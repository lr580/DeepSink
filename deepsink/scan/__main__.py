"""扫描命令入口，由显式子命令选择本机或远端扫描。"""

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from .local import add_local_arguments, run_local
from .. import config


def main(argv=None) -> int:
    """由显式子命令选择执行路径；导入模块不扫描、不连接服务器。"""
    parser = argparse.ArgumentParser(description='扫描本机实验，或通过 SSH 收集远端实验报告')
    commands = parser.add_subparsers(dest='command', required=True)
    local_parser = commands.add_parser('local', help='只扫描当前机器上的仓库')
    add_local_arguments(local_parser)
    remote_parser = commands.add_parser('remote', help='通过 Windows SSH 包装器收集服务器报告')
    remote_parser.add_argument('--ssh-wrapper', type=Path, required=True)
    remote_parser.add_argument('--output-dir', type=Path, required=True, help='调用端收集目录；每次生成新文件，不覆盖旧报告')
    remote_parser.add_argument('--servers', nargs='+', metavar='SERVER', help='服务器代号，默认收集全部配置服务器')
    remote_parser.add_argument('--with-files', action='store_true', help='带回任务入库使用的轻量原件')
    plans_parser = commands.add_parser('plans', help='预览旧文档映射，或导入核对后的计划包')
    plans_parser.add_argument('action', choices=['preview', 'import'])
    plans_parser.add_argument('input', type=Path, help='preview 读取来源映射，import 读取预览产生的包')
    plans_parser.add_argument('--db', type=Path, default=config.DEFAULT_DB)
    plans_parser.add_argument('--repo', type=Path, default=config.WORKSPACE)
    plans_parser.add_argument('--output', type=Path, help='保存完整处理结果')
    args = parser.parse_args(argv)
    try:
        if args.command == 'plans':
            from .plan_migration import import_plans, prepare_plans
            from ..main import atomic_file
            data = json.loads(args.input.read_text(encoding='utf-8-sig'))
            result = prepare_plans(args.db, data, root=args.repo) if args.action == 'preview' else import_plans(args.db, data)
            output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
            if args.output:
                atomic_file(args.output, output.encode('utf-8'))
                print(json.dumps({'output': str(args.output), 'plans': len(result['plans']) if isinstance(result['plans'], list) else result['plans'], 'review': len(result.get('review', []))}, ensure_ascii=False))
            else:
                print(output, end='')
            return 1 if result.get('review') else 0
        if args.command == 'local':
            return run_local(args)
        from .remote import run_remote
        return run_remote(args)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print('扫描失败：' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
