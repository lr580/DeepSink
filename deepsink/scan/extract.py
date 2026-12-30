"""根据清单、输出目录和接续依据提取独立任务，并保留需要人工确认的来源。"""

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import NAMESPACE_URL, uuid5

from .. import config
from ..models import BoardStatus, FileLocation, RunRef, Task
from .local import definition_digest, metric_values

VERIFIED_WRITERS = config.VERIFIED_WRITERS
""" 人工核对过的历史输出写入者证据，属于研究工作区的数据，不入 DeepSink 仓库。 """


def identity(prefix, location, key=None):
    parts = [location.server_id, location.path, key or location.entry_key]
    return prefix + '-' + uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False)).hex


def first_path(row, key):
    locations = row.get('artifacts', {}).get(key, [])
    return locations[0]['path'] if len(locations) == 1 else None


def verified_output_log(row, sources, proof):
    """按原件摘要和整组启动日志核对已人工确认的指标写入者。"""
    directory = row['location']['path']
    config = first_path(row, 'config')
    metrics = row['field_sources'].get('metrics', {}).get('path')
    if sources.get(config, {}).get('sha256') != proof['config_sha256'] or sources.get(metrics, {}).get('sha256') != proof['metrics_sha256']:
        return None
    expected_logs = {directory + '/' + name: stat for name, stat in proof['logs'].items()}
    observed_logs = {entry['path'] for entry in row['artifacts'].get('log', [])}
    if observed_logs != expected_logs.keys():
        return None
    for path, stat in expected_logs.items():
        source = sources.get(path, {})
        if (source.get('size_bytes'), source.get('mtime_ns')) != (stat['size_bytes'], stat['mtime_ns']):
            return None
    writer = directory + '/' + proof['writer']
    return writer if writer in observed_logs else None


def state_epoch(state):
    """只采用状态原件中的非负整数轮次，缺失的轮次保持未知。"""
    epoch = state.get('epoch')
    return epoch if type(epoch) is int and epoch >= 0 else None


def state_time(value):
    """状态原件中的时间：带时区换算成 UTC，无时区标记原样保留，无法解析视为缺失。"""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(timezone.utc).isoformat(timespec='microseconds') if stamp.tzinfo else value


def state_started_at(state):
    """只采用状态原件中的开始时间，缺失或无法解析视为没有登记。"""
    return state_time(state.get('started_at'))


STOPPED_PHASES = frozenset({'completed', 'failed', 'paused', 'preflight_revised', 'blocked_cache', 'blocked_stage'})
""" 状态文件里已经停下、不再变化的阶段；只有这些阶段的时间才能当作收尾时刻。 """


def state_finished_at(state):
    """收尾时刻只取已停下阶段的状态文件更新时间；训练、排队等阶段仍会变化，不当作收尾。"""
    phase = state.get('phase') or state.get('state')
    if phase not in STOPPED_PHASES:
        return None
    return state_time(state.get('updated_at') or state.get('time'))


def finished_at_of(audit_meta, state):
    """优先取原审计记录的完成时间，其次取状态文件的收尾更新时间；都没有时留空，由展示层退回看板记录时间。"""
    value = (audit_meta or {}).get('finished_at')
    return value if isinstance(value, str) and value else state_finished_at(state)


def declared_model(values):
    """优先使用清单预检保存的实际模型类，避免把 v3、gwnet 等执行别名当作筛选模型。"""
    parameters = values.get('training_parameters')
    path = parameters.get('model') if isinstance(parameters, dict) else None
    if isinstance(path, str) and '.' in path and all(part.isidentifier() for part in path.split('.')):
        return path.rsplit('.', 1)[-1]
    return values.get('model')


def candidates(entry, outputs):
    links = entry['related_records']
    ids = set(links.get('output', []))
    if ids or entry['kind'] != 'condition':
        return ids or set(links.get('output_candidates', []))
    # 工程输出目录采用 实验批次/条件名/配置摘要，两个完整路径分量须同时匹配。
    values = entry['values']
    tag = values.get('tag') or PurePosixPath(entry['location']['path']).parent.name
    pool = links.get('output_candidates', outputs.keys())
    matches = set()
    for oid in pool:
        output = outputs[oid]
        parts = PurePosixPath(output['location']['path']).parts
        if (tag, values.get('name')) in zip(parts, parts[1:]) and all(
            values.get(k) is None or output['values'].get(k) in (None, values[k]) for k in ('dataset', 'seed')
        ):
            matches.add(oid)
    return matches or set(links.get('output_candidates', []))


def audit_metadata(audit):
    """保留自动审核结论与失败原因，详细日志和校验清单留在执行机。"""
    fields = ('audit_kind', 'audited_at', 'passed', 'epochs', 'train_epochs', 'val_epochs', 'train_epoch_count',
              'val_epoch_count', 'test_calls', 'validation_calls', 'test_count', 'final_test_count',
              'finished_at', 'resumed', 'resume_epoch', 'cache_unchanged', 'source_and_dataset_unchanged',
              'source_commit', 'device', 'torch', 'wall_seconds', 'cache_fingerprint', 'cache_bytes', 'automatic_review', 'failed_stage', 'error', 'reason')
    values = audit.get('values', {}) if audit else {}
    return {k: values[k] for k in fields if isinstance(values.get(k), (bool, int, float, str))} or None


def evidence_status(phase, state, audit, metric, metrics, sources):
    """补审计须明确覆盖同一次历史失败且指标未变；普通旧报告不能覆盖失败。"""
    values = (audit or {}).get('values', {})
    status = BoardStatus.from_evidence(phase, has_metrics=bool(metric), audit_passed=values.get('passed') is True)
    if status != BoardStatus.FAILED or values.get('passed') is not True or values.get('audit_kind') != 'posthoc_read_only':
        return status
    failure = values.get('original_failure')
    if not isinstance(failure, dict) or failure.get('phase') != 'failed' or not state.get('job') or failure.get('job') != state['job'] or values.get('job') != state['job']:
        return status
    failure_time = state.get('time') or state.get('updated_at')
    if not failure_time or state_time(failure.get('time')) != state_time(failure_time):
        return status
    try:
        audited_at = datetime.fromisoformat(values['audited_at'])
        stamps = [datetime.fromisoformat(value) for value in (failure_time, state.get('updated_at')) if value]
        if audited_at.utcoffset() is None or any(stamp.utcoffset() is None or stamp >= audited_at for stamp in stamps):
            return status
    except (KeyError, TypeError, ValueError):
        return status
    if not metric or first_path(audit, 'metrics') != metric or not values.get('metrics_sha256') or values['metrics_sha256'] != sources.get(metric, {}).get('sha256'):
        return status
    actual = metric_values(metrics.get(metric))
    if not actual or actual != metric_values(values.get('audited_metrics')):
        return status
    return BoardStatus.AUDIT_PASSED


def dispatched_writer(dispatch, output, claimants, rows, sources):
    """核对计划条目和实际执行清单是否描述同一次派发；有额外写入者或审计不符时保留冲突。"""
    if not dispatch or len(claimants) != 2 or len(output['artifacts'].get('log', [])) > 1:
        return None
    directory = 'logs/board_worker/' + dispatch['token'] + '/'
    worker = [i for i in claimants if rows[i]['location']['path'] == directory + 'manifest.json']
    if len(worker) != 1:
        return None
    writer = worker[0]
    entry = rows[writer]
    plan = rows[next(i for i in claimants if i != writer)]
    if (plan['location']['path'], plan['location'].get('entry_key')) != (dispatch['source_path'], dispatch['entry_key']):
        return None
    if set(plan['related_records']) != {'output'} or any(plan['values'].get(key) for key in ('log', 'audit', 'resume_log', 'resume_from', 'resumed_from_checkpoints')):
        return None
    path = dispatch['output_dir']
    if any(row['values'].get('name') != dispatch['name'] or first_path(row, 'checkpoint') != path for row in (plan, entry)):
        return None
    if any(dispatch[key] is not None and row['values'].get(key) != dispatch[key] for key in ('seed', 'dataset') for row in (plan, output)):
        return None
    if entry['values'].get('board_task_id') != dispatch['task_id'] or entry['values'].get('tag') != dispatch['token'] or first_path(entry, 'log') != directory + 'train.log':
        return None
    links = entry['related_records']
    if links.get('resume_of') or links.get('output_candidates'):
        return None
    audits = links.get('audit', [])
    metric = first_path(output, 'metrics')
    if dispatch['state'] == 'failed':
        return writer
    if dispatch['state'] != 'completed':
        return writer if not audits and not metric and not output['values'].get('metrics') else None
    if len(audits) != 1 or not metric or metric != output['field_sources'].get('metrics', {}).get('path'):
        return None
    audit = rows[audits[0]]
    values = audit['values']
    if values.get('passed') is not True or first_path(audit, 'metrics') != metric or not values.get('metrics_sha256') or values['metrics_sha256'] != sources.get(metric, {}).get('sha256'):
        return None
    if not output['values'].get('metrics') or values.get('result_metrics') != output['values']['metrics']:
        return None
    return writer


def extract(report, documents, bindings=None, *, dispatches=None):
    """每项独立实验生成一个 Task；身份来自来源位置，共享输出和未定运行单列。"""
    rows = {r['record_id']: r for r in report['records']}
    entries = {i: r for i, r in rows.items() if r['kind'] in ('job', 'condition', 'experiment')}
    outputs = {i: r for i, r in rows.items() if r['kind'] == 'output'}
    output_paths = {r['location']['path']: i for i, r in outputs.items()}
    sources = {s['location']['path']: s for s in report['sources']}
    paths = {p: p for p, s in sources.items() if s['kind'] in ('config', 'manifest', 'metrics', 'audit')}
    metrics = {p: doc for p, doc in documents.items() if sources[p]['kind'] == 'metrics'}
    for output in outputs.values():
        path = output['field_sources'].get('metrics', {}).get('path')
        if path and isinstance(output['values'].get('metrics'), dict):
            metrics[path] = output['values']['metrics']
    def definition(row):
        path = row['location']['path']
        if path in documents:
            return definition_digest(documents[path], row['location'].get('entry_key'))
        return row['values'].get('definition_digest')

    def resumed(row):
        return (row['values'].get('resumed_from_checkpoints') is True
                or documents.get(row['location']['path'], {}).get('resumed_from_checkpoints') is True)
    review = []
    used = set()

    def flag(row, reason, disputed_output=False):
        evidence = {kind: [paths[loc['path']] for loc in refs if loc['path'] in paths]
                    for kind, refs in row['artifacts'].items() if kind in ('config', 'metrics', 'audit', 'plan_config')}
        if row['location']['path'] in paths:
            evidence['source'] = [paths[row['location']['path']]]
        item = {'source': row['location'], 'name': row['values'].get('name'),
                'reason': reason, 'files': evidence}
        if disputed_output:
            item['disputed_output'] = row['location']['path']
        review.append(item)

    matches = {i: candidates(e, outputs) for i, e in entries.items()}
    owners = defaultdict(list)
    for i, matches_for_entry in matches.items():
        for oid in matches_for_entry:
            owners[oid].append(i)
    # 计划清单只描述预定位置，实际运行仍由本机派发编号标识。保留计划任务，避免为它生成第二次运行。
    for oid, claimants in owners.items():
        output = outputs[oid]
        dispatch = (dispatches or {}).get((report['server_id'], output['location']['path']))
        if not dispatch or any(len(matches[j]) != 1 for j in claimants):
            continue
        writer = dispatched_writer(dispatch, output, claimants, rows, sources)
        if writer is not None:
            for j in claimants:
                if j != writer:
                    matches[j].clear()
            owners[oid] = [writer]
    previous = {}
    for i, entry in entries.items():
        parents = entry['related_records'].get('resume_of', [])
        if len(parents) == 1 and parents[0] in entries:
            previous[i] = parents[0]
            continue
        # 旧清单也有显式恢复标志，恢复条目位于原清单的子目录并精确引用同一输出。
        if resumed(entry) and len(matches[i]) == 1:
            parent_dir = PurePosixPath(entry['location']['path']).parent.parent
            possible = [j for j in owners[next(iter(matches[i]))] if j != i and PurePosixPath(entries[j]['location']['path']).parent == parent_dir and all(entry['values'].get(k) == entries[j]['values'].get(k) for k in ('name', 'config', 'seed'))]
            if len(possible) == 1:
                previous[i] = possible[0]

    def lineage(i):
        chain = [i]
        while chain[-1] in previous:
            parent = previous[chain[-1]]
            if parent in chain:
                raise ValueError('接续关系出现循环')
            chain.append(parent)
        return chain

    by_name = Counter((r['location']['path'], r['values'].get('name')) for r in entries.values())
    def stable(prefix, row):
        location = FileLocation(**row['location'])
        name = row['values'].get('name')
        unique = name and 'name' in row['field_sources'] and by_name[location.path, name] == 1
        return identity(prefix, location, 'name=' + str(name) if unique else None)

    tasks = {}
    blocked = set()
    for i, entry in entries.items():
        hint = entry['values']
        if i not in previous and stable('task', entry) not in (bindings or {}) and (hint.get('resume_from') or hint.get('resume_log') or resumed(entry)):
            blocked.add(i)
            flag(entry, '接续条目缺少唯一原运行')
    disputed = set()
    for oid, claimants in owners.items():
        if len({lineage(j)[-1] for j in claimants}) > 1 or any(len(matches[j]) != 1 for j in claimants):
            disputed.add(oid)
            flag(outputs[oid], '输出归属存在多个候选，等待核对', disputed_output=True)
    for i in sorted(entries, key=lambda key: len(lineage(key))):
        if any(j in blocked for j in lineage(i)):
            continue
        row = entries[i]
        root = entries[lineage(i)[-1]]
        task_id = stable('task', root)
        root_values = root['values']
        task = tasks.setdefault(task_id, Task(task_id, FileLocation(**root['location']),
            name=str(root_values.get('name') or root['location']['path']),
            condition=root_values.get('condition') or root_values.get('config'),
            dataset=root_values.get('dataset'), seed=root_values.get('seed'), model=declared_model(root_values),
            config_path=paths.get(first_path(root, 'plan_config')),
            config_sha256=sources.get(first_path(root, 'plan_config'), {}).get('sha256'),
            definition_digest=definition(root)))
        output = None
        claimants = []
        if len(matches[i]) == 1:
            oid = next(iter(matches[i]))
            claimants = owners[oid]
            if all(len(matches[j]) == 1 and lineage(j)[-1] == lineage(i)[-1] for j in claimants):
                output = outputs[oid]
        links = row['related_records']
        dispatch = (dispatches or {}).get((report['server_id'], first_path(row, 'checkpoint')))
        if dispatch and (row['location']['path'] != 'logs/board_worker/' + dispatch['token'] + '/manifest.json' or row['values'].get('board_task_id') != dispatch['task_id'] or row['values'].get('name') != dispatch['name']):
            dispatch = None
        attached = {}
        for kind in ('state', 'audit'):
            found = links.get(kind, [])
            if kind == 'state' and dispatch and len(found) == 2:
                # 同一派发的训练脚本可能停留在最后一次进度，最终状态以匹配本机回执的监督进程为准。
                base = str(PurePosixPath(row['location']['path']).parent) + '/'
                pair = {rows[k]['location']['path']: k for k in found}
                if set(pair) == {base + 'worker_state.json', base + dispatch['name'] + '_worker_state.json'} and all(first_path(rows[k], 'log') == base + 'train.log' for k in found):
                    supervisor = pair[base + 'worker_state.json']
                    phase = rows[supervisor]['values'].get('phase')
                    if phase == dispatch['state'] or (dispatch['state'] == 'running' and phase not in STOPPED_PHASES):
                        used.update(found)
                        found = [supervisor]
            if len(found) == 1:
                attached[kind] = rows[found[0]]
                used.add(found[0])
            elif found:
                flag(row, '多份' + kind + '归属待核对')
        log = first_path(row, 'resume_log') or first_path(row, 'log') or first_path(attached.get('state', {}), 'log')
        state = attached.get('state', {}).get('values', {})
        phase = state.get('phase') or state.get('state')
        if not phase and dispatch and dispatch['state'] in STOPPED_PHASES:
            phase = dispatch['state']
        audit = attached.get('audit')
        has_log = log in sources and sources[log]['size_bytes'] > 0
        # 已唯一关联的执行状态本身就是运行证据，等待阶段尚无训练产物也要入库；清单内的计划阶段不作为执行证据。
        has_stage = isinstance(phase, str) and bool(phase.strip())
        if not (output or audit or has_log or has_stage or i in previous):
            continue
        output_values = output['values'] if output else {}
        # 清单预检可能保存短别名或配置模块；唯一输出内的实际模型名优先。
        if output_values.get('model'):
            task.model = output_values['model']
        for field in ('dataset', 'model', 'seed'):
            if getattr(task, field) is None:
                setattr(task, field, output_values.get(field))
        # 共享目录中的最终文件只归给证据链中唯一的末次执行。
        terminal = [j for j in claimants if not any(j in lineage(other)[1:] for other in claimants)]
        owns_result = output and (len(claimants) == 1 or terminal == [i])
        if owns_result and len(claimants) == 1 and len(output['artifacts'].get('log', [])) > 1 and not audit:
            flag(output, '同一输出有多份训练日志，缺少将最终指标归到本次运行的审计', disputed_output=True)
            owns_result = False
        metric = output['field_sources'].get('metrics', {}).get('path') if owns_result else None
        if metric is None and audit:
            specific = first_path(audit, 'metrics') or audit['values'].get('metrics')
            if isinstance(specific, str):
                specific = specific.removeprefix(report['repo_root'].rstrip('/') + '/')
            if isinstance(specific, str) and specific in paths and (not output or owns_result) and output_paths.get(str(PurePosixPath(specific).parent)) not in disputed:
                metric = specific
                if isinstance(audit['values'].get('result_metrics'), dict):
                    metrics[specific] = audit['values']['result_metrics']
        config = first_path(output, 'config') if output else None
        config_meta = documents.get(config, {})
        if audit and audit['values'].get('passed') is False:
            phase = 'failed'
        status = evidence_status(phase, state, audit, metric, metrics, sources)
        audit_meta = audit_metadata(audit)
        task.runs.append(RunRef(stable('run', row), FileLocation(**row['location']),
            run_tag=row['values'].get('run_tag') or row['values'].get('tag'),
            output_dir=output['location']['path'] if output else None, log_path=log if has_log else None,
            resumed_from=stable('run', entries[previous[i]]) if i in previous else None,
            status=status, source_phase=phase, epoch=state_epoch(state), started_at=state_started_at(state), finished_at=finished_at_of(audit_meta, state), config_path=paths.get(config),
            metrics=metric_values(metrics.get(metric)), audit_meta=audit_meta, definition_digest=definition(row),
            epoch_budget=output_values.get('epochs', row['values'].get('epochs')),
            input_len=output_values.get('input_len', config_meta.get('input_len')),
            output_len=output_values.get('output_len', config_meta.get('output_len')),
            config_sha256=sources.get(config, {}).get('sha256'),
            result_path=paths.get(metric), audit_path=paths.get(audit['location']['path']) if audit else None))
    auxiliary = defaultdict(lambda: defaultdict(list))
    for i, row in rows.items():
        if i in used or row['kind'] not in ('audit', 'state'):
            continue
        related = set(row['related_records'].get('output', []))
        metric_ref = row['values'].get('metrics')
        if isinstance(metric_ref, str):
            relative = metric_ref.removeprefix(report['repo_root'].rstrip('/') + '/')
            oid = output_paths.get(str(PurePosixPath(relative).parent))
            if oid and PurePosixPath(relative).name == 'test_metrics.json':
                related.add(oid)
        if len(related) == 1:
            auxiliary[next(iter(related))][row['kind']].append(row)
    verified_writers = json.loads(VERIFIED_WRITERS.read_text(encoding='utf-8')).get(report['server_id'], {})
    for oid, row in outputs.items():
        if oid in owners:
            continue
        logs = row['artifacts'].get('log', [])
        values = row['values']
        log = first_path(row, 'log')
        proof = verified_writers.get(row['location']['path'])
        if proof is not None:
            log = verified_output_log(row, sources, proof)
            if log is None:
                flag(row, '本次采样与已核实的历史指标或启动日志不符，需重新核对归属', disputed_output=True)
                continue
        if (len(logs) > 1 and log is None) or not (values.get('model') and values.get('dataset')):
            flag(row, '历史输出包含多次启动或缺少识别独立实验所需的配置', disputed_output=True)
            continue
        loc = FileLocation(**row['location'])
        detail = {}
        for kind, items in auxiliary[oid].items():
            if len(items) == 1:
                detail[kind] = items[0]
                used.add(items[0]['record_id'])
        state = detail.get('state', {}).get('values', {})
        audit = detail.get('audit', {})
        task = Task(identity('task', loc), loc, name=str(state.get('job') or values.get('name') or loc.path),
                    dataset=values.get('dataset'), model=values.get('model'), seed=values.get('seed'))
        metric = row['field_sources'].get('metrics', {}).get('path')
        config_meta = documents.get(first_path(row, 'config'), {})
        phase = state.get('phase') or state.get('state')
        if audit.get('values', {}).get('passed') is False:
            phase = 'failed'
        audit_meta = audit_metadata(audit)
        task.runs.append(RunRef(identity('run', loc), loc, output_dir=loc.path,
            log_path=log, epoch=state_epoch(state), started_at=state_started_at(state), finished_at=finished_at_of(audit_meta, state),
            status=evidence_status(phase, state, audit, metric, metrics, sources), source_phase=phase,
            config_path=paths.get(first_path(row, 'config')), result_path=paths.get(metric),
            metrics=metric_values(metrics.get(metric)), audit_meta=audit_meta, epoch_budget=values.get('epochs'),
            input_len=values.get('input_len', config_meta.get('input_len')),
            output_len=values.get('output_len', config_meta.get('output_len')),
            config_sha256=sources.get(first_path(row, 'config'), {}).get('sha256'),
            audit_path=paths.get(audit.get('location', {}).get('path'))))
        tasks[task.task_id] = task
    for i, row in rows.items():
        if row['kind'] in ('state', 'audit', 'unclassified') and i not in used:
            flag(row, '暂未关联到可辨认的独立任务')
    return list(tasks.values()), review
