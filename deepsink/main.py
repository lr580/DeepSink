"""实验看板命令入口：计划、任务、扫描、导入及导出。

scan 在执行机生成报告并可携带轻量原件。preview 展示任务归属，import 将
Task、运行摘要和指标事务性登记。list/show/report/export 从任务库离线查询。
默认数据库为本机数据目录的 `.local/db.sqlite3`，可通过 --db 指定。

示例：deepsink scan --server-id new
      deepsink import report.json
      deepsink list --dataset SD --seed 42
      deepsink start
      deepsink start -b
      deepsink stop
      deepsink web

双服连接及原件收集由 `deepsink scan remote` 负责。通过 --db 显式打开旧扫描库仍可查询。
退出码 0 为成功，1 为部分扫描/查看失败，2 为参数、
报告、数据库或文件操作失败。默认任务库提交变更后刷新计划页和明细 CSV。
"""

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from uuid import uuid4
from pathlib import Path
from typing import Optional

from . import DEFAULT_DB, config

REPO = config.WORKSPACE
""" 研究工作区根目录；计划来源路径和对比导出按它解析。 """
RECORD_KINDS = ('job', 'condition', 'experiment', 'output', 'unclassified', 'state', 'audit')


def _dump(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def _tsv(values) -> None:
    """统一转义终端列表中的空值、换行和制表符。"""
    print('\t'.join('-' if value is None else str(value).replace('\t', ' ').replace('\n', ' ') for value in values))


def atomic_file(path, data):
    """以同目录临时文件发布完整内容，允许并发写入相同的内容地址。"""
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _add_db_argument(parser) -> None:
    """统一使用当前工作树中的任务库作为默认路径。"""
    parser.add_argument('--db', type=Path, default=DEFAULT_DB, help='本地 SQLite 文件路径')


def _add_filters(parser) -> None:
    """任务查询和导出共用筛选参数，旧扫描库的限制在执行前校验。"""
    parser.add_argument('--server', action='append', default=[], help='可重复；同字段多值为或，不同字段为且')
    parser.add_argument('--dataset', action='append', default=[])
    parser.add_argument('--seed', action='append', type=int, default=[])
    parser.add_argument('--model', action='append', default=[])
    parser.add_argument('--kind', action='append', default=[], choices=RECORD_KINDS, help='仅用于旧扫描库；默认包含全部记录类别')


def _register_plan_commands(commands) -> None:
    """注册计划命令，每个操作直接绑定其处理函数。"""
    plan_command = commands.add_parser('plan', help='维护研究计划及其关联任务')
    plan_commands = plan_command.add_subparsers(dest='plan_command', required=True)
    for verb, description, handler in (('create', '从 Markdown 创建计划', _create_plan), ('list', '列出或反查计划', _list_plans), ('show', '查看计划及关联任务', _show_plan), ('edit', '编辑计划正文和状态', _edit_plan), ('link', '关联已有任务', _change_plan_links), ('unlink', '解除任务关联', _change_plan_links), ('export', '导出只读 Markdown 进度视图', _export_plans)):
        cmd = plan_commands.add_parser(verb, help=description)
        cmd.set_defaults(handler=handler)
        _add_db_argument(cmd)
        if verb == 'export':
            cmd.add_argument('--output', type=Path, default=Path('docs/RESEARCH_BOARD.md'), help='仓库内 Markdown 导出路径')
        if verb in ('show', 'edit', 'link', 'unlink'):
            cmd.add_argument('plan_id')
        if verb in ('create', 'edit'):
            default = None if verb == 'create' else argparse.SUPPRESS
            cmd.add_argument('--title', required=verb == 'create', default=default)
            cmd.add_argument('--file', type=Path, required=verb == 'create', help='读取 Markdown 正文；原文件只读')
            cmd.add_argument('--status', choices=['active', 'closed'], default=default)
            cmd.add_argument('--include-in-comparison', action=argparse.BooleanOptionalAction, default=True if verb == 'create' else argparse.SUPPRESS, help='是否参与准确率对比，默认开启')
            start = cmd.add_mutually_exclusive_group()
            start.add_argument('--started-at', default=default, help='计划启动日期 YYYY-MM-DD，或带时区 ISO 时间')
            if verb == 'edit':
                start.add_argument('--clear-started-at', action='store_true', help='清空起始时间')
        if verb == 'create':
            cmd.add_argument('--id', dest='plan_id', help='省略时生成 UUID')
        if verb in ('create', 'link', 'unlink'):
            cmd.add_argument('--task', action='append', default=[], required=verb in ('link', 'unlink'))
        if verb == 'list':
            cmd.add_argument('--status', choices=['active', 'closed'])
            cmd.add_argument('--task', help='反查使用该 task_id 的全部计划')
        if verb == 'show':
            cmd.add_argument('--original', action='store_true', help='查看首次录入原文')
        if verb in ('list', 'show'):
            cmd.add_argument('--json', action='store_true')


def _register_source_commands(commands) -> None:
    """扫描只注册转发入口，选择扫描后再加载其参数和实现。"""
    scan = commands.add_parser('scan', add_help=False, help='扫描本地已有实验，保存 JSON 来源报告')
    scan.set_defaults(handler=_scan, forward_scan=True, scan_prog=scan.prog)
    for verb, description in [('import', '从扫描材料登记独立任务和运行'), ('preview', '预览任务归属与待核对来源')]:
        cmd = commands.add_parser(verb, help=description)
        cmd.set_defaults(handler=_import_tasks)
        _add_db_argument(cmd)
        cmd.add_argument('--repo', type=Path, default=REPO, help='迁移旧任务库时用于找回指标的旧附件根目录')
        cmd.add_argument('--from-db', type=Path, help='读取旧扫描库当前采用的报告')
        cmd.add_argument('--output', type=Path, help='将提取或导入回执保存到文件')
        cmd.add_argument('--bindings', type=Path, help='人工核对的接续映射 JSON：提取的 task_id 到原 run_id')
        cmd.add_argument('files', type=Path, nargs='*', help='扫描报告或带原件的采集包')


def _register_review_commands(commands) -> None:
    """待核对来源由同步落库，页面与命令读同一份记录。"""
    review = commands.add_parser('review', help='查看并登记同步发现的待核对来源')
    verbs = review.add_subparsers(dest='review_command', required=True)
    for verb, description in (('list', '按状态和服务器列出来源清单'), ('resolve', '标记来源已处理'), ('reopen', '恢复为待核对')):
        cmd = verbs.add_parser(verb, help=description)
        _add_db_argument(cmd)
        cmd.set_defaults(handler=_review)
        if verb == 'list':
            cmd.add_argument('--status', choices=['pending', 'resolved', 'all'], default='pending', help='默认只看仍待核对的来源')
            cmd.add_argument('--server', help='只显示这台服务器的记录')
            cmd.add_argument('--json', action='store_true')
        else:
            cmd.add_argument('review_id', help='review- 开头的来源编号')
            cmd.add_argument('--note', default='', help='处理说明，写入来源记录')


def _register_queue_commands(commands) -> None:
    """注册全局任务队列及双服资源预览。"""
    queue = commands.add_parser('queue', help='维护全局队列、查看候选 GPU')
    verbs = queue.add_subparsers(dest='queue_command', required=True)
    for verb, description in [('list', '按全局位置查看队列'), ('add', '批量追加任务或更新资源条件'), ('move', '将一批任务移至指定任务之前'), ('remove', '批量移出任务'), ('preview', '只读采样并解释单卡资源条件')]:
        cmd = verbs.add_parser(verb, help=description)
        _add_db_argument(cmd)
        cmd.set_defaults(handler=_queue)
        if verb in ('list', 'preview'):
            cmd.add_argument('--json', action='store_true')
        else:
            cmd.add_argument('task_ids', nargs='+', help='完整任务编号')
        if verb == 'list':
            cmd.add_argument('--plan', help='仅显示该计划的任务，保留全局位置')
        if verb == 'move':
            cmd.add_argument('--before', required=True, help='队列中的目标任务编号')
        if verb == 'add':
            targets = cmd.add_mutually_exclusive_group()
            targets.add_argument('--servers', dest='allowed_server_ids', nargs='+', default=argparse.SUPPRESS, help='允许的服务器编号，例如 old new')
            targets.add_argument('--all-servers', dest='allowed_server_ids', action='store_const', const=None, default=argparse.SUPPRESS, help='恢复使用全局服务器配置')
            memory = cmd.add_mutually_exclusive_group()
            memory.add_argument('--min-free-mib', type=int, default=argparse.SUPPRESS, help='按预检设置最低空闲显存（MiB）')
            memory.add_argument('--use-manifest-memory', dest='min_free_mib', action='store_const', const=None, default=argparse.SUPPRESS, help='恢复使用原清单的显存门槛')
            cards = cmd.add_mutually_exclusive_group()
            cards.add_argument('--gpus', dest='gpu_ids', type=int, nargs='+', default=argparse.SUPPRESS, help='指定使用的 GPU 编号，例如 0 1')
            cards.add_argument('--auto-gpus', dest='gpu_ids', action='store_const', const=None, default=argparse.SUPPRESS, help='恢复由调度按空闲情况选择')


def _register_task_commands(commands) -> None:
    """注册任务查询和统一导出入口。"""
    list_command = commands.add_parser('list', help='按服务器、数据集、模型、seed 列出独立任务')
    list_command.set_defaults(handler=_list_tasks)
    _add_db_argument(list_command)
    _add_filters(list_command)
    list_command.add_argument('--json', action='store_true', help='输出完整 JSON；默认显示摘要')

    show_command = commands.add_parser('show', help='查看任务基本信息、运行历史与外存文件路径')
    show_command.set_defaults(handler=_show_tasks)
    _add_db_argument(show_command)
    show_command.add_argument('record_ids', nargs='+', help='完整 task- 编号，可一次指定多个')

    note_command = commands.add_parser('note', help='写入任务备注：人工核验结论或说明')
    note_command.set_defaults(handler=_note)
    _add_db_argument(note_command)
    note_command.add_argument('task_id', help='完整 task- 编号')
    note_command.add_argument('--text', default='', help='备注正文；省略或传空字符串表示清空')

    report_command = commands.add_parser('report', help='汇总任务、运行和已有指标的数量')
    report_command.set_defaults(handler=_report)
    _add_db_argument(report_command)
    export_command = commands.add_parser('export', help='只读导出任务明细或实验结果对比表')
    export_command.set_defaults(handler=_export)
    _add_db_argument(export_command)
    _add_filters(export_command)
    export_command.add_argument('--output', type=Path, help='comparison 默认写入本机数据目录的 exports/；其他导出需指定输出路径')
    export_command.add_argument('--format', choices=['xlsx', 'csv', 'comparison'], help='默认由 .xlsx / .csv 后缀推断；csv 为每表一个 CSV 的目录，comparison 为结果对比目录')
    export_command.add_argument('--comparison-format', choices=['xlsx', 'csv', 'latex'], help='仅用于 --format comparison；对比表格式默认为 xlsx，仅输出对比表')
    export_command.add_argument('--extra', nargs='+', choices=['csv', 'json'], default=[], help='仅用于 --format comparison；附加 results.csv 和/或 sources.json')
    export_command.add_argument('--horizon', type=int, help='仅用于 --format comparison；默认 -1 为 overall，正整数为单个预测步')
    export_command.add_argument('--plan', nargs='*', action='append', default=None, help='仅用于 comparison；不带参数表示全部计划，也可输入多个 plan_id，Excel 每个计划一个 sheet')
    export_command.add_argument('--labels', choices=['compact', 'full'], help='仅用于 comparison Excel；默认 compact 按方案并排各数据集，full 按运行显示完整标签')
    export_command.add_argument('--single-sheet', action='store_true', help='仅用于 comparison Excel；将选中计划的运行去重后写入一张总表')
    export_command.add_argument('--repo', type=Path, default=REPO)
    export_command.add_argument('--report-id', action='append', default=[], help='可重复；显式选择历史报告，默认使用各服最近完整报告')

    refresh_command = commands.add_parser('refresh-exports', help='从默认任务库刷新计划 Markdown 和五张明细 CSV')
    refresh_command.set_defaults(handler=_refresh_exports)

    web_command = commands.add_parser('web', help='启动本地 Vue 实验看板')
    web_command.set_defaults(handler=_web)
    web_command.add_argument('--port', type=int, default=8765)
    web_command.add_argument('--db', type=Path, default=DEFAULT_DB, help='本地 SQLite 文件路径')


def _register_controller_commands(commands):
    """本机 controller 管理执行定义；worker 只接受单次执行包。"""
    controller = commands.add_parser('controller', help='本机唯一 controller，管理双服 worker')
    verbs = controller.add_subparsers(dest='controller_command', required=True)
    for verb in ('register', 'adopt-waiting', 'preview', 'status', 'run'):
        cmd = verbs.add_parser(verb)
        _add_db_argument(cmd)
        cmd.set_defaults(handler=_controller)
        if verb in ('register', 'adopt-waiting'):
            cmd.add_argument('task_id')
            cmd.add_argument('--file', type=Path, required=True, help='本机执行定义 JSON；每个目标机须先准备好源码、数据和执行入口')
        if verb == 'adopt-waiting':
            cmd.add_argument('--worker-sha256', required=True, help='已核对的历史 worker.py SHA256；仅停止无训练日志、输出与子进程的等待监督器')
        if verb == 'run':
            cmd.add_argument('--interval', type=int, default=30, help='本机轮询间隔，至少 5 秒')


def _controller(args):
    """所有写操作和控制状态均位于调用端，不更新服务器上的 board。"""
    from .controller import Controller, adopt_waiting, dispatch_preview
    from .dispatch_store import control_data, save_spec
    if args.controller_command == 'register':
        save_spec(args.db, args.task_id, json.loads(args.file.read_text(encoding='utf-8-sig')))
        _dump({'registered': args.task_id})
    elif args.controller_command == 'adopt-waiting':
        _dump(adopt_waiting(args.db, args.task_id, json.loads(args.file.read_text(encoding='utf-8-sig')), args.worker_sha256))
    elif args.controller_command == 'preview':
        report = dispatch_preview(args.db)
        _dump(report)
        return int(bool(report['errors']))
    elif args.controller_command == 'status':
        _dump(control_data(args.db))
    else:
        if args.interval < 5:
            raise ValueError('轮询间隔至少为 5 秒')
        import time
        controller = Controller(args.db, args.interval)
        controller.start()
        print('本机 controller 已启动；两台服务器仅执行单次 worker。Ctrl+C 停止新增派发。', flush=True)
        try:
            while controller.thread.is_alive():
                time.sleep(1)
        except KeyboardInterrupt:
            controller.stop()
            controller.thread.join()
    return 0


def _register_launch_commands(commands) -> None:
    """一键启停只登记参数，调度依赖在实际执行时再加载。"""
    start_command = commands.add_parser('start', help='同时启动本机看板和调度器')
    start_command.set_defaults(handler=_start)
    start_command.add_argument('-b', '--background', action='store_true', help='后台启动：已在运行时只提示，不重启现有服务')
    start_command.add_argument('--port', type=int, default=8765)
    start_command.add_argument('--interval', type=int, default=30, help='调度器轮询间隔秒数，至少 5 秒')
    start_command.add_argument('--python', default=sys.executable, help='运行看板和调度器的解释器')
    start_command.add_argument('--wait', type=float, default=25, help='等待看板接口就绪的秒数')
    stop_command = commands.add_parser('stop', help='停止本机看板并停止新增派发')
    stop_command.set_defaults(handler=_stop)
    stop_command.add_argument('--port', type=int, default=8765)


def build_parser() -> argparse.ArgumentParser:
    """组装固定的命令结构，不加载数据库、扫描器或导出依赖。"""
    parser = argparse.ArgumentParser(description='实验任务看板')
    commands = parser.add_subparsers(dest='command', required=True)
    _register_source_commands(commands)
    _register_plan_commands(commands)
    _register_review_commands(commands)
    _register_queue_commands(commands)
    _register_controller_commands(commands)
    _register_launch_commands(commands)
    _register_task_commands(commands)
    return parser


def _parse_args(argv):
    """只向扫描入口转交未解析参数，其余命令严格拒绝未知参数。"""
    parser = build_parser()
    args, remaining = parser.parse_known_args(argv)
    if getattr(args, 'forward_scan', False):
        args.scan_args = remaining
    elif remaining:
        parser.error('unrecognized arguments: ' + ' '.join(remaining))
    return args


def _scan(args) -> int:
    """按原本机扫描参数解析转发内容，帮助信息也由扫描器生成。"""
    from .scan.local import add_local_arguments, run_local
    parser = argparse.ArgumentParser(prog=args.scan_prog, description='扫描本地已有实验，保存 JSON 来源报告')
    add_local_arguments(parser)
    return run_local(parser.parse_args(args.scan_args))


def _import_tasks(args) -> int:
    """预览和导入共用来源加载；事务返回后再保存或打印回执。"""
    from .scan.report import load_report
    from .scan.importer import import_tasks
    packages = [load_report(path) for path in args.files]
    if args.from_db:
        from .scan.legacy_db import migration_inputs
        packages.extend(migration_inputs(args.from_db))
    links = load_report(args.bindings) if args.bindings else {}
    receipts = import_tasks(args.db, packages, root=args.repo, preview=args.command == 'preview', bindings=links)
    if args.output:
        atomic_file(args.output, (json.dumps(receipts, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8'))
        _dump([dict(server=r['server'], tasks=r.get('extracted_tasks'), runs=r.get('extracted_runs'), review=r.get('review_count', len(r.get('review', []))), receipt=str(args.output)) for r in receipts])
    else:
        _dump(receipts)
    return 0


def _list_plans(args) -> int:
    from . import plan_store
    rows = plan_store.select_plans(args.db, status=args.status, task_id=args.task)
    if args.json:
        _dump(rows)
    else:
        _tsv(('plan_id', 'status', 'started_at', 'tasks', 'include_in_comparison', 'title'))
        for row in rows:
            _tsv((row['plan_id'], row['status'], row['started_at'] or '-', len(row['task_ids']), row['include_in_comparison'], row['title']))
    return 0


def _review(args) -> int:
    """来源清单和人工处理结果都写在本机库，页面与同步回执引用同一份记录。"""
    from . import review_store
    if args.review_command == 'list':
        rows = review_store.select_reviews(args.db, status=None if args.status == 'all' else args.status, server_id=args.server)
        if args.json:
            _dump(rows)
        else:
            keys = ('review_id', 'status', 'server_id', 'source_path', 'reason', 'first_seen_at', 'last_seen_at', 'resolved_at')
            _tsv(keys)
            for row in rows:
                _tsv(row[key] for key in keys)
        return 0
    _dump(review_store.set_review_status(args.db, {'review_id': args.review_id, 'action': args.review_command, 'note': args.note}))
    return 0


def _queue(args) -> int:
    from .queue import edit_queue, list_queue
    if args.queue_command not in ('list', 'preview'):
        constraints = {key: getattr(args, key) for key in ('allowed_server_ids', 'min_free_mib', 'gpu_ids') if hasattr(args, key)}
        _dump(edit_queue(args.db, args.queue_command, args.task_ids, before=getattr(args, 'before', None), **constraints))
        return 0
    rows = list_queue(args.db, getattr(args, 'plan', None))
    if args.queue_command == 'preview':
        from .queue_preview import preview
        report = preview(rows)
        if args.json:
            _dump(report)
        else:
            _tsv(('queue_position', 'task_id', 'name', 'status', 'resources'))
            for row in report['tasks']:
                _tsv((row['queue_position'], row['task_id'], row['name'], row['status'], ' / '.join(row['explanations'])))
            print('按资源首选：' + (report['first_candidate'] or '无'))
            for server, error in report['errors'].items():
                print(f'{server} 采样异常：{error}', file=sys.stderr)
        return int(bool(report['errors']))
    if args.json:
        _dump(rows)
    else:
        keys = ('queue_position', 'task_id', 'name', 'status', 'epoch', 'allowed_server_ids', 'min_free_mib', 'gpu_ids')
        _tsv(keys)
        for row in rows:
            _tsv(row[key] for key in keys)
    return 0


def _show_plan(args) -> int:
    from . import plan_store
    row = plan_store.show_plan(args.db, args.plan_id)
    if args.json:
        _dump(row)
    elif args.original:
        print(row['original_body'])
    else:
        _print_plan(row)
    return 0


def _print_plan(row) -> None:
    """展示计划正文及各运行的原有采样时间和指标。"""
    print(row['title'] + ' [' + row['status'] + ']\n起始时间 ' + (row['started_at'] or '未记录') + '\n参与准确率对比 ' + ('是' if row['include_in_comparison'] else '否') + '\n' + row['body'])
    print('\n关联任务（服务器最近采样，UTC）')
    for server in row['servers']:
        _tsv((server['server_id'], str(server['last_scan_finished_at'])))
    _tsv(('task_id', 'name', 'queue_position', 'seed', 'run_id', 'server', 'status', 'epoch', 'MAE', 'audit', 'updated_at'))
    for task in row['tasks']:
        for run in task['runs'] or [{}]:
            _tsv((task['task_id'], task['name'], task['queue_position'], task['seed'], run.get('run_id'), run.get('server_id', task['server_id']), run.get('status', task['status']), run.get('epoch'), (run.get('metrics') or {}).get('overall', {}).get('MAE'), run.get('audit_path'), run.get('updated_at', task['updated_at'])))


def _create_plan(args) -> int:
    from . import plan_store
    from .models import Plan
    with args.file.open(encoding='utf-8-sig', newline='') as stream:
        original = stream.read()
    path = args.file.resolve()
    source = path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else None
    plan = Plan(args.plan_id or 'plan-' + uuid4().hex, args.title, original, original, args.status or 'active', source, args.started_at, include_in_comparison=args.include_in_comparison)
    with plan_store.connect(args.db, write=True) as con:
        created = plan_store.create_plan(con, plan, args.task)
    _dump({'plan_id': plan.plan_id, 'created': created})
    return 0


def _edit_plan(args) -> int:
    """省略的字段保留原值，明确清空起始时间才传入 None。"""
    from . import plan_store
    fields = {key: getattr(args, key) for key in ('title', 'status', 'started_at', 'include_in_comparison') if hasattr(args, key)}
    if args.clear_started_at:
        fields['started_at'] = None
    if args.file:
        fields['body'] = args.file.read_text(encoding='utf-8-sig')
    with plan_store.connect(args.db, write=True) as con:
        changed = plan_store.edit_plan(con, args.plan_id, fields)
    _dump({'plan_id': args.plan_id, 'changed': changed})
    return 0


def _change_plan_links(args) -> int:
    from . import plan_store
    with plan_store.connect(args.db, write=True) as con:
        changed = plan_store.change_links(con, args.plan_id, args.task, remove=args.plan_command == 'unlink')
    _dump({'plan_id': args.plan_id, 'changed_links': changed})
    return 0


def _export_plans(args) -> int:
    """从当前数据库生成只读 Markdown 快照。"""
    from .plan_export import export_plans
    _dump(export_plans(args.db, args.output))
    return 0


def _refresh_exports(args) -> int:
    from .snapshot import refresh_exports
    _dump(refresh_exports(DEFAULT_DB))
    return 0


def _web(args) -> int:
    from .web.__main__ import serve
    serve(port=args.port, db=args.db)
    return 0


def _start(args) -> int:
    """前台重启两者；-b 只补齐缺失的后台进程，已在运行时不重启。"""
    from .launcher import start, start_background
    launch = start_background if args.background else start
    launch(port=args.port, interval=args.interval, python=args.python, wait=args.wait)
    return 0


def _stop(args) -> int:
    """停止新增派发并关闭网页后端；远端已启动的训练不受影响。"""
    from .launcher import stop
    stop(port=args.port)
    return 0


def _query_store(args):
    """识别库类型并拒绝无法应用的筛选，随后按需加载旧库实现。"""
    from . import task_store
    if task_store.is_legacy(args.db):
        if getattr(args, 'model', None):
            raise ValueError('旧扫描库不支持 --model 筛选；请先迁移为任务库')
        from .scan import legacy_db
        return legacy_db, True
    if getattr(args, 'kind', None) or getattr(args, 'report_id', None):
        raise ValueError('任务库请按 --dataset、--seed、--server、--model 筛选，不支持 --kind 或 --report-id')
    return task_store, False


def _list_tasks(args) -> int:
    store, legacy = _query_store(args)
    if legacy:
        records = store.list_records(args.db, args.server, args.dataset, args.seed, args.kind)
        if args.json:
            _dump(records)
        else:
            _tsv(('record_id', 'server', 'kind', 'dataset', 'seed', 'name'))
            for row in records:
                record = row['record']
                values = record['values']
                _tsv((record['record_id'], record['location']['server_id'], record['kind'], values.get('dataset'), values.get('seed'), values.get('name')))
            print('%d 条扫描记录；依据最近完整报告，不代表独立任务数或实时状态。' % len(records))
    else:
        rows = store.select_tasks(args.db, args.server, args.dataset, args.seed, args.model)
        if args.json:
            _dump(rows)
        else:
            keys = ('task_id', 'name', 'dataset', 'model', 'seed', 'status', 'updated_at')
            _tsv(keys)
            for row in rows:
                _tsv(row[key] for key in keys)
    return 0


def _show_tasks(args) -> int:
    store, legacy = _query_store(args)
    if legacy:
        records = store.show_records(args.db, args.record_ids)
    else:
        rows = {row['task_id']: row for row in store.select_tasks(args.db, identities=args.record_ids)}
        records = [rows.get(identity, {'task_id': identity, 'error': '任务不存在'}) for identity in args.record_ids]
    _dump(records)
    return int(any('error' in row for row in records))


def _note(args) -> int:
    """任务备注是 board 维护的人工文本，不涉及采样和运行状态。"""
    from .task_store import save_note
    _dump(save_note(args.db, args.task_id, args.text))
    return 0


def _report(args) -> int:
    store, legacy = _query_store(args)
    _dump(store.list_reports(args.db) if legacy else store.summarize_tasks(args.db))
    return 0


def _export(args) -> int:
    """统一校验导出选项，再选择结果对比、任务明细或旧扫描记录。"""
    plan_groups = [] if args.plan is None else [identity for group in args.plan for identity in group]
    plans = ['0'] if args.plan is not None and not plan_groups else plan_groups
    if args.format == 'comparison':
        if args.kind or args.report_id:
            raise ValueError('结果对比请按 --dataset、--seed、--server、--model 筛选，不支持 --kind 或 --report-id')
        from .comparison import export_results
        if args.labels is not None and args.comparison_format not in (None, 'xlsx'):
            raise ValueError('--labels 仅用于 --format comparison 的 Excel 导出')
        result = export_results(args.db, args.output, args.comparison_format or 'xlsx', root=args.repo, servers=args.server, datasets=args.dataset, seeds=args.seed, models=args.model, horizon=-1 if args.horizon is None else args.horizon, plans=plans, labels=args.labels or 'compact', extras=args.extra, single_sheet=args.single_sheet)
        _dump(dict(result, format='comparison', comparison_format=result['format']))
        return 0
    if args.horizon is not None or args.comparison_format is not None or args.plan or args.labels is not None or args.extra or args.single_sheet:
        raise ValueError('--horizon、--comparison-format、--plan、--labels、--single-sheet 和 --extra 仅用于 --format comparison')
    if args.output is None:
        raise ValueError('明细导出需要指定 --output')
    store, legacy = _query_store(args)
    if legacy:
        result = store.export_database(args.db, args.output, args.format, servers=args.server, datasets=args.dataset, seeds=args.seed, kinds=args.kind, report_ids=args.report_id)
    else:
        from .export import export_tasks
        result = export_tasks(args.db, args.output, args.format, root=args.repo, servers=args.server, datasets=args.dataset, seeds=args.seed, models=args.model)
    _dump(result)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """解析、分派命令，并统一报告预期的操作失败。"""
    args = _parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError, sqlite3.Error, TypeError, KeyError) as exc:
        print('操作失败：' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
