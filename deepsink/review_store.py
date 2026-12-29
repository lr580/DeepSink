"""待核对来源的当前库读写：同步时发现、需要人工确认的来源清单。

同一条来源与同一原因只保留一条记录：来源位置和首次发现时间固定，重扫只更新最近采样时间；
人工确认归属后登记为已处理，重扫不会把它改回待核对。页面、同步回执和命令读同一张表。
"""

import json
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from .task_store import connect, read_snapshot

PENDING = 'pending'
""" 仍待人工确认的来源；同步回执与任务页「待核对来源」只按这个状态计数。 """

RESOLVED = 'resolved'
""" 人工确认归属后的来源；重扫仍会更新最近采样时间，但保持已处理。 """

STATUSES = (PENDING, RESOLVED)

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS review_items(review_id TEXT PRIMARY KEY, server_id TEXT NOT NULL REFERENCES servers, source_path TEXT NOT NULL, entry_key TEXT, name TEXT, reason TEXT NOT NULL, files TEXT, disputed_output TEXT, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','resolved')), resolved_at TEXT, note TEXT NOT NULL DEFAULT '')""",
    'CREATE INDEX IF NOT EXISTS review_item_state ON review_items(status,server_id,last_seen_at)',
)
""" 待核对来源表与按状态检索的索引；随任务库的写事务幂等建表。 """


def _stamp():
    """返回人工处理时间，与扫描采样时间分别保存。"""
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def review_identity(server_id, source, reason):
    """按服务器、来源位置与原因生成稳定编号，重扫命中同一条记录，首次发现时间得以保留。"""
    source = source or {}
    parts = [server_id, source.get('path'), source.get('entry_key'), reason]
    return 'review-' + uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False)).hex


def record_reviews(con, server_id, sampled_at, items):
    """在一次采样后登记待核对来源；已有记录只更新最近采样时间、名称、原因与证据文件。"""
    for item in items:
        source = item.get('source') or {}
        reason = item.get('reason') or ''
        identity = review_identity(server_id, source, reason)
        files = item.get('files') or None
        con.execute('''INSERT INTO review_items(review_id,server_id,source_path,entry_key,name,reason,files,disputed_output,first_seen_at,last_seen_at,status,resolved_at,note)
            VALUES (?,?,?,?,?,?,?,?,?,?,? ,NULL,'') ON CONFLICT(review_id) DO UPDATE SET
            last_seen_at=MAX(last_seen_at,excluded.last_seen_at),name=excluded.name,reason=excluded.reason,
            files=excluded.files,disputed_output=excluded.disputed_output''',
            (identity, server_id, source.get('path') or '', source.get('entry_key'), item.get('name'), reason,
             json.dumps(files, ensure_ascii=False, sort_keys=True) if files else None, item.get('disputed_output'),
             sampled_at, sampled_at, PENDING))
    return [review_identity(server_id, item.get('source'), item.get('reason') or '') for item in items]


def pending_count(con, server_id):
    """按服务器统计仍待人工确认的来源条数；同步回执与任务页列表都以它为准。"""
    return con.execute('SELECT COUNT(*) FROM review_items WHERE server_id=? AND status=?', (server_id, PENDING)).fetchone()[0]


def select_reviews(db, *, status=None, server_id=None, connection=None):
    """只读列出来源清单；旧库尚无该表时返回空列表，files 解码为按类别的路径列表。"""
    with read_snapshot(db, connection) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_items'").fetchone():
            return []
        sql = 'SELECT * FROM review_items WHERE 1=1'
        params = []
        if status in STATUSES:
            sql += ' AND status=?'
            params.append(status)
        if server_id:
            sql += ' AND server_id=?'
            params.append(server_id)
        rows = [dict(row) for row in con.execute(sql + ' ORDER BY (status=?),last_seen_at DESC,source_path', (*params, PENDING))]
    for row in rows:
        row['files'] = json.loads(row['files']) if row['files'] else {}
    return rows


def set_review_status(db, data):
    """按页面或命令的动作把来源登记为已处理或恢复待核对，并保存处理说明。"""
    identity = data.get('review_id')
    action = data.get('action', 'resolve')
    note = data.get('note') or ''
    if not isinstance(identity, str) or not identity:
        raise ValueError('需要 review_id')
    if action not in ('resolve', 'reopen'):
        raise ValueError('未知待核对操作：' + str(action))
    if not isinstance(note, str):
        raise ValueError('note 必须是字符串')
    if len(note) > 2000:
        raise ValueError('note 不能超过 2000 字')
    status = RESOLVED if action == 'resolve' else PENDING
    resolved_at = _stamp() if status == RESOLVED else None
    with connect(db, write=True) as con:
        found = con.execute('SELECT status FROM review_items WHERE review_id=?', (identity,)).fetchone()
        if found is None:
            raise ValueError('待核对来源不存在：' + identity)
        con.execute('UPDATE review_items SET status=?,resolved_at=?,note=? WHERE review_id=?', (status, resolved_at, note, identity))
    return dict(review_id=identity, status=status, resolved_at=resolved_at, note=note)
