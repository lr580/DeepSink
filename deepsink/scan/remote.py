"""通过统一 SSH 包装器收集远端扫描报告。"""

import base64
import hashlib
import io
import json
import shlex
import subprocess
import sys
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from ..models import ServerConfig
from ..servers import SERVERS, remote_command
from .report import summarize_report


def bundle() -> bytes:
    """只打包扫描依赖，不携带实验数据或数据库。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('board_scan/__init__.py', '')
        directory = Path(__file__).resolve().parent
        archive.write(directory.parent / 'config.py', 'board_scan/config.py')
        archive.write(directory.parent / 'models.py', 'board_scan/models.py')
        archive.write(directory.parent / 'manifest.py', 'board_scan/manifest.py')
        for name in ('__init__.py', '__main__.py', 'report.py', 'local.py'):
            archive.write(directory / name, 'board_scan/scan/' + name)
    return buffer.getvalue()


def remote(wrapper: Path, server: ServerConfig, code: str, timeout: int = 180):
    """所有连接统一交给显式指定的 Windows SSH 包装器。"""
    return remote_command(wrapper, server, 'python3 -c ' + shlex.quote(code), timeout=timeout)


def scan_server(wrapper: Path, server: ServerConfig, package: bytes, with_files=False) -> dict:
    """通过包装器在指定服务器执行 local 扫描，并核对报告来源。"""
    temporary = '/tmp/board-scan-' + uuid.uuid4().hex + '.zip'
    try:
        for start in range(0, len(package), 4000):
            chunk = base64.b64encode(package[start:start + 4000]).decode('ascii')
            code = 'import base64;open(%r,%r).write(base64.b64decode(%r))' % (
                temporary, 'xb' if start == 0 else 'ab', chunk)
            result = remote(wrapper, server, code)
            if result.returncode:
                raise RuntimeError('扫描代码传输失败：' + result.stderr.strip())
        command = [server.python_bin, '-m', 'board_scan.scan', 'local',
                   '--server-id', server.server_id, '--repo-root', server.repo_root, '--output', '-']
        if with_files:
            command.append('--with-files')
        code = '''import hashlib,os,subprocess,sys,tempfile,zipfile
from pathlib import Path
archive=Path(%r)
try:
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==%r, "扫描代码摘要不一致"
    with tempfile.TemporaryDirectory(prefix="board-scan-") as directory:
        with zipfile.ZipFile(archive) as package:
            package.extractall(directory)
        env=dict(os.environ,PYTHONPATH=directory,PYTHONDONTWRITEBYTECODE="1")
        result=subprocess.run(%r,env=env,cwd=directory)
        sys.exit(result.returncode)
finally:
    archive.unlink(missing_ok=True)
''' % (temporary, hashlib.sha256(package).hexdigest(), command)
        result = remote(wrapper, server, code)
        if result.returncode not in (0, 1):
            raise RuntimeError('远端扫描未完成：' + result.stderr.strip())
        try:
            payload = json.loads(result.stdout)
            report = payload['report'] if with_files else payload
        except ValueError as exc:
            raise RuntimeError('远端没有返回有效报告：' + result.stderr.strip()) from exc
        if report.get('server_id') != server.server_id or report.get('repo_root') != server.repo_root:
            raise ValueError('返回报告的服务器或仓库与目标不一致')
        summary = summarize_report(report)
        if result.returncode == 1 and not summary.get('errors'):
            raise ValueError('远端返回失败，但没有完整的扫描错误报告')
        return payload
    finally:
        # 上传或执行中断时也尽力清理临时包，清理错误不掩盖原始连接错误。
        try:
            remote(wrapper, server, 'from pathlib import Path;Path(%r).unlink(missing_ok=True)' % temporary, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass


def run_remote(args) -> int:
    """逐台收集远端报告，单台失败时保留错误并继续其余服务器。"""
    wrapper = args.ssh_wrapper.expanduser().resolve()
    if not wrapper.is_file():
        raise ValueError('SSH 包装器不存在：' + str(wrapper))
    selected = list(SERVERS) if args.servers is None else args.servers
    unknown = sorted(set(selected) - SERVERS.keys())
    if unknown:
        raise ValueError('未知服务器：' + ', '.join(unknown))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    package = bundle()
    failed = False
    for server_id in dict.fromkeys(selected):
        timestamp = datetime.now().astimezone().strftime('%Y%m%dT%H%M%S%f%z')
        try:
            payload = scan_server(wrapper, SERVERS[server_id], package, with_files=args.with_files)
            report = payload.get('report', payload)
            output = args.output_dir / (server_id + '-' + timestamp + '.json')
            with output.open('x', encoding='utf-8') as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write('\n')
            summary = summarize_report(report)
            failed = failed or bool(summary['errors'])
            print(json.dumps({'server': server_id, 'target': SERVERS[server_id].ssh_target, 'report': str(output.resolve()), 'sampled_at': report['finished_at'], 'summary': summary}, ensure_ascii=False), flush=True)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            failed = True
            error = {'server': server_id, 'target': SERVERS[server_id].ssh_target, 'time': timestamp, 'error': str(exc)}
            output = args.output_dir / (server_id + '-' + timestamp + '.error.json')
            with output.open('x', encoding='utf-8') as stream:
                json.dump(error, stream, ensure_ascii=False, indent=2)
            print(json.dumps(error, ensure_ascii=False), file=sys.stderr, flush=True)
    return 1 if failed else 0
