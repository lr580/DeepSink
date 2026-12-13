"""重启本机看板后端：结束同端口旧进程，用当前代码启动新进程，并核对接口没有停在旧版本。"""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

PROGRAM_ROOT = Path(__file__).resolve().parents[1]
""" DeepSink 仓库根目录；重启命令与日志都相对它定位。 """

LOG_DIR = PROGRAM_ROOT / '.local' / 'logs'
""" 看板进程的标准输出与错误日志目录，沿用 .local/logs 的命名习惯。 """

WEB_MARKERS = ('deepsink web', 'deepsink.web')
""" 识别看板进程的命令行标记；调度器 `deepsink controller` 与扫描子命令不会命中。 """


def matches(command, port):
    """判断命令行是否为目标端口的看板进程；未写 --port 时按默认 8765 处理。"""
    if not command or not any(marker in command for marker in WEB_MARKERS):
        return False
    tokens = command.split()
    if '--port' in tokens:
        index = tokens.index('--port')
        return index + 1 < len(tokens) and tokens[index + 1] == str(port)
    for token in tokens:
        if token.startswith('--port='):
            return token.split('=', 1)[1] == str(port)
    return port == 8765


def windows_processes():
    """用 PowerShell 读取 python 进程的编号、启动时间与命令行；读取失败时返回空列表。"""
    query = "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Select-Object ProcessId,@{n='Started';e={if ($_.CreationDate) { $_.CreationDate.ToString('yyyy-MM-dd HH:mm:ss') }}},CommandLine | ConvertTo-Json -Compress"
    try:
        result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', query], capture_output=True, text=True, timeout=30)
        rows = json.loads(result.stdout.strip() or '[]')
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    if isinstance(rows, dict):
        rows = [rows]
    return [{'pid': int(row['ProcessId']), 'started': row.get('Started') or '', 'command': row.get('CommandLine') or ''} for row in rows]


def posix_processes():
    """在非 Windows 上从 ps 读取 python 进程，只保留含 python 的命令行。"""
    try:
        result = subprocess.run(['ps', '-eo', 'pid=,args='], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and 'python' in parts[1]:
            rows.append({'pid': int(parts[0]), 'started': '', 'command': parts[1]})
    return rows


def processes():
    """按平台列出候选进程，供 matches 过滤。"""
    return windows_processes() if os.name == 'nt' else posix_processes()


def terminate(pid):
    """强制结束指定进程；失败时由调用方观察端口是否释放。"""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/F'], capture_output=True, text=True)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def port_free(port):
    """尝试独占绑定端口；已有进程监听时绑定失败，说明还没释放。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(('127.0.0.1', port))
        except OSError:
            return False
        return True


def start(port, python):
    """以脱离当前会话的方式启动看板，返回进程号与日志路径。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out_path = LOG_DIR / f'web-{stamp}.out.log'
    err_path = LOG_DIR / f'web-{stamp}.err.log'
    out = out_path.open('w', encoding='utf-8', errors='replace')
    err = err_path.open('w', encoding='utf-8', errors='replace')
    options = dict(cwd=str(PROGRAM_ROOT), stdin=subprocess.DEVNULL, stdout=out, stderr=err)
    if os.name == 'nt':
        options['creationflags'] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    else:
        options['start_new_session'] = True
    process = subprocess.Popen([python, '-X', 'utf8', '-u', '-m', 'deepsink.web', '--port', str(port)], **options)
    out.close()
    err.close()
    return process.pid, out_path, err_path


def probe(path, timeout=3):
    """请求本机接口；返回状态码与正文，连接失败时状态码为 None。"""
    try:
        with urllib.request.urlopen(path, timeout=timeout) as response:
            return response.status, response.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode('utf-8', 'replace')
    except OSError as error:
        return None, str(error)


def first_line(path):
    """读取启动横幅；进程刚起来时日志可能还是空的。"""
    try:
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            if line.strip():
                return line.strip()
    except OSError:
        pass
    return ''


def main(argv=None):
    parser = argparse.ArgumentParser(description='重启本机看板后端并核对接口')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--wait', type=float, default=25)
    args = parser.parse_args(argv)
    base = f'http://127.0.0.1:{args.port}'
    stale = [row for row in processes() if matches(row['command'], args.port)]
    for row in stale:
        terminate(row['pid'])
        print(f"结束进程 {row['pid']}（启动于 {row['started'] or '未知'}）：{row['command']}")
    deadline = time.monotonic() + 15
    while not port_free(args.port) and time.monotonic() < deadline:
        time.sleep(0.3)
    if not port_free(args.port):
        raise SystemExit(f'端口 {args.port} 仍被占用，请手工检查')
    pid, out_path, err_path = start(args.port, args.python)
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        if probe(base + '/api/board')[0] == 200:
            break
        time.sleep(0.3)
    board_status, _ = probe(base + '/api/board')
    if board_status != 200:
        raise SystemExit(f'看板未在 {args.wait} 秒内就绪：{first_line(err_path) or first_line(out_path) or "无输出"}')
    curve_status, curve_body = probe(base + '/api/run-curves')
    route_ok = curve_status == 400 and '需要 run_id' in curve_body
    alive = [row for row in processes() if matches(row['command'], args.port)]
    print(f'看板已启动：PID {pid}，端口 {args.port}，同端口进程 {len(alive)} 个')
    print(f'启动横幅：{first_line(out_path) or "未知"}')
    print(f'日志：{out_path.relative_to(PROGRAM_ROOT)} / {err_path.relative_to(PROGRAM_ROOT)}')
    print(f'接口核对：/api/board {board_status}，/api/run-curves {curve_status}（{"路由存在" if route_ok else "疑似旧代码"}）')
    if len(alive) != 1:
        raise SystemExit(f'同端口仍有 {len(alive)} 个看板进程，请手工清理：' + '，'.join(str(row['pid']) for row in alive))
    if not route_ok:
        raise SystemExit('接口核对失败：/api/run-curves 没有返回 run_id 校验错误，确认 frontend/dist 与后端代码是最新的')
    print(f'打开 {base}/')


if __name__ == '__main__':
    main()
