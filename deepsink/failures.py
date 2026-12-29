"""失败运行的展示与人工处理记录；原始执行状态和证据保持可追溯。"""

from .dispatch_store import now
from .task_store import connect

DISPOSITIONS = {'pending': '待排查', 'investigating': '排查中', 'retry_planned': '待准备重跑', 'dismissed': '不再运行'}


def failure_reviews(db):
    """读取每次运行的最新处理记录，旧库没有处理表时返回空集合。"""
    with connect(db) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='failure_reviews'").fetchone():
            return {}
        return {row['run_id']: dict(row) for row in con.execute('SELECT * FROM failure_reviews WHERE review_id IN (SELECT MAX(review_id) FROM failure_reviews GROUP BY run_id)')}


def failure_rows(tasks, dispatches, reviews):
    """按运行关联失败回执；后续执行已开始或成功的旧失败归入历史。"""
    receipts = {(d['request'].get('existing_run_id') or 'run-' + d['token']): d for d in reversed(dispatches)}
    by_task = {task['task_id']: task for task in tasks}
    rows = []
    for task in tasks:
        runs = task['runs']
        for index, run in enumerate(runs):
            dispatch = receipts.get(run['run_id'], {})
            if run['status'] != 'failed' and not (dispatch.get('state') == 'failed' and run['status'] not in ('audit_passed', 'completed')):
                continue
            receipt = dispatch.get('receipt') or {}
            error = dispatch.get('error') or receipt.get('error') or (run.get('audit_meta') or {}).get('error') or (run.get('audit_meta') or {}).get('reason') or ''
            review = reviews.get(run['run_id'], {})
            superseded = any(later['status'] in ('cache_preparing', 'training_started', 'completed', 'audit_passed') for later in runs[index + 1:])
            disposition = review.get('disposition', 'pending')
            retry_task_id = review.get('retry_task_id')
            retry = by_task.get(retry_task_id)
            retry_run = retry['runs'][-1] if retry and retry['runs'] else None
            retry_dispatch = receipts.get(retry_run['run_id'], {}) if retry_run else next((item for item in dispatches if item['task_id'] == retry_task_id), {})
            retry_receipt = retry_dispatch.get('receipt') or {}
            retry_audited = bool(retry_run and (retry_run.get('audit_meta') or {}).get('passed') is True)
            # 认领、提交和单独的输出归属疑点不等于已启动；实际运行或终态回执才接续原失败。
            retry_started = bool(retry_audited or retry_receipt.get('state') in ('running', 'completed', 'failed') or retry_dispatch.get('state') in ('running', 'completed', 'failed') or retry_run and retry_run['status'] in ('cache_preparing', 'training_started', 'completed', 'audit_passed', 'metrics_available', 'failed'))
            retry_failed = bool(retry_dispatch.get('state') == 'failed' or retry_run and retry_run['status'] == 'failed')
            retry_finished = bool(retry_audited or retry_dispatch.get('state') == 'completed' or retry_run and retry_run['status'] in ('completed', 'audit_passed', 'metrics_available'))
            retry_ambiguous = bool(retry_run and retry_run['status'] == 'output_ambiguous')
            retry_verified = bool(retry_audited or retry_run and retry_run['status'] == 'audit_passed')
            retry_label = '已接续，重跑失败待处理' if retry_failed else '重跑已通过审计，待结果归属核对' if retry_verified and retry_ambiguous else '已处理，重跑审计通过' if retry_verified else '重跑完成，待结果核验' if retry_finished else '已接续，重跑状态待核对' if retry_started and (retry_ambiguous or retry_dispatch.get('state') == 'uncertain') else '已接续，重跑中' if retry_started else '已关联重跑，等待启动' if retry else ''
            # 重跑再次失败时，由新的失败记录进入待处理，原失败保持历史，避免同一条接续链重复计数。
            pending = not superseded and disposition != 'dismissed' and not retry_started
            label = retry_label or DISPOSITIONS.get(disposition, disposition)
            row = dict(task_id=task['task_id'], run_id=run['run_id'], name=task['name'], server_id=run['server_id'], gpu=dispatch.get('gpu'), failed_at=receipt.get('updated_at') or dispatch.get('updated_at') or run.get('finished_at') or run['updated_at'], exit_code=receipt.get('exit_code'), error=error or '尚未采集失败回执，请同步实验记录并核对原始日志', stage='审计' if error.startswith('审计命令失败') else '执行' if error.startswith('执行命令退出失败') else '待核对', log_path=receipt.get('log_path') or run.get('log_path'), audit_log_path='logs/board_worker/' + dispatch['token'] + '/audit.log' if dispatch and error.startswith('审计命令失败') else None, disposition=disposition, disposition_label=label, note=review.get('note', ''), reviewed_at=review.get('updated_at'), retry_task_id=retry_task_id, retry_task_name=retry.get('name') if retry else None, retry_run_id=retry_run['run_id'] if retry_run else None, retry_status=retry_run['status'] if retry_run else None, superseded=superseded or retry_started, pending=pending)
            run['failure'] = row
            rows.append(row)
    return sorted(rows, key=lambda row: row['failed_at'] or '', reverse=True)


def review_failure(db, data):
    """追加人工处理记录；标记待准备重跑只记录意图，不会派发或改写运行。"""
    run_id, disposition, note, retry_task_id = data.get('run_id'), data.get('disposition'), data.get('note'), data.get('retry_task_id')
    if not isinstance(run_id, str) or not isinstance(disposition, str) or disposition not in DISPOSITIONS or not isinstance(note, str) or len(note) > 4000 or not note.strip():
        raise ValueError('请选择有效处理状态并填写 1 至 4000 字的处理说明')
    with connect(db, write=True) as con:
        run = con.execute('SELECT status,task_id FROM runs WHERE run_id=?', (run_id,)).fetchone()
        if run is None or run['status'] in ('audit_passed', 'completed') or (run['status'] != 'failed' and not con.execute("SELECT 1 FROM dispatches WHERE state='failed' AND (json_extract(request,'$.existing_run_id')=? OR ('run-' || token)=?)", (run_id, run_id)).fetchone()):
            raise ValueError('只能记录失败运行的处理情况')
        if 'retry_task_id' not in data:
            previous = con.execute('SELECT retry_task_id FROM failure_reviews WHERE run_id=? ORDER BY review_id DESC LIMIT 1', (run_id,)).fetchone()
            retry_task_id = previous['retry_task_id'] if previous else None
        if retry_task_id is not None:
            retry = con.execute('SELECT * FROM tasks WHERE task_id=?', (retry_task_id,)).fetchone() if isinstance(retry_task_id, str) else None
            if retry is None or retry_task_id == run['task_id']:
                raise ValueError('关联的重跑任务不存在或与失败任务相同')
            original = con.execute('SELECT * FROM tasks WHERE task_id=?', (run['task_id'],)).fetchone()
            if any(original[key] != retry[key] for key in ('dataset', 'model', 'seed', 'condition') if original[key] is not None and retry[key] is not None):
                raise ValueError('重跑须匹配原任务的数据集、模型、种子与实验条件')
            links = con.execute('SELECT r.task_id,f.retry_task_id FROM failure_reviews f JOIN runs r ON r.run_id=f.run_id WHERE f.review_id IN (SELECT MAX(review_id) FROM failure_reviews GROUP BY run_id) AND f.retry_task_id IS NOT NULL').fetchall()
            graph = {}
            for link in links:
                graph.setdefault(link['task_id'], set()).add(link['retry_task_id'])
            todo, visited = [retry_task_id], set()
            while todo:
                identity = todo.pop()
                if identity == run['task_id']:
                    raise ValueError('重跑关联不能形成循环')
                if identity not in visited:
                    visited.add(identity)
                    todo.extend(graph.get(identity, ()))
        con.execute('INSERT INTO failure_reviews(run_id,disposition,note,retry_task_id,updated_at) VALUES (?,?,?,?,?)', (run_id, disposition, note.strip(), retry_task_id, now()))
