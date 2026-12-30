"""供 Vue 页面调用的研究看板数据服务。"""

import json
import re
import shlex
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from threading import Lock, Thread

from .. import DEFAULT_DB
from .. import config
from ..baselines import baseline_data as read_baselines
from ..baselines import baseline_selection, extend_results
from ..comparison import export_custom, load_comparison, load_custom_view, merged_view, plan_coverage
from ..comparison_layout import comparison_view, plan_rules
from ..dispatch_store import control_data
from ..failures import failure_reviews, failure_rows
from ..models import STATUS_LABELS, Plan
from ..plan_store import change_links, create_plan, edit_plan, select_plans
from ..queue import edit_queue, list_queue
from ..result_view_store import metrics_digest, save_result_view, select_result_views
from ..review_store import select_reviews
from ..servers import SERVERS, remote_command, ssh_connection
from ..task_store import REPO, connect, contained, read_snapshot, select_tasks

WRAPPER = config.SSH_WRAPPER
""" 研究工作区里的 SSH 包装器入口。 """

REPO_SIZE_CACHE = {}
""" 按服务器缓存 du 结果；成功缓存 10 分钟，失败缓存 2 分钟，避免每次采样都跑 du。 """

CURVE_TAGS = ('train/loss', 'train/MAE', 'train/MAPE', 'train/RMSE', 'train/lr', 'val/loss', 'val/MAE', 'val/MAPE', 'val/RMSE', 'test/loss', 'test/MAE', 'test/MAPE', 'test/RMSE')
""" 训练曲线支持的 13 个标量白名单；不含去重假设（loss 与 MAE 是否同值取决于配置的损失函数），客户端不能扩展抓取范围。 """

CURVE_BEST_TARGETS = ('val/loss', 'val/MAE', 'val/MAPE', 'val/RMSE')
""" 允许按最小值判定最优轮次的验证指标；只有这四个误差类指标方向明确，其它目标指标（含 METRICS.BEST=max）只能报未知。 """

CURVE_PREFIXES = ('checkpoints/', 'logs/')
""" 允许读取曲线的仓库内目录前缀；执行目录来自运行记录，仍在此处再校验一次。 """

CURVE_BYTES = 8 * 1024 * 1024
""" 单次读取的 event 文件合计上限；200 轮实测约 123 KB，超过上限时退回无逐轮记录提示。 """

CURVE_POINTS = 2000
""" 单条曲线最多返回的点数；超过时按等步长抽稀，避免响应过大。 """

CURVE_CACHE = {}
""" 曲线抓取缓存：(server_id, run_id, output_dir) -> (单调时钟, 结果)；到期后重新读取。 """

CURVE_SCRIPT = '''
import glob
import json
import math
import os

root = __ROOT__
relative = __RELATIVE__
tags = __TAGS__
targets = __TARGETS__
limit = __LIMIT__
points = __POINTS__


def answer(payload):
    """把结果写成一行 JSON 后结束；错误也走同一通道，由看板转成可读提示。"""
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    raise SystemExit(0)


def unknown(reason):
    """最优轮次判定不了时只给原因，页面据此显示「未知」，不用猜出来的轮次顶替。"""
    return {'reason': reason}


def pick_best(full, train_last_epoch):
    """按最优权重文件名确定目标指标，再在完整序列上取最小的一轮；抽稀会漏掉中间点，所以比较必须在抽稀之前。"""
    found = sorted(glob.glob(os.path.join(base, '*_best_val_*.pt')))
    if len(found) != 1:
        return unknown('运行目录里有 ' + str(len(found)) + ' 个最优权重文件，不能确定按哪个指标选轮次' if found else '运行目录里没有最优权重文件，不能确定按哪个指标选轮次')
    name = os.path.splitext(os.path.basename(found[0]))[0]
    if '_best_' not in name:
        return unknown('最优权重文件名无法解析：' + name)
    tag = name.split('_best_', 1)[1].replace('_', '/', 1)
    if tag not in targets:
        return unknown('最优权重的目标指标是 ' + tag + '，不在可按最小值判定的范围内')
    if tag not in full:
        return unknown('事件文件里没有 ' + tag + ' 曲线')
    trains = [item for item in tags if item.startswith('train/') and item in full]
    if not trains:
        return unknown('事件文件里没有训练曲线，不能确认轮次与完整性')
    train_steps = [int(item.step) for item in full[trains[0]]]
    val_steps = [int(item.step) for item in full[tag]]
    if not train_steps or not val_steps:
        return unknown('训练或验证曲线没有数据点，不能判定最优轮次')
    if min(train_steps) != 1:
        return unknown('训练曲线自第 ' + str(min(train_steps)) + ' 轮开始，最优轮次可能不在本曲线内')
    if min(val_steps) != 1:
        return unknown('验证曲线自第 ' + str(min(val_steps)) + ' 次验证开始，无法换算回训练轮次')
    if len(set(val_steps)) != len(val_steps) or len(val_steps) != max(val_steps):
        return unknown('验证曲线的轮次不连续或有重复，无法换算回训练轮次')
    train_last = max(train_steps)
    interval = max(1, round(train_last / max(val_steps)))
    if train_last // interval != max(val_steps):
        return unknown('验证每 ' + str(interval) + ' 轮一次，与训练记录到的第 ' + str(train_last) + ' 轮对不上，无法换算回训练轮次')
    if isinstance(train_last_epoch, int) and train_last < train_last_epoch:
        return unknown('曲线只到第 ' + str(train_last) + ' 轮，运行记录登记的是 ' + str(train_last_epoch) + ' 轮')
    finite = [(int(item.step), float(item.value)) for item in full[tag] if math.isfinite(float(item.value))]
    if not finite:
        return unknown(tag + ' 曲线没有有效数值')
    step, value = min(finite, key=lambda pair: pair[1])
    return {'metric': tag, 'step': step, 'epoch': step * interval, 'value': round(value, 6), 'interval': interval, 'last_step': train_last}


base = os.path.realpath(os.path.join(root, relative))
if base != root and not base.startswith(root + os.sep):
    answer({'error': '执行目录越出仓库：' + relative})
if not os.path.isdir(base):
    answer({'source': 'none', 'reason': '执行目录已不存在：' + relative})
files = sorted(glob.glob(os.path.join(base, 'tensorboard', 'events.out.tfevents.*')))
if not files:
    answer({'source': 'none', 'reason': '该运行没有 tensorboard 事件文件'})
total = sum(os.path.getsize(path) for path in files)
if total > limit:
    answer({'source': 'none', 'reason': '事件文件合计 ' + str(total) + ' 字节，超过单次读取上限'})
try:
    from tensorboard.backend.event_processing.event_accumulator import EventAccumulator
    events = EventAccumulator(os.path.join(base, 'tensorboard'), size_guidance={'scalars': 0})
    events.Reload()
    available = events.Tags()['scalars']
except Exception as error:
    answer({'error': '读取 tensorboard 失败：' + str(error)})
series = {}
full = {}
missing = []
for tag in tags:
    if tag not in available:
        missing.append(tag)
        continue
    scalars = events.Scalars(tag)
    full[tag] = scalars
    stride = max(1, len(scalars) // points)
    picked = scalars[::stride]
    series[tag] = {'step': [int(item.step) for item in picked], 'value': [round(float(item.value), 6) for item in picked]}
if not series:
    answer({'source': 'none', 'reason': '事件文件里没有需要的曲线：' + ', '.join(tags)})
answer({'source': 'tensorboard', 'series': series, 'missing': missing, 'best': pick_best(full, __EPOCHS__), 'files': len(files), 'bytes': total, 'mtime': max(os.path.getmtime(path) for path in files)})
'''
""" 执行机侧的只读 curve 脚本：校验路径落在仓库内，再解析 tensorboard 标量并输出一行 JSON；best 由完整序列现算，不落库。 """


def run_curves(db, params):
    """按运行编号读取一次 tensorboard 曲线；只读、不写库，路径只取运行记录里的执行目录。

    阶段 0 只支持 tensorboard 源：没有事件文件时返回 source=none 及原因，由页面提示无逐轮记录，
    不报错。路径先按运行记录反查服务器，再校验前缀与仓库边界；远端脚本会再校验一次。
    best 由最优权重文件名定目标指标、在抽稀前的完整序列上取最小值现算；训练中的运行不传总轮次，
    由页面按「当前最优」展示，跑完的运行才要求曲线覆盖到登记轮次，否则只报未知。
    """
    run_id = (params.get('run_id') or [''])[0].strip()
    if not run_id:
        raise ValueError('需要 run_id')
    with read_snapshot(db) as con:
        row = con.execute('SELECT run_id,server_id,output_dir,status,epoch_budget FROM runs WHERE run_id=?', (run_id,)).fetchone()
    if row is None:
        raise ValueError('运行记录不存在：' + run_id)
    server = SERVERS.get(row['server_id'])
    if server is None:
        raise ValueError('运行记录的服务器未在连接配置中：' + str(row['server_id']))
    relative = (row['output_dir'] or '').strip().strip('/')
    if not relative:
        return dict(run_id=run_id, server_id=server.server_id, source='none', reason='该运行没有登记执行目录')
    if not relative.startswith(CURVE_PREFIXES):
        raise ValueError('执行目录不在允许读取的范围内：' + relative)
    contained(config.WORKSPACE, relative)
    now = time.monotonic()
    cached = CURVE_CACHE.get((server.server_id, run_id, relative))
    if cached and now - cached[0] < (60 if row['status'] == 'training_started' else 300):
        return dict(cached[1], cached=True)
    budget = row['epoch_budget'] if isinstance(row['epoch_budget'], int) and row['status'] != 'training_started' else None
    script = (CURVE_SCRIPT.replace('__ROOT__', ascii(server.repo_root))
              .replace('__RELATIVE__', ascii(relative))
              .replace('__TAGS__', ascii(list(CURVE_TAGS)))
              .replace('__TARGETS__', ascii(list(CURVE_BEST_TARGETS)))
              .replace('__EPOCHS__', repr(budget))
              .replace('__LIMIT__', str(CURVE_BYTES))
              .replace('__POINTS__', str(CURVE_POINTS)))
    result = remote_command(WRAPPER, server, shlex.quote(server.python_bin) + ' -', stdin=script, timeout=20)
    if result.returncode:
        raise ValueError(result.stderr.strip() or 'SSH 读取曲线失败')
    try:
        payload = json.loads(result.stdout)
    except ValueError as exc:
        raise ValueError('执行机返回的不是 JSON 曲线数据') from exc
    if not isinstance(payload, dict):
        raise ValueError('执行机返回的曲线数据格式不正确')
    if payload.get('error'):
        raise ValueError(payload['error'])
    value = dict(run_id=run_id, server_id=server.server_id, sampled_at=datetime.now(timezone.utc).isoformat(), **payload)
    if len(CURVE_CACHE) > 256:
        CURVE_CACHE.pop(min(CURVE_CACHE, key=lambda item: CURVE_CACHE[item][0]))
    CURVE_CACHE[(server.server_id, run_id, relative)] = (now, value)
    return dict(value, cached=False)


def plan_rules_preview(plan):
    """把计划的 comparison 规则整理成可读预览；解析失败时保留具体错误，供计划详情与结果页同一处展示。"""
    try:
        factors, seeds = plan_rules(plan)
    except ValueError as exc:
        return dict(factors=[], seeds=[], error=str(exc))
    items = []
    for title, field in factors.items():
        items.append(dict(title=title, field=None, values=[dict(task_id=key, value=value) for key, value in field.items()]) if isinstance(field, dict) else dict(title=title, field=field, values=[]))
    return dict(factors=items, seeds=list(seeds), error=None)


def board_data(db):
    """在同一快照读取计划、任务和指标，沿用 CLI 的队列位置，并附每计划对比覆盖数。"""
    with read_snapshot(db) as con:
        tasks = select_tasks(db, connection=con)
        plans = select_plans(db, connection=con)
        servers = [dict(row) for row in con.execute('SELECT * FROM servers ORDER BY server_id')]
        reviews = select_reviews(db, connection=con)
    coverage = {item['plan_id']: item for item in plan_coverage(tasks, plans)}
    for plan in plans:
        plan['coverage'] = coverage[plan['plan_id']]
        plan['comparison_rules'] = plan_rules_preview(plan)
    queue = sorted((t for t in tasks if t['queue_position'] is not None), key=lambda t: t['queue_position'])
    control = control_data(db)
    for task in tasks:
        task['execution_ready'] = task['task_id'] in control['specs']
        task['prepared_server_ids'] = list(control['specs'].get(task['task_id'], {}).get('targets', {}))
        task['controller_handoff'] = task['task_id'] in control['handoffs']
    failures = failure_rows(tasks, control['dispatches'], failure_reviews(db))
    views = select_result_views(db)
    by_run = {run['run_id']: run for task in tasks for run in task['runs']}
    for view in views:
        view['missing_runs'] = [run_id for run_id in view['run_ids'] if run_id not in by_run]
        changed = []
        for entry in view['provenance'].get('saved_runs') or []:
            current = by_run.get(entry['run_id'])
            if current is None:
                continue
            notes = []
            if entry.get('saved_status') and entry['saved_status'] != current.get('status'):
                notes.append('状态由 ' + entry['saved_status'] + ' 变为 ' + str(current.get('status')))
            if entry.get('metrics_sha256') is not None and metrics_digest(current.get('metrics')) != entry['metrics_sha256']:
                notes.append('指标已更新')
            if notes:
                changed.append(dict(run_id=entry['run_id'], reason='、'.join(notes)))
        view['changed_runs'] = changed
    return dict(tasks=tasks, plans=plans, queue=[t['task_id'] for t in queue], servers=servers, logins=server_logins(), server_rules=server_rules(), status_labels=STATUS_LABELS, dispatches=control['dispatches'], failures=failures, result_views=views, reviews=reviews)


def server_logins():
    """ 按共享配置拆分登录目标，供页面展示可直接粘贴的 SSH 命令。 """
    logins = {}
    for identity, server in SERVERS.items():
        try:
            destination, port = ssh_connection(server)
        except ValueError:
            continue
        user, _, host = destination.partition('@')
        logins[identity] = dict(user=user, host=host, port=port)
    return logins


def server_rules():
    """ 逐服给出调度与执行硬约束：预留空闲卡数和执行入口；数值来自本机连接配置，页面不再写死。 """
    return {identity: dict(reserved_idle_gpus=server.reserved_idle_gpus, python_bin=server.python_bin, repo_root=server.repo_root) for identity, server in SERVERS.items()}


def task_ids(data):
    values = data.get('task_ids')
    if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
        raise ValueError('任务编号须为字符串列表')
    return list(dict.fromkeys(values))


def save_plan(db, action, data):
    """计划和任务关联在同一事务内保存，版本校验避免覆盖另一窗口的修改。"""
    identity = data['plan_id']
    fields = {key: data[key] for key in ('title', 'status', 'body', 'started_at', 'include_in_comparison') if key in data}
    with connect(db, write=True) as con:
        if action == 'create':
            if not create_plan(con, Plan(plan_id=identity, original_body=fields['body'], **fields), task_ids(data)):
                raise ValueError('计划编号已存在')
            return
        current = con.execute('SELECT updated_at FROM plans WHERE plan_id=?', (identity,)).fetchone()
        if current is None or current[0] != data['updated_at']:
            raise ValueError('计划已变更或删除，请刷新后重试')
        if action == 'delete':
            con.execute('DELETE FROM plan_tasks WHERE plan_id=?', (identity,))
            con.execute('DELETE FROM plans WHERE plan_id=?', (identity,))
        elif action == 'update':
            edit_plan(con, identity, fields)
            linked = {row[0] for row in con.execute('SELECT task_id FROM plan_tasks WHERE plan_id=?', (identity,))}
            wanted = set(task_ids(data))
            change_links(con, identity, linked - wanted, remove=True)
            change_links(con, identity, wanted - linked)
        else:
            raise ValueError('未知计划操作')


def queue_change(db, data):
    options = {key: data[key] for key in ('before', 'allowed_server_ids', 'min_free_mib', 'gpu_ids') if key in data}
    return edit_queue(db, data['action'], task_ids(data), **options)


def plan_scope(params):
    """读取总表勾选的计划范围；未传或为空表示全部参与准确率对比的计划。"""
    values = [part for value in params.get('plans', []) for part in value.split(',') if part]
    return list(dict.fromkeys(values)) or ['0']


def model_scope(params):
    """读取页面勾选的实验模型；用逗号分隔可一次传多个，空列表表示不筛自有运行。"""
    return list(dict.fromkeys(part for key in ('models', 'model') for value in params.get(key, []) for part in value.split(',') if part))


def seed_scope(params):
    """读取页面勾选的 seed；默认空表示不筛，用于按计划看与自选运行共用的页头下拉。"""
    values = [part for key in ('seeds', 'seed') for value in params.get(key, []) for part in value.split(',') if part]
    try:
        return tuple(dict.fromkeys(int(value) for value in values))
    except ValueError:
        raise ValueError('seed 只支持整数')


def dataset_scope(params):
    """读取页面勾选的数据集列；用逗号分隔可一次传多个，与数据集下拉同时出现时取交集，空列表表示不按数据集筛列。"""
    scope = list(dict.fromkeys(part for value in params.get('datasets', []) for part in value.split(',') if part))
    picked = [part for value in params.get('dataset', []) for part in value.split(',') if part]
    if not scope:
        return picked
    return [name for name in scope if not picked or name in picked]


def custom_data(db, params):
    """读取自选运行，返回与按计划看同构的多数据集矩阵、逐运行明细与相对基准的差值；smerge=1 时跨执行机合并，icond=1 时无冲突地忽略 condition。"""
    runs = [part for value in params.get('runs', []) for part in value.split(',') if part]
    view = (params.get('custom_view') or ['value'])[0]
    if view not in ('delta', 'value'):
        raise ValueError('自选视图仅支持 delta 或 value')
    scope = (params.get('scope') or ['overall'])[0]
    return load_custom_view(db, runs=runs, base=(params.get('base') or [''])[0], scope=scope, view=view, baselines=custom_baselines(params), seeds=seed_scope(params), models=model_scope(params), datasets=dataset_scope(params), servers=params.get('server', []), merge_servers=merge_servers(params), ignore_condition=ignore_condition(params))


def merge_servers(params):
    """读取自选运行的服务器口径：smerge=1 表示跨执行机合并成一行，缺省按执行机分行。"""
    return (params.get('smerge') or ['0'])[0] in ('1', 'true', 'True')


def ignore_condition(params):
    """读取自选运行的 condition 口径：缺省按忽略处理，icond=0 才关闭。"""
    return (params.get('icond') or ['1'])[0] not in ('0', 'false', 'False')


def show_std(params):
    """读取自选运行的标准差开关：std=1 时页面、导出与成果视图都显示 ±样本标准差。"""
    return (params.get('std') or ['0'])[0] in ('1', 'true', 'True')


def custom_baselines(params):
    """读取自选运行勾选的文献基准集与模型；与按计划看一样只并入本次响应，不写库。"""
    key = (params.get('bset') or [''])[0]
    if not key:
        return None
    models = [part for value in params.get('bmodels', []) for part in value.split(',') if part]
    return key, list(dict.fromkeys(models))


def baseline_switch(params):
    """读取自选运行的基准开关：关闭时页面与导出都只给原值，缺省按启用处理以兼容旧链接与旧视图。"""
    return (params.get('baseline') or ['1'])[0] not in ('0', 'false', 'False', '')


def comparison_data(db, params):
    """复用 llm_tfp 的运行结果和 board 的计划布局，返回完整来源明细、逐计划覆盖数与待补项；mode=all 输出合并总表。

    勾选文献基准时只在本接口内合并只读结果，任务、运行、覆盖数与待补项都不随之变化。
    """
    mode = (params.get('mode') or ['plan'])[0]
    if mode not in ('plan', 'all', 'custom'):
        raise ValueError('对比模式仅支持 plan、all 或 custom')
    if mode == 'custom':
        return custom_data(db, params)
    ids = plan_scope(params) if mode == 'all' else params.get('plan', [])
    data = load_comparison(db, servers=params.get('server', []), datasets=dataset_scope(params), models=model_scope(params), seeds=seed_scope(params), horizon=int(params.get('horizon', [-1])[0]), plans=ids)
    extras = dict(scope=data['scope'], coverage=data['coverage'], pending=data['pending'])
    baseline_meta = None
    baseline = baseline_scope(params)
    if baseline:
        baseline_meta, baseline_results, baseline_sources = baseline_selection(*baseline, datasets=dataset_scope(params))
        if len(baseline_results):
            data['results'] = extend_results(data['results'], baseline_results)
            data['sources'] = [*data['sources'], *baseline_sources]
    if not data['sources']:
        return dict(columns=[], rows=[], skipped=data['skipped'], baseline=baseline_meta, **extras)
    if mode == 'all':
        matrix = merged_view(data)
    else:
        factors, seeds = plan_rules(data['plans'][0]) if data['plans'] else ({}, ())
        matrix = comparison_view(data['results'], data['sources'], factors, seeds)
    view, labels, sources, meta = matrix
    label_rows = json.loads(labels.to_json(orient='records'))
    values = json.loads(view.to_json(orient='values', double_precision=15))
    columns = [list(pair) for pair in view.columns]
    rows = []
    for label, line, refs, info in zip(label_rows, values, sources, meta):
        items = {dataset: [dict(source) for source in entries] for dataset, entries in refs.items()}
        origin = 'baseline' if any(source.get('origin') == 'baseline' for entries in items.values() for source in entries) else 'own'
        rows.append(dict(label=label, values=line, sources=items, origin=origin, mixed=bool(info.get('mixed')), n=info.get('n') or {}, note=''))
    return dict(columns=columns, rows=rows, skipped=data['skipped'], baseline=baseline_meta, **extras)


def baseline_scope(params):
    """读取页面勾选的基准集与模型；未选择基准集时返回 None，模型为空表示只取说明不并入表格。"""
    key = (params.get('baseline') or [''])[0]
    if not key:
        return None
    models = [part for value in params.get('baseline_models', []) for part in value.split(',') if part]
    return key, list(dict.fromkeys(models))


def baseline_set(params):
    """读取一个预设的文献基准集；未指定时默认 LargeST，非法键由基准模块报错。"""
    return read_baselines((params.get('set') or ['largest'])[0])


EXPORT_ARTIFACTS = {'plan': ('xlsx', False, 'comparison.xlsx'), 'merged': ('xlsx', True, 'comparison_merged.xlsx'), 'csv': ('csv', False, 'results.csv'), 'json': ('csv', False, 'sources.json'), 'latex': ('latex', False, 'comparison.tex')}
""" 页面导出菜单可下载的产物：导出格式、是否合并成一张总表、临时目录内的文件名。 """

EXPORT_TYPES = {'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'csv': 'text/csv; charset=utf-8', 'json': 'application/json; charset=utf-8', 'tex': 'text/x-tex; charset=utf-8', 'md': 'text/markdown; charset=utf-8'}
""" 导出文件的响应类型；网页按 Content-Disposition 保存为附件。 """


def markdown_sort(params):
    """读取页面当前的排序列与方向；都没传时返回 None，保持矩阵原有行顺序。"""
    values = params.get('sort_col') or []
    if not values:
        return None
    try:
        column = int(values[0])
    except ValueError as exc:
        raise ValueError('排序列必须是非负整数') from exc
    direction = (params.get('sort_dir') or ['asc'])[0]
    if column < 0 or direction not in ('asc', 'desc'):
        raise ValueError('排序列必须是非负整数，排序方向仅支持 asc 或 desc')
    return column, direction


def export_download(db, params):
    """按页面当前筛选在服务端生成一份对比产物，返回文件名、响应类型与字节；口径与页面矩阵共用同一份数据加载。"""
    from ..comparison import export_markdown, export_results
    view_id = (params.get('view_id') or [''])[0]
    if view_id and view_id not in {view['view_id'] for view in select_result_views(db)}:
        raise ValueError('成果视图不存在：' + view_id)
    def tagged(name):
        return 'view-' + view_id + '-' + name if view_id else name
    mode = (params.get('mode') or ['plan'])[0]
    if mode not in ('plan', 'all', 'custom'):
        raise ValueError('导出模式仅支持 plan、all 或 custom')
    fmt = (params.get('format') or ['merged'])[0]
    if mode == 'custom':
        kind = 'xlsx' if fmt in ('custom', 'plan', 'merged') else fmt
        if kind not in ('xlsx', 'csv', 'json', 'markdown', 'latex'):
            raise ValueError('自选运行导出支持 custom、csv、json、markdown 或 latex')
        runs = [part for value in params.get('runs', []) for part in value.split(',') if part]
        if not runs:
            raise ValueError('自选运行导出需要先选择运行')
        digits = (params.get('digits') or ['2'])[0]
        if digits not in ('0', '2'):
            raise ValueError('digits 仅支持 0 或 2')
        view = (params.get('custom_view') or ['value'])[0]
        if view not in ('delta', 'value'):
            raise ValueError('自选视图仅支持 delta 或 value')
        layout = 'runs' if (params.get('cview') or ['matrix'])[0] == 'runs' else 'matrix'
        scope = (params.get('scope') or ['overall'])[0]
        payload = export_custom(db, runs=runs, base=(params.get('base') or [''])[0], fmt=kind, view=view, digits=int(digits), baseline=baseline_switch(params), scope=scope, baselines=custom_baselines(params), layout=layout, seeds=seed_scope(params), models=model_scope(params), datasets=dataset_scope(params), servers=params.get('server', []), merge_servers=merge_servers(params), ignore_condition=ignore_condition(params), show_std=show_std(params))
        suffix = 'md' if kind == 'markdown' else 'tex' if kind == 'latex' else kind
        effective = view if baseline_switch(params) else 'value'
        return (tagged(f'custom-{len(runs)}-runs-{scope}-{layout}-{effective}.{suffix}'), EXPORT_TYPES[suffix], payload)
    if fmt not in EXPORT_ARTIFACTS and fmt != 'markdown':
        raise ValueError('导出格式仅支持：' + '、'.join([*EXPORT_ARTIFACTS, 'markdown']))
    plans = plan_scope(params) if mode == 'all' else [value for value in params.get('plan', []) if value]
    if not plans:
        raise ValueError('导出需要先在页面上选择计划')
    horizon = int(params.get('horizon', [-1])[0])
    scope = 'overall' if horizon == -1 else 'horizon-' + str(horizon)
    label = 'all-plans' if mode == 'all' else '-'.join(plans)
    label = re.sub(r'[^0-9A-Za-z._-]+', '_', label).strip('_') or 'plans'
    if fmt == 'markdown':
        digits = (params.get('digits') or ['0'])[0]
        if digits not in ('0', '2'):
            raise ValueError('digits 仅支持 0 或 2')
        text = export_markdown(db, mode=mode, servers=params.get('server', []), datasets=dataset_scope(params), models=model_scope(params), seeds=seed_scope(params), horizon=horizon, plans=plans, baselines=baseline_scope(params), sort=markdown_sort(params), digits=int(digits))
        return (tagged(f'markdown-{label}-{scope}.md'), EXPORT_TYPES['md'], text.encode('utf-8'))
    kind, single_sheet, name = EXPORT_ARTIFACTS[fmt]
    extras = ['json'] if fmt == 'json' else []
    with tempfile.TemporaryDirectory(prefix='board-export-') as folder:
        report = Path(folder) / 'report'
        export_results(db, report, kind, servers=params.get('server', []), datasets=dataset_scope(params), models=model_scope(params), seeds=seed_scope(params), horizon=horizon, plans=plans, single_sheet=single_sheet, extras=extras, baselines=baseline_scope(params))
        payload = (report / name).read_bytes()
    suffix = Path(name).suffix
    return (tagged(f'{fmt}-{label}-{scope}{suffix}'), EXPORT_TYPES[suffix[1:]], payload)


def repo_size(server):
    """ 统计仓库占用（du）；成功缓存 10 分钟，失败缓存 2 分钟并复用上次数值。 """
    now = datetime.now(timezone.utc)
    cached = REPO_SIZE_CACHE.get(server.server_id)
    fresh = cached and (now - cached['at']).total_seconds() < (600 if cached['ok'] else 120)
    if fresh:
        return {'bytes': cached['bytes'], 'measured_at': cached['measured_at'], 'error': cached['error'], 'cached': True}
    try:
        result = remote_command(WRAPPER, server, 'du -s -B1 ' + shlex.quote(server.repo_root), timeout=15)
        if result.returncode:
            raise ValueError(result.stderr.strip() or '无法统计仓库占用')
        entry = {'bytes': int(result.stdout.split()[0]), 'measured_at': now.isoformat(), 'error': None, 'ok': True, 'at': now}
    except Exception as exc:
        entry = {'bytes': cached['bytes'] if cached else None, 'measured_at': cached['measured_at'] if cached else None, 'error': str(exc), 'ok': False, 'at': now}
    REPO_SIZE_CACHE[server.server_id] = entry
    return {'bytes': entry['bytes'], 'measured_at': entry['measured_at'], 'error': entry['error'], 'cached': entry['ok']}


def live_server(db, identity):
    """通过已有 SSH 包装器读取现场；只在能唯一确定运行时关联，多候选或多次运行标记归属待核对。"""
    server = SERVERS[identity]
    directory = Path(__file__).parent
    script = (directory.parent / 'queue_probe.py').read_text(encoding='utf-8') + '\n' + (directory / 'live_probe.py').read_text(encoding='utf-8')
    script += '\nprint(json.dumps(live_snapshot(' + ascii(server.repo_root) + ')))\n'
    result = remote_command(WRAPPER, server, 'python3 -', stdin=script, timeout=45)
    if result.returncode:
        raise ValueError(result.stderr.strip() or 'SSH 采样失败')
    live = json.loads(result.stdout)
    with read_snapshot(db) as con:
        runs = [dict(row) for row in con.execute('SELECT run_id,task_id,log_path FROM runs WHERE server_id=? AND log_path IS NOT NULL', (identity,))]
        task_runs = {}
        for row in con.execute('SELECT run_id,task_id FROM runs WHERE server_id=?', (identity,)):
            task_runs.setdefault(row['task_id'], []).append(row['run_id'])
        tasks = [dict(row) for row in con.execute('SELECT task_id,name,source_path FROM tasks WHERE source_path IS NOT NULL AND (server_id=? OR task_id IN (SELECT task_id FROM runs WHERE server_id=?))', (identity, identity))]
        dispatches = {row['token']: dict(row) for row in con.execute('SELECT token,task_id FROM dispatches WHERE server_id=?', (identity,))} if con.execute("SELECT 1 FROM sqlite_master WHERE name='dispatches'").fetchone() else {}
    by_log = {}
    for row in runs:
        by_log.setdefault(row['log_path'], []).append(row)
    by_task = {row['task_id']: row for row in tasks}

    def directory_tasks(proc):
        """同一清单目录下的候选任务，用于日志未精确命中时的等价证据。"""
        log = PurePosixPath(proc['log_path'])
        return [row for row in tasks if PurePosixPath(row['source_path']).name == 'manifest.json' and PurePosixPath(row['source_path']).parent == log.parent]

    def associate(proc):
        """返回 (可关联字段, 待核对原因)；只有唯一运行或唯一任务且该任务只有一次运行才成立。"""
        matches = by_log.get(proc.get('log_path'), [])
        if len(matches) == 1:
            task_id = matches[0]['task_id']
            return {'run_id': matches[0]['run_id'], 'task_id': task_id, 'name': by_task.get(task_id, {}).get('name')}, ''
        if matches:
            return None, '同一条日志对应多条运行'
        log = PurePosixPath(proc.get('log_path') or '')
        if log.parent.parent == PurePosixPath('logs/board_worker'):
            dispatch = dispatches.get(log.parent.name)
            if dispatch and dispatch['task_id'] in by_task:
                return dict(task_id=dispatch['task_id'], run_id='run-' + dispatch['token'], name=by_task[dispatch['task_id']]['name']), ''
        if not (proc.get('training') and proc.get('log_path')):
            return None, ''
        found = directory_tasks(proc)
        if not found:
            return None, ''
        named = [row for row in found if row['name'] == PurePosixPath(proc['log_path']).stem]
        pool = named or found
        if len(pool) > 1:
            return None, '同目录存在多条候选任务'
        task = pool[0]
        fields = {'task_id': task['task_id'], 'name': task['name']}
        identities = task_runs.get(task['task_id'], [])
        if not identities:
            return dict(fields, run_id=None), ''
        if len(identities) > 1:
            return None, '同目录任务已有多次运行'
        return dict(fields, run_id=identities[0]), ''

    for proc in live['processes']:
        fields, reason = associate(proc)
        if fields:
            proc.update(fields)
        elif reason:
            proc['ambiguous'] = reason
            if proc.get('training') and proc.get('log_path'):
                # 仍保留任务名便于辨认，但不给 run_id，避免沿用该任务旧运行的轮次与指标。
                named = [row for row in directory_tasks(proc) if row['name'] == PurePosixPath(proc['log_path']).stem]
                if len(named) == 1:
                    proc['name'] = named[0]['name']
    live['repo_size'] = repo_size(server)
    return live


class Sync:
    """共用一次双服扫描，保存分服回执及采集原件。"""

    def __init__(self, db):
        self.db = db
        self.lock = Lock()
        self.state = {'running': False, 'servers': {}}

    def status(self):
        with self.lock:
            return dict(self.state, servers=dict(self.state['servers']))

    def start(self):
        with self.lock:
            if self.state['running']:
                return
            self.state = {'running': True, 'servers': {}}
        Thread(target=self._run, daemon=True).start()

    def _collect(self, identity):
        from ..scan.remote import bundle, scan_server
        from ..scan.importer import import_tasks
        root = config.LOGS_DIR / 'research_board/scans'
        report = scan_server(WRAPPER, SERVERS[identity], bundle())
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        path = root / f'{identity}-{stamp}.json'
        with path.open('x', encoding='utf-8') as out:
            json.dump(report, out, ensure_ascii=False, allow_nan=False)
        preview = import_tasks(self.db, [report], preview=True)[0]
        receipt = import_tasks(self.db, [report])[0]
        return dict(sampled_at=report['finished_at'], tasks=receipt.get('extracted_tasks', preview.get('extracted_tasks')), runs=receipt.get('extracted_runs', preview.get('extracted_runs')), review=receipt.get('review_count', len(receipt.get('review', preview.get('review', [])))), path=str(path), skipped=receipt.get('skipped'))

    def _run(self):
        try:
            with ThreadPoolExecutor(max_workers=len(SERVERS)) as pool:
                jobs = {identity: pool.submit(self._collect, identity) for identity in SERVERS}
                for identity, job in jobs.items():
                    try:
                        result = job.result()
                    except Exception as exc:
                        result = {'error': str(exc)}
                    with self.lock:
                        self.state['servers'][identity] = result
        finally:
            with self.lock:
                self.state['running'] = False
