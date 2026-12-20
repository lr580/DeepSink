"""本机 controller 的执行定义与派发记录；服务器不保存或修改这些控制表。"""

import json
import re
from datetime import datetime, timezone
from pathlib import PurePosixPath

from .servers import SERVERS
from .task_store import connect, encode

SCHEMA = (
    'CREATE TABLE IF NOT EXISTS failure_reviews(review_id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs, disposition TEXT NOT NULL, note TEXT NOT NULL, retry_task_id TEXT REFERENCES tasks, updated_at TEXT NOT NULL)',
    'CREATE INDEX IF NOT EXISTS failure_review_run ON failure_reviews(run_id,review_id)',
    'CREATE TABLE IF NOT EXISTS execution_specs(task_id TEXT PRIMARY KEY REFERENCES tasks, spec TEXT NOT NULL, updated_at TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS worker_handoffs(task_id TEXT PRIMARY KEY REFERENCES tasks, run_id TEXT NOT NULL REFERENCES runs, receipt TEXT NOT NULL, updated_at TEXT NOT NULL)',
    "CREATE TABLE IF NOT EXISTS dispatches(token TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks, server_id TEXT NOT NULL, gpu INTEGER NOT NULL, state TEXT NOT NULL, request TEXT NOT NULL, receipt TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE UNIQUE INDEX IF NOT EXISTS one_active_dispatch ON dispatches(task_id) WHERE state IN ('claimed','running','uncertain')",
)


def now():
    """控制事件统一使用带时区的 UTC 时间。"""
    return datetime.now(timezone.utc).isoformat()


def relative_path(value):
    """执行包路径只接受仓库内的普通相对路径。"""
    return isinstance(value, str) and bool(value) and not PurePosixPath(value).is_absolute() and not re.match(r'^[A-Za-z]:', value) and '\\' not in value and '..' not in PurePosixPath(value).parts


def validate_spec(spec):
    """显式登记各目标机已准备的执行入口，不从历史命令猜测启动方式。"""
    if not isinstance(spec, dict) or set(spec) - {'targets', 'depends_on', 'same_server_as'} or not isinstance(spec.get('targets'), dict) or not spec['targets'] or set(spec['targets']) - SERVERS.keys():
        raise ValueError('执行定义需要 targets，键为 new 或 old')
    dependencies = spec.get('depends_on', [])
    if not isinstance(dependencies, list) or any(not isinstance(item, str) or not item for item in dependencies):
        raise ValueError('depends_on 须为任务编号列表，表示必须成功完成的前置任务')
    if 'same_server_as' in spec and (not isinstance(spec['same_server_as'], str) or not spec['same_server_as']):
        raise ValueError('same_server_as 须为配对基准任务编号')
    for target in spec['targets'].values():
        required = {'cwd', 'argv', 'env', 'checks', 'output_dir', 'audit_argv'}
        if not isinstance(target, dict) or set(target) != required or not relative_path(target['cwd']) or not relative_path(target['output_dir']) or not target['output_dir'].startswith('checkpoints/'):
            raise ValueError('每个目标需要 cwd、argv、env、checks、output_dir 和 audit_argv；路径须在仓库内，输出须在 checkpoints 下')
        for field in ('argv', 'audit_argv'):
            if not isinstance(target[field], list) or not target[field] or any(not isinstance(arg, str) or not arg or '\x00' in arg for arg in target[field]):
                raise ValueError(field + ' 须为非空参数数组，使用 {python}、{repo}、{gpu} 占位符，不使用 shell')
        if not isinstance(target['env'], dict) or any(not isinstance(k, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', k) or not isinstance(v, str) or '\x00' in v for k, v in target['env'].items()):
            raise ValueError('env 须为字符串环境变量字典')
        if not isinstance(target['checks'], dict) or not target['checks'] or any(not relative_path(k) or not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v) for k, v in target['checks'].items()):
            raise ValueError('checks 需要仓库内源码、配置及数据文件的 SHA256')
    return json.loads(encode(spec))


def save_spec(db, task_id, spec):
    """执行定义只写本机库；已有未确认或执行中的派发时禁止改写。"""
    spec = validate_spec(spec)
    with connect(db, write=True) as con:
        if not con.execute('SELECT 1 FROM tasks WHERE task_id=?', (task_id,)).fetchone():
            raise ValueError('任务不存在：' + task_id)
        if task_id in spec.get('depends_on', []) or task_id == spec.get('same_server_as'):
            raise ValueError('任务不能依赖或配对自身')
        for identity in [*spec.get('depends_on', []), *([spec['same_server_as']] if spec.get('same_server_as') else [])]:
            if not con.execute('SELECT 1 FROM tasks WHERE task_id=?', (identity,)).fetchone():
                raise ValueError('引用任务不存在：' + identity)
        graph = {row['task_id']: json.loads(row['spec']).get('depends_on', []) for row in con.execute('SELECT * FROM execution_specs')}
        graph[task_id] = spec.get('depends_on', [])
        def visit(identity, chain):
            if identity in chain:
                raise ValueError('执行依赖形成循环')
            for dependency in graph.get(identity, []):
                visit(dependency, chain | {identity})
        visit(task_id, set())
        if con.execute("SELECT 1 FROM dispatches WHERE task_id=? AND state IN ('claimed','running','uncertain')", (task_id,)).fetchone():
            raise ValueError('任务已认领，先核对执行回执')
        con.execute('INSERT INTO execution_specs VALUES (?,?,?) ON CONFLICT(task_id) DO UPDATE SET spec=excluded.spec,updated_at=excluded.updated_at', (task_id, encode(spec), now()))


def control_data(db):
    """旧库只读访问不迁移；返回本机派发历史及执行定义。"""
    with connect(db) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='execution_specs'").fetchone():
            return dict(specs={}, dispatches=[], handoffs={})
        specs = {row['task_id']: json.loads(row['spec']) for row in con.execute('SELECT * FROM execution_specs')}
        dispatches = [dict(row) for row in con.execute('SELECT * FROM dispatches ORDER BY created_at DESC')]
        has_handoffs = con.execute("SELECT 1 FROM sqlite_master WHERE name='worker_handoffs'").fetchone()
        handoffs = {row['task_id']: dict(row, receipt=json.loads(row['receipt'])) for row in con.execute('SELECT * FROM worker_handoffs')} if has_handoffs else {}
    for row in dispatches:
        row['request'] = json.loads(row['request'])
        row['receipt'] = json.loads(row['receipt']) if row['receipt'] else None
    return dict(specs=specs, dispatches=dispatches, handoffs=handoffs)
