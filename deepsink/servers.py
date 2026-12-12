"""共享服务器连接配置；扫描器、controller 和 Windows SSH 包装器从同一入口读取。"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

if __package__:
    from . import config
    from .models import ServerConfig
else:
    # 包装器从任意工作目录直接调用本文件，仍使用完整包名导入。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from deepsink import config
    from deepsink.models import ServerConfig


# Windows 上调用方常常没有可见控制台（IDE 集成终端、pythonw、计划任务等），
# 此时 bash、内层 python 和 ssh 每次都会各自新建一个可见的 cmd 窗口，
# 采样/扫描会连续闪窗。CREATE_NO_WINDOW 让子进程使用隐藏控制台；
# Linux 上该常量不存在，保持 0，命令行行为不变。
HIDDEN_CONSOLE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

EXAMPLE_CONFIG = config.PROGRAM_ROOT / 'config' / 'servers.example.json'
""" 随仓示例；字段与 `models.ServerConfig` 一致。 """


def load_servers(path=None) -> dict[str, ServerConfig]:
    """读取本机连接配置；未配置时退回随仓示例，便于首次安装和测试。"""
    source = Path(path or config.SERVER_CONFIG)
    if not source.is_file():
        source = EXAMPLE_CONFIG
    data = json.loads(source.read_text(encoding='utf-8'))
    return {server_id: ServerConfig(server_id=server_id, **values) for server_id, values in data.items()}


SERVERS: dict[str, ServerConfig] = load_servers()


def ssh_connection(server: ServerConfig) -> tuple[str, int]:
    """拆分登录目标和端口，拒绝把无效配置当成 SSH 选项。"""
    destination, separator, port = server.ssh_target.rpartition(':')
    if (not separator or '@' not in destination or destination.startswith('-')
            or any(char.isspace() for char in destination)
            or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535):
        raise ValueError('ssh_target 必须是 用户@主机:端口，端口范围为 1–65535')
    return destination, int(port)


def remote_command(wrapper, server, command, *, stdin=None, timeout=180):
    """经统一 SSH 包装器运行命令，可通过标准输入传送只读采样脚本。"""
    args = [str(wrapper), '--server', server.server_id, command]
    if os.name == 'nt' and wrapper.suffix == '.sh':
        args.insert(0, str(Path(os.environ['ProgramFiles']) / 'Git/bin/bash.exe'))
    env = dict(os.environ, BOARD_PYTHON_BIN=sys.executable)
    return subprocess.run(args, input=stdin, capture_output=True, text=True, encoding='utf-8', timeout=timeout, env=env, creationflags=HIDDEN_CONSOLE)


def main(argv=None) -> int:
    """向包装器输出端口和登录目标；只读配置，不发起网络连接。"""
    parser = argparse.ArgumentParser(description='读取共享服务器的 SSH 连接参数')
    parser.add_argument('--server', choices=SERVERS, required=True)
    args = parser.parse_args(argv)
    try:
        destination, port = ssh_connection(SERVERS[args.server])
    except ValueError as exc:
        parser.error(str(exc))
    # 不输出换行，避免 Windows 的 CRLF 混入 Shell 参数；不生成可执行 Shell 代码。
    sys.stdout.write(f'{port}\t{destination}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
