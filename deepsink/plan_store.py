"""计划的当前库操作，复用任务库事务并保护首次录入内容。"""

from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import PurePosixPath, PureWindowsPath

from .models import Plan
from .task_store import connect, read_snapshot, select_tasks


def _stamp():
    """返回人工修改的 UTC 时间，与运行采样时间分别展示。"""
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _validate(fields):
    """统一验证首次录入和日常编辑的字段。"""
    for key in ('plan_id', 'title'):
        if key in fields and (not isinstance(fields[key], str) or not fields[key].strip()):
            raise ValueError(key + ' 必须为非空字符串')
    if 'status' in fields and fields['status'] not in ('active', 'closed'):
        raise ValueError('计划状态必须为 active 或 closed')
    if 'include_in_comparison' in fields and type(fields['include_in_comparison']) is not bool:
        raise ValueError('include_in_comparison 必须为 bool')
    for key in ('body', 'original_body'):
        if key in fields and not isinstance(fields[key], str):
            raise ValueError(key + ' 必须为字符串')
    path = fields.get('source_path')
    if path is not None and (not isinstance(path, str) or not path or PureWindowsPath(path).anchor or '..' in PureWindowsPath(path).parts or '\\' in path):
        raise ValueError('source_path 必须为仓库内的相对路径')
    start = fields.get('started_at')
    if start is not None:
        try:
            if len(start) == 10:
                if date.fromisoformat(start).isoformat() != start:
                    raise ValueError()
            elif 'T' not in start or datetime.fromisoformat(start.replace('Z', '+00:00')).tzinfo is None:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise ValueError('started_at 必须为 YYYY-MM-DD 或带时区的 ISO 时间，例如 2026-12-01T14:27:10+08:00') from None


def _require_plan(con, plan_id):
    """写操作在同一事务内确认计划存在。"""
    row = con.execute('SELECT * FROM plans WHERE plan_id=?', (plan_id,)).fetchone()
    if row is None:
        raise ValueError('计划不存在：' + plan_id)
    return row


def change_links(con, plan_id, task_ids, *, remove=False):
    """全量验证后批量关联或解除关联；重复操作保持幂等。"""
    _require_plan(con, plan_id)
    identities = list(dict.fromkeys(task_ids))
    for task_id in identities:
        if not con.execute('SELECT 1 FROM tasks WHERE task_id=?', (task_id,)).fetchone():
            raise ValueError('任务不存在：' + str(task_id))
    statement = 'DELETE FROM plan_tasks WHERE plan_id=? AND task_id=?' if remove else 'INSERT OR IGNORE INTO plan_tasks(plan_id,task_id) VALUES (?,?)'
    before = con.total_changes
    con.executemany(statement, [(plan_id, task_id) for task_id in identities])
    changed = con.total_changes - before
    if changed:
        con.execute('UPDATE plans SET updated_at=? WHERE plan_id=?', (_stamp(), plan_id))
    return changed


def create_plan(con, plan: Plan, task_ids=()):
    """首次创建并关联任务；同一原文重试保留当前正文和人工关联。"""
    fields = asdict(plan)
    _validate(fields)
    old = con.execute('SELECT original_body,source_path FROM plans WHERE plan_id=?', (plan.plan_id,)).fetchone()
    if old is not None:
        if old['original_body'].replace('\r\n', '\n') != plan.original_body.replace('\r\n', '\n') or old['source_path'] != plan.source_path:
            raise ValueError('计划编号已用于另一份原文：' + plan.plan_id)
        return False
    con.execute('INSERT INTO plans(plan_id,title,status,source_path,original_body,body,updated_at,started_at,include_in_comparison) VALUES (?,?,?,?,?,?,?,?,?)', (plan.plan_id, plan.title, plan.status, plan.source_path, plan.original_body, plan.body, _stamp(), plan.started_at, plan.include_in_comparison))
    change_links(con, plan.plan_id, task_ids)
    return True


def edit_plan(con, plan_id, fields):
    """编辑明确提供的标题、正文、状态和起始时间，首次原文由数据库触发器保护。"""
    if set(fields) - {'title', 'body', 'status', 'started_at', 'include_in_comparison'}:
        raise ValueError('只可编辑 title、body、status、started_at、include_in_comparison')
    old = _require_plan(con, plan_id)
    _validate(fields)
    changes = {key: value for key, value in fields.items() if value != old[key]}
    if not changes:
        return False
    changes['updated_at'] = _stamp()
    con.execute('UPDATE plans SET ' + ','.join(key + '=?' for key in changes) + ' WHERE plan_id=?', (*changes.values(), plan_id))
    return True


def select_plans(db, *, status=None, task_id=None, plan_id=None, connection=None):
    """按计划状态和任务反查，旧库尚无计划表时返回空列表。"""
    if status is not None:
        _validate({'status': status})
    clauses, args = [], []
    for key, value in (('p.status', status), ('p.plan_id', plan_id)):
        if value is not None:
            clauses.append(key + '=?')
            args.append(value)
    if task_id is not None:
        clauses.append('EXISTS (SELECT 1 FROM plan_tasks pt WHERE pt.plan_id=p.plan_id AND pt.task_id=?)')
        args.append(task_id)
    with read_snapshot(db, connection) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plans'").fetchone():
            return []
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        rows = [dict(row) for row in con.execute('SELECT p.* FROM plans p' + where + ' ORDER BY p.updated_at DESC,p.plan_id', args)]
        for row in rows:
            row.setdefault('started_at', None)
            row['include_in_comparison'] = bool(row.get('include_in_comparison', 1))
            row['task_ids'] = [r[0] for r in con.execute('SELECT task_id FROM plan_tasks WHERE plan_id=? ORDER BY task_id', (row['plan_id'],))]
            row['link_base'] = str(PurePosixPath(row['source_path']).parent) if row['source_path'] else '.'
            row['original_link_base'] = row['link_base']
        return rows


def show_plan(db, plan_id):
    """组合当前计划和已有任务运行，分别给出人工编辑与执行机采样时间。"""
    with read_snapshot(db) as con:
        rows = select_plans(db, plan_id=plan_id, connection=con)
        if not rows:
            raise ValueError('计划不存在：' + plan_id)
        plan = rows[0]
        plan['tasks'] = select_tasks(db, identities=plan['task_ids'], connection=con) if plan['task_ids'] else []
        plan['servers'] = [dict(row) for row in con.execute('SELECT * FROM servers ORDER BY server_id')]
    return plan
