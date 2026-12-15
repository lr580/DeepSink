"""安装或更新 DeepSink：同一命令可重复执行，首次安装与后续更新走同一套步骤。"""

import argparse
import os
import shutil
import subprocess
import sys

from . import config

ROOT = config.PROGRAM_ROOT
""" DeepSink 仓库根目录；拉取代码、安装 Python 包和构建前端都相对它执行。 """


def run(command, check=True):
    """回显并执行命令；检查模式失败时抛出异常，并保留命令原文方便手工重跑。"""
    text = ' '.join(str(part) for part in command)
    print('$ ' + text, flush=True)
    code = subprocess.run([str(part) for part in command], cwd=str(ROOT)).returncode
    if check and code:
        raise ValueError(f'命令失败（退出码 {code}）：{text}')
    return code


def pull():
    """干净的 Git 工作树先快速前进到远端；分叉、缺少远端或不是 Git 仓库时提示后继续用当前代码。"""
    if not (ROOT / '.git').exists():
        print('跳过拉取：当前目录不是 Git 仓库，按现有代码安装。', flush=True)
        return
    try:
        status = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain'], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        print('跳过拉取：无法调用 git，按现有代码安装。', flush=True)
        return
    if status.returncode:
        print('跳过拉取：git status 执行失败，按现有代码安装。', flush=True)
        return
    if status.stdout.strip():
        print('跳过拉取：工作树有未提交改动，按现有代码安装。', flush=True)
        return
    try:
        result = subprocess.run(['git', '-C', str(ROOT), 'pull', '--ff-only'], env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))
    except (OSError, subprocess.SubprocessError):
        print('拉取未完成：无法调用 git，继续用现有代码安装。', flush=True)
        return
    if result.returncode:
        print('拉取未完成：本地与远端分叉或没有远端，继续用现有代码安装。', flush=True)
        return
    print('代码已更新到远端最新提交。', flush=True)


def python_package(python):
    """可编辑安装当前仓库，刷新 deepsink 命令入口和 Python 依赖。"""
    run([python, '-m', 'pip', 'install', '-e', '.'])


def frontend(npm):
    """按锁文件重装前端依赖再构建；esbuild 安装脚本未批准或依赖缺失时按提示补齐后重试一次。"""
    if run([npm, '--prefix', 'frontend', 'ci'], check=False):
        print('依赖安装失败，先批准 esbuild 安装脚本再重试。', flush=True)
        run([npm, '--prefix', 'frontend', 'install-scripts', 'approve', 'esbuild'], check=False)
        run([npm, '--prefix', 'frontend', 'ci'])
    if run([npm, '--prefix', 'frontend', 'run', 'build'], check=False):
        print('前端构建失败，重装依赖后重试一次。', flush=True)
        run([npm, '--prefix', 'frontend', 'ci'])
        run([npm, '--prefix', 'frontend', 'run', 'build'])


def install(python=None, pull_changes=True):
    """先确认解释器和 npm，再依次结束拉取、Python 包安装和前端构建。"""
    python = python or sys.executable
    if sys.version_info < (3, 9):
        raise ValueError('需要 Python 3.9 或更高版本，当前为 ' + sys.version.split()[0])
    npm = shutil.which('npm')
    if not npm:
        raise ValueError('未找到 npm：请先安装带 npm 的 Node.js（推荐 22 版）并重新打开终端。')
    if not (ROOT / 'frontend' / 'package.json').is_file():
        raise ValueError('缺少 frontend/package.json：请在 DeepSink 仓库根目录安装。')
    if pull_changes:
        pull()
    print('安装 Python 包…', flush=True)
    python_package(python)
    print('安装前端依赖并构建…', flush=True)
    frontend(npm)
    print('安装或更新完成。启动看板和调度器：deepsink start', flush=True)


def main(argv=None):
    """解析参数并执行安装；供 scripts/install.py 在未装命令入口时直接调用。"""
    parser = argparse.ArgumentParser(description='安装或更新 DeepSink，可重复执行')
    parser.add_argument('--python', default=sys.executable, help='安装 Python 包使用的解释器')
    parser.add_argument('--no-pull', action='store_true', help='不拉取 Git 远端，只用当前代码安装')
    args = parser.parse_args(argv)
    try:
        install(python=args.python, pull_changes=not args.no_pull)
    except (OSError, ValueError) as exc:
        print('安装失败：' + str(exc), file=sys.stderr)
        return 2
    return 0
