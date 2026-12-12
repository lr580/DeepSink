"""维护全局任务队列，队列编辑与实验采样共用任务编号。"""

import json

from .models import BoardStatus
from .servers import SERVERS
from .task_store import QUEUE_POSITIONS_SQL, connect, encode, read_snapshot


def list_queue(db, plan_id=None):
    """按全局位置展示排队任务，计划过滤在计算位置之后生效。"""
    with read_snapshot(db) as con:
        plan_filter = ''
        if plan_id is not None:
            has_plans = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plans'").fetchone()
            if not has_plans or not con.execute('SELECT 1 FROM plans WHERE plan_id=?', (plan_id,)).fetchone():
                raise ValueError('计划不存在：' + plan_id)
            plan_filter = ' WHERE t.task_id IN (SELECT task_id FROM plan_tasks WHERE plan_id=?)'
        # 旧库可能缺少定义摘要和轮次，读取队列时保留空值。
        digest = 't.definition_digest' if any(col['name'] == 'definition_digest' for col in con.execute('PRAGMA table_info(tasks)')) else 'NULL'
        epoch = 'r.epoch' if any(col['name'] == 'epoch' for col in con.execute('PRAGMA table_info(runs)')) else 'NULL'
        query = f'SELECT t.task_id,t.name,q.queue_position,t.allowed_server_ids,t.min_free_mib,t.gpu_ids,t.server_id,t.source_path,t.entry_key,r.status,{digest} AS definition_digest,{epoch} AS epoch FROM ({QUEUE_POSITIONS_SQL}) q JOIN tasks t USING(task_id) LEFT JOIN runs r ON r.rowid=(SELECT MAX(rowid) FROM runs WHERE task_id=t.task_id)' + plan_filter + ' ORDER BY q.queue_position'
        rows = [dict(row) for row in con.execute(query, (plan_id,) if plan_id is not None else ())]
    for row in rows:
        row['status'] = BoardStatus(row['status']).value if row['status'] is not None else BoardStatus.DEFINED.value
        if row['allowed_server_ids'] is not None:
            row['allowed_server_ids'] = json.loads(row['allowed_server_ids'])
        if row.get('gpu_ids') is not None:
            row['gpu_ids'] = json.loads(row['gpu_ids'])
    return rows


def edit_queue(db, action, task_ids, *, before=None, **constraints):
    """一次写事务内验证整批任务、调整顺序及显式指定的资源条件。"""
    selected = list(dict.fromkeys(task_ids))
    if not selected or action not in ('add', 'move', 'remove'):
        raise ValueError('需要有效操作和至少一个任务')
    if (action == 'move') != (before is not None) or before in selected:
        raise ValueError('移动需要指定选中任务以外的队列锚点')
    if constraints.keys() - {'allowed_server_ids', 'min_free_mib', 'gpu_ids'} or (action != 'add' and constraints):
        raise ValueError('资源条件只能随入队设置')
    servers = constraints.get('allowed_server_ids')
    if servers is not None:
        if not isinstance(servers, (list, tuple)) or set(servers) - SERVERS.keys():
            raise ValueError('允许的服务器应取自 ' + ', '.join(SERVERS))
        constraints['allowed_server_ids'] = encode(list(dict.fromkeys(servers)))
    cards = constraints.get('gpu_ids')
    if cards is not None:
        if not isinstance(cards, (list, tuple)) or not cards or any(type(card) is not int or card < 0 or card > 2**31 - 1 for card in cards):
            raise ValueError('指定 GPU 须为非空的非负整数编号列表')
        constraints['gpu_ids'] = encode(list(dict.fromkeys(cards)))
    memory = constraints.get('min_free_mib')
    if memory is not None and (type(memory) is not int or memory < 0 or memory > 2**63 - 1):
        raise ValueError('最低空闲显存须为非负 SQLite 整数，单位 MiB')

    with connect(db, write=True) as con:
        missing = [identity for identity in selected if not con.execute('SELECT 1 FROM tasks WHERE task_id=?', (identity,)).fetchone()]
        if missing:
            raise ValueError('任务不存在：' + ', '.join(missing))
        active = [identity for identity in selected if con.execute("SELECT 1 FROM dispatches WHERE task_id=? AND state IN ('claimed','running','uncertain')", (identity,)).fetchone()]
        if active:
            raise ValueError('任务已由本机 controller 认领，请先核对执行回执：' + ', '.join(active))
        if action == 'remove':
            con.executemany('UPDATE tasks SET queue_order=NULL WHERE task_id=? AND queue_order IS NOT NULL', [(identity,) for identity in selected])
            return dict.fromkeys(selected)

        current = dict(con.execute('SELECT task_id,queue_order FROM tasks WHERE queue_order IS NOT NULL ORDER BY queue_order,task_id'))
        if action == 'add':
            order = list(current)
            order.extend(identity for identity in selected if identity not in current)
            for column, value in constraints.items():
                con.executemany(f'UPDATE tasks SET {column}=? WHERE task_id=? AND {column} IS NOT ?', [(value, identity, value) for identity in selected])
        else:
            group = set(selected)
            if not group.issubset(current) or before not in current:
                raise ValueError('移动的任务和锚点均须已在队列中')
            order = [identity for identity in current if identity not in group]
            index = order.index(before)
            order[index:index] = [identity for identity in current if identity in group]
        positions = {identity: rank for rank, identity in enumerate(order, 1)}
        if order != list(current):
            con.executemany('UPDATE tasks SET queue_order=? WHERE task_id=?', [(rank, identity) for identity, rank in positions.items() if rank != current.get(identity)])
        return {identity: positions[identity] for identity in selected}
