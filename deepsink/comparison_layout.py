"""按研究方案和数据集组织对比表，保留每组指标的运行来源。"""

import json
import math
import re
from collections import Counter, defaultdict
from statistics import mean, stdev

from .baselines import ordered_datasets


def plan_rules(plan):
    """读取计划正文的 comparison 规则；普通计划用默认布局，错误带代码块起始行与 JSON 行列位置。"""
    body = plan.get('body', '').replace('\r\n', '\n')
    marker = r'^```comparison[ \t]*$'
    opening = re.search(marker, body, flags=re.M)
    if opening is None:
        return {}, ()
    line = body.count('\n', 0, opening.end()) + 1
    rest = body[opening.end():]
    closing = re.search(r'^```[ \t]*$', rest, flags=re.M)

    def fail(message):
        return ValueError(f"计划 {plan['plan_id']} 的 comparison 规则无效（第 {line} 行 comparison 代码块）：{message}")

    if closing is None:
        raise fail('需要一个完整的 comparison 代码块，以独立行 ``` 结束')
    if re.search(marker, rest, flags=re.M):
        raise fail('每个计划只能声明一个 comparison 代码块')
    try:
        rules = json.loads(rest[:closing.start()])
    except json.JSONDecodeError as exc:
        raise ValueError(f"计划 {plan['plan_id']} 的 comparison 规则无效（第 {line + exc.lineno - 1} 行第 {exc.colno} 列）：JSON 解析失败：{exc.msg}") from exc
    if not isinstance(rules, dict) or rules.keys() - {'factors', 'summary_seeds'}:
        raise fail('仅支持 factors 和 summary_seeds')
    factors = rules.get('factors', {})
    if not isinstance(factors, dict):
        raise fail('factors 应为列名到字段或任务取值的映射')
    for title, field in factors.items():
        if not title.strip() or title.casefold() in {'model', 'condition', 'seed', 'run_id'}:
            raise fail('比较因素列名为空或与固定列重名：' + title)
        if isinstance(field, dict):
            if any(type(v) not in (int, float, str) or v == '' or (type(v) is float and not math.isfinite(v)) for v in field.values()):
                raise fail('任务因素值应为文字或有限数值：' + title)
        elif field not in ('server_id', 'input_len', 'output_len', 'run_tag', 'seed'):
            raise fail('未知比较字段：' + str(field))
    seeds = rules.get('summary_seeds', [])
    if not isinstance(seeds, list) or any(type(v) is not int for v in seeds) or len(set(seeds)) != len(seeds) or len(seeds) == 1:
        raise fail('summary_seeds 应列出至少两个互异整数，或留空')
    return factors, tuple(sorted(seeds))


def _complete_repeats(entries, seeds):
    """仅汇总计划指定的完整种子组，并核对已登记的执行机及窗口。"""
    rows = [row for row, _ in entries]
    if not seeds or len(rows) != len(seeds) or {row['seed'] for row in rows} != set(seeds):
        return False
    return all(len({row.get(field) for row in rows}) == 1 for field in ('server_id', 'input_len', 'output_len'))


def single_sheet_factors(groups):
    """记录各运行所属计划，按 run 合并这些计划实际声明的比较因素。"""
    declared = defaultdict(lambda: defaultdict(dict))
    for group in groups:
        if not group['rows']:
            continue
        factors, _ = plan_rules(group)
        plan_id = group['plan_id']
        for row in group['rows']:
            row.setdefault('plan_ids', []).append(plan_id)
            for title, field in factors.items():
                value = field.get(row['task_id']) if isinstance(field, dict) else row.get(field)
                declared[title][row['run_id']][plan_id] = value
    combined = {}
    for title, runs in declared.items():
        values = {}
        for run_id, by_plan in runs.items():
            unique = set(by_plan.values())
            values[run_id] = next(iter(unique)) if len(unique) == 1 else ', '.join(f'{plan}={value}' for plan, value in by_plan.items())
        combined[title] = values
    return combined


def single_sheet_rules(groups):
    """合并各计划实际声明的比较因素与重复种子组；种子组声明不一致时保留逐运行展开，避免跨声明混算。"""
    factors = single_sheet_factors(groups)
    declared = {seeds for group in groups if group['rows'] for seeds in (plan_rules(group)[1],) if seeds}
    return factors, next(iter(declared)) if len(declared) == 1 else ()


def comparison_view(results, rows, factors, seeds, *, single_sheet=False, merge_duplicates=False, merge_servers=False, ignore_condition=False):
    """每个数据集占一组指标列；重复数据先按种子再按运行拆开。

    merge_duplicates 供自选运行复用同一套透视：一个（模型 × 条件）一行，各项指标按 seed 聚成均值。
    merge_servers 为真时跨执行机并入同一行并记录来源机器（混机行由调用方排除在最优/次优之外），
    为假时按执行机分行，便于直接对照同机结果；ignore_condition 为真时同一模型的不同 condition 在无冲突时并入一行。
    返回行标签、数值矩阵、逐格来源和行元数据；行元数据记录来源类型、是否混机、每格样本数、
    参与聚合的 seed 列表、样本标准差与合并的 condition 列表。
    """
    import pandas as pd
    schemes = defaultdict(lambda: defaultdict(list))
    for result, row in zip(results, rows):
        if single_sheet:
            values = tuple(field.get(row['run_id'], '') for field in factors.values())
        else:
            values = tuple(field.get(row['task_id']) if isinstance(field, dict) else row.get(field) for field in factors.values())
        # 比较因素或条件缺失时保留该运行的独立身份。
        private_run = row['run_id'] if not row.get('condition') or None in values else None
        scheme = (row['model'], row.get('condition'), *values, private_run)
        schemes[scheme][row['dataset']].append((row, result.evaluateResult))
    return _merged_view(schemes, rows, factors, seeds, merge_servers, ignore_condition) if merge_duplicates else _expanded_view(schemes, rows, factors, seeds, single_sheet)


def _metrics_mean(entries):
    """同一格里多条运行的三项指标取均值；没有可用数值时留空（差值视图里基准行没有差值）。"""
    scored = [score for _, score in entries if score is not None]
    return ({metric: mean([getattr(score, metric.lower()) for score in scored]) for metric in ('MAE', 'MAPE', 'RMSE')} if scored else None), len(scored)


def _merged_view(schemes, rows, factors, seeds, merge_servers=False, ignore_condition=False):
    """自选运行的论文口径合并：一个（模型 × 条件）一行，各项指标按 seed 聚成均值。

    merge_servers 为真时跨执行机并入同一行，来源机器只进行元数据（页面在单元格悬停里说明）；为假时按执行机分行，便于对照同机结果。
    ignore_condition 为真时同一模型的不同 condition 尽量并入一行，但只要该模型在任一数据集上出现多个不同 condition，
    就仍按 condition 分行并把冲突数据集写进行元数据，由页面悬停说明未忽略的原因。
    同一执行机同一 seed 的重复运行先取均值再参与聚合，避免重复运行被重复加权；文献基准行按来源单独成行。
    返回行标签、数值矩阵、逐格来源和行元数据，行元数据记录来源类型、是否混机、每格样本数、参与聚合的 seed 列表、
    来源机器、样本标准差、该行合并的 condition 列表与未忽略原因；样本数只随元数据返回，不单独占一列。
    """
    import pandas as pd
    metrics = ('MAE', 'MAPE', 'RMSE')
    labels, records, sources, meta = [], [], [], []
    # 先按模型核对 condition：任一数据集出现多个 condition 的模型不忽略，保留逐 condition 行。
    by_model = defaultdict(lambda: defaultdict(set))
    for scheme, datasets in schemes.items():
        for dataset, entries in datasets.items():
            for row, _ in entries:
                if row.get('origin') != 'baseline' and row.get('condition'):
                    by_model[scheme[0]][dataset].add(row['condition'])
    conflicts = {model: sorted(name for name, names in datasets.items() if len(names) > 1) for model, datasets in by_model.items()}
    conflicts = {model: names for model, names in conflicts.items() if names}
    # 未忽略原因只在勾选忽略 condition 且确实有冲突时给出，普通口径不提示。
    notes = {model: f"因 {'、'.join(names)} 数据集存在多个 condition 未忽略" for model, names in conflicts.items()} if ignore_condition else {}
    lines = defaultdict(lambda: defaultdict(list))
    line_conditions = defaultdict(set)
    for scheme, datasets in schemes.items():
        model, condition = scheme[0], scheme[1]
        factor_values = scheme[2:-1]
        ignore = ignore_condition and model not in conflicts
        # 行的身份只按模型（忽略 condition 时）、condition 与执行机区分，seed 与重复运行都并进同一行的均值。
        for dataset, entries in datasets.items():
            for row, score in entries:
                if row.get('origin') == 'baseline':
                    key = ('baseline', model, factor_values, None, None, row.get('run_id'))
                elif ignore:
                    key = ('own', model, factor_values, None, None if merge_servers else row.get('server_id'), scheme[-1])
                    line_conditions[key].add(row.get('condition') or '原始模型')
                else:
                    key = ('own', model, factor_values, condition, None if merge_servers else row.get('server_id'), scheme[-1])
                lines[key][dataset].append((row, score))
    for key, cells in lines.items():
        kind, model, factor_values, condition, server, _private = key
        label = dict(zip(('Model', 'Condition', *factors), (model, condition, *factor_values)))
        label['Server'] = server
        record, counts, cell_seeds, cell_sd = {}, {}, {}, {}
        line_servers = set()
        for dataset, entries in cells.items():
            # 同一执行机同一 seed 的多条先取均值，再与其它 seed 的均值一起算合并值。
            groups = defaultdict(list)
            for row, score in entries:
                groups[row.get('server_id'), row.get('seed')].append((row, score))
                if row.get('origin') != 'baseline' and row.get('server_id'):
                    line_servers.add(row['server_id'])
            means = [value for value in (_metrics_mean(scores)[0] for scores in groups.values()) if value]
            for metric in metrics:
                record[dataset, metric] = mean([value[metric] for value in means]) if means else None
            counts[dataset] = len(groups)
            cell_seeds[dataset] = sorted({row.get('seed') for row, _ in entries if row.get('origin') != 'baseline' and row.get('seed') is not None})
            cell_sd[dataset] = {metric: stdev([value[metric] for value in means]) for metric in metrics} if len(means) > 1 else None
        merged_servers = sorted(line_servers)
        label['run_id'] = None
        labels.append(label)
        records.append(record)
        sources.append({dataset: [row for row, _ in entries] for dataset, entries in cells.items()})
        meta.append(dict(origin='baseline' if kind == 'baseline' else 'own', mixed=kind == 'own' and len(merged_servers) > 1, n=counts, seeds=cell_seeds, sd=cell_sd, servers=merged_servers, conditions=sorted(line_conditions[key]), note=notes.get(model)))
    row_labels = pd.DataFrame(labels, dtype=object)
    # 合并口径是整个服务器列收起（来源机器改由单元格悬停说明）；分行口径只有跨机时才需要服务器列区分行。
    own_servers = {name for item in meta for name in item['servers']}
    show_server = False if merge_servers else len(own_servers) > 1
    if not show_server:
        row_labels.drop(columns='Server', inplace=True)
    # 忽略 condition 且所有行都合并成功时，Condition 列整体收起，行键只剩模型。
    if ignore_condition and row_labels['Condition'].isna().all():
        row_labels.drop(columns='Condition', inplace=True)
    if row_labels['run_id'].isna().all():
        row_labels.drop(columns='run_id', inplace=True)
    row_labels.sort_values(list(row_labels.columns), kind='stable', na_position='last', inplace=True)
    datasets = ordered_datasets(row['dataset'] for row in rows)
    # 样本数与 seed 列表只作为行元数据给页面悬停和导出说明，合并表本身不再单列 n。
    stats = list(metrics)
    columns = pd.MultiIndex.from_product([datasets, stats], names=['dataset', 'metric'])
    view = pd.DataFrame(records).reindex(index=row_labels.index, columns=columns)
    order = list(row_labels.index)
    return view, row_labels, [sources[index] for index in order], [meta[index] for index in order]


def _expanded_view(schemes, rows, factors, seeds, single_sheet):
    """按计划看的逐运行展开：声明过的完整种子组给均值、标准差和 n，其余逐运行并排。"""
    import pandas as pd
    labels, records, sources, meta = [], [], [], []
    metrics = ('MAE', 'MAPE', 'RMSE')
    show_seed = False
    for scheme, datasets in schemes.items():
        summaries = {name for name, entries in datasets.items() if _complete_repeats(entries, seeds)}
        split_seed = any(len(entries) > 1 for name, entries in datasets.items() if name not in summaries)
        show_seed |= split_seed
        lines = defaultdict(dict)
        for dataset, entries in datasets.items():
            if dataset in summaries:
                lines[('summary', None, None, None)][dataset] = entries
                continue
            counts = Counter(row['seed'] for row, _ in entries)
            host_counts = Counter((row['seed'], row['server_id']) for row, _ in entries)
            for row, score in entries:
                seed = row['seed'] if split_seed else None
                duplicate = counts[row['seed']] > 1
                server = row['server_id'] if single_sheet and duplicate else None
                needs_id = host_counts[row['seed'], row['server_id']] > 1 if single_sheet else duplicate
                run_id = row['run_id'] if needs_id or scheme[-1] else None
                lines[('run', seed, server, run_id)][dataset] = [(row, score)]
        for (kind, seed, server, run_id), cells in lines.items():
            label = dict(zip(('Model', 'Condition', *factors), scheme[:-1]))
            line_seeds = {row['seed'] for entries in cells.values() for row, _ in entries}
            label['Seed'] = next(iter(line_seeds)) if len(line_seeds) == 1 else None
            if server is not None:
                label.setdefault('Server', server)
            label['run_id'] = run_id
            record = {}
            for dataset, entries in cells.items():
                for metric in metrics:
                    values = [getattr(score, metric.lower()) for _, score in entries]
                    record[dataset, metric] = mean(values) if kind == 'summary' else values[0]
                    if kind == 'summary':
                        record[dataset, metric + ' SD'] = stdev(values)
                if seeds:
                    record[dataset, 'n'] = len(entries)
            labels.append(label)
            records.append(record)
            sources.append({dataset: [row for row, _ in entries] for dataset, entries in cells.items()})
            meta.append(dict(origin='own', mixed=False, n=None))
    row_labels = pd.DataFrame(labels, dtype=object)
    # 只剩一个 seed（例如按 seed 筛完只剩一种）时 Seed 列不占位；多个 seed 或部分行没有 seed 时保留。
    distinct = set(row_labels['Seed'].dropna())
    if not distinct or (len(distinct) == 1 and not row_labels['Seed'].isna().any()):
        row_labels.drop(columns='Seed', inplace=True)
    if row_labels['run_id'].isna().all():
        row_labels.drop(columns='run_id', inplace=True)
    row_labels.sort_values(list(row_labels.columns), kind='stable', na_position='last', inplace=True)
    datasets = ordered_datasets(row['dataset'] for row in rows)
    stats = (*metrics, *(metric + ' SD' for metric in metrics), 'n') if seeds else metrics
    columns = pd.MultiIndex.from_product([datasets, stats], names=['dataset', 'metric'])
    view = pd.DataFrame(records).reindex(index=row_labels.index, columns=columns)
    order = list(row_labels.index)
    return view, row_labels, [sources[index] for index in order], [meta[index] for index in order]
