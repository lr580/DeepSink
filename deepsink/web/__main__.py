"""启动本地实验看板，向浏览器提供 Vue 静态资源和同源 JSON 接口。"""

import argparse
import json
import sqlite3
import subprocess
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import DEFAULT_DB, config
from ..controller import Controller, dispatch_preview
from ..failures import review_failure
from ..review_store import set_review_status
from ..servers import SERVERS
from .service import Sync, baseline_set, board_data, comparison_data, export_download, live_server, queue_change, run_curves, save_plan, save_result_view

DEV_ORIGINS = {'http://127.0.0.1:5173', 'http://localhost:5173'}
""" 允许写请求的开发代理来源；只放行本机 5173（vite），其它来源仍按同源校验拒绝。 """

FILE_TYPES = {'.md': 'text/plain; charset=utf-8', '.txt': 'text/plain; charset=utf-8', '.log': 'text/plain; charset=utf-8', '.csv': 'text/plain; charset=utf-8', '.py': 'text/plain; charset=utf-8', '.sh': 'text/plain; charset=utf-8', '.yaml': 'text/plain; charset=utf-8', '.yml': 'text/plain; charset=utf-8', '.json': 'application/json; charset=utf-8', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.pdf': 'application/pdf'}
""" 资料文件的响应类型；图片与 PDF 供成果视图预览，其它类型仍按纯文本或下载处理。 """


class Handler(SimpleHTTPRequestHandler):
    """只提供构建目录内的静态资源，并限制写接口为同源 JSON 请求。"""

    def payload(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def valid_host(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

    def list_directory(self, path):
        self.send_error(404)

    def end_headers(self):
        """ 静态资源分开缓存策略：入口页每次向服务端校验，带内容摘要的 bundle 可长期缓存；重建后入口不会再指向已删除的旧文件，避免整页空白。 """
        path = urlsplit(self.path).path
        if not (path.startswith('/api/') or path.startswith('/files/')):
            self.send_header('Cache-Control', 'public, max-age=31536000, immutable' if path.startswith('/assets/') else 'no-cache')
        super().end_headers()

    def serve_file(self, relative, root=None):
        """只读返回资料文件：`/files/` 指研究工作区，`/docs/` 指 DeepSink 自己的文档；隐藏目录和越界路径一律 404。"""
        root = (root or config.WORKSPACE).resolve()
        parts = [part for part in relative.split('/') if part]
        if not parts or any(part.startswith('.') or '\\' in part for part in parts):
            return self.send_error(404)
        target = (root / Path(*parts)).resolve()
        if root not in target.parents or not target.is_file():
            return self.send_error(404)
        data = target.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', FILE_TYPES.get(target.suffix.lower(), 'application/octet-stream'))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def download(self, artifact):
        """以附件形式返回服务端生成的导出文件；文件名只含 ASCII 安全字符。"""
        name, media, data = artifact
        self.send_response(200)
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Content-Disposition', f'attachment; filename="{name}"')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        url = urlsplit(self.path)
        if url.path.startswith('/files/'):
            return self.serve_file(unquote(url.path[len('/files/'):]))
        if url.path.startswith('/docs/'):
            return self.serve_file(unquote(url.path[len('/docs/'):]), config.PROGRAM_ROOT / 'docs')
        if not url.path.startswith('/api/'):
            return super().do_GET()
        try:
            if url.path == '/api/board':
                result = board_data(self.server.db)
            elif url.path == '/api/comparison':
                result = comparison_data(self.server.db, parse_qs(url.query))
            elif url.path == '/api/baselines':
                result = baseline_set(parse_qs(url.query))
            elif url.path == '/api/export':
                return self.download(export_download(self.server.db, parse_qs(url.query)))
            elif url.path == '/api/sync':
                result = self.server.sync.status()
            elif url.path == '/api/controller':
                result = self.server.controller.status()
            elif url.path in {'/api/live/' + s for s in SERVERS}:
                result = live_server(self.server.db, url.path.rsplit('/', 1)[1])
            elif url.path == '/api/run-curves':
                result = run_curves(self.server.db, parse_qs(url.query))
            else:
                return self.payload({'error': '接口不存在'}, 404)
            self.payload(result)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as exc:
            self.payload({'error': str(exc)}, 400)

    def do_POST(self):
        """ 写请求要求本地 Host 与 JSON 类型；Origin 须是本机同源地址，额外放行本机 5173 开发代理。 """
        origin = 'http://' + self.headers.get('Host', '')
        given = self.headers.get('Origin', origin)
        # 127.0.0.1 与 localhost 指同一台本机，代理改写 Host 或省略默认端口时都算同源。
        local_origins = {origin, 'http://127.0.0.1', 'http://localhost', 'http://127.0.0.1:' + str(self.server.server_port), 'http://localhost:' + str(self.server.server_port), *DEV_ORIGINS}
        if not self.valid_host() or given not in local_origins or self.headers.get_content_type() != 'application/json':
            print('拒绝写请求：Host=' + str(self.headers.get('Host')) + '，Origin=' + str(self.headers.get('Origin')) + '，Content-Type=' + str(self.headers.get('Content-Type')), flush=True)
            return self.payload({'error': '需要本地同源 JSON 请求'}, 403)
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 4_194_304:
                raise ValueError('请求大小无效')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('需要 JSON 对象')
            if self.path == '/api/queue':
                queue_change(self.server.db, data)
            elif self.path == '/api/reviews':
                set_review_status(self.server.db, data)
            elif self.path == '/api/failures/review':
                review_failure(self.server.db, data)
            elif self.path in ('/api/plans/create', '/api/plans/update', '/api/plans/delete'):
                save_plan(self.server.db, self.path.rsplit('/', 1)[1], data)
            elif self.path in ('/api/result-views/create', '/api/result-views/update', '/api/result-views/delete', '/api/result-views/move'):
                save_result_view(self.server.db, self.path.rsplit('/', 1)[1], data)
            elif self.path == '/api/sync':
                self.server.sync.start()
            elif self.path == '/api/controller':
                action = data.get('action')
                if action == 'start':
                    self.server.controller.start()
                elif action == 'stop':
                    self.server.controller.stop()
                elif action == 'preview':
                    return self.payload(dispatch_preview(self.server.db))
                else:
                    raise ValueError('未知 controller 操作')
            else:
                return self.payload({'error': '接口不存在'}, 404)
            self.payload({'ok': True})
        except (ValueError, KeyError, TypeError, sqlite3.Error, OSError) as exc:
            self.payload({'error': str(exc)}, 400)


def code_version():
    """返回程序目录当前的短提交号；取不到时为 unknown，便于核对监听进程跑的是哪版代码。"""
    try:
        result = subprocess.run(['git', '-C', str(config.PROGRAM_ROOT), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, timeout=5)
        return result.stdout.strip() or 'unknown'
    except (OSError, subprocess.SubprocessError):
        return 'unknown'


def serve(port=8765, db=None):
    """启动本地页面；`deepsink web` 与 `python -m deepsink.web` 共用同一入口。"""
    db = Path(db or DEFAULT_DB)
    dist = config.FRONTEND_DIST
    if not (dist / 'index.html').is_file():
        raise ValueError('请先在 board/frontend 运行 npm ci 和 npm run build')
    if not db.is_file():
        raise ValueError('任务库不存在：' + str(db))
    with ThreadingHTTPServer(('127.0.0.1', port), partial(Handler, directory=str(dist))) as server:
        server.db = db.resolve()
        server.sync = Sync(server.db)
        server.controller = Controller(server.db)
        print(f'DeepSink  http://127.0.0.1:{server.server_port}  ·  代码 {code_version()}  ·  {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if server.controller.thread:
                server.controller.stop()
                server.controller.thread.join()


def main(argv=None):
    parser = argparse.ArgumentParser(description='启动本地 Vue 实验看板')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    args = parser.parse_args(argv)
    try:
        serve(port=args.port, db=args.db)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
