"""成果视图的当前库读写：保存结果页取数状态、论文图表归属与复现出处。

视图只登记取数口径，不冻结指标数值；任务库重扫后按 query 回放得到的是最近采样的结果。
"""

import hashlib
import json
import math
import re
from dataclasses import asdict, fields as dataclass_fields
from datetime import datetime, timezone

from . import config
from .models import ResultView
from .task_store import connect, contained, encode, read_snapshot

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS result_views(view_id TEXT PRIMARY KEY, title TEXT NOT NULL CHECK(length(trim(title))>0), draft_ref TEXT NOT NULL DEFAULT '', source_kind TEXT NOT NULL DEFAULT 'board' CHECK(source_kind IN ('board','script')), query TEXT NOT NULL, presentation TEXT NOT NULL, provenance TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', view_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS result_view_ref ON result_views(draft_ref) WHERE draft_ref<>''",
)
""" 成果视图表与图表编号唯一索引；空 draft_ref 不受唯一约束，view_order 决定卡片展示顺序。 """

MOVES = ('up', 'down', 'first', 'last')
""" 页面允许的排序动作：前移一位、后移一位、移到最前、移到最后。 """

VIEW_FIELDS = tuple(item.name for item in dataclass_fields(ResultView) if item.name != 'view_id')
""" 创建或更新时可写的字段，与 ResultView 的数据类字段保持一致。 """

QUERY_KEYS = frozenset({'mode', 'scope', 'plan', 'plans', 'runs', 'base', 'rt', 'baseline', 'horizon', 'dataset', 'server', 'model', 'status', 'from', 'to', 'bset', 'bmodels', 'emodels', 'cemodels', 'dsets', 'cdsets', 'seeds', 'cseeds', 'smerge', 'std', 'icond', 'digits', 'full', 'sort', 'dir', 'custom_view', 'cscope', 'cview', 'view_id'})
""" 结果页地址栏参数白名单；保存的 query 必须能原样交给页面回放。 """

PRESENTATION_KEYS = frozenset({'chart_metric', 'chart_kind'})
""" 不随地址栏保存的展示设置；目前为画图弹窗预留。 """

PROVENANCE_KEYS = frozenset({'script', 'evidence', 'preview', 'snapshot_path', 'note', 'saved_runs'})
""" 出处字段：前四项为仓库相对路径，note 为说明，saved_runs 为保存时的运行引用摘要。 """

PROVENANCE_PATHS = ('script', 'evidence', 'preview', 'snapshot_path')
""" 需要校验落在研究工作区内的相对路径字段。 """

MODES = ('plan', 'runs', 'custom', 'all', 'merged', 'views')
""" query.mode 允许的结果页查看方式；scope=multi 沿用计划总表模式。 """

VIEW_ID = re.compile(r'^[0-9A-Za-z._-]{1,64}$')
""" 视图编号只含 URL 安全字符，避免路径分隔符或空格进入地址栏。 """


def _stamp():
    """返回人工修改的 UTC 时间，与任务库采样时间分别展示。"""
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _plain(value, label):
    """只允许 JSON 可序列化的标量、列表和字典；拒绝 NaN、Infinity 和自定义对象。"""
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError(label + ' 不能包含非有限数值')
        return
    if type(value) is list:
        for item in value:
            _plain(item, label)
        return
    if type(value) is dict:
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise ValueError(label + ' 的字典键必须是非空字符串')
            _plain(item, label)
        return
    raise ValueError(label + ' 只能包含文字、有限数值、布尔值、列表和字典')


def _mapping(value, label, allowed):
    """校验一个地址栏参数或展示设置字典：键必须在白名单内，值可安全编码为 JSON。"""
    if not isinstance(value, dict):
        raise ValueError(label + ' 必须是字典')
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(label + ' 不支持这些字段：' + '、'.join(sorted(unknown)))
    if label == 'query':
        for key, item in value.items():
            if not isinstance(item, (str, int, float, bool, type(None))):
                raise ValueError('query.' + key + ' 必须是标量')
    _plain(value, label)


def _paths(provenance):
    """出处路径必须落在研究工作区内；空字符串表示尚未登记。"""
    for key in PROVENANCE_PATHS:
        value = provenance.get(key)
        if value in (None, ''):
            continue
        if not isinstance(value, str):
            raise ValueError('provenance.' + key + ' 必须是仓库相对路径')
        contained(config.WORKSPACE, value)


def metrics_digest(metrics):
    """按规范 JSON 计算运行指标摘要；只用于辨认重扫后的数值变化，不保存指标本身。"""
    text = encode(metrics)
    return hashlib.sha256(text.encode('utf-8')).hexdigest() if text else ''


def _saved_runs(value):
    """保存时的运行引用摘要只登记已有运行的标识、seed、执行机、状态与服务端补全的指标摘要。"""
    if not isinstance(value, list):
        raise ValueError('provenance.saved_runs 必须是列表')
    for entry in value:
        if not isinstance(entry, dict) or set(entry) - {'run_id', 'seed', 'server_id', 'status', 'saved_status', 'metrics_sha256'}:
            raise ValueError('provenance.saved_runs 每项只允许 run_id、seed、server_id、status、saved_status、metrics_sha256')
        if not isinstance(entry.get('run_id'), str) or not entry['run_id']:
            raise ValueError('provenance.saved_runs 每项需要 run_id')
        _plain(entry, 'provenance.saved_runs')


def _validate(fields):
    """统一验证首次保存和日常编辑的字段；未给出的字段不校验。"""
    for key in ('view_id', 'title'):
        if key in fields and (not isinstance(fields[key], str) or not fields[key].strip()):
            raise ValueError(key + ' 必须为非空字符串')
    if 'view_id' in fields and not VIEW_ID.fullmatch(fields['view_id']):
        raise ValueError('view_id 只能包含字母、数字、点、下划线和连字符，长度不超过 64')
    if 'title' in fields and len(fields['title']) > 200:
        raise ValueError('title 不能超过 200 字')
    for key in ('draft_ref', 'note'):
        if key in fields and not isinstance(fields[key], str):
            raise ValueError(key + ' 必须是字符串')
    if 'draft_ref' in fields and len(fields['draft_ref']) > 200:
        raise ValueError('draft_ref 不能超过 200 字')
    if 'note' in fields and len(fields['note']) > 2000:
        raise ValueError('note 不能超过 2000 字')
    if 'source_kind' in fields and fields['source_kind'] not in ('board', 'script'):
        raise ValueError("source_kind 必须为 board 或 script")
    if 'query' in fields:
        _mapping(fields['query'], 'query', QUERY_KEYS)
        if 'mode' in fields['query'] and fields['query']['mode'] not in MODES:
            raise ValueError('query.mode 不是已知查看方式')
        if 'digits' in fields['query'] and str(fields['query']['digits']) not in ('0', '2'):
            raise ValueError('query.digits 仅支持 0 或 2')
        if 'custom_view' in fields['query'] and fields['query']['custom_view'] not in ('delta', 'value'):
            raise ValueError('query.custom_view 仅支持 delta 或 value')
        if 'baseline' in fields['query'] and str(fields['query']['baseline']) not in ('0', '1'):
            raise ValueError('query.baseline 仅支持 0 或 1')
        if 'cview' in fields['query'] and fields['query']['cview'] not in ('matrix', 'runs'):
            raise ValueError('query.cview 仅支持 matrix 或 runs')
        if 'std' in fields['query'] and str(fields['query']['std']) not in ('0', '1'):
            raise ValueError('query.std 仅支持 0 或 1')
        if 'smerge' in fields['query'] and str(fields['query']['smerge']) not in ('0', '1'):
            raise ValueError('query.smerge 仅支持 0 或 1')
        if 'icond' in fields['query'] and str(fields['query']['icond']) not in ('0', '1'):
            raise ValueError('query.icond 仅支持 0 或 1')
    if 'presentation' in fields:
        _mapping(fields['presentation'], 'presentation', PRESENTATION_KEYS)
    if 'provenance' in fields:
        _mapping(fields['provenance'], 'provenance', PROVENANCE_KEYS)
        _paths(fields['provenance'])
        if 'saved_runs' in fields['provenance']:
            _saved_runs(fields['provenance']['saved_runs'])


def _require_runs(con, query):
    """自选运行视图引用的运行必须仍在任务库，基准必须在所选集合内。"""
    if query.get('mode') != 'custom':
        return
    runs = [part for part in str(query.get('runs') or '').split(',') if part]
    if not runs:
        raise ValueError('自选运行视图需要选择运行')
    known = {row[0] for row in con.execute('SELECT run_id FROM runs')}
    missing = [run_id for run_id in runs if run_id not in known]
    if missing:
        raise ValueError('视图引用的运行已不在任务库：' + '、'.join(missing[:5]))
    base = query.get('base')
    if base and base not in runs:
        raise ValueError('视图指定的基准不在所选运行中')
    return runs


def _reference_summary(con, provenance):
    """写入前由服务端补全引用运行的状态与指标摘要，避免客户端自报的数值影响之后的漂移巡检。"""
    entries = provenance.get('saved_runs') or []
    if not entries:
        return
    rows = {row['run_id']: row for row in con.execute('SELECT run_id,server_id,status,metrics FROM runs')}
    for entry in entries:
        row = rows.get(entry['run_id'])
        if row is None:
            raise ValueError('引用运行已不在任务库：' + entry['run_id'])
        entry['server_id'] = row['server_id']
        entry['status'] = row['status']
        entry['saved_status'] = row['status']
        try:
            entry['metrics_sha256'] = metrics_digest(json.loads(row['metrics'])) if row['metrics'] else ''
        except (TypeError, ValueError) as exc:
            raise ValueError('引用运行的指标不是合法 JSON：' + entry['run_id']) from exc


def _require_view(con, view_id):
    """写操作在同一事务内确认视图存在。"""
    row = con.execute('SELECT * FROM result_views WHERE view_id=?', (view_id,)).fetchone()
    if row is None:
        raise ValueError('成果视图不存在：' + str(view_id))
    return row


def has_view_order(con):
    """判断当前库是否已有排序列；只读连接的旧库需沿用图表定位顺序。"""
    return any(row['name'] == 'view_order' for row in con.execute('PRAGMA table_info(result_views)'))


def legacy_order_sql():
    """返回旧库按图表定位展示的顺序子句，与迁移回填顺序保持一致。"""
    return "(draft_ref=''),draft_ref COLLATE NOCASE,view_id"


def ordered_view_ids(con):
    """按当前展示顺序列出视图编号；旧库无排序列时退回图表定位顺序。"""
    sql = 'SELECT view_id FROM result_views ORDER BY ' + ('view_order,view_id' if has_view_order(con) else legacy_order_sql())
    return [row['view_id'] for row in con.execute(sql)]


def migrate_view_order(con):
    """旧任务库补排序列，并按原有图表定位顺序回填 1..n 的编号；新库或已迁移的库不做改动。"""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_views'").fetchone() or has_view_order(con):
        return
    ids = ordered_view_ids(con)
    con.execute('ALTER TABLE result_views ADD COLUMN view_order INTEGER NOT NULL DEFAULT 0')
    con.executemany('UPDATE result_views SET view_order=? WHERE view_id=?', [(rank, identity) for rank, identity in enumerate(ids, 1)])


def move_result_view(con, view_id, move):
    """按页面动作移动一条视图，并把全库顺序号重写为 1..n，避免留下重复或空洞。"""
    if move not in MOVES:
        raise ValueError('未知排序动作：' + str(move))
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_views'").fetchone():
        raise ValueError('成果视图不存在：' + str(view_id))
    _require_view(con, view_id)
    ids = ordered_view_ids(con)
    index = ids.index(view_id)
    target = {'up': max(0, index - 1), 'down': min(len(ids) - 1, index + 1), 'first': 0, 'last': len(ids) - 1}[move]
    ids.insert(target, ids.pop(index))
    con.executemany('UPDATE result_views SET view_order=? WHERE view_id=?', [(rank, identity) for rank, identity in enumerate(ids, 1)])


def create_result_view(con, view: ResultView):
    """创建一条成果视图；同一事务内校验字段、引用运行与图表编号唯一性。"""
    fields = asdict(view)
    _validate(fields)
    _require_runs(con, fields['query'])
    _reference_summary(con, fields['provenance'])
    if con.execute('SELECT 1 FROM result_views WHERE view_id=?', (view.view_id,)).fetchone():
        raise ValueError('视图编号已存在：' + view.view_id)
    stamp = _stamp()
    order = con.execute('SELECT COALESCE(MAX(view_order),0)+1 FROM result_views').fetchone()[0]
    con.execute('INSERT INTO result_views(view_id,title,draft_ref,source_kind,query,presentation,provenance,note,view_order,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)', (view.view_id, view.title, view.draft_ref, view.source_kind, encode(fields['query']), encode(fields['presentation']), encode(fields['provenance']), view.note, order, stamp, stamp))
    return stamp


def edit_result_view(con, view_id, fields):
    """编辑明确提供的字段；省略字段保留原值，无变化时不改 updated_at。"""
    unknown = set(fields) - set(VIEW_FIELDS)
    if unknown:
        raise ValueError('只可编辑 ' + '、'.join(VIEW_FIELDS))
    old = _require_view(con, view_id)
    _validate(fields)
    if 'query' in fields:
        _require_runs(con, fields['query'])
    if 'provenance' in fields:
        _reference_summary(con, fields['provenance'])
    changes = {}
    for key, value in fields.items():
        stored = encode(value) if key in ('query', 'presentation', 'provenance') else value
        if stored != old[key]:
            changes[key] = stored
    if not changes:
        return False
    changes['updated_at'] = _stamp()
    con.execute('UPDATE result_views SET ' + ','.join(key + '=?' for key in changes) + ' WHERE view_id=?', (*changes.values(), view_id))
    return True


def delete_result_view(con, view_id):
    """删除视图本身；任务、运行和导出产物不受影响。"""
    _require_view(con, view_id)
    con.execute('DELETE FROM result_views WHERE view_id=?', (view_id,))


def select_result_views(db, *, connection=None):
    """只读列出成果视图；旧库尚无视图表时返回空列表，JSON 字段解码为对象。"""
    with read_snapshot(db, connection) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_views'").fetchone():
            return []
        rows = [dict(row) for row in con.execute('SELECT * FROM result_views ORDER BY ' + ('view_order,view_id' if has_view_order(con) else legacy_order_sql()))]
    for row in rows:
        for key in ('query', 'presentation', 'provenance'):
            row[key] = json.loads(row[key])
        row['run_ids'] = [part for part in str(row['query'].get('runs') or '').split(',') if part]
    return rows


def save_result_view(db, action, data):
    """按页面动作在同一事务内创建、更新或删除成果视图；updated_at 版本校验避免覆盖另一窗口的修改。"""
    identity = data.get('view_id')
    if not isinstance(identity, str) or not identity:
        raise ValueError('需要 view_id')
    fields = {key: data[key] for key in VIEW_FIELDS if key in data}
    with connect(db, write=True) as con:
        if action == 'create':
            create_result_view(con, ResultView(view_id=identity, **fields))
            return
        current = con.execute('SELECT updated_at FROM result_views WHERE view_id=?', (identity,)).fetchone()
        if current is None or current[0] != data.get('updated_at'):
            raise ValueError('视图已变更或删除，请刷新后重试')
        if action == 'move':
            move_result_view(con, identity, data.get('move'))
        elif action == 'delete':
            delete_result_view(con, identity)
        elif action == 'update':
            edit_result_view(con, identity, fields)
        else:
            raise ValueError('未知成果视图操作')
