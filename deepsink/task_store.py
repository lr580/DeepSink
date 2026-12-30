"""当前任务库的表结构、事务读写与任务查询。"""

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

from . import DEFAULT_DB, config
from .db import LEGACY_SCAN_APPLICATION_ID, connect as connect_database, read_application_id
from .models import BoardStatus

REPO = config.WORKSPACE
""" 研究工作区根目录；运行原件路径按它拼接。 """
# 任务库在 SQLite 文件头登记的类型标识；与扫描库的 1112490322 区分，打开时标识不符就拒绝读写。
APP = 1112490324
QUEUE_POSITIONS_SQL = 'SELECT task_id, ROW_NUMBER() OVER (ORDER BY queue_order,task_id) AS queue_position FROM tasks WHERE queue_order IS NOT NULL'
RUN_TRIGGERS = tuple(
    f'''CREATE TRIGGER task_after_run_{name} AFTER {event} ON runs
        BEGIN UPDATE tasks SET updated_at=NEW.updated_at
        WHERE task_id=NEW.task_id AND updated_at<NEW.updated_at; END'''
    for name, event in (('insert', 'INSERT'), ('update', 'UPDATE OF updated_at'))
)
PLAN_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS plans(plan_id TEXT PRIMARY KEY, title TEXT NOT NULL CHECK(length(trim(title))>0), status TEXT NOT NULL CHECK(status IN ('active','closed')), source_path TEXT, original_body TEXT NOT NULL, body TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, include_in_comparison INTEGER NOT NULL DEFAULT 1 CHECK(include_in_comparison IN (0,1)))""",
    '''CREATE TABLE IF NOT EXISTS plan_tasks(plan_id TEXT NOT NULL REFERENCES plans, task_id TEXT NOT NULL REFERENCES tasks, PRIMARY KEY(plan_id,task_id))''',
    'CREATE INDEX IF NOT EXISTS plan_task_reverse ON plan_tasks(task_id)',
    """CREATE TRIGGER IF NOT EXISTS plan_original_immutable BEFORE UPDATE OF original_body,source_path ON plans WHEN NEW.original_body IS NOT OLD.original_body OR NEW.source_path IS NOT OLD.source_path BEGIN SELECT RAISE(ABORT,'首次录入原文和来源不能修改'); END""",
)
SCHEMA = (
    'CREATE TABLE servers(server_id TEXT PRIMARY KEY, repo_root TEXT NOT NULL, last_scan_finished_at TEXT)',
    '''CREATE TABLE tasks(task_id TEXT PRIMARY KEY, origin_id TEXT NOT NULL UNIQUE, server_id TEXT NOT NULL REFERENCES servers,
       source_path TEXT NOT NULL, entry_key TEXT, name TEXT NOT NULL, dataset TEXT, model TEXT,
       seed INTEGER, condition TEXT, note TEXT, config_path TEXT, updated_at TEXT NOT NULL,
       queue_order INTEGER, min_free_mib INTEGER, allowed_server_ids TEXT, gpu_ids TEXT,
       definition_digest TEXT, config_sha256 TEXT)''',
    '''CREATE TABLE runs(run_id TEXT PRIMARY KEY, origin_id TEXT NOT NULL UNIQUE, task_id TEXT NOT NULL REFERENCES tasks,
       server_id TEXT NOT NULL REFERENCES servers, source_path TEXT NOT NULL, entry_key TEXT, run_tag TEXT,
       output_dir TEXT, log_path TEXT, resumed_from TEXT REFERENCES runs, status TEXT NOT NULL, source_phase TEXT,
       updated_at TEXT NOT NULL, config_path TEXT, result_path TEXT, audit_path TEXT, epoch INTEGER,
       metrics TEXT, audit_meta TEXT, epoch_budget INTEGER, input_len INTEGER, output_len INTEGER,
       config_sha256 TEXT, definition_digest TEXT, started_at TEXT, finished_at TEXT)''',
    'CREATE INDEX task_filter ON tasks(dataset,seed,model)',
    'CREATE INDEX run_task ON runs(task_id)',
    'CREATE INDEX run_output ON runs(server_id,output_dir)',
) + RUN_TRIGGERS


@contextmanager
def connect(db, write=False):
    """写入时迁移旧库，默认库提交变更后刷新导出。"""
    db = Path(db).expanduser()
    refresh = write and db.resolve() == DEFAULT_DB
    with connect_database(db, application_id=APP, schema=SCHEMA, write=write) as con:
        if refresh:
            schema_version = con.execute('PRAGMA schema_version').fetchone()[0]
        if write and any(r['name'] == 'sampled_at' for r in con.execute('PRAGMA table_info(tasks)')):
            con.execute('ALTER TABLE servers ADD COLUMN last_scan_finished_at TEXT')
            con.execute('''UPDATE servers SET last_scan_finished_at=(SELECT MAX(stamp) FROM (
                SELECT sampled_at AS stamp FROM tasks WHERE server_id=servers.server_id UNION ALL
                SELECT sampled_at FROM runs WHERE server_id=servers.server_id))''')
            for table in ('tasks', 'runs'):
                con.execute(f'ALTER TABLE {table} RENAME COLUMN sampled_at TO updated_at')
            con.execute('ALTER TABLE runs ADD COLUMN epoch INTEGER')
            con.execute('''UPDATE tasks SET updated_at=MAX(updated_at, COALESCE(
                (SELECT MAX(updated_at) FROM runs WHERE runs.task_id=tasks.task_id), updated_at))''')
            for statement in RUN_TRIGGERS:
                con.execute(statement)
        if write and not any(r['name'] == 'source_phase' for r in con.execute('PRAGMA table_info(runs)')):
            con.execute('ALTER TABLE runs ADD COLUMN source_phase TEXT')
            # 命名迁移不代表新采样，不改动任务或运行的 updated_at。
            legacy_statuses = {'已观察到执行': BoardStatus.OBSERVED, '已有指标': BoardStatus.METRICS_AVAILABLE, '审计报告通过': BoardStatus.AUDIT_PASSED, '输出归属待核对': BoardStatus.OUTPUT_AMBIGUOUS}
            for row in con.execute('SELECT run_id,status FROM runs').fetchall():
                status = legacy_statuses[row['status']] if row['status'] in legacy_statuses else BoardStatus(row['status'])
                phase = row['status'] if BoardStatus.from_source_phase(row['status']) not in (None, BoardStatus.UNKNOWN) else None
                con.execute('UPDATE runs SET status=?,source_phase=? WHERE run_id=?', (status.value, phase, row['run_id']))
        if write:
            from .dispatch_store import SCHEMA as DISPATCH_SCHEMA
            from .result_view_store import SCHEMA as RESULT_VIEW_SCHEMA, migrate_view_order
            from .review_store import SCHEMA as REVIEW_SCHEMA
            for statement in (*DISPATCH_SCHEMA, *RESULT_VIEW_SCHEMA, *REVIEW_SCHEMA):
                con.execute(statement)
            migrate_view_order(con)
            if not any(row['name'] == 'retry_task_id' for row in con.execute('PRAGMA table_info(failure_reviews)')):
                con.execute('ALTER TABLE failure_reviews ADD COLUMN retry_task_id TEXT REFERENCES tasks')
            if any(row['name'] == 'metrics' for row in con.execute('PRAGMA table_info(runs)')):
                merge_source_columns(con)
            for statement in PLAN_SCHEMA:
                con.execute(statement)
            if not any(row['name'] == 'started_at' for row in con.execute('PRAGMA table_info(plans)')):
                con.execute('ALTER TABLE plans ADD COLUMN started_at TEXT')
            if not any(row['name'] == 'include_in_comparison' for row in con.execute('PRAGMA table_info(plans)')):
                con.execute('ALTER TABLE plans ADD COLUMN include_in_comparison INTEGER NOT NULL DEFAULT 1 CHECK(include_in_comparison IN (0,1))')
            if not any(row['name'] == 'gpu_ids' for row in con.execute('PRAGMA table_info(tasks)')):
                con.execute('ALTER TABLE tasks ADD COLUMN gpu_ids TEXT')
            if not any(row['name'] == 'note' for row in con.execute('PRAGMA table_info(tasks)')):
                # 只加列；历史任务保持空备注，等人工补充。
                con.execute('ALTER TABLE tasks ADD COLUMN note TEXT')
            if not any(row['name'] == 'started_at' for row in con.execute('PRAGMA table_info(runs)')):
                # 只加列，不重建表；历史运行保持缺失，等重扫状态文件再补。
                con.execute('ALTER TABLE runs ADD COLUMN started_at TEXT')
            if not any(row['name'] == 'finished_at' for row in con.execute('PRAGMA table_info(runs)')):
                # 只加列，不重建表；历史运行的收尾时刻等重扫状态文件或审计后补，展示层先退回看板记录时间。
                con.execute('ALTER TABLE runs ADD COLUMN finished_at TEXT')
        yield con
        if refresh:
            refresh = bool(con.total_changes or con.execute('PRAGMA schema_version').fetchone()[0] != schema_version)
    if refresh:
        try:
            from .snapshot import refresh_exports
            refresh_exports(db)
        except Exception as exc:
            raise ValueError(f'数据库已提交，刷新导出失败。请运行 deepsink refresh-exports 重试。原因：{exc}') from exc


@contextmanager
def read_snapshot(db, connection=None):
    """由调用方复用其读事务，或开启新的只读事务。"""
    if connection is not None:
        yield connection
        return
    with connect(db) as con:
        con.execute('BEGIN')
        yield con


def merge_source_columns(con):
    """在写事务内合并重复来源路径，并移除尚未使用的当前运行引用。"""
    for table, column in (('tasks', 'definition_path'), ('runs', 'manifest_path')):
        existing = {row['name'] for row in con.execute(f'PRAGMA table_info({table})')}
        if column not in existing:
            continue
        if con.execute(f'SELECT 1 FROM {table} WHERE {column} IS NOT NULL AND {column} IS NOT source_path LIMIT 1').fetchone():
            raise ValueError(f'{table}.{column} 与 source_path 不一致，拒绝迁移')
        con.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
    columns = {row['name'] for row in con.execute('PRAGMA table_info(tasks)')}
    if 'active_run_id' in columns:
        if con.execute('SELECT 1 FROM tasks WHERE active_run_id IS NOT NULL LIMIT 1').fetchone():
            raise ValueError('tasks.active_run_id 含有值，拒绝删除当前运行引用')
        con.execute('ALTER TABLE tasks DROP COLUMN active_run_id')


def is_legacy(db):
    return read_application_id(Path(db)) == LEGACY_SCAN_APPLICATION_ID


def summarize_tasks(db):
    """只读统计同一快照中的任务、运行及已有结果数量，兼容仅保存结果路径的旧任务库。"""
    with connect(db) as con:
        con.execute('BEGIN')
        result = 'metrics' if any(row['name'] == 'metrics' for row in con.execute('PRAGMA table_info(runs)')) else 'result_path'
        return dict(con.execute(f'SELECT (SELECT COUNT(*) FROM tasks) AS tasks, COUNT(*) AS runs, COUNT({result}) AS with_results FROM runs').fetchone())


def utc(stamp):
    return datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(timezone.utc).isoformat(timespec='microseconds')


def contained(root, relative):
    """跨平台检查输入路径，限制所有文件读写在指定根目录内。"""
    if not relative or PureWindowsPath(relative).anchor or '..' in PureWindowsPath(relative).parts:
        raise ValueError('文件路径必须位于仓库内：' + str(relative))
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('文件越出仓库：' + relative)
    return path


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False) if value is not None else None


def upgrade_result_schema(con):
    """为旧任务库增加结果及来源摘要列，历史内容恢复由导入器在同一事务内完成。"""
    for table, columns in (('tasks', ('definition_digest TEXT', 'config_sha256 TEXT')), ('runs', ('definition_digest TEXT', 'config_sha256 TEXT', 'metrics TEXT', 'audit_meta TEXT', 'epoch_budget INTEGER', 'input_len INTEGER', 'output_len INTEGER', 'finished_at TEXT'))):
        existing = {row['name'] for row in con.execute(f'PRAGMA table_info({table})')}
        for column in columns:
            if column.split()[0] not in existing:
                con.execute(f'ALTER TABLE {table} ADD COLUMN {column}')


def _row_key(con, table, fields):
    """限制可写表与列名，字段值统一通过 SQLite 参数传入。"""
    keys = {'tasks': 'task_id', 'runs': 'run_id', 'servers': 'server_id'}
    if table not in keys:
        raise ValueError('不支持的当前库表：' + str(table))
    columns = {row['name'] for row in con.execute(f'PRAGMA table_info({table})')}
    if set(fields) - columns:
        raise ValueError('不支持的字段：' + ', '.join(sorted(set(fields) - columns)))
    return keys[table]


def insert_row(con, table, row):
    """在调用方事务内创建当前记录，主键和必填字段由数据库约束校验。"""
    key = _row_key(con, table, row)
    if not row.get(key):
        raise ValueError('缺少记录编号：' + key)
    con.execute(f'INSERT INTO {table} ({",".join(row)}) VALUES ({",".join("?" for _ in row)})', tuple(row.values()))


def update_row(con, table, identity, fields):
    """按编号更新明确给出的字段；省略字段保留原值，None 清空可空字段。"""
    key = _row_key(con, table, fields)
    if key in fields:
        raise ValueError('记录编号不能修改：' + key)
    if not fields:
        return
    assignments = ','.join(f'{column}=?' for column in fields)
    cursor = con.execute(f'UPDATE {table} SET {assignments} WHERE {key}=?', (*fields.values(), identity))
    if not cursor.rowcount:
        raise ValueError('记录不存在：' + str(identity))


def save_note(db, task_id, note):
    """写入或清空任务备注；只改这一列，不改动任务与运行的采样时间。"""
    with connect(db, write=True) as con:
        update_row(con, 'tasks', task_id, {'note': note or None})
    return {'task_id': task_id, 'note': note or None}


def select_tasks(db, servers=(), datasets=(), seeds=(), models=(), identities=(), *, root=REPO, connection=None):
    """同一事务中读取所选任务与所属运行，按接续顺序展示历史。"""
    clauses, args = [], []
    for column, values in [('t.dataset', datasets), ('t.seed', seeds), ('t.model', models), ('t.task_id', identities)]:
        if values:
            clauses.append(column + ' IN (' + ','.join('?' * len(values)) + ')')
            args.extend(values)
    if servers:
        marks = ','.join('?' * len(servers))
        clauses.append(f'(EXISTS (SELECT 1 FROM runs r WHERE r.task_id=t.task_id AND r.server_id IN ({marks})) ' f'OR (t.server_id IN ({marks}) AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.task_id=t.task_id)))')
        args.extend([*servers, *servers])
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    with read_snapshot(db, connection) as con:
        query = f'SELECT t.*, q.queue_position FROM tasks t LEFT JOIN ({QUEUE_POSITIONS_SQL}) q USING(task_id)' + where + ' ORDER BY t.dataset,t.seed,t.name,t.task_id'
        tasks = {r['task_id']: dict(r, runs=[]) for r in con.execute(query, args)}
        for row in con.execute('SELECT r.* FROM runs r JOIN tasks t USING(task_id)' + where + ' ORDER BY r.rowid', args):
            run = dict(row)
            run['status'] = BoardStatus(run['status']).value
            run.setdefault('source_phase', None)
            run.setdefault('started_at', None)
            if 'metrics' in run:
                for field in ('metrics', 'audit_meta'):
                    run[field] = json.loads(run[field]) if run[field] is not None else None
            elif run['result_path']:
                path = contained(Path(root), run['result_path'])
                run['metrics'] = json.loads(path.read_bytes()) if path.is_file() else None
            tasks[row['task_id']]['runs'].append(run)
    for task in tasks.values():
        runs = task['runs']
        if task['allowed_server_ids'] is not None:
            task['allowed_server_ids'] = json.loads(task['allowed_server_ids'])
        if task.get('gpu_ids') is not None:
            task['gpu_ids'] = json.loads(task['gpu_ids'])
        status = BoardStatus(runs[-1]['status']) if runs else BoardStatus.DEFINED
        task['status'] = status.value
        if 'sampled_at' in task:
            # 只读打开旧任务库时沿用原有观测基准，正式迁移在首次写入时完成。
            for run in runs:
                run['updated_at'] = run.pop('sampled_at')
                run['epoch'] = None
            task['updated_at'] = max([task.pop('sampled_at'), *(r['updated_at'] for r in runs)])
    return sorted(tasks.values(), key=lambda t: t['updated_at'], reverse=True)
