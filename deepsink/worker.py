"""独立的单次执行协议；仅依赖标准库，不读取 board 数据库或决定下一个任务。"""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path


def stamp():
    """执行证据使用 UTC 时间。"""
    return datetime.now(timezone.utc).isoformat()


def atomic(path, value):
    """原子发布单次执行回执，不覆盖事件历史。"""
    temporary = path.with_suffix('.tmp.' + str(os.getpid()))
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    os.replace(temporary, path)


def event(directory, state, **fields):
    """先追加事件，再更新可读取的执行回执。"""
    path = directory / 'receipt.json'
    value = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    value.update(state=state, updated_at=stamp(), **fields)
    with (directory / 'events.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    atomic(path, value)
    phase = {'running': 'training_started', 'completed': 'completed', 'failed': 'failed', 'rejected': 'failed', 'uncertain': 'unknown', 'submitted': 'queued'}[state]
    atomic(directory / 'worker_state.json', dict(value, phase=phase, job=value.get('name'), supervisor_pid=value.get('worker_pid'), log=str(directory / 'train.log')))
    return value


def path_in(root, relative):
    """拒绝路径穿越和指向仓库外的符号链接。"""
    path = (root / relative).resolve()
    if path != root and root not in path.parents:
        raise ValueError('执行路径越出仓库：' + relative)
    return path


def file_hash(path):
    """流式核对源码与数据，不把完整文件加载到内存。"""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024**2), b''):
            digest.update(block)
    return digest.hexdigest()


def process_identity(pid):
    """读取 PID 的启动时钟，避免把复用的 PID 当成原 worker。"""
    try:
        fields = Path('/proc/' + str(pid) + '/stat').read_text().rsplit(')', 1)[1].split()
        return fields[19] if fields[0] != 'Z' else None
    except (OSError, IndexError):
        return None


def process_handle(pid):
    """旧 Conda 未暴露 pidfd 时用标准库调用同一内核接口，仍避免 PID 复用。"""
    import ctypes
    import platform
    import signal
    library = ctypes.CDLL(None, use_errno=True)
    if platform.machine() not in ('x86_64', 'aarch64'):
        raise ValueError('当前平台未核验 pidfd 接口，拒绝移交')
    descriptor = os.pidfd_open(pid) if hasattr(os, 'pidfd_open') else library.syscall(434, pid, 0)
    if descriptor < 0:
        raise OSError(ctypes.get_errno(), '内核不支持安全进程句柄，拒绝移交')
    def send(number):
        if hasattr(signal, 'pidfd_send_signal'):
            return signal.pidfd_send_signal(descriptor, number)
        if library.syscall(424, descriptor, number, ctypes.c_void_p(), 0) < 0:
            raise OSError(ctypes.get_errno(), '进程句柄信号发送失败')
    return descriptor, send


def status(root, token):
    """失联的已提交执行保持待核对，不重新启动或改派。"""
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('派发令牌无效')
    path = root / 'logs/board_worker' / token / 'receipt.json'
    if not path.is_file():
        return dict(token=token, state='missing')
    value = json.loads(path.read_text(encoding='utf-8'))
    if value['state'] == 'completed' and (path.parent / 'request.json').is_file():
        try:
            result = completion_result(json.loads((path.parent / 'request.json').read_text(encoding='utf-8')), path.parent)
            value.update(result=result, automatic_review=True)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            value = event(path.parent, 'failed', failed_stage='audit', automatic_review=True, error='自动审核失败：' + str(exc), audit_log=str(path.parent / 'audit.log'))
    if value['state'] in ('submitted', 'running'):
        value['alive'] = bool(value.get('worker_start') and process_identity(value.get('worker_pid')) == value['worker_start'])
        if not value['alive']:
            value.update(state='uncertain', error='执行回执存在，但未确认原 worker 存活；禁止自动重派')
    return value


def completion_result(request, directory):
    """校验审核原件与本次指标，返回轻量结果，使本机无需等待整服扫描。"""
    root = Path(request['repo_root']).resolve()
    output = path_in(root, request['target']['output_dir'])
    named = directory / (request['name'] + '.audit.json')
    candidates = [named] if named.is_file() else [directory / 'audit.json', *output.glob('*.audit.json')]
    compatible = []
    for path in candidates:
        if not path.is_file():
            continue
        path = path_in(root, str(path.relative_to(root)))
        audit = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(audit, dict):
            raise ValueError('审核报告不是 JSON 对象：' + str(path))
        reference = audit.get('metrics')
        if not isinstance(reference, str):
            continue
        metric_path = path_in(root, reference)
        if metric_path.parent != output:
            if path == named:
                raise ValueError('审核报告指向其他运行的指标')
            continue
        compatible.append((path, audit, metric_path))
    if len(compatible) != 1:
        raise ValueError('没有唯一指向本次输出的审核报告；审核命令返回成功仍须保存 passed=true 与指标引用')
    audit_path, audit, metric_path = compatible[0]
    if audit.get('passed') is not True:
        raise ValueError('审核报告未通过：' + str(audit.get('error') or audit.get('reason') or audit.get('issues') or audit_path.name))
    data = metric_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if audit.get('metrics_sha256') != digest:
        raise ValueError('审核报告的指标 SHA256 缺失或与原件不符')
    document = json.loads(data)
    if not isinstance(document, dict) or not document:
        raise ValueError('最终指标必须是非空 JSON 对象')
    if 'values' in audit and audit['values'] != document:
        raise ValueError('审核报告数值与原始指标不一致')
    groups = document if any(isinstance(value, dict) for value in document.values()) else {'overall': document}
    metrics = {}
    for scope, values in groups.items():
        if not isinstance(values, dict):
            continue
        scores = {key: value for key, value in values.items() if type(value) in (int, float)}
        if any(not math.isfinite(value) for value in scores.values()):
            raise ValueError('最终指标包含非有限值：' + scope)
        if scores:
            metrics[scope] = scores
    if not metrics.get('overall'):
        raise ValueError('最终指标缺少 overall 数值')
    fields = ('passed', 'epochs', 'validation_calls', 'test_calls', 'resumed', 'cache_unchanged', 'source_and_dataset_unchanged', 'finished_at', 'device', 'torch', 'cache_fingerprint', 'cache_bytes')
    summary = {key: audit[key] for key in fields if isinstance(audit.get(key), (bool, int, float, str))}
    summary.update(automatic_review=True, metrics_sha256=digest)
    result = dict(output_dir=output.relative_to(root).as_posix(), result_path=metric_path.relative_to(root).as_posix(), metrics=metrics, metrics_sha256=digest, audit_path=audit_path.relative_to(root).as_posix(), audit_meta=summary, finished_at=audit.get('finished_at') or stamp())
    config_path = output / 'cfg.txt'
    if config_path.is_file():
        config_path = path_in(root, str(config_path.relative_to(root)))
        configuration, stack = {}, []
        for line in config_path.read_text(encoding='utf-8').splitlines():
            match = re.match(r'^( *)([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$', line)
            if not match:
                continue
            indent, key, value = len(match[1]), match[2], match[3].strip()
            while stack and stack[-1][0] >= indent:
                stack.pop()
            if value:
                configuration['.'.join([entry[1] for entry in stack] + [key])] = value
            else:
                stack.append((indent, key))
        result.update(config_path=config_path.relative_to(root).as_posix(), config_sha256=file_hash(config_path))
        for key, name in (('DATASET.NAME', 'dataset'), ('MODEL.NAME', 'model'), ('ENV.SEED', 'seed'), ('TRAIN.NUM_EPOCHS', 'epoch_budget'), ('DATASET.PARAM.input_len', 'input_len'), ('DATASET.PARAM.output_len', 'output_len')):
            value = configuration.get(key)
            if value is not None:
                result[name] = int(value) if name in ('seed', 'epoch_budget', 'input_len', 'output_len') else value
    return result


def execute(request, directory, snapshot=None):
    """只执行 controller 已选定的一项任务与 GPU；资源不合格立即拒绝，不在服务器等待。"""
    import fcntl
    if snapshot is None:
        from gpu_probe import gpu_snapshot
        snapshot = gpu_snapshot
    root = Path(request['repo_root']).resolve()
    locks = []
    child_started = False
    try:
        for name in ('/tmp/basicts_board_admission.lock', '/tmp/basicts_board_task_' + hashlib.sha256(request['task_id'].encode()).hexdigest() + '.lock'):
            lock = open(name, 'a')
            locks.append(lock)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        devices = snapshot()
        idle = [device for device in devices if not device['busy'] and not device['locked']]
        selected = next((device for device in idle if device['gpu'] == request['gpu'] and device['free_mib'] >= request['min_free_mib']), None)
        if selected is None or len(idle) <= request['reserved_idle_gpus']:
            return event(directory, 'rejected', error='启动前资源复核未通过，留给本机重新调度')
        card = open('/tmp/basicts_granularity_gpu_' + str(request['gpu']) + '.lock', 'a')
        locks.append(card)
        fcntl.flock(card, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # 同机准入锁只覆盖采样与持卡；任务锁和卡锁覆盖完整执行，并传给训练子进程。
        fcntl.flock(locks[0], fcntl.LOCK_UN)
        target = request['target']
        cwd = path_in(root, target['cwd'])
        output = path_in(root, target['output_dir'])
        if output.exists():
            raise ValueError('输出目录已存在，禁止覆盖：' + target['output_dir'])
        for name, expected in target['checks'].items():
            if file_hash(path_in(root, name)) != expected:
                raise ValueError('执行文件摘要不一致：' + name)
        replacements = {'{python}': request['python_bin'], '{repo}': str(root), '{gpu}': str(request['gpu']), '{run_dir}': str(directory), '{output_dir}': str(output)}
        def expand(value):
            for key, replacement in replacements.items():
                value = value.replace(key, replacement)
            return value
        argv = [expand(arg) for arg in target['argv']]
        audit = [expand(arg) for arg in target['audit_argv']]
        environment = dict(os.environ, **{key: expand(value) for key, value in target['env'].items()})
        environment.update(BOARD_TASK_ID=request['task_id'], BOARD_RUN_TOKEN=request['token'], BOARD_GPU=str(request['gpu']), PYTHONDONTWRITEBYTECODE='1')
        event(directory, 'running', command=argv, audit_command=audit, gpu=request['gpu'], free_mib=selected['free_mib'], log_path=str(directory / 'train.log'), output_dir=target['output_dir'], worker_pid=os.getpid(), worker_start=process_identity(os.getpid()))
        with (directory / 'train.log').open('xb') as stream:
            process = subprocess.Popen(argv, cwd=cwd, env=environment, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, pass_fds=tuple(lock.fileno() for lock in locks[1:]))
            child_started = True
            event(directory, 'running', pid=process.pid)
            result = process.wait()
            child_started = False
        if result:
            return event(directory, 'failed', exit_code=result, error='执行命令退出失败；保留输出，不自动重跑')
        event(directory, 'running', stage='auditing', automatic_review=True, audit_log=str(directory / 'audit.log'))
        with (directory / 'audit.log').open('xb') as stream:
            result = subprocess.call(audit, cwd=cwd, env=environment, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, pass_fds=tuple(lock.fileno() for lock in locks[1:]))
        if result:
            with (directory / 'audit.log').open('rb') as stream:
                stream.seek(max(0, (directory / 'audit.log').stat().st_size - 4000))
                detail = stream.read().decode('utf-8', errors='replace').strip()
            return event(directory, 'failed', exit_code=result, failed_stage='audit', automatic_review=True, error='自动审核命令失败：' + (detail or '退出码 ' + str(result)) + '；原件见 audit.log')
        try:
            reviewed = completion_result(request, directory)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return event(directory, 'failed', exit_code=1, failed_stage='audit', automatic_review=True, error='自动审核失败：' + str(exc))
        return event(directory, 'completed', exit_code=0, stage='completed', automatic_review=True, result=reviewed)
    except BlockingIOError:
        return event(directory, 'rejected', error='任务锁或 GPU 锁被占用')
    except Exception:
        return event(directory, 'uncertain' if child_started else 'failed', error=traceback.format_exc())
    finally:
        for lock in reversed(locks):
            lock.close()


def launch(request, source, probe_source):
    """在服务器创建一个幂等执行包；同令牌重试只返回已有回执。"""
    import fcntl
    root = Path(request['repo_root']).resolve()
    token = request['token']
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('派发令牌无效')
    with open('/tmp/basicts_board_launch.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        directory = root / 'logs/board_worker' / token
        if directory.exists():
            existing = json.loads((directory / 'request.json').read_text())
            if existing != request:
                raise ValueError('同一令牌的执行请求不一致')
            return status(root, token)
        directory.mkdir(parents=True)
        atomic(directory / 'request.json', request)
        (directory / 'worker.py').write_text(source, encoding='utf-8')
        (directory / 'gpu_probe.py').write_text(probe_source, encoding='utf-8')
        if not request.get('existing_run_id'):
            atomic(directory / 'manifest.json', dict(name=request['name'], board_task_id=request['task_id'], tag=token, checkpoint=request['target']['output_dir'], log=str(directory / 'train.log')))
        event(directory, 'submitted', token=token, task_id=request['task_id'], name=request['name'], server_id=request['server_id'], gpu=request['gpu'])
        with (directory / 'supervisor.log').open('xb') as stream:
            process = subprocess.Popen([request['python_bin'], str(directory / 'worker.py'), str(directory / 'request.json')], cwd=root, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        # 子进程也在此锁内登记身份，避免启动回执覆盖其训练状态。
        value = json.loads((directory / 'receipt.json').read_text())
        value.update(worker_pid=process.pid, worker_start=process_identity(process.pid))
        atomic(directory / 'receipt.json', value)
        return value


def handoff(root, request):
    """仅移交无训练子进程的历史等待 worker；先冻结核验，再停止并保留执行证据。"""
    import fcntl
    import select
    import signal
    import time
    root = Path(root).resolve()
    manifest = path_in(root, request['manifest'])
    source = manifest.parent / 'worker.py'
    state_path = manifest.parent / (request['name'] + '_worker_state.json')
    proof_path = root / 'logs/research_board/handoffs' / (request['run_id'] + '.json')
    if proof_path.exists():
        proof = json.loads(proof_path.read_text())
        if proof['run_id'] != request['run_id'] or proof['worker_sha256'] != request['worker_sha256'] or not proof.get('released'):
            raise ValueError('已有未完成或不匹配的移交记录，请人工核对')
        return proof
    if file_hash(source) != request['worker_sha256']:
        raise ValueError('历史 worker 摘要不一致')
    data = json.loads(manifest.read_text())
    jobs = data.get('jobs', [])
    matching = [job for job in jobs if job.get('name') == request['name']]
    if len(matching) != 1:
        raise ValueError('无法唯一定位历史任务')
    job = matching[0]
    condition = job['condition']
    state = json.loads(state_path.read_text())
    pid = state['supervisor_pid']
    if type(pid) is not int or pid <= 1:
        raise ValueError('历史监督进程编号无效')
    cmdline = Path('/proc/' + str(pid) + '/cmdline').read_bytes().split(b'\0')
    expected = [str(source).encode(), str(manifest).encode(), str(condition).encode()]
    script_names = (expected[0], source.name.encode(), ('./' + source.name).encode())
    manifest_names = (expected[1], manifest.name.encode(), ('./' + manifest.name).encode())
    script_index = next((index for index, item in enumerate(cmdline) if item in script_names), -1)
    if script_index < 1 or any(arg not in (b'-u', b'-B') for arg in cmdline[1:script_index]) or cmdline[script_index + 1] not in manifest_names or cmdline[script_index + 2] != expected[2] or Path('/proc/' + str(pid)).stat().st_uid != os.getuid():
        raise ValueError('历史进程命令或所属用户不匹配')
    if job.get('runtime_root') and Path('/proc/' + str(pid) + '/cwd').resolve() != Path(job['runtime_root']).resolve():
        raise ValueError('历史进程工作目录与冻结入口不匹配')
    lock_stat = (manifest.parent / (str(condition) + '.worker.lock')).stat()
    lock_identity = (lock_stat.st_dev, lock_stat.st_ino)
    owns_lock = False
    for line in Path('/proc/locks').read_text().splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[1] == 'FLOCK' and fields[4] == str(pid):
            major, minor, inode = fields[5].split(':')
            owns_lock |= (os.makedev(int(major, 16), int(minor, 16)), int(inode)) == lock_identity
    if not owns_lock:
        raise ValueError('历史进程未持有对应任务的原 worker 锁')
    identity = process_identity(pid)
    descriptor, send = process_handle(pid)
    killed = False
    try:
        send(signal.SIGSTOP)
        deadline = time.monotonic() + 3
        while Path('/proc/' + str(pid) + '/stat').read_text().rsplit(')', 1)[1].split()[0] != 'T':
            if time.monotonic() > deadline:
                raise ValueError('未确认历史进程已冻结')
            time.sleep(0.02)
        state = json.loads(state_path.read_text())
        children = any(path.read_text().strip() for path in Path('/proc/' + str(pid) + '/task').glob('*/children'))
        if process_identity(pid) != identity or state.get('phase') not in ('queued', 'queued_after', 'cache_ready', 'waiting_for_gpu') or state.get('pid') or children:
            raise ValueError('历史任务已进入执行阶段或存在子进程，拒绝移交')
        output = path_in(root, job['checkpoint'])
        if output.exists() or (manifest.parent / (request['name'] + '.log')).exists():
            raise ValueError('已有训练日志或输出，拒绝作为未启动任务接管')
        proof = dict(request, previous_state=dict(state), supervisor_pid=pid, supervisor_start=identity, released=False, time=stamp())
        proof_path.parent.mkdir(parents=True, exist_ok=True)
        atomic(proof_path, proof)
        send(signal.SIGKILL)
        killed = True
        if not select.select([descriptor], [], [], 3)[0]:
            raise ValueError('历史进程尚未确认退出，移交待核对')
        with (manifest.parent / (str(condition) + '.worker.lock')).open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state.update(phase='paused', time=stamp(), reason='未启动训练，监督职责已移交本机 controller')
            with (manifest.parent / (request['name'] + '_events.jsonl')).open('a') as stream:
                stream.write(json.dumps(state, ensure_ascii=False) + '\n')
            atomic(state_path, state)
        proof.update(released=True, finished_at=stamp())
        atomic(proof_path, proof)
        return proof
    finally:
        if not killed:
            send(signal.SIGCONT)
        os.close(descriptor)


if __name__ == '__main__':
    import fcntl
    request_path = Path(sys.argv[1])
    with open('/tmp/basicts_board_launch.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
    execute(json.loads(request_path.read_text()), request_path.parent)
