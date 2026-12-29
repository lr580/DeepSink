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


def comparison_view(results, rows, factors, seeds, *, single_sheet=False, merge_duplicates=False):
    """每个数据集占一组指标列；重复数据先按种子再按运行拆开。

    merge_duplicates 供自选运行复用同一套透视：同一执行机、同一 seed 的多条取均值并记 n，
    跨机不并入均值而是按执行机单独成行并标记混机（由调用方排除在最优/次优之外）。
    返回行标签、数值矩阵、逐格来源和行元数据；行元数据记录来源类型、是否混机与每格样本数。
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
    return _merged_view(schemes, rows, factors, seeds) if merge_duplicates else _expanded_view(schemes, rows, factors, seeds, single_sheet)


def _metrics_mean(entries):
    """同一格里多条运行的三项指标取均值；没有可用数值时留空（差值视图里基准行没有差值）。"""
    scored = [score for _, score in entries if score is not None]
    return ({metric: mean([getattr(score, metric.lower()) for score in scored]) for metric in ('MAE', 'MAPE', 'RMSE')} if scored else None), len(scored)


def _merged_view(schemes, rows, factors, seeds):
    """自选运行的合并透视：同机同 seed 取均值，跨机单独成行；文献基准行不参与混机判定。"""
    import pandas as pd
    labels, records, sources, meta = [], [], [], []
    metrics = ('MAE', 'MAPE', 'RMSE')
    show_seed = show_server = False
    for scheme, datasets in schemes.items():
        own = [(row, score) for entries in datasets.values() for row, score in entries if row.get('origin') != 'baseline']
        servers = {row.get('server_id') for row, _ in own}
        mixed = len(servers) > 1
        # 同一数据集出现多个 seed 时按 seed 分行；只在每个数据集各有一个 seed 时横向并排。
        seed_split = any(len({row['seed'] for row, _ in entries}) > 1 for entries in datasets.values())
        show_seed |= seed_split
        show_server |= mixed
        lines = defaultdict(lambda: defaultdict(list))
        for dataset, entries in datasets.items():
            buckets = defaultdict(list)
            for row, score in entries:
                key = ('baseline', row.get('run_id'), None) if row.get('origin') == 'baseline' else ('own', row['seed'], row.get('server_id'))
                buckets[key].append((row, score))
            for (kind, seed, server), group in buckets.items():
                lines[(kind, seed if seed_split else None, server if mixed else None)][dataset].extend(group)
        for (kind, seed, server), cells in lines.items():
            label = dict(zip(('Model', 'Condition', *factors), scheme[:-1]))
            label['Seed'] = seed if kind == 'own' else None
            label['Server'] = server
            label['run_id'] = None
            record, counts = {}, {}
            for dataset, entries in cells.items():
                values, count = _metrics_mean(entries)
                counts[dataset] = count
                for metric in metrics:
                    record[dataset, metric] = None if values is None else values[metric]
                record[dataset, 'n'] = count
            labels.append(label)
            records.append(record)
            sources.append({dataset: [row for row, _ in entries] for dataset, entries in cells.items()})
            meta.append(dict(origin='baseline' if kind == 'baseline' else 'own', mixed=mixed, n=counts))
    row_labels = pd.DataFrame(labels, dtype=object)
    if not show_seed:
        row_labels.drop(columns='Seed', inplace=True)
    if not show_server:
        row_labels.drop(columns='Server', inplace=True)
    if row_labels['run_id'].isna().all():
        row_labels.drop(columns='run_id', inplace=True)
    row_labels.sort_values(list(row_labels.columns), kind='stable', na_position='last', inplace=True)
    datasets = ordered_datasets(row['dataset'] for row in rows)
    # 只有确实出现同格重复时才补 n 列，单条运行的行保持与按计划看相同的列数。
    stats = [*metrics] + (['n'] if any(count > 1 for record in meta for count in (record['n'] or {}).values()) else [])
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
