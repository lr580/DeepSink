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
    rows = []
    for task in tasks:
        runs = task['runs']
        for index, run in enumerate(runs):
            dispatch = receipts.get(run['run_id'], {})
            if run['status'] != 'failed' and not (dispatch.get('state') == 'failed' and run['status'] not in ('audit_passed', 'completed')):
                continue
            receipt = dispatch.get('receipt') or {}
            error = dispatch.get('error') or receipt.get('error') or ''
            review = reviews.get(run['run_id'], {})
            superseded = any(later['status'] in ('cache_preparing', 'training_started', 'completed', 'audit_passed') for later in runs[index + 1:])
            disposition = review.get('disposition', 'pending')
            row = dict(task_id=task['task_id'], run_id=run['run_id'], name=task['name'], server_id=run['server_id'], gpu=dispatch.get('gpu'), failed_at=receipt.get('updated_at') or dispatch.get('updated_at') or run.get('finished_at') or run['updated_at'], exit_code=receipt.get('exit_code'), error=error or '尚未采集失败回执，请同步实验记录并核对原始日志', stage='审计' if error.startswith('审计命令失败') else '执行' if error.startswith('执行命令退出失败') else '待核对', log_path=receipt.get('log_path') or run.get('log_path'), audit_log_path='logs/board_worker/' + dispatch['token'] + '/audit.log' if dispatch and error.startswith('审计命令失败') else None, disposition=disposition, disposition_label=DISPOSITIONS.get(disposition, disposition), note=review.get('note', ''), reviewed_at=review.get('updated_at'), superseded=superseded, pending=not superseded and disposition != 'dismissed')
            run['failure'] = row
            rows.append(row)
    return sorted(rows, key=lambda row: row['failed_at'] or '', reverse=True)


def review_failure(db, data):
    """追加人工处理记录；标记待准备重跑只记录意图，不会派发或改写运行。"""
    run_id, disposition, note = data.get('run_id'), data.get('disposition'), data.get('note')
    if not isinstance(run_id, str) or not isinstance(disposition, str) or disposition not in DISPOSITIONS or not isinstance(note, str) or len(note) > 4000 or not note.strip():
        raise ValueError('请选择有效处理状态并填写 1 至 4000 字的处理说明')
    with connect(db, write=True) as con:
        run = con.execute('SELECT status FROM runs WHERE run_id=?', (run_id,)).fetchone()
        if run is None or run['status'] in ('audit_passed', 'completed') or (run['status'] != 'failed' and not con.execute("SELECT 1 FROM dispatches WHERE state='failed' AND (json_extract(request,'$.existing_run_id')=? OR ('run-' || token)=?)", (run_id, run_id)).fetchone()):
            raise ValueError('只能记录失败运行的处理情况')
        con.execute('INSERT INTO failure_reviews(run_id,disposition,note,updated_at) VALUES (?,?,?,?)', (run_id, disposition, note.strip(), now()))
