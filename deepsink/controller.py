"""本机唯一 controller：轮询资源、原子认领、单次派发及失联核对。"""

import base64
import json
import math
import os
import shlex
import subprocess
import time
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

from .dispatch_store import control_data, now, save_spec, validate_spec
from .queue import list_queue
from .queue_preview import preview
from .servers import SERVERS, remote_command
from .task_store import REPO, connect, encode, select_tasks

ACTIVE = ('claimed', 'running', 'uncertain')
SUCCESS = ('completed', 'audit_passed')


def status_snapshot(result):
    """状态仅保留候选与等待原因，完整冻结定义仍从控制库读取，避免每轮重复序列化全部文件摘要。"""
    if not result or 'preview' not in result:
        return result
    report = result['preview']
    return dict(result, preview=dict(report, tasks=[{key: value for key, value in row.items() if key != 'execution_spec'} for row in report['tasks']]))


def worker_call(server_id, action, payload):
    """经本机 SSH 包装器传输独立 worker；远端不导入 board 或读取控制库。"""
    server = SERVERS[server_id]
    source = Path(__file__).with_name('worker.py').read_text(encoding='utf-8')
    probe = Path(__file__).with_name('queue_probe.py').read_text(encoding='utf-8')
    request = dict(action=action, payload=payload, source=source, probe=probe, repo_root=server.repo_root)
    encoded = base64.b64encode(json.dumps(request).encode()).decode()
    script = "import base64,json;from pathlib import Path\nr=json.loads(base64.b64decode(" + repr(encoded) + "))\nns={'__name__':'board_worker'}\nexec(compile(r['source'],'worker.py','exec'),ns)\nif r['action']=='launch':\n    result=ns['launch'](r['payload'],r['source'],r['probe'])\nelif r['action']=='handoff':\n    result=ns['handoff'](Path(r['repo_root']),r['payload'])\nelse:\n    result=ns['status'](Path(r['repo_root']).resolve(),r['payload']['token'])\nprint(json.dumps(result))\n"
    result = remote_command(REPO / 'scripts/windows_sysu_ssh.sh', server, shlex.quote(server.python_bin) + ' -', stdin=script, timeout=60)
    if result.returncode:
        raise ValueError(result.stderr.strip() or 'worker 未返回成功回执')
    value = json.loads(result.stdout)
    if action == 'handoff':
        if value.get('run_id') != payload['run_id'] or value.get('released') is not True:
            raise ValueError('历史 worker 未返回有效移交回执')
        return value
    if not isinstance(value, dict) or value.get('token') != payload['token'] or value.get('state') not in ('submitted', 'running', 'completed', 'failed', 'rejected', 'uncertain', 'missing'):
        raise ValueError('worker 回执与派发请求不匹配')
    return value


def adopt_waiting(db, task_id, spec, worker_sha256):
    """先核对历史 worker 并完成停止回执，再在本机登记移交和执行定义。"""
    spec = validate_spec(spec)
    tasks = select_tasks(db, identities=[task_id])
    if len(tasks) != 1 or len(tasks[0]['runs']) != 1:
        raise ValueError('接管仅接受一条尚未训练的等待记录')
    task = tasks[0]
    run = task['runs'][0]
    control = control_data(db)
    if task_id in control['handoffs']:
        return control['handoffs'][task_id]['receipt']
    if run['status'] not in ('queued', 'queued_after', 'cache_ready', 'waiting_for_gpu') or run['log_path'] or run['metrics']:
        raise ValueError('任务已经执行或证据不足，拒绝接管')
    # 引用检查在停止远端旧 worker 之前完成。
    save_spec(db, task_id, spec)
    request = dict(task_id=task_id, run_id=run['run_id'], manifest=run['source_path'], name=task['name'], worker_sha256=worker_sha256)
    receipt = worker_call(run['server_id'], 'handoff', request)
    with connect(db, write=True) as con:
        con.execute('INSERT INTO worker_handoffs VALUES (?,?,?,?) ON CONFLICT(task_id) DO NOTHING', (task_id, run['run_id'], encode(receipt), now()))
        con.execute("UPDATE runs SET status='paused',source_phase='paused',updated_at=? WHERE run_id=?", (now(), run['run_id']))
    return receipt


def eligibility(task, spec, tasks, dispatches, handoffs=None):
    """就绪性、真正的前置依赖及同机配对约束均由本机判断。"""
    if spec is None:
        return [], '尚未登记目标机执行定义'
    if any(row['task_id'] == task['task_id'] and row['state'] in ACTIVE for row in dispatches):
        return [], '已有派发，等待原 worker 回执'
    runs = task['runs']
    if runs:
        handoff = (handoffs or {}).get(task['task_id'])
        already_dispatched = any(row['task_id'] == task['task_id'] and row['state'] != 'rejected' for row in dispatches)
        if len(runs) != 1 or not handoff or handoff['run_id'] != runs[0]['run_id'] or runs[0]['log_path'] or runs[0]['metrics'] or already_dispatched:
            return [], '已有运行记录；历史 worker 须先完成显式移交，暂停续训须使用专门恢复入口'
    for dependency in spec.get('depends_on', []):
        previous = tasks[dependency]
        if not previous['runs'] or previous['runs'][-1]['status'] not in SUCCESS:
            return [], '等待前置任务成功完成：' + dependency
    allowed = task['allowed_server_ids'] if task['allowed_server_ids'] is not None else list(SERVERS)
    allowed = [identity for identity in allowed if identity in spec['targets']]
    anchor = spec.get('same_server_as')
    if anchor:
        previous = tasks[anchor]['runs']
        if not previous:
            return [], '等待同机基准确定执行服务器：' + anchor
        allowed = [identity for identity in allowed if identity == previous[-1]['server_id']]
    return allowed, '' if allowed else '没有已准备且符合配对条件的目标服务器'


def dispatch_preview(db):
    """基于本地定义筛选，再只读检查双服；资源可用不代表已认领。"""
    tasks = {task['task_id']: task for task in select_tasks(db)}
    control = control_data(db)
    pending, reasons = [], {}
    for row in list_queue(db):
        allowed, reason = eligibility(tasks[row['task_id']], control['specs'].get(row['task_id']), tasks, control['dispatches'], control['handoffs'])
        row['allowed_server_ids'] = allowed
        row['execution_spec'] = control['specs'].get(row['task_id'])
        reasons[row['task_id']] = reason
        pending.append(row)
    report = preview(pending)
    for row in report['tasks']:
        if reasons[row['task_id']]:
            row['explanations'] = [reasons[row['task_id']]]
    return report


def claim(db, candidate, server_id, gpu):
    """在本机 SQLite 同一事务内复核定义、队列和依赖并认领；不提前出队。"""
    token = uuid4().hex
    with connect(db, write=True) as con:
        tasks = {task['task_id']: task for task in select_tasks(db, connection=con)}
        task = tasks[candidate['task_id']]
        row = con.execute('SELECT spec FROM execution_specs WHERE task_id=?', (task['task_id'],)).fetchone()
        spec = json.loads(row['spec']) if row else None
        dispatches = [dict(item) for item in con.execute('SELECT task_id,state FROM dispatches')]
        handoffs = {item['task_id']: dict(item) for item in con.execute('SELECT * FROM worker_handoffs')}
        allowed, reason = eligibility(task, spec, tasks, dispatches, handoffs)
        if reason or server_id not in allowed or task['queue_position'] is None or (task['gpu_ids'] is not None and gpu not in task['gpu_ids']):
            raise ValueError(reason or '队列或资源条件已变更，下一轮重新采样')
        if any(task.get(key) != candidate.get(key) for key in ('gpu_ids', 'min_free_mib', 'definition_digest', 'queue_position')) or spec != candidate.get('execution_spec'):
            raise ValueError('任务定义、队列位置或资源条件已变更')
        memory = candidate['required_mib']
        if type(memory) is not int or memory < 0:
            raise ValueError('缺少有效显存要求')
        server = SERVERS[server_id]
        request = dict(token=token, task_id=task['task_id'], name=task['name'], server_id=server_id, repo_root=server.repo_root, python_bin=server.python_bin, gpu=gpu, min_free_mib=memory, reserved_idle_gpus=server.reserved_idle_gpus, target=spec['targets'][server_id])
        if task['task_id'] in handoffs:
            # 尚未训练的历史等待沿用原运行归属，执行包另留派发令牌。
            request.update(existing_run_id=handoffs[task['task_id']]['run_id'], evidence_source=task['source_path'], evidence_entry=task['entry_key'])
        timestamp = now()
        con.execute('INSERT INTO dispatches(token,task_id,server_id,gpu,state,request,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)', (token, task['task_id'], server_id, gpu, 'claimed', encode(request), timestamp, timestamp))
    return request


def record_receipt(db, token, receipt=None, error=None):
    """不确定回包保留认领；仅确认未启动的拒绝允许下轮重选资源。"""
    with connect(db, write=True) as con:
        row = con.execute('SELECT * FROM dispatches WHERE token=?', (token,)).fetchone()
        if row is None:
            raise ValueError('派发不存在')
        request = json.loads(row['request'])
        result = (receipt or {}).get('result')
        if not error and receipt['state'] == 'completed':
            try:
                if not isinstance(result, dict) or (result.get('audit_meta') or {}).get('passed') is not True or result.get('output_dir') != request['target']['output_dir']:
                    raise ValueError('完成回执缺少本次运行的通过审核结果')
                for field in ('audit_path', 'result_path'):
                    if not isinstance(result.get(field), str) or not result[field] or result[field].startswith(('/', '\\')) or '..' in result[field].split('/'):
                        raise ValueError('审核回执缺少有效的原件路径')
                if result['result_path'].rsplit('/', 1)[0] != result['output_dir'] or not isinstance(result.get('metrics'), dict) or not result['metrics'].get('overall'):
                    raise ValueError('审核结果的指标归属或 overall 缺失')
                digest = result.get('metrics_sha256')
                if not isinstance(digest, str) or len(digest) != 64 or any(char not in '0123456789abcdef' for char in digest) or result['audit_meta'].get('metrics_sha256') != digest:
                    raise ValueError('审核回执缺少一致的指标 SHA256')
                if any(not isinstance(values, dict) or not values or any(type(value) not in (int, float) or not math.isfinite(value) for value in values.values()) for values in result['metrics'].values()):
                    raise ValueError('审核回执包含无效指标')
                metadata = con.execute('SELECT dataset,model,seed FROM tasks WHERE task_id=?', (row['task_id'],)).fetchone()
                if any(metadata[key] is not None and result.get(key) is not None and metadata[key] != result[key] for key in ('dataset', 'model', 'seed')):
                    raise ValueError('审核回执的数据集、模型或种子与任务不符')
            except (ValueError, TypeError, AttributeError) as exc:
                receipt = dict(receipt, state='failed', automatic_review=True, failed_stage='audit', error='自动审核失败：' + str(exc))
                result = None
        state = 'uncertain' if error else receipt['state']
        submitted = state == 'submitted'
        state = 'claimed' if submitted else 'uncertain' if state == 'missing' else state
        timestamp = now()
        con.execute('UPDATE dispatches SET state=?,receipt=COALESCE(?,receipt),error=?,updated_at=? WHERE token=?', (state, encode(receipt), error or (receipt or {}).get('error'), timestamp, token))
        if state == 'rejected':
            request = json.loads(row['request'])
            if row['state'] in ('claimed', 'uncertain'):
                con.execute("DELETE FROM runs WHERE run_id=? AND status='unknown' AND metrics IS NULL AND origin_id=run_id", ('run-' + token,))
                if request.get('existing_run_id'):
                    con.execute("UPDATE runs SET status='paused',source_phase='paused',updated_at=? WHERE run_id=? AND status='unknown'", (timestamp, request['existing_run_id']))
                queued = con.execute('SELECT queue_order FROM tasks WHERE task_id=?', (row['task_id'],)).fetchone()
                if queued['queue_order'] is None:
                    con.execute('UPDATE tasks SET queue_order=(SELECT COALESCE(MAX(queue_order),0)+1 FROM tasks) WHERE task_id=?', (row['task_id'],))
            return
        if submitted:
            return
        request = json.loads(row['request'])
        # 回执失联时仍保留待核对运行；不会因为跨服重新扫描而另建实验。
        status = {'running': 'training_started', 'completed': 'audit_passed', 'failed': 'failed', 'uncertain': 'unknown'}[state]
        run_id = request.get('existing_run_id', 'run-' + token)
        source = request.get('evidence_source', 'logs/board_worker/' + token + '/manifest.json')
        con.execute('INSERT OR IGNORE INTO servers(server_id,repo_root) VALUES (?,?)', (row['server_id'], SERVERS[row['server_id']].repo_root))
        con.execute('INSERT OR IGNORE INTO runs(run_id,origin_id,task_id,server_id,source_path,run_tag,status,updated_at,output_dir,log_path) VALUES (?,?,?,?,?,?,?,?,?,?)', (run_id, run_id, row['task_id'], row['server_id'], source, token, status, timestamp, request['target']['output_dir'], 'logs/board_worker/' + token + '/train.log'))
        if state in ('completed', 'failed'):
            con.execute('UPDATE runs SET status=?,source_phase=?,updated_at=? WHERE run_id=? AND (status IS NOT ? OR source_phase IS NOT ?)', (status, 'completed' if state == 'completed' else 'failed', timestamp, run_id, status, 'completed' if state == 'completed' else 'failed'))
        else:
            con.execute("UPDATE runs SET status=?,source_phase=?,updated_at=? WHERE run_id=? AND status NOT IN ('audit_passed','metrics_available','failed') AND (status IS NOT ? OR source_phase IS NOT ?)", (status, status, timestamp, run_id, status, status))
        if state == 'completed':
            fields = {key: result[key] for key in ('metrics', 'audit_meta', 'result_path', 'audit_path', 'config_path', 'config_sha256', 'finished_at', 'epoch_budget', 'input_len', 'output_len') if result.get(key) is not None}
            fields['metrics'], fields['audit_meta'] = encode(fields['metrics']), encode(fields['audit_meta'])
            if type(result['audit_meta'].get('epochs')) is int:
                fields['epoch'] = result['audit_meta']['epochs']
            con.execute('UPDATE runs SET ' + ','.join(key + '=?' for key in fields) + ' WHERE run_id=?', (*fields.values(), run_id))
            for key in ('dataset', 'model', 'seed'):
                if result.get(key) is not None:
                    con.execute('UPDATE tasks SET ' + key + '=? WHERE task_id=? AND ' + key + ' IS NULL', (result[key], row['task_id']))
        elif state == 'running':
            run = con.execute('SELECT status,audit_meta FROM runs WHERE run_id=?', (run_id,)).fetchone()
            if run['status'] not in ('audit_passed', 'failed'):
                meta = json.loads(run['audit_meta']) if run['audit_meta'] else {}
                meta.update(automatic_review=True)
                if receipt.get('stage'):
                    meta['stage'] = receipt['stage']
                con.execute('UPDATE runs SET audit_meta=? WHERE run_id=?', (encode(meta), run_id))
        elif state == 'failed' and (receipt or {}).get('failed_stage') == 'audit':
            meta = dict(passed=False, automatic_review=True, failed_stage='audit', error=receipt['error'])
            con.execute('UPDATE runs SET audit_meta=?,finished_at=? WHERE run_id=?', (encode(meta), receipt.get('updated_at') or timestamp, run_id))
        con.execute('UPDATE tasks SET queue_order=NULL WHERE task_id=? AND queue_order IS NOT NULL', (row['task_id'],))


def tick(db):
    """一次先核对既有执行，再最多派发一项；每项启动都使用新鲜资源采样。"""
    reconciled = []
    for row in control_data(db)['dispatches']:
        if row['state'] not in ACTIVE:
            continue
        try:
            receipt = worker_call(row['server_id'], 'status', {'token': row['token']})
            record_receipt(db, row['token'], receipt)
            reconciled.append(receipt)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            record_receipt(db, row['token'], error=str(exc))
    report = dispatch_preview(db)
    first = next((row for row in report['tasks'] if row['candidates']), None)
    if first is None:
        return dict(preview=report, reconciled=reconciled, dispatched=None)
    server_id = next(iter(first['candidates']))
    request = claim(db, first, server_id, first['candidates'][server_id][0])
    try:
        receipt = worker_call(server_id, 'launch', request)
        record_receipt(db, request['token'], receipt)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        record_receipt(db, request['token'], error=str(exc))
    return dict(preview=report, reconciled=reconciled, dispatched=request['token'])


class Controller:
    """本机后端的独立调度线程；关闭浏览器不影响，退出后端停止新增派发。"""

    def __init__(self, db, interval=30):
        self.db = db
        self.interval = interval
        self.stop_event = Event()
        self.thread = None
        self.latest = None
        self.error = None
        self.lease = None
        self.state_path = Path(str(Path(db).resolve()) + '.controller.json')
        self.stop_path = Path(str(Path(db).resolve()) + '.controller.stop')
        self.state_lock = Lock()
        self.publish_error = None

    def start(self):
        """在本机文件上持有操作系统锁，同一数据库只允许运行一个 controller。"""
        if self.thread and self.thread.is_alive():
            return
        self.lease = open(str(Path(self.db).resolve()) + '.controller.lock', 'a+b')
        self.lease.seek(0)
        self.lease.write(b'0')
        self.lease.flush()
        self.lease.seek(0)
        try:
            if __import__('os').name == 'nt':
                import msvcrt
                msvcrt.locking(self.lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lease.close()
            self.lease = None
            raise ValueError('该本机数据库已有 controller 在运行')
        self.stop_event.clear()
        self.stop_path.unlink(missing_ok=True)
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        """异常只影响本轮并记录错误；未确认的派发不会自动过期。"""
        try:
            while not self.stop_event.is_set():
                if self.stop_path.exists():
                    self.stop_event.set()
                    break
                self.publish(True)
                try:
                    self.latest = status_snapshot(tick(self.db))
                    self.error = None
                except Exception as exc:
                    self.error = str(exc)
                self.publish(True)
                if self.pause(self.interval):
                    break
        finally:
            try:
                self.publish(False)
            finally:
                if self.lease:
                    self.lease.close()
                    self.lease = None

    def pause(self, seconds):
        """等待下一轮时每秒检查停止请求，外部停止不必等满整个轮询间隔。"""
        deadline = time.monotonic() + seconds
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            if self.stop_path.exists():
                self.stop_event.set()
            else:
                time.sleep(min(1, max(deadline - time.monotonic(), 0)))
        return self.stop_event.is_set()

    def stop(self):
        """暂停新增派发，正在核对的一轮结束后释放本机锁，远端运行继续。"""
        self.stop_event.set()
        if not self.thread or not self.thread.is_alive():
            self.stop_path.write_text('stop', encoding='utf-8')

    def publish(self, running):
        """同一台本机的网页与 CLI 共用只读状态文件，不向服务器同步控制状态。"""
        value = dict(running=running, stopping=self.stop_event.is_set(), latest=status_snapshot(self.latest), error=self.error, role='local-controller', pid=os.getpid(), updated_at=now())
        with self.state_lock:
            temporary = self.state_path.with_suffix('.tmp.' + uuid4().hex)
            try:
                temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
                os.replace(temporary, self.state_path)
                self.publish_error = None
                return True
            except (OSError, MemoryError) as exc:
                # 状态文件占用或临时内存不足时仅跳过发布，不停止调度；下轮重试。
                self.publish_error = str(exc) or type(exc).__name__
                return False
            finally:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def status(self):
        """页面展示本机 controller 状态与最近一轮的候选、等待原因。"""
        if (not self.thread or not self.thread.is_alive()) and self.state_path.exists():
            value = json.loads(self.state_path.read_text(encoding='utf-8'))
            path = Path(str(Path(self.db).resolve()) + '.controller.lock')
            busy = False
            if path.exists():
                with path.open('r+b') as lease:
                    try:
                        if os.name == 'nt':
                            import msvcrt
                            msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
                            lease.seek(0)
                            msvcrt.locking(lease.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        busy = True
            return dict(value, running=busy, stopping=busy and self.stop_path.exists(), external=busy)
        return dict(running=bool(self.thread and self.thread.is_alive()), stopping=self.stop_event.is_set(), latest=self.latest, error=self.error or self.publish_error, role='local-controller')
