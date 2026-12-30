"""整理离线实验结果，保留运行来源并导出对比表。"""

import json
import math
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from copy import copy
from hashlib import sha256
from pathlib import Path

from . import config
from .baselines import baseline_selection, extend_results, ordered_datasets


DEFAULT_EXPORTS = config.EXPORTS_DIR
""" 默认对比产物目录；位于本机数据目录，不纳入 Git。 """


def _library():
    """只在使用结果库时加载依赖，普通看板查询保持原有环境要求。"""
    try:
        from llm_tfp import EvaluateResult, Result, Results, pdDataFrame2excel
    except ImportError as exc:
        raise ValueError(
            '实验结果对比所需的结果库或其依赖未安装；请在当前 Python 环境运行 '
            'python -m pip install -e "../llm_tfp[excel]"'
        ) from exc
    return EvaluateResult, Result, Results, pdDataFrame2excel


def metric_scope(horizon):
    """把 horizon 解析为指标分组名；-1 表示 overall，正整数表示单个预测步。"""
    if type(horizon) is not int or (horizon != -1 and horizon <= 0):
        raise ValueError('horizon 必须为 -1（overall）或正整数')
    return 'overall' if horizon == -1 else f'horizon_{horizon}'


def admission(task, run, scope):
    """判定一次运行能否进入对比，返回指标三元组或跳过项；网页覆盖数与 CLI 导出共用这一处口径。"""
    if run.get('status') == 'failed' or (run.get('audit_meta') or {}).get('passed') is False:
        return None, dict(category='failed_run', reason='运行或自动审核失败，原始指标仅用于排查')
    if (run.get('audit_meta') or {}).get('automatic_review') and (run.get('audit_meta') or {}).get('passed') is not True:
        return None, dict(category='incomplete_run', reason='运行尚未完成自动审核')
    if not task.get('dataset') or not task.get('model'):
        return None, dict(category='missing_metadata', reason='缺少数据集或模型名称')
    group = (run.get('metrics') or {}).get(scope)
    if not isinstance(group, dict):
        return None, dict(category='missing_metrics', reason=f'没有 {scope} 指标')
    values = [group.get(name) for name in ('MAE', 'MAPE', 'RMSE')]
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        return None, dict(category='missing_metrics', reason=f'{scope} 的 MAE/MAPE/RMSE 不完整或不是有限数值')
    mae, mape, rmse = values
    mape *= 100
    if not math.isfinite(mape):
        return None, dict(category='missing_metrics', reason='MAPE 转为百分数后溢出')
    return (mae, mape, rmse), None


def build_results(tasks, *, servers=(), horizon=-1):
    """返回 Results、逐行来源和跳过原因；MAPE 比例转百分数且不聚合多次运行。"""
    scope = metric_scope(horizon)
    EvaluateResult, Result, Results, _ = _library()
    results, sources, skipped = Results(), [], []
    seen_runs = {}
    for task in tasks:
        runs = [run for run in task['runs'] if not servers or run['server_id'] in servers]
        if not runs:
            skipped.append({'task_id': task['task_id'], 'category': 'no_runs', 'reason': '没有匹配的运行'})
        for run in runs:
            identity = {'task_id': task['task_id'], 'run_id': run['run_id'], 'server_id': run['server_id']}
            values, problem = admission(task, run, scope)
            if problem:
                skipped.append(dict(identity, status=run.get('status'), **problem))
                continue
            mae, mape, rmse = values
            source = dict(identity, scope=scope, name=task.get('name'), model=task['model'], dataset=task['dataset'], seed=task.get('seed'), condition=task.get('condition'), run_tag=run.get('run_tag'), resumed_from=run.get('resumed_from'), status=run.get('status'), result_path=run.get('result_path'), audit_path=run.get('audit_path'), config_path=run.get('config_path'), input_len=run.get('input_len'), output_len=run.get('output_len'), updated_at=run.get('updated_at'))
            # SQLite 当前没有划分比例；未知窗口用 -1，绝不借用库的 12 步默认值。
            source['split'] = None
            signature = (source, mae, mape, rmse)
            if run['run_id'] in seen_runs:
                if seen_runs[run['run_id']] != signature:
                    raise ValueError('同一 run_id 的来源或指标冲突：' + run['run_id'])
                continue
            seen_runs[run['run_id']] = signature
            label = ' | '.join(str(value) for value in (
                task['model'], task.get('condition') or task.get('name') or '未命名',
                f"seed={task.get('seed')}", run['server_id'], run['run_id']))
            window = lambda key: run[key] if type(run.get(key)) is int and run[key] > 0 else -1
            results.append(Result(
                model=label, dataset=task['dataset'], evaluateResult=EvaluateResult(mae, mape, rmse),
                split='', inLen=window('input_len'), outLen=window('output_len'), horizon=horizon,
                tags='BasicTS,board', source=json.dumps(source, ensure_ascii=False, sort_keys=True),
            ))
            sources.append(dict(source, display_name=label))
    return results, sources, skipped


def plan_coverage(tasks, plans, *, servers=(), horizon=-1):
    """分别统计计划的指标覆盖与其中已有通过审计运行的任务数。"""
    scope = metric_scope(horizon)
    by_task = {task['task_id']: task for task in tasks}
    coverage = []
    for plan in plans:
        linked = [by_task[task_id] for task_id in plan.get('task_ids', ()) if task_id in by_task]
        covered, audited = 0, 0
        for task in linked:
            runs = [run for run in task['runs'] if not servers or run['server_id'] in servers]
            admitted = [run for run in runs if admission(task, run, scope)[1] is None]
            if admitted:
                covered += 1
            if any(run.get('status') in ('audit_passed', 'completed') and (run.get('audit_meta') or {}).get('passed') is True for run in admitted):
                audited += 1
        coverage.append(dict(plan_id=plan['plan_id'], tasks=len(linked), covered=covered, audited=audited))
    return coverage


def pending_items(sources, skipped):
    """合并被排除的运行与进入对比但输出归属待核对的运行；核验记录已停用，不再计入待补项。"""
    pending = [dict(item) for item in skipped]
    for source in sources:
        if source.get('status') == 'output_ambiguous':
            identity = dict(task_id=source['task_id'], run_id=source['run_id'], server_id=source['server_id'], status=source.get('status'))
            pending.append(dict(identity, category='output_ambiguous', reason='输出归属待核对，指标未经人工确认归属'))
    return pending


def _load_tasks(db, *, root=None, servers=(), datasets=(), seeds=(), models=(), plans=(), default_by_plan=False):
    """按计划关联与已有筛选取交集，保留请求计划的顺序并核对编号；0 表示全部计划。"""
    from .task_store import is_legacy, select_tasks
    from .plan_store import select_plans
    if is_legacy(db):
        raise ValueError('实验结果对比需要任务库；请先将旧扫描库迁移为任务库')
    selected = []
    available = {plan['plan_id']: plan for plan in select_plans(db)}
    enabled = {key: plan for key, plan in available.items() if plan.get('include_in_comparison', True)}
    if default_by_plan and available and not plans:
        plans = ('0',)
    if plans:
        identities = []
        for identity in dict.fromkeys(plans):
            if identity == '0':
                # 0 是当前库的全部计划别名，按库中顺序就地展开，显式编号仍排前面。
                identities.extend(available)
            else:
                identities.append(identity)
        for identity in dict.fromkeys(identities):
            if identity not in available:
                raise ValueError('计划不存在：' + identity)
            if identity in enabled:
                selected.append(enabled[identity])
        if not selected:
            raise ValueError('所选计划均未参与准确率对比')
    tasks = select_tasks(db, servers, datasets, seeds, models, **({} if root is None else {'root': root}))
    if selected:
        identities = {identity for plan in selected for identity in plan['task_ids']}
        tasks = [task for task in tasks if task['task_id'] in identities]
    else:
        excluded = {task_id for key in available.keys() - enabled.keys() for task_id in available[key]['task_ids']}
        excluded.difference_update(task_id for plan in enabled.values() for task_id in plan['task_ids'])
        tasks = [task for task in tasks if task['task_id'] not in excluded]
    return tasks, selected


def load_comparison(db, *, root=None, servers=(), datasets=(), seeds=(), models=(), horizon=-1, plans=(), default_by_plan=False):
    """一次读取任务与计划，返回结果、来源、跳过项、每计划覆盖数和待补项；网页与 CLI 共用同一快照。"""
    data = dict(scope=metric_scope(horizon))
    tasks, data['plans'] = _load_tasks(db, root=root, servers=servers, datasets=datasets, seeds=seeds, models=models, plans=plans, default_by_plan=default_by_plan)
    data['tasks'] = tasks
    data['results'], data['sources'], data['skipped'] = build_results(tasks, servers=servers, horizon=horizon)
    data['coverage'] = plan_coverage(tasks, data['plans'], servers=servers, horizon=horizon)
    data['pending'] = pending_items(data['sources'], data['skipped'])
    return data


def load_results(db, *, root=None, servers=(), datasets=(), seeds=(), models=(), horizon=-1, plans=()):
    """从任务库只读加载计划关联的结果对象，多个计划按任务并集取数。"""
    data = load_comparison(db, root=root, servers=servers, datasets=datasets, seeds=seeds, models=models, horizon=horizon, plans=plans)
    return data['results'], data['sources'], data['skipped']


CUSTOM_METRICS = ('MAE', 'MAPE', 'RMSE')
""" 自选运行并排展示的指标顺序；MAPE 与差值分别按百分数和百分点理解。 """


PAIR_FIELDS = (('dataset', '数据集'), ('server_id', '执行机'), ('input_len', '输入长度'), ('output_len', '输出长度'), ('seed', 'seed'), ('epoch_budget', '训练预算'))
""" 自选差值的配对判据与中文名；顺序决定提示里先报哪一项。 """


def _pair_problem(row, base):
    """返回第一处不合格的配对判据：kind 区分元数据缺失与口径不同，reason 供页面与导出直接展示。"""
    for key, label in PAIR_FIELDS:
        candidate, reference = row.get(key), base.get(key)
        valid = lambda value: type(value) is int and value >= (0 if key == 'seed' else 1) if key in ('input_len', 'output_len', 'seed', 'epoch_budget') else isinstance(value, str) and bool(value.strip())
        if not valid(candidate) or not valid(reference):
            return dict(kind='unknown', field=key, label=label, candidate=candidate, reference=reference, reason=f'{label} 未知，无法确认配对（候选 {candidate}，基准 {reference}）')
        if candidate != reference:
            return dict(kind='mismatch', field=key, label=label, candidate=candidate, reference=reference, reason=f'{label} 不一致：候选 {candidate}，基准 {reference}')
    return None


def custom_comparison(tasks, *, runs=(), base=None):
    """按运行编号整理自选对比：基础条件已知且一致时计算候选减基准的差值。"""
    index = {}
    for task in tasks:
        for run in task['runs']:
            index[run['run_id']] = (task, run)
    ids = list(dict.fromkeys(value for value in runs if value))
    if not ids:
        raise ValueError('请先选择要对比的运行')
    missing = [dict(run_id=value, reason='运行不在任务库') for value in ids if value not in index]
    present = [value for value in ids if value in index]
    if not present:
        raise ValueError('所选运行都不在任务库：' + '、'.join(ids))
    base = base or present[0]
    if base not in present:
        raise ValueError('基准运行不在自选集合中：' + base)
    keys = set()
    for run_id in present:
        keys.update(index[run_id][1].get('metrics') or {})
    scopes = (['overall'] if 'overall' in keys else []) + [f'horizon_{number}' for number in sorted(int(key[8:]) for key in keys if re.fullmatch(r'horizon_\d+', str(key)))]
    rows = []
    for run_id in present:
        task, run = index[run_id]
        values, reasons = {}, {}
        for scope in scopes:
            pair, problem = admission(task, run, scope)
            values[scope] = None if problem else dict(zip(CUSTOM_METRICS, pair))
            if problem:
                reasons[scope] = problem['reason']
        rows.append(dict(run_id=run_id, task_id=task['task_id'], name=task.get('name'), model=task.get('model'), dataset=task.get('dataset'), condition=task.get('condition'), seed=task.get('seed'), server_id=run.get('server_id'), status=run.get('status'), input_len=run.get('input_len'), output_len=run.get('output_len'), epoch_budget=run.get('epoch_budget'), run_tag=run.get('run_tag'), resumed_from=run.get('resumed_from'), result_path=run.get('result_path'), audit_path=run.get('audit_path'), config_path=run.get('config_path'), started_at=run.get('started_at'), updated_at=run.get('updated_at'), values=values, reasons=reasons, baseline=run_id == base, paired=None, pair_reason=None, duplicate_seed=False, deltas={}))
    base_row = next(row for row in rows if row['baseline'])
    base_values = base_row['values']
    for row in rows:
        problem = _pair_problem(row, base_row)
        row['pair_reason'] = problem['reason'] if problem else None
        row['pair_kind'] = problem['kind'] if problem else None
        row['pair_field'] = problem['field'] if problem else None
        row['pair_label'] = problem['label'] if problem else None
        row['paired'] = problem is None
    for row in rows:
        row['duplicate_seed'] = not row['baseline'] and row['paired'] and sum(other['paired'] and not other['baseline'] and other['seed'] == row['seed'] for other in rows) > 1
        for scope in scopes:
            if row['baseline'] or not row['paired']:
                row['deltas'][scope] = None
            elif row['values'].get(scope) and base_values.get(scope):
                row['deltas'][scope] = {metric: row['values'][scope][metric] - base_values[scope][metric] for metric in CUSTOM_METRICS}
            else:
                row['deltas'][scope] = None
    return dict(mode='custom', base=base, runs=rows, scopes=scopes, metrics=list(CUSTOM_METRICS), mape_unit='percent', missing=missing, note='MAPE 与 MAPE 差值分别按百分数和百分点展示；仅在数据集、实际执行机、输入输出长度、seed 和训练预算已知且一致时计算差值，否则只列原值并提示原因。不合格分两类：判据取值未知属元数据不足，需补登记；判据取值不同属口径不同，多见于跨数据集或逐 seed 并排。基础条件一致不代表训练配置或单因素条件已核验。')


def load_custom(db, *, runs=(), base=None):
    """只读任务库取自选运行；页面与自选导出共用这一处口径。"""
    from .task_store import is_legacy, select_tasks
    if is_legacy(db):
        raise ValueError('实验结果对比需要任务库；请先将旧扫描库迁移为任务库')
    return custom_comparison(select_tasks(db), runs=runs, base=base)


CUSTOM_DEFAULT_CONDITION = '原始模型'
""" 运行没登记条件、所属计划也没声明规则时的兜底条件文案。 """


def _plan_condition(plans, task_id):
    """按所属计划的 comparison 规则找回任务的条件文本；只看任务到取值的映射。

    规则写错的计划在下拉预览里已单独报错，这里只用于展示兜底，按跳过处理，避免一处笔误拖垮整张表。
    """
    from .comparison_layout import plan_rules
    for plan in plans:
        try:
            factors, _ = plan_rules(plan)
        except ValueError:
            continue
        values = [str(field[task_id]) for field in factors.values() if isinstance(field, dict) and field.get(task_id) not in (None, '')]
        if values:
            return ' · '.join(values)
    return ''


def custom_condition(row, plans=()):
    """条件兜底：运行登记的条件 → 所属计划的 comparison 规则 → 原始模型；同时给出是否真有标注。"""
    text = (row.get('condition') or '').strip()
    if text:
        return text, True
    text = _plan_condition(plans, row.get('task_id'))
    if text:
        return text, True
    return CUSTOM_DEFAULT_CONDITION, False


class _Metrics:
    """三项指标的只读载体，供透视层按 mae/mape/rmse 读取。"""

    __slots__ = ('mae', 'mape', 'rmse')

    def __init__(self, pair):
        self.mae, self.mape, self.rmse = pair['MAE'], pair['MAPE'], pair['RMSE']


class _Score:
    """自选透视的结果占位；与结果库的记录同形，只是不额外依赖结果库。"""

    __slots__ = ('evaluateResult',)

    def __init__(self, pair):
        self.evaluateResult = _Metrics(pair)


def custom_matrix(data, *, plans=(), scope='overall', view='value', baselines=None, merge_servers=False, ignore_condition=False):
    """自选运行的多数据集透视：行是模型 × 条件，列按数据集并排 MAE/MAPE/RMSE。

    与按计划看共用 `comparison_view`，只把运行集合换成手挑结果；差值视图只保留与基准可配对的候选，
    未配对、缺指标或缺数据集的运行记入 skipped，由页面提示。merge_servers 控制跨执行机合并，
    ignore_condition 为真时同一模型的不同 condition 在无冲突时并入一行（有冲突的模型仍逐 condition 分行并记录原因），
    每行另给参与聚合的 seed 列表、来源机器、合并的 condition 列表与逐格样本标准差，供悬停说明与标准差显示。
    """
    from .comparison_layout import comparison_view
    baseline_results, baseline_sources = baselines or ([], [])
    results, sources, skipped = [], [], []
    for row in data['runs']:
        condition, annotated = custom_condition(row, plans)
        record = dict(run_id=row['run_id'], task_id=row['task_id'], name=row.get('name'), model=row.get('model'), dataset=row.get('dataset'), condition=condition, condition_annotated=annotated, seed=row.get('seed'), server_id=row.get('server_id'), status=row.get('status'), input_len=row.get('input_len'), output_len=row.get('output_len'), epoch_budget=row.get('epoch_budget'), scope=scope, origin='own', baseline=bool(row.get('baseline')), result_path=row.get('result_path'), audit_path=row.get('audit_path'), updated_at=row.get('updated_at'))
        if view == 'delta':
            pair = None if row.get('baseline') else row['deltas'].get(scope)
            reason = row.get('pair_reason') or ('基准运行不作差' if row.get('baseline') else '没有 ' + scope + ' 的差值')
        else:
            pair = row['values'].get(scope)
            reason = row['reasons'].get(scope) or ('没有 ' + scope + ' 指标')
        if not row.get('dataset'):
            skipped.append(dict(run_id=row['run_id'], task_id=row['task_id'], reason='缺少数据集名称'))
            continue
        if not pair:
            skipped.append(dict(run_id=row['run_id'], task_id=row['task_id'], reason=reason))
            continue
        results.append(_Score(pair))
        sources.append(record)
    # 文献基准只并入本次响应的矩阵，不写库；结果库的记录直接沿用。
    results.extend(baseline_results)
    sources.extend(dict(source) for source in baseline_sources)
    if not results:
        return dict(columns=[], rows=[], skipped=skipped)
    view_frame, labels, refs, meta = comparison_view(results, sources, {}, (), merge_duplicates=True, merge_servers=merge_servers, ignore_condition=ignore_condition)
    label_rows = json.loads(labels.to_json(orient='records'))
    # 不展示 Condition 列时，文献基准模型名补「年份 会议」，字段取自基准数据，缺失就只留模型名。
    show_condition = 'Condition' in labels.columns
    values = json.loads(view_frame.to_json(orient='values', double_precision=15))
    columns = [list(pair) for pair in view_frame.columns]
    rows = []
    for label, line, cells, info in zip(label_rows, values, refs, meta):
        if not show_condition and info['origin'] == 'baseline':
            entries = [entry for dataset_entries in cells.values() for entry in dataset_entries]
            source = next((entry for entry in entries if entry.get('origin') == 'baseline'), entries[0] if entries else {})
            suffix = ' '.join(str(value) for value in (source.get('year'), source.get('venue')) if value)
            if suffix:
                label = dict(label, Model=f"{label['Model']}（{suffix}）")
        # 条件既没写进运行也没在计划里声明时，行尾标出「条件未标注」，提醒回到任务或计划补登记。
        annotated = all(source.get('condition_annotated', True) for entries in cells.values() for source in entries)
        sd = info.get('sd') or {}
        note = '；'.join(value for value in (info.get('note'), '' if annotated else '条件未标注') if value)
        rows.append(dict(label=label, values=line, sources={dataset: [dict(source) for source in entries] for dataset, entries in cells.items()}, origin=info['origin'], mixed=bool(info['mixed']), n=info.get('n') or {}, seeds=info.get('seeds') or {}, servers=info.get('servers') or [], conditions=info.get('conditions') or [], sd=[(sd.get(dataset) or {}).get(metric) for dataset, metric in columns], note=note))
    return dict(columns=columns, rows=rows, skipped=skipped)


def load_custom_view(db, *, runs=(), base=None, scope='overall', view='value', baselines=None, seeds=(), models=(), datasets=(), servers=(), merge_servers=False, ignore_condition=False):
    """一次读取自选运行并生成与按计划看同构的透视；页面、下载与 JSON 导出共用这一份快照。"""
    from .plan_store import select_plans
    from .task_store import is_legacy, select_tasks
    if is_legacy(db):
        raise ValueError('实验结果对比需要任务库；请先将旧扫描库迁移为任务库')
    data = custom_comparison(select_tasks(db), runs=runs, base=base)
    # 页头的 seed、实验模型、数据集与服务器筛选只收窄参与透视的运行，基准与差值仍按整份选择计算。
    if seeds or models or datasets or servers:
        kept = [row for row in data['runs'] if (not seeds or row.get('seed') in seeds) and (not models or row.get('model') in models) and (not datasets or row.get('dataset') in datasets) and (not servers or row.get('server_id') in servers)]
        scopes = [name for name in data['scopes'] if any(name in row['values'] for row in kept)]
        data = dict(data, runs=kept, scopes=scopes)
    # 保存的视图可能带着已不在本次集合里的预测步：退回 Overall 或第一个可用步，响应里回传真正生效的一步。
    effective = scope if scope in data['scopes'] else ('overall' if 'overall' in data['scopes'] else (data['scopes'][0] if data['scopes'] else 'overall'))
    meta, baseline_rows, baseline_sources = (None, [], [])
    if baselines:
        meta, baseline_records, baseline_sources = baseline_selection(*baselines, datasets=datasets)
        baseline_rows = baseline_records.results if effective == 'overall' else []
        if effective != 'overall':
            baseline_sources = []
    matrix = custom_matrix(data, plans=select_plans(db), scope=effective, view=view, baselines=(baseline_rows, baseline_sources), merge_servers=merge_servers, ignore_condition=ignore_condition)
    return dict(mode='custom', scope=effective, view=view, base=data['base'], scopes=data['scopes'], metrics=list(CUSTOM_METRICS), mape_unit='percent', missing=data['missing'], runs=data['runs'], note=data['note'], baseline=meta, columns=matrix['columns'], rows=matrix['rows'], skipped=matrix['skipped'])


def _custom_workbook(data, *, digits=2, show_pairing=True, show_std=False):
    """自选运行工作簿：首张合并页与页面同构，另附逐运行证据页与差值页；证据页保留机器、seed 与开始时间。"""
    from io import BytesIO
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise ValueError('自选运行导出需要 openpyxl；请安装 "../llm_tfp[excel]"') from exc
    base_fields = [('run_id', 'run_id'), ('task_id', 'task_id'), ('dataset', 'dataset'), ('model', 'model'), ('condition', 'condition'), ('seed', 'seed'), ('server_id', 'server_id'), ('started_at', 'started_at'), ('input_len', 'input_len'), ('output_len', 'output_len'), ('epoch_budget', 'epoch_budget'), ('role', 'role')]
    fields = [key for key, _ in base_fields if show_pairing or key != 'role']
    workbook = Workbook()
    workbook.remove(workbook.active)
    _custom_matrix_sheet(workbook, data, digits=digits, show_std=show_std)
    values = workbook.create_sheet('values')
    values.append(fields + [f'{scope}-{metric}' for scope in data['scopes'] for metric in data['metrics']])
    for row in data['runs']:
        record = dict(row, role='基准' if row['baseline'] else '候选')
        values.append([record.get(key) for key in fields] + [(row['values'].get(scope) or {}).get(metric) for scope in data['scopes'] for metric in data['metrics']])
    if show_pairing:
        deltas = workbook.create_sheet('deltas')
        deltas.append(['run_id', 'seed', 'paired', 'pair_reason'] + [f'{scope}-Δ{metric}' for scope in data['scopes'] for metric in data['metrics']])
        for row in data['runs']:
            if row['baseline']:
                continue
            deltas.append([row['run_id'], row['seed'], '是' if row['paired'] else '否', row['pair_reason'] or ''] + [(row['deltas'].get(scope) or {}).get(metric) for scope in data['scopes'] for metric in data['metrics']])
        deltas.column_dimensions['A'].width = 40
        deltas.column_dimensions['D'].width = 46
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def _custom_matrix_sheet(workbook, data, *, digits=2, show_std=False):
    """合并页：顶层按数据集分组合并表头，第二行写指标名，标签列与页面同序；显示标准差时单元格两行。"""
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    sheet = workbook.create_sheet('merged')
    labels = list(data['rows'][0]['label']) if data['rows'] else []
    columns = [tuple(pair) for pair in data['columns']]
    for position, name in enumerate(labels, start=1):
        sheet.cell(1, position, name)
        sheet.merge_cells(start_row=1, end_row=2, start_column=position, end_column=position)
        sheet.cell(1, position).alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    offset = len(labels) + 1
    for dataset in dict.fromkeys(dataset for dataset, _ in columns):
        start = offset + next(index for index, pair in enumerate(columns) if pair[0] == dataset)
        span = sum(1 for name, _ in columns if name == dataset)
        sheet.cell(1, start, dataset)
        sheet.merge_cells(start_row=1, end_row=1, start_column=start, end_column=start + span - 1)
        sheet.cell(1, start).alignment = Alignment(horizontal='center')
    for index, (_, metric) in enumerate(columns):
        sheet.cell(2, offset + index, _custom_metric_label(metric, data['view']))
    for cell in list(sheet[1]) + list(sheet[2]):
        cell.font = Font(bold=True)
    marks = _custom_matrix_marks(data, rankable=lambda metric: metric != 'n', digits=digits)
    notes = any(row.get('note') for row in data['rows'])
    for row_index, row in enumerate(data['rows'], start=3):
        for position, name in enumerate(labels, start=1):
            text = '—' if row['label'].get(name) is None else str(row['label'].get(name))
            if name == 'Model' and row.get('origin') == 'baseline':
                text += '（文献）'
            sheet.cell(row_index, position, text)
        for index, (_, metric) in enumerate(columns):
            value = row['values'][index]
            sd = (row.get('sd') or [None] * len(columns))[index]
            if show_std and metric != 'n' and isinstance(value, (int, float)) and isinstance(sd, (int, float)):
                cell = sheet.cell(row_index, offset + index, _custom_number(value, digits, delta=data['view'] == 'delta') + '\n±' + _custom_number(sd, digits))
                cell.alignment = Alignment(horizontal='right', vertical='center', wrap_text=True)
            else:
                cell = sheet.cell(row_index, offset + index, '—' if value is None else int(value) if metric == 'n' else value)
                if isinstance(value, float):
                    cell.number_format = '0.0000' if digits == 0 else '0.00'
            if marks[index].get(row_index - 3) == 'best':
                cell.font = Font(bold=True)
        if notes:
            sheet.cell(row_index, offset + len(columns), row.get('note') or '')
    sheet.freeze_panes = sheet.cell(3, len(labels) + 1)
    for position, name in enumerate(labels, start=1):
        sheet.column_dimensions[get_column_letter(position)].width = 28 if position <= 2 else 10
    for position in range(offset, offset + len(columns)):
        sheet.column_dimensions[get_column_letter(position)].width = 12 if not show_std else 16
    if notes:
        sheet.column_dimensions[get_column_letter(offset + len(columns))].width = 16
    return sheet


CUSTOM_MARKDOWN_COLUMNS = ('运行', '角色', 'Seed', '配对', '数据集', '服务器', '时间', '窗口')
""" 自选按运行表格的固定列，与页面自选表同序；机器、seed 与开始时间作为证据保留。 """


def _custom_scope_label(scope):
    """自选表头的预测步名称，与页面 scopeLabel 一致。"""
    return 'Overall' if scope == 'overall' else 'Horizon ' + str(scope).replace('horizon_', '')


def _custom_metric_label(metric, view):
    """自选表头的指标名称：差值视图的 MAPE 按百分点，数值视图标注百分数；n 是样本数不改名。"""
    if metric == 'n' or view == 'value':
        return 'MAPE (%)' if metric == 'MAPE' else metric
    return 'MAPE Δ (pp)' if metric == 'MAPE' else 'Δ' + metric


def _custom_cell_value(row, scope, metric, view):
    """按页面当前视图取单元格原值：差值视图基准行不作差，缺失或未配对返回 None。"""
    if view == 'value':
        return (row['values'].get(scope) or {}).get(metric)
    if row['baseline']:
        return None
    return (row['deltas'].get(scope) or {}).get(metric)


def _custom_number(value, digits, *, delta=False):
    """按页面口径写数值：两位小数固定两位，否则千分位并最多四位小数；正差值带加号。"""
    text = _markdown_number(value, digits)
    return ('+' if delta and value > 0 else '') + text


def _short_run(run_id):
    """运行编号短号：去掉 run- 前缀后取前 8 位；完整编号保留在 JSON 快照与任务详情里。"""
    text = str(run_id or '')
    return text[4:] if text.startswith('run-') else text


def custom_run_markdown(data, *, view='delta', digits=2, show_pairing=True):
    """把「按运行」逐条视图写成 GFM 表格：列顺序同页面，基准行只作参照，同列最优加粗、次优下划线。"""
    if not show_pairing:
        view = 'value'
    if view not in ('delta', 'value'):
        raise ValueError('自选视图仅支持 delta 或 value')
    if digits not in (0, 2):
        raise ValueError('digits 仅支持 0 或 2')
    columns = [(scope, metric) for scope in data['scopes'] for metric in data['metrics']]
    if not columns:
        raise ValueError('所选运行没有可并排的预测步指标')
    # 机器、seed 与开始时间是证据视图的固定列，关闭基准开关只省掉角色与配对两列。
    fixed = [name for name in CUSTOM_MARKDOWN_COLUMNS if show_pairing or name not in ('角色', '配对')]
    header = list(fixed) + [_markdown_text(f'{_custom_scope_label(scope)} {_custom_metric_label(metric, view)}') for scope, metric in columns]
    # 与页面 customRanks 同源：基准行只作参照，按显示值排名，显示同值并列同标，最优加粗、次优下划线。
    marks = []
    for scope, metric in columns:
        ladder = sorted({_display_value(value, digits) for row in data['runs'] if not row['baseline'] for value in [_custom_cell_value(row, scope, metric, view)] if type(value) in (int, float) and math.isfinite(value)})
        cell_marks = {}
        for row in data['runs']:
            if row['baseline']:
                continue
            value = _custom_cell_value(row, scope, metric, view)
            if type(value) not in (int, float) or not math.isfinite(value):
                continue
            shown = _display_value(value, digits)
            if ladder and shown == ladder[0]:
                cell_marks[row['run_id']] = 'best'
            elif len(ladder) > 1 and shown == ladder[1]:
                cell_marks[row['run_id']] = 'second'
        marks.append(cell_marks)
    rows = ['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join('---' for _ in header) + ' |']
    for row in data['runs']:
        gaps = [scope for scope in data['scopes'] if not row['values'].get(scope)]
        pair = '—' if row['baseline'] else ('基础条件一致' if row['paired'] else row['pair_reason'] or '—')
        if gaps:
            pair += '；缺 ' + '、'.join(_custom_scope_label(scope) for scope in gaps)
        seed = '—' if row['seed'] is None else str(row['seed'])
        if row['duplicate_seed']:
            seed += '（同 seed 多条）'
        window = f"输入 {row['input_len'] if row['input_len'] is not None else '—'} / 输出 {row['output_len'] if row['output_len'] is not None else '—'}"
        cells_all = {
            '运行': _markdown_text(_short_run(row['run_id'])),
            '角色': '基准' if row['baseline'] else ('候选' if row['paired'] else '未配对'),
            'Seed': _markdown_text(seed),
            '配对': _markdown_text(pair),
            '数据集': _markdown_text(row['dataset'] or '—'),
            '服务器': _markdown_text(row['server_id'] or '—'),
            '时间': _markdown_text(row.get('started_at') or '—'),
            '窗口': _markdown_text(window),
        }
        cells = [cells_all[name] for name in fixed]
        for index, (scope, metric) in enumerate(columns):
            if view == 'delta' and row['baseline']:
                cells.append('基准')
                continue
            value = _custom_cell_value(row, scope, metric, view)
            if type(value) not in (int, float) or not math.isfinite(value):
                cells.append('—')
                continue
            text = _markdown_text(_custom_number(value, digits, delta=view == 'delta'))
            mark = marks[index].get(row['run_id'])
            cells.append(f'**{text}**' if mark == 'best' else f'<u>{text}</u>' if mark == 'second' else text)
        rows.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(rows) + '\n'


def _display_value(value, digits):
    """按页面显示口径取整：两位小数模式固定两位，否则按千分位的最多四位；排名与显示保持一致。"""
    return float(f'{value:.2f}') if digits == 2 else float(f'{value:.4f}')


def _custom_matrix_marks(data, *, rankable=lambda metric: True, digits=2):
    """同列最优/次优：按显示值排名，显示同值并列同标；混机行不参与也不被标注，n 列按调用方要求跳过。"""
    marks = []
    for position, (_, metric) in enumerate(data['columns']):
        cell_marks = {}
        if rankable(metric):
            values = [_display_value(row['values'][position], digits) for row in data['rows'] if not row.get('mixed') and isinstance(row['values'][position], (int, float)) and math.isfinite(row['values'][position])]
            ladder = sorted(set(values))
            for index, row in enumerate(data['rows']):
                value = row['values'][position]
                if row.get('mixed') or not isinstance(value, (int, float)) or not math.isfinite(value):
                    continue
                shown = _display_value(value, digits)
                if ladder and shown == ladder[0]:
                    cell_marks[index] = 'best'
                elif len(ladder) > 1 and shown == ladder[1]:
                    cell_marks[index] = 'second'
        marks.append(cell_marks)
    return marks


def _custom_matrix_cell(row, position, metric, view, digits):
    """按页面口径写一格：缺值破折号，n 写整数，数值按小数位，正差值带加号。"""
    value = row['values'][position]
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return '—'
    if metric == 'n':
        return str(int(value))
    return _custom_number(value, digits, delta=view == 'delta')


def _custom_matrix_spread(row, position, metric, digits):
    """显示标准差时返回该格的 ±sd 文字；n 列、缺值与不足两个样本的格子不给。"""
    sd = (row.get('sd') or [None] * (position + 1))[position]
    if metric == 'n' or not isinstance(sd, (int, float)) or not math.isfinite(sd):
        return ''
    return _custom_number(sd, digits)


def custom_matrix_markdown(data, *, digits=2, show_std=False):
    """把自选运行的合并表写成 GFM：列序、小数位与最优/次优都和页面同一份取数。"""
    columns = [tuple(pair) for pair in data['columns']]
    if not columns:
        raise ValueError('所选运行没有可并排的指标')
    labels = list(data['rows'][0]['label'])
    notes = any(row.get('note') for row in data['rows'])
    header = [_markdown_text(name) for name in labels] + [_markdown_text(f'{dataset} {_custom_metric_label(metric, data["view"])}') for dataset, metric in columns]
    if notes:
        header.append('备注')
    marks = _custom_matrix_marks(data, rankable=lambda metric: metric != 'n', digits=digits)
    lines = ['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join('---' for _ in header) + ' |']
    for index, row in enumerate(data['rows']):
        cells = []
        for name in labels:
            text = '—' if row['label'].get(name) is None else _markdown_text(row['label'].get(name))
            if name == 'Model' and row.get('origin') == 'baseline':
                text += '（文献）'
            cells.append(text)
        for position, (_, metric) in enumerate(columns):
            text = _custom_matrix_cell(row, position, metric, data['view'], digits)
            spread = _custom_matrix_spread(row, position, metric, digits) if show_std else ''
            if spread:
                text += '<br>±' + spread
            mark = marks[position].get(index)
            if mark == 'best':
                text = f'**{text}**'
            elif mark == 'second':
                text = f'<u>{text}</u>'
            cells.append(text)
        if notes:
            cells.append(_markdown_text(row.get('note') or ''))
        lines.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines) + '\n'


def custom_matrix_csv(data, *, show_std=False):
    """合并表的 CSV：固定列后按数据集并排指标列，缺值留空，便于直接再计算；显示标准差时写「值±sd」。"""
    import csv
    import io
    columns = [tuple(pair) for pair in data['columns']]
    if not columns:
        raise ValueError('所选运行没有可并排的指标')
    labels = list(data['rows'][0]['label'])
    notes = any(row.get('note') for row in data['rows'])
    header = list(labels) + [f'{dataset}-{_custom_metric_label(metric, data["view"])}' for dataset, metric in columns] + (['备注'] if notes else [])
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in data['rows']:
        line = [row['label'].get(name) for name in labels]
        cells = []
        for position, (_, metric) in enumerate(columns):
            value = row['values'][position]
            sd = (row.get('sd') or [None] * len(columns))[position]
            if value is None:
                cells.append('')
            elif metric == 'n':
                cells.append(int(value))
            elif show_std and isinstance(sd, (int, float)) and math.isfinite(sd):
                cells.append(f'{value}±{sd}')
            else:
                cells.append(value)
        line += cells
        if notes:
            line.append(row.get('note') or '')
        writer.writerow(line)
    return '\ufeff' + buffer.getvalue()


LATEX_ESCAPES = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#', '_': r'\_', '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
""" 导出的 LaTeX 特殊字符表；与按计划看的 LaTeX 导出同一份口径。 """


def _latex_text(value):
    """标签里的下划线和百分号直接进表格会报错，先转义再写。"""
    return re.sub(r'[\\&%$#_{}~^]', lambda match: LATEX_ESCAPES[match[0]], str(value))


def custom_matrix_latex(data, *, digits=2, show_std=False):
    """合并表的 LaTeX 片段：按数据集分组合并表头，混机与文献来源在标签里标注。"""
    columns = [tuple(pair) for pair in data['columns']]
    if not columns:
        raise ValueError('所选运行没有可并排的指标')
    labels = list(data['rows'][0]['label'])
    datasets = list(dict.fromkeys(dataset for dataset, _ in columns))
    groups = ' & '.join(r'\multicolumn{' + str(sum(1 for name, _ in columns if name == dataset)) + '}{c}{' + _latex_text(dataset) + '}' for dataset in datasets)
    marks = _custom_matrix_marks(data, rankable=lambda metric: metric != 'n', digits=digits)
    lines = [r'\begin{tabular}{' + 'l' * len(labels) + 'r' * len(columns) + '}', r'\hline', (' & ' * len(labels)) + groups + r' \\', ' & '.join([''] * len(labels) + [_latex_text(_custom_metric_label(metric, data['view'])) for _, metric in columns]) + r' \\', r'\hline']
    for index, row in enumerate(data['rows']):
        cells = [_latex_text('—' if row['label'].get(name) is None else row['label'].get(name)) for name in labels]
        cells = [text + (r' (文献)' if name == 'Model' and row.get('origin') == 'baseline' else '') for name, text in zip(labels, cells)]
        for position, (_, metric) in enumerate(columns):
            text = _custom_matrix_cell(row, position, metric, data['view'], digits)
            spread = _custom_matrix_spread(row, position, metric, digits) if show_std else ''
            if spread:
                text += r' $\pm$ ' + spread
            mark = marks[position].get(index)
            text = r'\textbf{' + text + '}' if mark == 'best' else r'\underline{' + text + '}' if mark == 'second' else text
            cells.append(text)
        lines.append(' & '.join(cells) + r' \\')
    lines += [r'\hline', r'\end{tabular}', '']
    return '\n'.join(lines)


def export_custom(db, *, runs=(), base=None, fmt='xlsx', view='value', digits=2, baseline=True, scope='overall', baselines=None, layout='matrix', seeds=(), models=(), datasets=(), servers=(), merge_servers=False, ignore_condition=False, show_std=False):
    """导出自选运行：合并页/合并表与页面同源，另附逐运行证据与差值；按运行视图可单独导出 Markdown。

    服务器口径、忽略 condition 与标准差开关随页面一起传进来，Excel 合并页与四种文本格式保持同源。
    """
    if fmt not in ('xlsx', 'csv', 'json', 'markdown', 'latex'):
        raise ValueError('自选运行导出仅支持 xlsx、csv、json、markdown 或 latex')
    if digits not in (0, 2):
        raise ValueError('digits 仅支持 0 或 2')
    data = load_custom_view(db, runs=runs, base=base, scope=scope, view=view if baseline else 'value', baselines=baselines, seeds=seeds, models=models, datasets=datasets, servers=servers, merge_servers=merge_servers, ignore_condition=ignore_condition)
    if fmt == 'markdown' and layout == 'runs':
        return custom_run_markdown(data, view=view, digits=digits, show_pairing=baseline).encode('utf-8')
    if fmt == 'json':
        return json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    if fmt == 'markdown':
        return custom_matrix_markdown(data, digits=digits, show_std=show_std).encode('utf-8')
    if fmt == 'csv':
        return custom_matrix_csv(data, show_std=show_std).encode('utf-8')
    if fmt == 'latex':
        return custom_matrix_latex(data, digits=digits, show_std=show_std).encode('utf-8')
    return _custom_workbook(data, digits=digits, show_pairing=baseline, show_std=show_std)


def _plan_sheets(plans):
    """用计划编号生成合法且不区分大小写时仍唯一的 Excel sheet 名。"""
    names, used = [], set()
    for plan in plans:
        base = re.sub(r'[\x00-\x1f\\/*?:\[\]]', '_', plan['plan_id'])[:31].strip("'") or 'plan'
        name, suffix = base, 1
        while name.casefold() in used or name.casefold() == 'history':
            suffix += 1
            ending = '-' + str(suffix)
            name = base[:31 - len(ending)] + ending
        used.add(name.casefold())
        names.append(name)
    return names


def plan_groups(data):
    """按计划拆分已加载的对比结果：保留标题、覆盖数、来源与逐计划跳过原因，逐计划导出与合并总表共用。"""
    groups = []
    if not data.get('plans'):
        return groups
    _, _, Results, _ = _library()
    by_plan = {item['plan_id']: item for item in data['coverage']}
    results, sources, skipped, tasks = data['results'], data['sources'], data['skipped'], data['tasks']
    for plan, sheet_name in zip(data['plans'], _plan_sheets(data['plans'])):
        pairs = [(result, row) for result, row in zip(results, sources) if row['task_id'] in plan['task_ids']]
        plan_skipped = [row for row in skipped if row['task_id'] in plan['task_ids']]
        if not any(task['task_id'] in plan['task_ids'] for task in tasks):
            plan_skipped.append({'plan_id': plan['plan_id'], 'category': 'no_tasks', 'reason': '计划没有关联任务' if not plan['task_ids'] else '关联任务均不符合筛选条件'})
        groups.append(dict(plan_id=plan['plan_id'], title=plan['title'], body=plan.get('body', ''), sheet_name=sheet_name, coverage=by_plan[plan['plan_id']], results=Results(results=[pair[0] for pair in pairs]), rows=[pair[1] for pair in pairs], skipped=plan_skipped))
    return groups


def merged_view(data):
    """把所选计划合并成一张总表：来源标注所属计划、共享运行只出现一次、声明过的重复组给均值/SD/n。"""
    from .comparison_layout import comparison_view, single_sheet_rules
    if not data['sources']:
        return None
    factors, seeds = single_sheet_rules(plan_groups(data))
    return comparison_view(data['results'], data['sources'], factors, seeds, single_sheet=True)


def _source_note(row):
    """单元格批注：自有运行保留运行身份，文献基准标注来源与预设口径。"""
    if row.get('origin') == 'baseline':
        paper = ' '.join(str(value) for value in (row.get('venue'), row.get('year')) if value) or '来源待补'
        return f"基准（文献） | {row.get('model')} | {paper} | {row.get('baseline_filter') or ''}"
    return f"{row['run_id']} | seed={row['seed']} | {row['server_id']} | input={row['input_len']} | output={row['output_len']}"


def _write_excel(results, rows, output, to_excel, *, labels='compact', sheet_name='baselines', plan=None, merged_factors=None, merged_seeds=()):
    """按方案并排各数据集指标，在每个数值的批注中保留原始运行身份。"""
    from .comparison_layout import comparison_view, plan_rules
    merged = merged_factors is not None
    if labels == 'full':
        view = results.dataset_view(list(dict.fromkeys(row['dataset'] for row in rows)))
        to_excel(view, output, sheet_name=sheet_name)
        if not merged:
            return
        by_name = {row['display_name']: row for row in rows}
        sources = [{by_name[name]['dataset']: [by_name[name]]} for name in view.index]
        label_count = 1
    else:
        factors, seeds = (merged_factors, merged_seeds) if merged else plan_rules(plan or {})
        view, row_labels, sources, _meta = comparison_view(results, rows, factors, seeds, single_sheet=merged)
        _write_labeled_view(to_excel, view, row_labels, output, sheet_name, seeds)
        label_count = len(row_labels.columns)
    from openpyxl import load_workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter
    workbook = load_workbook(output)
    try:
        sheet = workbook.active
        if merged:
            plan_col = sheet.max_column + 1
            sheet.merge_cells(start_row=1, end_row=2, start_column=plan_col, end_column=plan_col)
            header = sheet.cell(1, plan_col, 'Plan')
            header.font = copy(sheet['A1'].font)
            header.alignment = copy(sheet['A1'].alignment)
            header.border = copy(sheet['A1'].border)
            sheet.column_dimensions[get_column_letter(plan_col)].width = 38
        # 这里只设置本仓显示列的宽度；指标样式和表头继续由结果库负责。
        widths = [min(46, sheet.column_dimensions[column].width) for column in ('A', 'B')[:label_count]]
        for column, width in zip(('A', 'B'), widths):
            sheet.column_dimensions[column].width = width
        for cells, source_row in zip(sheet.iter_rows(min_row=3), sources):
            lines = max(math.ceil(sum(1 if ord(char) < 128 else 2 for char in str(cell.value or '')) / max(1, width - 2)) for cell, width in zip(cells, widths))
            sheet.row_dimensions[cells[0].row].height = max(18, lines * 16)
            for cell in cells[:len(widths)]:
                cell.alignment = Alignment(vertical='center', wrap_text=True)
            if merged:
                plans = sorted({p for entries in source_row.values() for row in entries for p in row.get('plan_ids', ())})
                plan_cell = cells[plan_col - 1]
                plan_cell.value = '\n'.join(plans)
                plan_cell.data_type = 's'
                plan_cell.alignment = Alignment(vertical='center', wrap_text=True)
                sheet.row_dimensions[plan_cell.row].height = max(sheet.row_dimensions[plan_cell.row].height, 16 * sum(max(1, math.ceil(len(p) / 36)) for p in plans))
            for cell, (dataset, metric) in zip(cells[label_count:], view.columns):
                if cell.value is None or dataset not in source_row:
                    continue
                entries = source_row[dataset]
                note = '\n'.join(_source_note(r) for r in entries)
                if merged:
                    note += '\nPlan: ' + ', '.join(entries[0].get('plan_ids', ()))
                cell.comment = Comment(note, 'BasicTS')
                cell.comment.width = 550
                cell.comment.height = 30 + 18 * (len(entries) + int(merged))
                if metric == 'n':
                    cell.number_format = '0'
        workbook.save(output)
    finally:
        workbook.close()


def _write_labeled_view(to_excel, view, row_labels, output, sheet_name, seeds):
    """使用多列行标题写指标，旧版结果库提示升级。"""
    try:
        to_excel(view, output, sheet_name=sheet_name, row_labels=row_labels, best=None if seeds else 'min')
    except TypeError as exc:
        if 'unexpected keyword argument' in str(exc) and 'row_labels' in str(exc):
            raise ValueError('llm_tfp 的 Excel 导出器需要更新；请运行 python -m pip install -e "../llm_tfp[excel]"，或暂用 --labels full') from exc
        raise


def _plan_workbook(groups, output, to_excel, *, labels='compact'):
    """逐计划复用底层单表导出，再合并单元格、样式及冻结设置。"""
    from openpyxl import Workbook, load_workbook
    groups = [group for group in groups if len(group['results'])]
    if not groups:
        raise ValueError('所选计划均没有符合筛选条件的完整指标，未生成工作簿')
    workbook = Workbook()
    workbook.remove(workbook.active)
    try:
        for index, group in enumerate(groups):
            sheet = workbook.create_sheet(group['sheet_name'])
            temporary = output.parent / ('plan-' + str(index) + '.xlsx')
            _write_excel(group['results'], group['rows'], temporary, to_excel, labels=labels, sheet_name=group['sheet_name'], plan=group)
            source = load_workbook(temporary)
            try:
                original = source.active
                for row in original:
                    for cell in row:
                        target = sheet.cell(cell.row, cell.column, cell.value)
                        # 跨工作簿的样式编号不同，各组件按值复制以重新登记。
                        target.font = copy(cell.font)
                        target.fill = copy(cell.fill)
                        target.border = copy(cell.border)
                        target.alignment = copy(cell.alignment)
                        target.protection = copy(cell.protection)
                        target.number_format = cell.number_format
                        target.data_type = cell.data_type
                        if cell.comment:
                            target.comment = copy(cell.comment)
                for name, dimension in original.column_dimensions.items():
                    sheet.column_dimensions[name] = copy(dimension)
                for name, dimension in original.row_dimensions.items():
                    sheet.row_dimensions[name] = copy(dimension)
                for merged in original.merged_cells.ranges:
                    sheet.merge_cells(str(merged))
                sheet.freeze_panes = original.freeze_panes
            finally:
                source.close()
                temporary.unlink(missing_ok=True)
        workbook.save(output)
    finally:
        workbook.close()


def _publish_default(staging, output):
    """串行发布本次生成的文件，多文件更新失败时恢复已替换的文件。"""
    files = sorted(staging.iterdir())
    # 用临时区的 SQLite 文件获取跨进程锁，进程退出时系统释放锁。
    key = sha256(bytes(output.resolve())).hexdigest()
    lock = Path(tempfile.gettempdir()) / f'basicts-comparison-{key}.lock'
    with closing(sqlite3.connect(lock, timeout=30)) as con:
        con.execute('BEGIN IMMEDIATE')
        if len(files) == 1:
            files[0].replace(output / files[0].name)
            return
        backups = staging.parent / 'previous'
        backups.mkdir()
        published = []
        try:
            for source in files:
                target = output / source.name
                if target.exists() or target.is_symlink():
                    shutil.copy2(target, backups / source.name, follow_symlinks=False)
                source.replace(target)
                published.append(target)
        except OSError:
            for target in reversed(published):
                backup = backups / target.name
                if backup.exists() or backup.is_symlink():
                    backup.replace(target)
                else:
                    target.unlink()
            raise


MARKDOWN_METRICS = {'MAPE': 'MAPE (%)', 'MAPE SD': 'MAPE SD (%)'}
""" Markdown 表头的指标名：与页面矩阵一致，MAPE 标注百分数单位。 """


def _markdown_number(value, digits):
    """按页面口径写数值：保留两位小数时固定两位，否则千分位并最多四位小数。"""
    if digits == 2:
        return f'{value:.2f}'
    text = f'{value:,.4f}'
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _markdown_text(value):
    """竖线与换行会切断 GFM 表格，单元格先转义再写入。"""
    return str(value).replace('\\', '\\\\').replace('|', '\\|').replace('\n', ' ')


def markdown_table(view, labels, sources, *, sort=None, digits=0):
    """把页面矩阵写成 GFM 表格：表头与列顺序同页面，同列最优加粗、次优下划线。

    sort 为 (列号, 'asc'|'desc')，与页面表头排序同口径：空值沉底，同值保持矩阵原有顺序。
    """
    if digits not in (0, 2):
        raise ValueError('digits 仅支持 0 或 2')
    columns = [list(pair) for pair in view.columns]
    label_rows = json.loads(labels.to_json(orient='records'))
    lines = json.loads(view.to_json(orient='values', double_precision=15))
    order = list(range(len(label_rows)))
    if sort is not None:
        column, direction = sort
        if not 0 <= column < len(columns):
            raise ValueError(f'排序列超出当前矩阵的列范围：{column}')
        if direction not in ('asc', 'desc'):
            raise ValueError('排序方向仅支持 asc 或 desc')
        sign = 1 if direction == 'asc' else -1
        order.sort(key=lambda index: (lines[index][column] is None, 0 if lines[index][column] is None else sign * lines[index][column]))
    # 与页面同源的同列标注：误差指标越小越优，最优加粗、次优下划线，并列同样标。
    marks = []
    for column in range(len(columns)):
        ladder = sorted({line[column] for line in lines if isinstance(line[column], (int, float))})
        cell_marks = {}
        for index, line in enumerate(lines):
            value = line[column]
            if not isinstance(value, (int, float)):
                continue
            if ladder and value == ladder[0]:
                cell_marks[index] = 'best'
            elif len(ladder) > 1 and value == ladder[1]:
                cell_marks[index] = 'second'
        marks.append(cell_marks)
    names = list(label_rows[0]) if label_rows else []
    header = [_markdown_text(name) for name in names]
    for dataset, metric in columns:
        header.append(_markdown_text(f'{dataset} {MARKDOWN_METRICS.get(metric, metric)}'))
    rows = ['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join('---' for _ in header) + ' |']
    for index in order:
        label = label_rows[index]
        baseline = any(entry.get('origin') == 'baseline' for entries in sources[index].values() for entry in entries)
        cells = []
        for name in names:
            text = '—' if label.get(name) is None else _markdown_text(label[name])
            if name == 'Model' and baseline:
                text += '（文献）'
            cells.append(text)
        for column, value in enumerate(lines[index]):
            if value is None:
                cells.append('—')
                continue
            text = _markdown_text(_markdown_number(value, digits))
            mark = marks[column].get(index)
            cells.append(f'**{text}**' if mark == 'best' else f'<u>{text}</u>' if mark == 'second' else text)
        rows.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(rows) + '\n'


def export_markdown(db, *, mode='plan', root=None, servers=(), datasets=(), seeds=(), models=(), horizon=-1, plans=(), baselines=None, sort=None, digits=0):
    """按页面当前筛选生成一张 GFM 表格；数据加载、行排序与同列标注都与网页矩阵共用同一份口径。"""
    from .comparison_layout import comparison_view, plan_rules
    if mode not in ('plan', 'all'):
        raise ValueError('Markdown 导出仅支持 plan 或 all 模式')
    data = load_comparison(db, root=root, servers=servers, datasets=datasets, seeds=seeds, models=models, horizon=horizon, plans=plans)
    # 文献基准只并入本次导出的矩阵，任务、覆盖数与待补项仍按自有运行统计。
    if baselines:
        _, baseline_rows, baseline_sources = baseline_selection(*baselines, datasets=datasets)
        if len(baseline_rows):
            data['results'] = extend_results(data['results'], baseline_rows)
            data['sources'] = [*data['sources'], *baseline_sources]
    if not data['sources']:
        reasons = '; '.join(dict.fromkeys(item['reason'] for item in data['skipped'])) or '没有匹配任务'
        raise ValueError('没有可导出的完整指标：' + reasons)
    if mode == 'all':
        view, labels, sources, _meta = merged_view(data)
    else:
        factors, group_seeds = plan_rules(data['plans'][0]) if data['plans'] else ({}, ())
        view, labels, sources, _meta = comparison_view(data['results'], data['sources'], factors, group_seeds)
    return markdown_table(view, labels, sources, sort=sort, digits=digits)


def export_results(db, output=None, fmt='csv', *, root=None, servers=(), datasets=(), seeds=(), models=(), horizon=-1, plans=(), labels='compact', extras=(), single_sheet=False, baselines=None):
    """默认在 exports 下刷新本次对比产物，指定其他路径时创建独立报告目录。"""
    output = DEFAULT_EXPORTS if output is None else Path(output).expanduser()
    shared = output.resolve() == DEFAULT_EXPORTS.resolve()
    if fmt not in ('csv', 'xlsx', 'latex'):
        raise ValueError('结果对比表仅支持 csv、xlsx 或 latex')
    if single_sheet and fmt != 'xlsx':
        raise ValueError('--single-sheet 仅用于 comparison Excel')
    if labels not in ('compact', 'full') or (labels == 'full' and fmt != 'xlsx'):
        raise ValueError('labels 仅支持 compact/full，完整标签仅用于 Excel 对比表')
    extras = tuple(dict.fromkeys(extras))
    if any(extra not in ('csv', 'json') for extra in extras):
        raise ValueError('extras 仅支持 csv 或 json')
    if not shared and (output.exists() or output.is_symlink()):
        raise ValueError('导出目录已存在，拒绝覆盖：' + str(output))
    data = load_comparison(db, root=root, servers=servers, datasets=datasets, seeds=seeds, models=models, horizon=horizon, plans=plans, default_by_plan=fmt == 'xlsx')
    # 文献基准只追加到本次导出数据里；任务、覆盖数、待补项与计划分组仍按自有运行计算。
    baseline_meta, baseline_rows, baseline_sources = (None, None, [])
    if baselines:
        baseline_meta, baseline_rows, baseline_sources = baseline_selection(*baselines, datasets=datasets)
        if len(baseline_rows):
            data['results'] = extend_results(data['results'], baseline_rows)
            data['sources'] = [*data['sources'], *baseline_sources]
    selected, results, sources, skipped = data['plans'], data['results'], data['sources'], data['skipped']
    if not len(results) and (not selected or fmt != 'xlsx'):
        reasons = '; '.join(dict.fromkeys(item['reason'] for item in skipped)) or '没有匹配任务'
        raise ValueError('没有可导出的完整指标：' + reasons)
    if single_sheet and not sources:
        raise ValueError('所选计划均没有符合筛选条件的完整指标，未生成工作簿')
    groups = plan_groups(data)
    # 逐计划工作表各自带上勾选的基准行；合并总表直接用整份数据，避免同一基准按计划重复。
    if baseline_rows and not single_sheet:
        for group in groups:
            if group['rows']:
                group['results'] = extend_results(group['results'], baseline_rows)
                group['rows'] = [*group['rows'], *baseline_sources]
    for group in groups:
        group['sheet_name'] = 'comparison' if single_sheet else (None if fmt == 'xlsx' and not group['rows'] else group['sheet_name'])
    from .comparison_layout import single_sheet_rules
    merged_rules = single_sheet_rules(groups) if single_sheet else None
    staging_parent = output if shared else output.parent
    staging_parent.mkdir(parents=True, exist_ok=True)
    # 临时目录构建成功后才交付，失败时不会留下半份报告。
    with tempfile.TemporaryDirectory(prefix='.board-comparison-', dir=staging_parent) as temporary:
        staging = Path(temporary) / 'report'
        staging.mkdir()
        if fmt == 'csv' or 'csv' in extras:
            csv_path = staging / 'results.csv'
            results.to_csv(csv_path, encoding='utf-8-sig')
            # 兼容历史 CSV 约定：overall 的 horizon 留空；读取时还原为 -1。
            if horizon == -1:
                import csv
                with csv_path.open(encoding='utf-8-sig', newline='') as stream:
                    rows = list(csv.DictReader(stream))
                with csv_path.open('w', encoding='utf-8-sig', newline='') as stream:
                    writer = csv.DictWriter(stream, fieldnames=results.ORDERS)
                    writer.writeheader()
                    writer.writerows(dict(row, horizon='') for row in rows)
        if 'json' in extras:
            report = dict(scope=data['scope'], mape_unit='percent', baseline=baseline_meta, rows=sources, skipped=skipped, pending=data['pending'], coverage=data['coverage'], note='原样展示已登记指标；未重新审计，不代表正式比较准入。未知 split 为空，未知窗口为 -1。')
            if selected:
                report['plans'] = [dict(plan_id=group['plan_id'], title=group['title'], sheet_name=group['sheet_name'], coverage=group['coverage'], rows=group['rows'], skipped=group['skipped']) for group in groups]
            (staging / 'sources.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        dataset_names = ordered_datasets(row['dataset'] for row in sources)
        if fmt == 'xlsx':
            *_, to_excel = _library()
            try:
                if single_sheet:
                    _write_excel(results, sources, staging / 'comparison_merged.xlsx', to_excel, labels=labels, sheet_name='comparison', merged_factors=merged_rules[0], merged_seeds=merged_rules[1])
                elif groups:
                    _plan_workbook(groups, staging / 'comparison.xlsx', to_excel, labels=labels)
                else:
                    _write_excel(results, sources, staging / 'comparison.xlsx', to_excel, labels=labels)
            except ImportError as exc:
                raise ValueError('Excel 导出需要 openpyxl；请安装 "../llm_tfp[excel]"') from exc
        elif fmt == 'latex':
            # 标签中包含路径和下划线；作为 LaTeX 正文转义，原始 CSV 仍保留完整显示名。
            escapes = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#', '_': r'\_', '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
            for result, source in zip(results, sources):
                name = result.model + ' (baseline)' if source.get('origin') == 'baseline' else result.model
                result.model = re.sub(r'[\\&%$#_{}~^]', lambda match: escapes[match[0]], name)
            text = results.to_latex_table(datasets=dataset_names, latex_bold_best=False)
            (staging / 'comparison.tex').write_text(text, encoding='utf-8')
        if shared:
            _publish_default(staging, output)
        else:
            if output.exists() or output.is_symlink():
                raise ValueError('导出目录已存在，拒绝覆盖：' + str(output))
            staging.rename(output)
    receipt = dict(output=str(output.resolve()), rows=len(sources), skipped=skipped, pending=data['pending'], coverage=data['coverage'], format=fmt, extras=list(extras))
    if selected:
        receipt['plans'] = [dict(plan_id=group['plan_id'], sheet_name=group['sheet_name'], coverage=group['coverage'], rows=len(group['rows'])) for group in groups if group['rows']]
        receipt['skipped_plans'] = [dict(plan_id=group['plan_id'], coverage=group['coverage'], reasons=[row['reason'] for row in group['skipped']]) for group in groups if not group['rows']]
    return receipt
