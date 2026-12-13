"""只读文献基准集：条件直接沿用 llm_tfp 的公开预设，结果不写入任务库。

页面只按预设取数并在内存里合并；任务、运行、覆盖数和待补项都不受影响。
MAPE 与结果库一致按百分数保存，例如 12 表示 12%，前端不再换算。
"""

import json

BASELINE_SETS = {'largest': 'LargeST', 'pems': 'PEMS0x'}
""" 页面可选的基准集：键为接口参数，值为 llm_tfp 中的预设名。 """

DATASET_ORDER = ('SD', 'GBA', 'GLA', 'CA', 'PEMS03', 'PEMS04', 'PEMS07', 'PEMS08')
""" 数据集列顺序：沿用两个预设 datasets 的原始顺序，四地在前后接 PEMS；未登记的数据集保持原有相对顺序排在末尾。 """

MAPE_UNIT = 'percent'
""" 基准指标的单位约定；与看板运行指标换算成百分数后的展示口径一致。 """


def ordered_datasets(names):
    """按预设顺序重排数据集列，未登记的数据集保持原有相对顺序排在末尾。"""
    seen = list(dict.fromkeys(names))
    rank = {name: index for index, name in enumerate(DATASET_ORDER)}
    return sorted([name for name in seen if name in rank], key=lambda name: rank[name]) + [name for name in seen if name not in rank]


def _condition(row):
    """基准行的条件文案：年份与刊物直接相连再加「基准模型」，并用已有部分兜底。"""
    return ''.join(str(row.get(key)) for key in ('year', 'venue') if row.get(key)) + '基准模型'


def _library():
    """按需加载结果库，普通看板查询不因此增加依赖。"""
    try:
        from llm_tfp import COMPARISON_CONFIGS, Comparison, EvaluateResult, Result, Results
        from llm_tfp.baselines.citations import CitationHandler
    except ImportError as exc:
        raise ValueError('基准模型集需要结果库及其依赖；请在当前 Python 环境运行 python -m pip install -e "../llm_tfp[excel]"') from exc
    return dict(configs=COMPARISON_CONFIGS, comparison=Comparison, evaluate=EvaluateResult, result=Result, results=Results, citations=CitationHandler)


def _filter_text(config):
    """把预设的筛选条件整理成一眼能读的口径文案，供页面与导出共同标注。"""
    filters = config.filters
    parts = [str(filters.get('split') or '未限定划分')]
    if filters.get('tags'):
        parts.append(str(filters['tags']))
    if type(filters.get('inLen')) is int and type(filters.get('outLen')) is int:
        parts.append(f"{filters['inLen']}→{filters['outLen']}")
    else:
        parts.append('未限定窗口')
    horizons = list(filters.get('horizons') or [-1])
    parts.append('overall' if horizons == [-1] else 'horizon ' + '、'.join(map(str, horizons)))
    return ' · '.join(parts)


def _average(values):
    """同一模型、同一数据集的多条记录按预设的 mean 口径求均值。"""
    return sum(values) / len(values)


def _aggregate(results, papers):
    """按模型和数据集聚合原始记录，并附论文元数据；排序只用于稳定展示，不代表择优。"""
    buckets = {}
    for result in results:
        buckets.setdefault((result.model, result.dataset), []).append(result)
    rows = []
    for (model, dataset), entries in buckets.items():
        paper = papers.get(model)
        rows.append(dict(model=model, dataset=dataset, mae=_average([entry.evaluateResult.mae for entry in entries]), mape=_average([entry.evaluateResult.mape for entry in entries]), rmse=_average([entry.evaluateResult.rmse for entry in entries]), venue=paper.venue if paper else '', year=paper.year if paper else None, ccf=paper.ccf if paper else '', cite=paper.cite if paper else '', source=next((entry.source for entry in entries if entry.source), ''), note=f'{len(entries)} 条记录取均值' if len(entries) > 1 else ''))
    rows.sort(key=lambda row: (row['model'].casefold(), row['dataset']))
    return rows


def _load(key):
    """读取一个预设并返回配置、聚合后的行与口径文案；键非法时直接报错。"""
    if key not in BASELINE_SETS:
        raise ValueError('基准集仅支持 ' + '、'.join(BASELINE_SETS))
    library = _library()
    config = library['configs'][BASELINE_SETS[key]]
    results = library['comparison'](config).prepare_results()
    papers = {result.model: library['citations'].paper(result.model, config.external_cites) for result in results}
    return config, _aggregate(results, papers), _filter_text(config)


def _describe(key, config, filter_text, rows):
    """基准集说明：预设条件、数据集和模型清单，页面据此渲染单选与多选。"""
    grouped = {}
    for row in rows:
        model = grouped.setdefault(row['model'], dict(model=row['model'], venue=row['venue'], year=row['year'], ccf=row['ccf'], cite=row['cite'], source=row['source'], datasets=[]))
        model['datasets'].append(row['dataset'])
    filters = config.filters
    return dict(set=key, key=config.key, title=config.title, filter_text=filter_text, filters=dict(split=filters.get('split') or '', tags=filters.get('tags') or '', in_len=filters.get('inLen'), out_len=filters.get('outLen'), horizon='overall' if list(filters.get('horizons') or [-1]) == [-1] else 'horizon'), datasets=list(config.datasets), mape_unit=MAPE_UNIT, models=sorted(grouped.values(), key=lambda item: item['model'].casefold()), note='数值来自 llm_tfp 公开文献汇总，不是本机运行；比较前请先核对数据集、划分、窗口与预测步是否同口径。')


def baseline_data(key):
    """返回一个预设的完整基准集，供页面读取条件、模型清单与逐项数值；不写文件或数据库。"""
    config, rows, filter_text = _load(key)
    data = _describe(key, config, filter_text, rows)
    data['rows'] = rows
    return data


def extend_results(results, extra):
    """把基准记录追加到已有结果集合，返回新的 Results，不修改调用方对象。"""
    return type(results)(results=list(results.results) + list(extra.results))


def baseline_selection(key, models=(), datasets=()):
    """读取选中的文献基准，返回（基准集说明, 结果记录, 来源行）；未选模型时记录与来源为空。

    结果记录的 MAPE 保持百分数，来源行带 origin='baseline'，供页面分组与导出标注来源；
    模型名不在预设中时报错，避免拼错后静默少行；datasets 非空时只保留选中数据集列上的基准行，
    让按数据集筛选后的列与基准行保持同一范围。
    """
    config, rows, filter_text = _load(key)
    meta = _describe(key, config, filter_text, rows)
    wanted = [model for model in dict.fromkeys(models) if model]
    known = {row['model'] for row in rows}
    unknown = [model for model in wanted if model not in known]
    if unknown:
        raise ValueError('基准集 ' + config.key + ' 中没有这些模型：' + '、'.join(unknown))
    scope = set(datasets)
    library = _library()
    records = library['results']()
    sources = []
    if not wanted:
        return meta, records, sources
    selected = set(wanted)
    in_len = config.filters.get('inLen')
    out_len = config.filters.get('outLen')
    split = config.filters.get('split') or ''
    for row in rows:
        if row['model'] not in selected:
            continue
        if scope and row['dataset'] not in scope:
            continue
        source = dict(origin='baseline', baseline_set=key, baseline_key=config.key, baseline_filter=filter_text, model=row['model'], dataset=row['dataset'], venue=row['venue'], year=row['year'], ccf=row['ccf'], cite=row['cite'], paper=row['source'], note=row['note'], run_id=None, task_id=None, server_id=None, seed=None, condition=_condition(row), status=None, audit_state=None, input_len=in_len if type(in_len) is int else -1, output_len=out_len if type(out_len) is int else -1, result_path=None, audit_path=None, config_path=None, updated_at=None)
        records.append(library['result'](model=row['model'], dataset=row['dataset'], evaluateResult=library['evaluate'](row['mae'], row['mape'], row['rmse']), split=split, inLen=source['input_len'], outLen=source['output_len'], horizon=-1, tags='baseline,' + config.key, source=json.dumps(source, ensure_ascii=False, sort_keys=True)))
        sources.append(source)
    return meta, records, sources
