"""同时启动本机看板与调度器：前台命令重启两者，`-b` 只补齐缺失的后台进程。"""

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config, task_store, web_control
from .controller import Controller

LOG_DIR = web_control.LOG_DIR
""" 看板和调度器的标准输出与错误日志，沿用 .local/logs 的命名习惯。 """


def spawn(module_args, prefix, python):
    """以脱离当前会话的方式启动后台进程，返回进程对象与两个日志路径。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out_path = LOG_DIR / f'{prefix}-{stamp}.out.log'
    err_path = LOG_DIR / f'{prefix}-{stamp}.err.log'
    out = out_path.open('w', encoding='utf-8', errors='replace')
    err = err_path.open('w', encoding='utf-8', errors='replace')
    options = dict(cwd=str(config.PROGRAM_ROOT), stdin=subprocess.DEVNULL, stdout=out, stderr=err)
    if os.name == 'nt':
        options['creationflags'] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    else:
        options['start_new_session'] = True
    try:
        process = subprocess.Popen([python, '-X', 'utf8', '-u', '-m', *module_args], **options)
    finally:
        out.close()
        err.close()
    return process, out_path, err_path


def ensure_database(db):
    """网页要求任务库已存在；首次启动时建一份空库，后续写入沿用同一份库。"""
    path = Path(db)
    with task_store.connect(path, write=True):
        pass
    print(f'已创建空任务库：{path}', flush=True)


def stop_web(port):
    """结束同端口的旧看板进程，并等端口释放后再启动新进程。"""
    stale = [row for row in web_control.processes() if web_control.matches(row['command'], port)]
    for row in stale:
        web_control.terminate(row['pid'])
        print(f"结束看板进程 {row['pid']}（启动于 {row['started'] or '未知'}）", flush=True)
    deadline = time.monotonic() + 15
    while not web_control.port_free(port) and time.monotonic() < deadline:
        time.sleep(0.3)
    if not web_control.port_free(port):
        raise ValueError(f'端口 {port} 仍被占用，请手工检查')


def idle_controller(interval):
    """先请求调度器停止，等它交出本机锁再结束网页，避免在派发途中强行中断。"""
    controller = Controller(config.DEFAULT_DB)
    if not controller.status().get('running'):
        return
    stop_path = Path(str(Path(config.DEFAULT_DB).resolve()) + '.controller.stop')
    stop_path.write_text('stop', encoding='utf-8')
    print('已请求调度器停止，等待本轮结束后退出…', flush=True)
    # 网页内线程固定按 30 秒轮询；一轮里两台服务器的只读采样各最多 60 秒，等待上限一并覆盖。
    deadline = time.monotonic() + max(interval, 30) + 150
    while time.monotonic() < deadline:
        if not controller.status().get('running'):
            print('调度器已停止新增派发。', flush=True)
            return
        time.sleep(0.5)
    raise ValueError('调度器仍在退出过程中，请稍后重试本命令')


def wait_web(port, wait, out_path, err_path):
    """等看板接口返回 200，返回站点根地址；超时用首行日志说明原因。"""
    base = f'http://127.0.0.1:{port}'
    deadline = time.monotonic() + wait
    status, _ = web_control.probe(base + '/api/board')
    while status != 200 and time.monotonic() < deadline:
        time.sleep(0.3)
        status, _ = web_control.probe(base + '/api/board')
    if status != 200:
        raise ValueError(f'看板未在 {wait} 秒内就绪：{web_control.first_line(err_path) or web_control.first_line(out_path) or "无输出"}')
    return base


def ensure_controller(interval, python):
    """拉起独立调度器并核对存活，返回两个日志路径；同库已有 controller 时只提示。"""
    controller, ctl_out, ctl_err = spawn(['deepsink', 'controller', 'run', '--interval', str(interval)], 'controller', python)
    time.sleep(3)
    if controller.poll() is not None:
        detail = web_control.first_line(ctl_err) or web_control.first_line(ctl_out) or '无输出'
        if '已有 controller 在运行' in detail:
            print('调度器已在运行，未重复启动。', flush=True)
        else:
            raise ValueError(f'调度器启动失败（退出码 {controller.returncode}）：{detail}；日志 {ctl_err}')
    else:
        print(f'调度器已启动：PID {controller.pid}，轮询间隔 {interval} 秒', flush=True)
    return ctl_out, ctl_err


def board_pid(port):
    """同端口看板进程的进程号；没有命中时返回 None。"""
    for row in web_control.processes():
        if web_control.matches(row['command'], port):
            return row['pid']
    return None


def start(port=8765, interval=30, python=None, wait=25):
    """一条命令完成重启：先停调度器，再换网页，最后拉起独立调度器。"""
    python = python or sys.executable
    if interval < 5:
        raise ValueError('调度器轮询间隔至少为 5 秒')
    if not Path(config.DEFAULT_DB).is_file():
        ensure_database(config.DEFAULT_DB)
    idle_controller(interval)
    stop_web(port)
    pid, web_out, web_err = web_control.start(port, python)
    base = wait_web(port, wait, web_out, web_err)
    print(f'看板已启动：PID {pid}，{base}/', flush=True)
    print(f'启动横幅：{web_control.first_line(web_out) or "未知"}', flush=True)
    ctl_out, ctl_err = ensure_controller(interval, python)
    print(f'日志：{web_out.relative_to(config.PROGRAM_ROOT)} / {web_err.relative_to(config.PROGRAM_ROOT)}', flush=True)
    print(f'      {ctl_out.relative_to(config.PROGRAM_ROOT)} / {ctl_err.relative_to(config.PROGRAM_ROOT)}', flush=True)
    print(f'打开 {base}/，到「进行中任务」查看调度器状态。', flush=True)


def start_background(port=8765, interval=30, python=None, wait=25):
    """后台启动：只补齐尚未运行的服务，已在运行时提示后直接退出，不重启旧进程。"""
    python = python or sys.executable
    if interval < 5:
        raise ValueError('调度器轮询间隔至少为 5 秒')
    base = f'http://127.0.0.1:{port}'
    if web_control.probe(base + '/api/board')[0] == 200:
        print(f'看板已在运行：PID {board_pid(port) or "未知"}，{base}/；未启动第二份。', flush=True)
    else:
        if not web_control.port_free(port):
            raise ValueError(f'端口 {port} 已被其他进程占用（PID {board_pid(port) or "未知"}），未启动第二份；先执行 deepsink stop 或手工清理')
        if not Path(config.DEFAULT_DB).is_file():
            ensure_database(config.DEFAULT_DB)
        pid, web_out, web_err = web_control.start(port, python)
        base = wait_web(port, wait, web_out, web_err)
        print(f'看板已在后台启动：PID {pid}，{base}/', flush=True)
        print(f'启动横幅：{web_control.first_line(web_out) or "未知"}', flush=True)
        print(f'日志：{web_out.relative_to(config.PROGRAM_ROOT)} / {web_err.relative_to(config.PROGRAM_ROOT)}', flush=True)
    if Controller(config.DEFAULT_DB).status().get('running'):
        print('调度器已在运行，未重复启动。', flush=True)
    else:
        ctl_out, ctl_err = ensure_controller(interval, python)
        print(f'日志：{ctl_out.relative_to(config.PROGRAM_ROOT)} / {ctl_err.relative_to(config.PROGRAM_ROOT)}', flush=True)
    print(f'关闭终端窗口不影响已启动的后台进程；需要换用新代码时执行前台 deepsink start。打开 {base}/', flush=True)


def stop(port=8765):
    """停止新增派发并关闭网页后端；已经下发到服务器的训练继续跑完。"""
    idle_controller(30)
    if any(web_control.matches(row['command'], port) for row in web_control.processes()):
        stop_web(port)
    else:
        print(f'端口 {port} 没有在运行的看板进程。', flush=True)
    print('已停止：调度器不再新增派发，网页后端已关闭；已下发到服务器的训练继续执行。', flush=True)
