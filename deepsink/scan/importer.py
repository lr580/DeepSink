"""将历史采集材料归入当前任务库，解释来源缺项、身份和接续关系。"""

import base64
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path

from ..models import BoardStatus
from ..review_store import pending_count, record_reviews
from ..task_store import REPO, connect, contained, encode, insert_row, merge_source_columns, update_row, upgrade_result_schema, utc
from .extract import audit_metadata, extract
from .local import MAX_TEXT_BYTES, definition_digest, metric_values, read_config
from .report import validate_report


def attachment_documents(report, attachments):
    """兼容旧采集包，核对附件后在内存中提取清单、指标及实际配置中的窗口长度。"""
    sources = {s['location']['path']: s for s in report['sources']}
    documents = {}
    for path, encoded in attachments.items():
        source = sources.get(path)
        if not source or source['kind'] not in ('config', 'metrics', 'manifest', 'audit'):
            raise ValueError('附件未列入扫描来源：' + path)
        if source['size_bytes'] > MAX_TEXT_BYTES:
            raise ValueError('附件过大：' + path)
        data = base64.b64decode(encoded, validate=True)
        if len(data) != source['size_bytes'] or hashlib.sha256(data).hexdigest() != source.get('sha256'):
            raise ValueError('原件与采样摘要不一致：' + path)
        if source['kind'] in ('manifest', 'metrics'):
            documents[path] = json.loads(data)
        elif source['kind'] == 'config' and path.endswith('/cfg.txt'):
            config = read_config(data.decode('utf-8-sig'))
            documents[path] = {key: config.get('DATASET.PARAM.' + key) for key in ('input_len', 'output_len')}
    return documents


def load_attribution_reviews(db):
    """读取本机人工核对的输出归属，免得重复扫描把同一运行的清单误判为多个候选。"""
    path = Path(db).parent / 'attribution_reviews.json'
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: item.get('output_dir') for key, item in data.items() if isinstance(key, str) and isinstance(item, dict) and isinstance(item.get('output_dir'), str)}


def migrate_evidence(con, snapshots, root):
    """首次导入旧任务库时保留已知结果，用同一来源的采集记录还原执行机路径。"""
    if 'metrics' in {r['name'] for r in con.execute('PRAGMA table_info(runs)')}:
        return
    upgrade_result_schema(con)
    known_tasks, known_runs = {}, {}
    for report, tasks, _ in snapshots:
        server = con.execute('SELECT last_scan_finished_at FROM servers WHERE server_id=?', (report['server_id'],)).fetchone()
        if server and server[0] and utc(report['finished_at']) < server[0]:
            continue
        for task in tasks:
            known_tasks[task.task_id] = task
            known_runs.update((run.run_id, run) for run in task.runs)
    for table, objects, manifest_column, fields in (('tasks', known_tasks, 'definition_path', ('config_path',)), ('runs', known_runs, 'manifest_path', ('config_path', 'audit_path', 'result_path'))):
        for row in con.execute(f'SELECT * FROM {table}').fetchall():
            item = objects.get(row['origin_id'])
            changes = {}
            # 早期库在这一列保存本地附件。先按原件恢复定义摘要，再合并执行机来源路径。
            if manifest_column in row.keys() and row[manifest_column] is not None:
                manifest = contained(root, row[manifest_column])
                if manifest.is_file():
                    changes['definition_digest'] = definition_digest(json.loads(manifest.read_bytes()), row['entry_key'])
                changes[manifest_column] = row['source_path']
            for field in fields:
                if row[field] is None:
                    continue
                changes[field] = getattr(item, field, None)
                original = contained(root, row[field])
                if not original.is_file():
                    continue
                if field == 'config_path':
                    changes['config_sha256'] = hashlib.sha256(original.read_bytes()).hexdigest()
                elif field == 'audit_path':
                    changes['audit_meta'] = encode(audit_metadata({'values': json.loads(original.read_bytes())}))
            if item and item.definition_digest and 'definition_digest' not in changes:
                changes['definition_digest'] = item.definition_digest
            if table == 'runs' and row['result_path']:
                original = contained(root, row['result_path'])
                metrics = metric_values(json.loads(original.read_bytes())) if original.is_file() else getattr(item, 'metrics', None)
                if metrics is None:
                    raise ValueError('无法迁移已有指标，请提供原采集报告或旧结果文件：' + row['result_path'])
                changes['metrics'] = encode(metrics)
            if changes:
                assignments = ','.join(f'{key}=?' for key in changes)
                con.execute(f'UPDATE {table} SET {assignments} WHERE origin_id=?', (*changes.values(), row['origin_id']))
    merge_source_columns(con)


def upsert(con, table, key, row):
    """在写事务中比较最终字段。来源缺项沿用旧值，内容有变化才更新时间。"""
    old = con.execute(f'SELECT * FROM {table} WHERE {key}=?', (row[key],)).fetchone()
    if old is None:
        insert_row(con, table, row)
        return
    if table == 'tasks' and old['condition'] not in (None, ''):
        # 已登记的条件由 board 整理维护，扫描只为尚无条件的任务补值。
        row.pop('condition', None)
    if table == 'runs' and old['metrics'] is not None and row['metrics'] is None:
        # 新报告只有文件位置时，已登记的数值仍引用当初取得它们的原件。
        row['result_path'] = old['result_path']
    if (table == 'runs' and row['status'] in (BoardStatus.METRICS_AVAILABLE, BoardStatus.OBSERVED)
            and not row.get('audit_meta') and row.get('metrics') in (None, old['metrics'])
            and old['status'] != BoardStatus.OUTPUT_AMBIGUOUS and row['result_path'] in (None, old['result_path'])):
        # 改名或缺项可能使旧状态文件暂时无法关联。相同输出没有提供新的阶段依据。
        row['status'] = old['status']
    changes = {k: v for k, v in row.items() if k not in (key, 'updated_at') and v is not None and v != old[k]}
    if not changes:
        return
    business_changed = bool(changes.keys() - {'origin_id', 'entry_key'})
    if business_changed:
        changes['updated_at'] = max(old['updated_at'], row['updated_at'])
    update_row(con, table, row[key], changes)


def renamed_task(con, task, names):
    """有唯一原清单条目且除名字外定义一致时，沿用任务编号。"""
    if not task.source.entry_key or not task.definition_digest:
        return None
    previous = con.execute('''SELECT task_id,name,definition_digest FROM tasks
        WHERE server_id=? AND source_path=? AND entry_key=?''',
        (task.source.server_id, task.source.path, task.source.entry_key)).fetchall()
    if len(previous) != 1 or (task.source.path, previous[0]['name']) in names:
        return None
    if previous[0]['definition_digest'] == task.definition_digest:
        return previous[0]['task_id']
    return None


def persist(con, task, sampled, review, bindings, disputed, names, confirmed=None):
    """保留先发现的历史输出身份，允许显式核对的接续绑定到已有运行。"""
    tid = task.task_id
    # 本机已派发的 worker 由 token 与执行机精确关联，忽略远端对任务编号的自报。
    dispatched = None
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='dispatches'").fetchone():
        dispatched = con.execute("SELECT task_id,token FROM dispatches WHERE server_id=? AND ('logs/board_worker/' || token || '/manifest.json')=? AND state IN ('claimed','running','uncertain','completed','failed')", (task.source.server_id, task.source.path)).fetchone()
    if dispatched:
        tid = dispatched['task_id']
    known = con.execute('SELECT task_id FROM tasks WHERE origin_id=?', (tid,)).fetchone()
    if known:
        tid = known[0]
    renamed = None if known else renamed_task(con, task, names)
    if renamed:
        tid = renamed
    aliases = {}
    for run in task.runs:
        if dispatched:
            aliases[run.run_id] = 'run-' + dispatched['token']
        known_run = con.execute('SELECT run_id,task_id FROM runs WHERE origin_id=?', (run.run_id,)).fetchone()
        if renamed and not known_run:
            old_runs = con.execute('''SELECT run_id,task_id FROM runs WHERE task_id=? AND server_id=?
                AND source_path=? AND entry_key IS ?''', (tid, run.location.server_id, run.location.path, run.location.entry_key)).fetchall()
            known_run = old_runs[0] if len(old_runs) == 1 else None
        if known_run:
            tid = known_run['task_id']
            aliases[run.run_id] = known_run['run_id']
        if not run.output_dir:
            continue
        if task.source.path == run.output_dir:
            registered = con.execute('SELECT source_path FROM runs WHERE server_id=? AND output_dir=?', (run.location.server_id, run.output_dir)).fetchall()
            if any(r['source_path'] != run.output_dir for r in registered):
                review.append({'source': asdict(task.source), 'reason': '本次仅见输出，沿用既有清单运行归属'})
                return
        old = con.execute('''SELECT r.run_id,r.task_id,t.entry_key FROM runs r JOIN tasks t USING(task_id)
            WHERE r.server_id=? AND r.output_dir=? AND r.source_path=r.output_dir''', (run.location.server_id, run.output_dir)).fetchone()
        if old and run.resumed_from is None:
            tid = old['task_id']
            aliases[run.run_id] = old['run_id']
    bound = bindings.get(task.task_id)
    if bound:
        parent = con.execute('SELECT task_id FROM runs WHERE run_id=?', (bound,)).fetchone()
        if parent is None or not task.runs:
            raise ValueError('人工接续引用缺少对应运行：' + str(bound))
        if tid != task.task_id and tid != parent['task_id']:
            raise ValueError('人工接续与既有任务归属冲突：' + tid)
        tid = parent['task_id']
        if any(aliases.get(r.run_id, r.run_id) == bound for r in task.runs):
            raise ValueError('接续不能指向自身')
        task.runs[0] = replace(task.runs[0], resumed_from=bound)
    existing = con.execute('SELECT task_id,origin_id,source_path,entry_key FROM tasks WHERE task_id IN (?,?)', (tid, task.task_id)).fetchall()
    if len(existing) > 1:
        review.append({'source': asdict(task.source), 'reason': '两个已登记任务后来指向同一运行，保留原编号等待核对'})
        return
    linked_continuation = existing and existing[0]['origin_id'] != task.task_id and existing[0]['entry_key'] is not None
    if not bound and not dispatched and (renamed or not linked_continuation):
        upsert(con, 'tasks', 'task_id', dict(task_id=tid, origin_id=task.task_id, server_id=task.source.server_id,
            source_path=task.source.path, entry_key=task.source.entry_key, updated_at=sampled,
            name=task.name, model=task.model, dataset=task.dataset, seed=task.seed, condition=task.condition,
            config_path=task.config_path,
            config_sha256=task.config_sha256, definition_digest=task.definition_digest))
    for run in task.runs:
        data = asdict(run)
        data['status'] = run.status.value
        data['metrics'] = encode(run.metrics)
        data['audit_meta'] = encode(run.audit_meta)
        loc = data.pop('location')
        data.update(run_id=aliases.get(run.run_id, run.run_id), origin_id=run.run_id, task_id=tid, server_id=loc['server_id'],
                    source_path=loc['path'], entry_key=loc['entry_key'], updated_at=sampled,
                    resumed_from=aliases.get(run.resumed_from, run.resumed_from))
        if data['resumed_from'] and not con.execute('SELECT 1 FROM runs WHERE run_id=? AND task_id=?', (data['resumed_from'], tid)).fetchone():
            review.append({'source': loc, 'reason': '接续缺少可辨认的前一次启动'})
            continue
        if data['resumed_from']:
            cyclic = con.execute('''WITH RECURSIVE chain(id) AS (
                SELECT ? UNION SELECT r.resumed_from FROM runs r JOIN chain c ON r.run_id=c.id
                WHERE r.resumed_from IS NOT NULL) SELECT 1 FROM chain WHERE id=?''',
                (data['resumed_from'], data['run_id'])).fetchone()
            if cyclic:
                raise ValueError('接续关系形成循环')
            con.execute('''UPDATE runs SET result_path=NULL,metrics=NULL,updated_at=MAX(updated_at,?)
                           WHERE run_id=? AND server_id=? AND output_dir=? AND (result_path IS NOT NULL OR metrics IS NOT NULL)''', (sampled, data['resumed_from'], loc['server_id'], run.output_dir))
        if run.output_dir in disputed and (confirmed or {}).get(run.run_id) != run.output_dir:
            data.update(status=BoardStatus.OUTPUT_AMBIGUOUS.value, result_path=None, metrics=None)
        upsert(con, 'runs', 'run_id', data)


def dispatched_outputs(db):
    """只信本机已登记的派发，预览和导入共用回执；其他运行也登记同一目录时不自动确认。"""
    if not Path(db).is_file():
        return {}
    with connect(db) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatches'").fetchone():
            return {}
        records = con.execute("SELECT d.token,d.server_id,d.task_id,d.state,d.request,d.receipt,t.name,t.source_path,t.entry_key,t.dataset,t.seed FROM dispatches d JOIN tasks t USING(task_id) WHERE d.state IN ('completed','failed','running') AND d.receipt IS NOT NULL")
        result = {}
        for row in records:
            try:
                request, receipt = json.loads(row['request']), json.loads(row['receipt'])
            except (TypeError, ValueError):
                continue
            if not isinstance(request, dict) or not isinstance(receipt, dict) or not isinstance(request.get('target'), dict):
                continue
            if any(request.get(k) != row[k] or receipt.get(k) != row[k] for k in ('token', 'server_id', 'task_id', 'name')):
                continue
            path = receipt.get('output_dir')
            if not isinstance(path, str) or not path or path != request['target'].get('output_dir') or receipt.get('state') != row['state']:
                continue
            if con.execute("SELECT 1 FROM runs WHERE server_id=? AND output_dir=? AND run_id!=?", (row['server_id'], path, 'run-' + row['token'])).fetchone():
                continue
            key = (row['server_id'], path)
            result[key] = None if key in result else dict(row, output_dir=path)
        return result


def import_tasks(db, packages, *, root=REPO, preview=False, bindings=None):
    """预览提取或在单一事务内保存指标、必要元信息及其执行机相对路径。"""
    packages = [(b.get('report', b), b.get('files', {})) for b in packages]
    if not packages:
        raise ValueError('至少需要一份报告')
    for report, _ in packages:
        _, _, errors = validate_report(report)
        if errors:
            raise ValueError('扫描含读取错误，请先复核：' + report['server_id'])
    snapshots = []
    dispatches = dispatched_outputs(db)
    for report, attachments in sorted(packages, key=lambda p: utc(p[0]['finished_at'])):
        documents = attachment_documents(report, attachments)
        tasks, review = extract(report, documents, bindings, dispatches=dispatches)
        snapshots.append((report, tasks, review))
    receipts = []
    confirmed = load_attribution_reviews(db)

    def process(con):
        for report, tasks, review in snapshots:
            server = report['server_id']
            sampled = utc(report['finished_at'])
            if con:
                existing = con.execute('SELECT repo_root,last_scan_finished_at FROM servers WHERE server_id=?', (server,)).fetchone()
                if existing and existing[0] != report['repo_root']:
                    raise ValueError('server_id 与既有仓库根目录不一致：' + server)
                current = existing['last_scan_finished_at'] if existing else None
                if current and sampled < current:
                    receipts.append({'server': server, 'finished_at': sampled, 'skipped': '采样较旧', 'review_count': pending_count(con, server)})
                    continue
                con.execute('INSERT OR IGNORE INTO servers(server_id,repo_root) VALUES (?,?)', (server, report['repo_root']))
            if con:
                disputed = {item['disputed_output'] for item in review if 'disputed_output' in item}
                names = {(t.source.path, t.name) for t in tasks}
                for task in tasks:
                    persist(con, task, sampled, review, bindings or {}, disputed, names, confirmed)
                for path in disputed:
                    sql = '''UPDATE runs SET result_path=NULL,metrics=NULL,status=?,updated_at=MAX(updated_at,?)
                             WHERE server_id=? AND output_dir=? AND (result_path IS NOT NULL OR metrics IS NOT NULL OR status!=?)'''
                    params = [BoardStatus.OUTPUT_AMBIGUOUS.value, sampled, server, path, BoardStatus.OUTPUT_AMBIGUOUS.value]
                    for run_id, confirmed_path in confirmed.items():
                        # 旧版人工记录只绑定目录，不能越过本轮派发原件暴露的新冲突。
                        if confirmed_path == path and (server, path) not in dispatches:
                            sql += ' AND NOT (run_id=? AND output_dir=?)'
                            params.extend((run_id, path))
                    con.execute(sql, params)
                con.execute('UPDATE servers SET last_scan_finished_at=? WHERE server_id=? AND last_scan_finished_at IS NOT ?', (sampled, server, sampled))
                record_reviews(con, server, sampled, review)
            receipt = dict(server=server, finished_at=sampled, extracted_tasks=len(tasks), extracted_runs=sum(len(t.runs) for t in tasks), review=review,
                           review_count=pending_count(con, server) if con else len(review))
            if preview:
                receipt['tasks'] = [asdict(t) for t in tasks]
            receipts.append(receipt)
    if preview:
        process(None)
    else:
        with connect(db, True) as con:
            migrate_evidence(con, snapshots, Path(root))
            process(con)
    return receipts
