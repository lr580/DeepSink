"""构造独立的扫描报告样例，供数据库、命令行和导出测试复用。"""

import copy


def sample(server='new', minute='01', seed=42):
    """生成含单条输出记录的最小完整报告，每次调用返回新对象。"""
    location = {'server_id': server, 'path': 'checkpoints/demo', 'entry_key': None}
    record = {'record_id': 'scan-' + server, 'kind': 'output', 'location': location,
              'values': {'name': 'demo', 'dataset': 'SD', 'seed': seed, 'model': 'Example',
                         'config_values': {'ENV.SEED': seed, 'SECRET_FULL_CONFIG_MARKER': 123}},
              'field_sources': {'config_values': dict(location, path='checkpoints/demo/cfg.txt')},
              'artifacts': {'config': [dict(location, path='checkpoints/demo/cfg.txt')]},
              'related_records': {}}
    return {'server_id': server, 'repo_root': '/repo', 'started_at': '2026-12-08T10:' + minute + ':00+08:00',
            'finished_at': '2026-12-08T10:' + minute + ':30+08:00',
            'sources': [], 'records': [record], 'issues': []}


def report_sample(server='new', minute='01', seed=42):
    """生成含指标、来源、状态和审计的导出报告样例。"""
    report = sample(server, minute, seed)
    output = report['records'][0]
    output['values'].update(name='=SUM(1,2)', metrics={
        'overall': {'MAE': 1.234567890123, 'RMSE': 0, 'MAPE': 0.125},
        'horizon_3': {'MAE': 2.5, 'MAPE': None},
        'horizon_6': {'MAE': 'unknown'},
    })
    location = output['location']
    source_location = dict(location, path='checkpoints/demo/test_metrics.json')
    output['field_sources']['metrics'] = source_location
    report['sources'] = [{'location': source_location, 'kind': 'metrics', 'size_bytes': 123,
                          'mtime_ns': 1796720000123456789, 'sha256': 'f' * 64}]
    for kind, values in (
        ('audit', {'passed': True, 'metrics': 'checkpoints/demo/test_metrics.json'}),
        ('state', {'phase': 'training', 'metrics': {'overall': {'MAE': 999}}}),
        ('job', {'name': '清单条目', 'dataset': 'SD', 'seed': seed}),
    ):
        record = copy.deepcopy(output)
        record.update(record_id='scan-' + server + '-' + kind, kind=kind, values=values,
                      field_sources={}, related_records={'output': [output['record_id']]})
        record['location'] = dict(location, path='logs/demo/' + kind + '.json')
        report['records'].append(record)
    report['issues'] = [{'location': location, 'code': 'ambiguous_output', 'severity': 'warning',
                         'message': '保留歧义，不合并条目'}]
    return report
