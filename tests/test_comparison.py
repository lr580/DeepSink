"""检查实验结果对比的可选依赖、指标单位、运行身份及统一导出入口。"""

import builtins
import contextlib
import copy
import importlib.util
import io
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from deepsink.comparison import admission, build_results, export_results, pending_items, plan_coverage
from deepsink.main import main


def sample():
    """两个同名实验的不同运行必须在对比表中保留两行。"""
    task = dict(task_id='task-one', name='test & run', model='V3', dataset='SD', seed=42, status='completed',
                condition='no_smoother', runs=[dict(
                    run_id='run_one', server_id='old', metrics={
                        'overall': {'MAE': 2.5, 'MAPE': 0.125, 'RMSE': 4.5},
                        'horizon_3': {'MAE': 1.5, 'MAPE': 0.1, 'RMSE': 3.5}},
                    input_len=12, output_len=12, result_path='checkpoints/a/test_metrics.json',
                    status='completed', audit_meta={'passed': True}, resumed_from=None)])
    other = copy.deepcopy(task)
    other['task_id'] = 'task-two'
    other['runs'][0].update(run_id='run_two', server_id='new', input_len=None,
                            metrics={'overall': {'MAE': 6.5, 'MAPE': 0.25, 'RMSE': 8.5}})
    return [task, other]


class OptionalLibraryTests(unittest.TestCase):
    def test_missing_dependency_has_install_hint_and_leaves_no_output(self):
        original = builtins.__import__

        def no_library(name, *args, **kwargs):
            if name == 'llm_tfp':
                raise ModuleNotFoundError('llm_tfp')
            return original(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'report'
            with mock.patch('builtins.__import__', side_effect=no_library):
                with self.assertRaisesRegex(ValueError, 'pip install'):
                    build_results(sample())
                with mock.patch('deepsink.task_store.is_legacy', return_value=False), \
                     mock.patch('deepsink.plan_store.select_plans', return_value=[]), \
                     mock.patch('deepsink.task_store.select_tasks', return_value=sample()), \
                     contextlib.redirect_stderr(io.StringIO()) as error:
                    self.assertEqual(main(['export', '--format', 'comparison', '--db', 'unused.db',
                                           '--output', str(output)]), 2)
                self.assertIn('pip install', error.getvalue())
            self.assertFalse(output.exists())

    def test_comparison_options_cannot_silently_change_detail_export(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'details.xlsx'
            for option in (['--horizon', '3'], ['--comparison-format', 'latex'], ['--plan'], ['--plan', 'planA', 'planB'], ['--labels', 'full'], ['--extra', 'csv']):
                with self.subTest(option=option), contextlib.redirect_stderr(io.StringIO()) as error:
                    self.assertEqual(main(['export', '--output', str(output), *option]), 2)
                self.assertIn('--format comparison', error.getvalue())
            self.assertFalse(output.exists())

    def test_scan_record_options_are_rejected_for_comparison(self):
        for option in (['--kind', 'output'], ['--report-id', 'report-one']):
            with self.subTest(option=option), contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(main(['export', '--format', 'comparison', '--output', 'unused', *option]), 2)
            self.assertIn('不支持', error.getvalue())

    def test_detail_exports_do_not_load_comparison_library(self):
        formats = ['csv'] + (['xlsx'] if importlib.util.find_spec('openpyxl') else [])
        with tempfile.TemporaryDirectory() as folder:
            for fmt in formats:
                output = Path(folder) / ('details.xlsx' if fmt == 'xlsx' else 'details')
                with self.subTest(fmt=fmt), \
                     mock.patch('deepsink.task_store.is_legacy', return_value=False), \
                     mock.patch('deepsink.task_store.select_tasks', return_value=sample()), \
                     mock.patch('deepsink.plan_store.select_plans', return_value=[]), \
                     mock.patch('deepsink.comparison._library', side_effect=AssertionError('不应加载结果库')), \
                     contextlib.redirect_stdout(io.StringIO()) as stream:
                    self.assertEqual(main(['export', '--db', 'unused.db', '--format', fmt,
                                           '--output', str(output)]), 0)
                self.assertEqual(json.loads(stream.getvalue())['rows'], dict(tasks=2, runs=2, metrics=3, plans=0, plan_tasks=0))
                if fmt == 'csv':
                    self.assertEqual({path.name for path in output.iterdir()},
                                     {'tasks.csv', 'runs.csv', 'metrics.csv', 'plans.csv', 'plan_tasks.csv'})
                else:
                    from openpyxl import load_workbook
                    with output.open('rb') as source:
                        workbook = load_workbook(source)
                        try:
                            self.assertEqual(workbook.sheetnames, ['tasks', 'runs', 'metrics', 'plans', 'plan_tasks'])
                        finally:
                            workbook.close()


class CoverageTests(unittest.TestCase):
    def test_plan_coverage_counts_admitted_tasks_and_shared_baselines(self):
        tasks = sample()
        plans = [dict(plan_id='a', task_ids=['task-one', 'task-two']), dict(plan_id='b', task_ids=['task-one']), dict(plan_id='empty', task_ids=[]), dict(plan_id='stale', task_ids=['missing-task'])]
        self.assertEqual([(item['plan_id'], item['covered'], item['tasks']) for item in plan_coverage(tasks, plans, horizon=3)], [('a', 1, 2), ('b', 1, 1), ('empty', 0, 0), ('stale', 0, 0)])
        self.assertEqual([(item['covered'], item['tasks']) for item in plan_coverage(tasks, plans, servers=['new'])], [(1, 2), (0, 1), (0, 0), (0, 0)])
        self.assertEqual([item['covered'] for item in plan_coverage(tasks, plans, horizon=3, servers=['new'])], [0, 0, 0, 0])

    def test_audited_coverage_is_separate_and_follows_metric_scope(self):
        """有指标不等于审计完成，失败或未完成运行的通过标记也不计入。"""
        tasks = custom_sample()
        plan = dict(plan_id='p', task_ids=['base', 'half', 'seed42b'])
        tasks[0]['runs'][0]['audit_meta'] = {}
        tasks[2]['runs'][0]['status'] = 'training_started'
        overall = plan_coverage(tasks, [plan])[0]
        self.assertEqual((overall['covered'], overall['audited'], overall['tasks']), (3, 1, 3))
        horizon = plan_coverage(tasks, [plan], horizon=3)[0]
        self.assertEqual((horizon['covered'], horizon['audited']), (2, 0))
        self.assertEqual(plan_coverage(tasks, [plan], servers=['new'])[0]['audited'], 0)

    def test_admission_category_matches_each_reason(self):
        tasks = sample()
        tasks[0]['runs'][0]['metrics']['overall'].pop('RMSE')
        tasks[1]['runs'][0]['metrics'] = {}
        values, problem = admission(tasks[0], tasks[0]['runs'][0], 'overall')
        self.assertIsNone(values)
        self.assertEqual(problem['category'], 'missing_metrics')
        self.assertIn('不完整', problem['reason'])
        self.assertEqual(admission(tasks[1], tasks[1]['runs'][0], 'overall'), (None, dict(category='missing_metrics', reason='没有 overall 指标')))
        self.assertEqual(admission(dict(task_id='x', model=None, dataset='SD', runs=[]), {}, 'overall'), (None, dict(category='missing_metadata', reason='缺少数据集或模型名称')))
        self.assertEqual(admission(tasks[0], tasks[0]['runs'][0], 'horizon_3'), ((1.5, 10.0, 3.5), None))


@unittest.skipUnless(importlib.util.find_spec('llm_tfp'), '当前环境未安装可选 llm_tfp 库')
class LibraryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / 'report'
        self.legacy = mock.patch('deepsink.task_store.is_legacy', return_value=False)
        self.select = mock.patch('deepsink.task_store.select_tasks', return_value=sample())
        self.legacy.start()
        self.select.start()
        plans = mock.patch('deepsink.plan_store.select_plans', return_value=[])
        plans.start()
        self.addCleanup(plans.stop)
        self.addCleanup(self.legacy.stop)
        self.addCleanup(self.select.stop)

    def test_units_scopes_unknown_fields_and_run_identity(self):
        results, sources, skipped = build_results(sample())
        self.assertEqual([r.evaluateResult.mape for r in results], [12.5, 25.0])
        self.assertEqual(len(set(r.model for r in results)), 2)
        self.assertEqual(len(results.dataset_view(['SD'])), 2)
        self.assertEqual([r.inLen for r in results], [12, -1])
        self.assertTrue(all(r.split == '' for r in results))
        self.assertEqual(sources[0]['result_path'], 'checkpoints/a/test_metrics.json')
        self.assertEqual(skipped, [])
        step, _, skipped = build_results(sample(), horizon=3)
        self.assertEqual(len(step), 1)
        self.assertEqual(next(iter(step)).evaluateResult.mape, 10.0)
        self.assertEqual(len(skipped), 1)
        old, _, skipped = build_results(sample(), servers=['old'])
        self.assertEqual(len(old), 1)
        self.assertTrue(all(s.get('run_id') != 'run_two' for s in skipped))

    def test_skipped_pending_and_sources_keep_category_status_and_fields(self):
        tasks = sample()
        tasks[1]['runs'][0]['status'] = 'output_ambiguous'
        tasks.append(dict(task_id='task-empty', name='等待采样', model='V3', dataset='SD', seed=42, status='defined', runs=[]))
        _, sources, skipped = build_results(tasks)
        self.assertEqual([(item['category'], item.get('status')) for item in skipped], [('no_runs', None)])
        for key in ('seed', 'server_id', 'input_len', 'output_len', 'status'):
            self.assertIn(key, sources[1])
        # 核验记录已停用：来源不再携带审计结论，待补项也不再统计缺核验记录。
        self.assertNotIn('audit_state', sources[1])
        self.assertNotIn('audit_meta', sources[1])
        pending = pending_items(sources, skipped)
        self.assertEqual([(item.get('run_id'), item['category'], item.get('status')) for item in pending], [(None, 'no_runs', None), ('run_two', 'output_ambiguous', 'output_ambiguous')])
        self.assertIn('归属', pending[1]['reason'])

    def test_api_and_cli_share_runs_coverage_skips_and_pending(self):
        from deepsink.web.service import comparison_data
        tasks = sample()
        tasks[0]['runs'][0]['status'] = 'output_ambiguous'
        plans = [dict(plan_id='planA', title='尺度对照', task_ids=['task-one']), dict(plan_id='planB', title='可靠性对照', task_ids=['task-one', 'task-two'])]
        with mock.patch('deepsink.task_store.select_tasks', return_value=tasks), mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            api = comparison_data('unused.db', {'plan': ['planA', 'planB'], 'horizon': ['3']})
            receipt = export_results('unused.db', self.output, 'xlsx', horizon=3, plans=['planA', 'planB'], extras=['json'])
        report = json.loads((self.output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual(sorted({source['run_id'] for row in api['rows'] for items in row['sources'].values() for source in items}), sorted({row['run_id'] for row in report['rows']}))
        self.assertEqual([(item['plan_id'], item['covered'], item['tasks']) for item in api['coverage']], [(item['plan_id'], item['coverage']['covered'], item['coverage']['tasks']) for item in report['plans']])
        self.assertEqual([(p['plan_id'], p['coverage']['covered'], p['coverage']['tasks']) for p in receipt['plans']], [('planA', 1, 1), ('planB', 1, 2)])
        self.assertEqual([(item['category'], item['reason']) for item in api['skipped']], [(item['category'], item['reason']) for item in report['skipped']])
        self.assertEqual([(item['category'], item['reason']) for item in api['pending']], [(item['category'], item['reason']) for item in report['pending']])
        self.assertEqual(api['scope'], report['scope'])
        source = api['rows'][0]['sources']['SD'][0]
        self.assertEqual((source['seed'], source['server_id'], source['input_len'], source['output_len'], source['status']), (42, 'old', 12, 12, 'output_ambiguous'))
        self.assertNotIn('audit_state', source)
        self.assertNotIn('audit_meta', source)

    def test_all_mode_merges_plans_and_matches_merged_export_cells(self):
        """总表接口与合并 Excel 在同一筛选下逐单元格一致，并保留共享运行的所属计划。"""
        from openpyxl import load_workbook
        from deepsink.web.service import comparison_data
        tasks = sample()
        tasks.append(dict(task_id='task-three', name='缺指标', model='V3', dataset='SD', seed=42, status='completed', condition='no_smoother', runs=[dict(run_id='run_three', server_id='new', metrics={}, input_len=12, output_len=12, epoch_budget=200, status='completed', audit_meta={'passed': True}, resumed_from=None)]))
        plans = [dict(plan_id='A', title='主对比', task_ids=['task-one', 'task-two']), dict(plan_id='B', title='可靠性', task_ids=['task-one', 'task-three'])]
        for horizon in (-1, 3):
            with self.subTest(horizon=horizon):
                with mock.patch('deepsink.task_store.select_tasks', return_value=tasks), mock.patch('deepsink.plan_store.select_plans', return_value=plans):
                    api = comparison_data('unused.db', {'mode': ['all'], 'horizon': [str(horizon)]})
                output = self.output.parent / ('all-' + str(horizon))
                with mock.patch('deepsink.task_store.select_tasks', return_value=tasks), mock.patch('deepsink.plan_store.select_plans', return_value=plans):
                    export_results('unused.db', output, 'xlsx', horizon=horizon, plans=['0'], single_sheet=True, extras=['json'])
                report = json.loads((output / 'sources.json').read_text(encoding='utf-8'))
                self.assertEqual(api['scope'], 'overall' if horizon == -1 else 'horizon_3')
                self.assertEqual([(item['category'], item['reason']) for item in api['skipped']], [(item['category'], item['reason']) for item in report['skipped']])
                self.assertEqual(sorted({source['run_id'] for row in api['rows'] for items in row['sources'].values() for source in items}), sorted({row['run_id'] for row in report['rows']}))
                shared = next(source for row in api['rows'] for items in row['sources'].values() for source in items if source['run_id'] == 'run_one')
                self.assertEqual(shared['plan_ids'], ['A', 'B'])
                book = load_workbook(output / 'comparison_merged.xlsx')
                self.addCleanup(book.close)
                sheet = book.active
                labels = list(api['rows'][0]['label'])
                for index, name in enumerate(labels, start=1):
                    self.assertEqual(sheet.cell(1, index).value, name)
                dataset = None
                for index in range(1, sheet.max_column + 1):
                    dataset = sheet.cell(1, index).value or dataset
                    if index > len(labels) and index <= len(labels) + len(api['columns']):
                        self.assertEqual([dataset, sheet.cell(2, index).value], api['columns'][index - len(labels) - 1])
                for offset, row in enumerate(api['rows']):
                    self.assertEqual(sheet.cell(3 + offset, 1).value, row['label']['Model'])
                    for index, value in enumerate(row['values']):
                        cell = sheet.cell(3 + offset, len(labels) + 1 + index)
                        if value is None:
                            self.assertIsNone(cell.value)
                        else:
                            self.assertAlmostEqual(cell.value, value, places=9)
                row_one = next(row for row in api['rows'] if any(source['run_id'] == 'run_one' for items in row['sources'].values() for source in items))
                mape = row_one['values'][api['columns'].index(['SD', 'MAPE'])]
                self.assertAlmostEqual(mape, 12.5 if horizon == -1 else 10.0)

    def test_all_mode_aggregates_declared_repeat_groups_with_mean_sd_and_n(self):
        """合并总表按计划声明的重复种子组给均值、SD 与 n，未声明时保持逐运行展开。"""
        from deepsink.web.service import comparison_data
        tasks = sample()
        tasks[1]['seed'] = 43
        tasks[1]['runs'][0].update(server_id='old', input_len=12, output_len=12)
        body = '```comparison\n' + json.dumps({'summary_seeds': [42, 43]}) + '\n```'
        plans = [dict(plan_id='A', title='主对比', body=body, task_ids=['task-one', 'task-two'])]
        with mock.patch('deepsink.task_store.select_tasks', return_value=tasks), mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            api = comparison_data('unused.db', {'mode': ['all']})
            self.assertEqual(len(api['rows']), 1)
            values = dict(zip(map(tuple, api['columns']), api['rows'][0]['values']))
            self.assertEqual(len(api['rows'][0]['sources']['SD']), 2)
            self.assertAlmostEqual(values[('SD', 'MAE')], 4.5)
            self.assertAlmostEqual(values[('SD', 'MAE SD')], 8 ** 0.5)
            self.assertEqual(values[('SD', 'n')], 2)
            plain = comparison_data('unused.db', {'mode': ['all'], 'plans': ['A']})
            self.assertEqual(len(plain['rows']), 1)
            plans[0]['body'] = ''
            expanded = comparison_data('unused.db', {'mode': ['all']})
            self.assertEqual(len(expanded['rows']), 2)
            self.assertNotIn(['SD', 'n'], expanded['columns'])

    def test_export_download_generates_each_format_under_page_filters(self):
        """页面下载在服务端生成产物，文件名与内容跟随模式、格式与预测步。"""
        from deepsink.web.service import export_download
        plans = [dict(plan_id='A', title='主对比', task_ids=['task-one']), dict(plan_id='B', title='可靠性', task_ids=['task-one', 'task-two'])]
        types = {'plan': ('xlsx', '.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'), 'merged': ('xlsx', '.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'), 'csv': ('csv', '.csv', 'text/csv; charset=utf-8'), 'json': ('csv', '.json', 'application/json; charset=utf-8'), 'latex': ('latex', '.tex', 'text/x-tex; charset=utf-8'), 'markdown': ('markdown', '.md', 'text/markdown; charset=utf-8')}
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            for fmt, (kind, suffix, media) in types.items():
                with self.subTest(fmt=fmt):
                    name, content_type, payload = export_download('unused.db', {'mode': ['all'], 'format': [fmt], 'horizon': ['3']})
                    self.assertTrue(name.endswith(suffix))
                    self.assertIn('all-plans', name)
                    self.assertIn('horizon-3', name)
                    self.assertEqual(content_type, media)
                    self.assertTrue(payload)
            name, _, payload = export_download('unused.db', {'mode': ['plan'], 'plan': ['B'], 'format': ['plan']})
            self.assertEqual(name, 'plan-B-overall.xlsx')
            self.assertTrue(payload)
            for params, reason in [({'mode': ['all'], 'format': ['docx']}, '导出格式'), ({'mode': ['plan'], 'format': ['plan']}, '选择计划'), ({'mode': ['sheet'], 'format': ['csv']}, '导出模式')]:
                with self.subTest(params=params), self.assertRaisesRegex(ValueError, reason):
                    export_download('unused.db', params)

    def test_markdown_export_marks_sort_and_digits_follow_page_matrix(self):
        """Markdown 导出与页面矩阵同源：列序一致，最优加粗、次优下划线（并列同标），排序与两位小数生效。"""
        from deepsink.web.service import comparison_data, export_download
        tasks = sample()
        third = copy.deepcopy(tasks[1])
        third.update(task_id='task-three', seed=43)
        third['runs'][0].update(run_id='run_three', input_len=12, output_len=12, metrics={'overall': {'MAE': 2.5, 'MAPE': 0.2, 'RMSE': 5.0}})
        tasks.append(third)
        plans = [dict(plan_id='A', title='主对比', task_ids=['task-one', 'task-two', 'task-three'])]
        cells = lambda line: [cell.strip() for cell in line.strip().strip('|').split('|')]
        with mock.patch('deepsink.task_store.select_tasks', return_value=tasks), mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            api = comparison_data('unused.db', {'plan': ['A']})
            name, media, payload = export_download('unused.db', {'mode': ['plan'], 'plan': ['A'], 'format': ['markdown']})
            two = export_download('unused.db', {'mode': ['plan'], 'plan': ['A'], 'format': ['markdown'], 'digits': ['2']})[2]
            asc = export_download('unused.db', {'mode': ['plan'], 'plan': ['A'], 'format': ['markdown'], 'sort_col': ['0'], 'sort_dir': ['asc']})[2]
            desc = export_download('unused.db', {'mode': ['plan'], 'plan': ['A'], 'format': ['markdown'], 'sort_col': ['0'], 'sort_dir': ['desc']})[2]
            for params, reason in [({'mode': ['plan'], 'plan': ['A'], 'format': ['markdown'], 'sort_col': ['9']}, '排序列'), ({'mode': ['plan'], 'plan': ['A'], 'format': ['markdown'], 'digits': ['1']}, 'digits')]:
                with self.subTest(params=params), self.assertRaisesRegex(ValueError, reason):
                    export_download('unused.db', params)
        self.assertEqual((name, media), ('markdown-A-overall.md', 'text/markdown; charset=utf-8'))
        lines = payload.decode('utf-8').splitlines()
        self.assertEqual(cells(lines[0]), ['Model', 'Condition', 'Seed', 'run_id'] + [f'{dataset} {metric if metric != "MAPE" else "MAPE (%)"}' for dataset, metric in api['columns']])
        self.assertEqual(cells(lines[1]), ['---'] * len(cells(lines[0])))
        body = [cells(line) for line in lines[2:]]
        self.assertEqual(len(body), len(api['rows']))
        # 未指定排序时保持矩阵原有行序（与页面接口一致）。
        self.assertEqual([row[3] for row in body], [row['label'].get('run_id') or '—' for row in api['rows']])
        by_run = {row[3]: row[4:] for row in body}
        self.assertEqual(by_run['run_one'], ['**2.5**', '**12.5**', '**4.5**'])
        self.assertEqual(by_run['run_two'], ['<u>6.5</u>', '25', '8.5'])
        # 第三条运行在矩阵里不需要 run_id 定序，标签留空时页面与导出都显示破折号。
        self.assertEqual(by_run['—'], ['**2.5**', '<u>20</u>', '<u>5</u>'])
        # 排序列与方向跟随页面表头：升序按 MAE 由小到大，降序反过来；同值保持原顺序。
        order = lambda text: [row[3] for row in (cells(line) for line in text.decode('utf-8').splitlines()[2:])]
        self.assertEqual(order(asc), ['run_one', '—', 'run_two'])
        self.assertEqual(order(desc), ['run_two', 'run_one', '—'])
        self.assertEqual({row[3]: row[4:] for row in (cells(line) for line in two.decode('utf-8').splitlines()[2:])}['run_one'], ['**2.50**', '**12.50**', '**4.50**'])


    def test_experiment_model_filter_reaches_page_matrix_and_export(self):
        """实验模型筛选按模型取数：页面矩阵与导出收到同一份模型清单，不筛选时不传。"""
        from deepsink.web.service import comparison_data, export_download
        plans = [dict(plan_id='A', title='主对比', task_ids=['task-one', 'task-two'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            comparison_data('unused.db', {'plan': ['A'], 'model': ['V3,GWNet']})
            export_download('unused.db', {'mode': ['plan'], 'plan': ['A'], 'format': ['csv'], 'model': ['V3,GWNet']})
            comparison_data('unused.db', {'plan': ['A']})
        from deepsink import task_store
        models = [call.args[4] for call in task_store.select_tasks.call_args_list]
        self.assertEqual(models, [['V3', 'GWNet'], ['V3', 'GWNet'], []])

    def test_dataset_filter_limits_columns_coverage_pending_and_export(self):
        """数据集筛选按列取数：矩阵只留选中数据集的列，覆盖数、待补项与导出收到同一份数据集范围。"""
        from deepsink.web.service import comparison_data, export_download
        tasks = sample()
        third = copy.deepcopy(tasks[0])
        third.update(task_id='task-three', dataset='GLA', name='GLA 运行')
        third['runs'][0].update(run_id='run_three')
        broken = copy.deepcopy(third)
        broken.update(task_id='task-four', name='GLA 缺指标')
        broken['runs'][0].update(run_id='run_four', metrics={})
        tasks.extend([third, broken])
        plans = [dict(plan_id='A', title='主对比', task_ids=['task-one', 'task-two', 'task-three', 'task-four'])]

        def filtered(db, servers=(), datasets=(), seeds=(), models=(), identities=(), **kwargs):
            return [task for task in tasks if not datasets or task['dataset'] in datasets]

        with mock.patch('deepsink.task_store.select_tasks', side_effect=filtered) as select, mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            both = comparison_data('unused.db', {'plan': ['A'], 'datasets': ['GLA,SD']})
            only_gla = comparison_data('unused.db', {'plan': ['A'], 'datasets': ['GLA']})
            narrowed = comparison_data('unused.db', {'plan': ['A'], 'datasets': ['GLA,SD'], 'dataset': ['SD']})
            export_download('unused.db', {'mode': ['plan'], 'plan': ['A'], 'format': ['csv'], 'datasets': ['GLA']})
            scopes = [call.args[2] for call in select.call_args_list]
        self.assertEqual({dataset for dataset, _ in both['columns']}, {'SD', 'GLA'})
        self.assertEqual([dataset for dataset, _ in only_gla['columns']], ['GLA', 'GLA', 'GLA'])
        self.assertEqual([dataset for dataset, _ in narrowed['columns']], ['SD', 'SD', 'SD'])
        self.assertEqual([(item['covered'], item['tasks']) for item in only_gla['coverage']], [(1, 2)])
        self.assertEqual({item['category'] for item in only_gla['pending']}, {'missing_metrics'})
        self.assertEqual({source['dataset'] for row in only_gla['rows'] for items in row['sources'].values() for source in items}, {'GLA'})
        self.assertEqual(scopes, [['GLA', 'SD'], ['GLA'], ['SD'], ['GLA']])

    def test_partial_nonfinite_and_invalid_scopes_are_not_silently_compared(self):
        tasks = sample()
        tasks[0]['runs'][0]['metrics']['overall']['MAPE'] = float('inf')
        del tasks[1]['runs'][0]['metrics']['overall']['RMSE']
        results, _, skipped = build_results(tasks)
        self.assertEqual(len(results), 0)
        self.assertEqual(len(skipped), 2)
        for horizon in (0, -2, True, '3'):
            with self.assertRaises(ValueError):
                build_results(tasks, horizon=horizon)

    def test_csv_roundtrip_and_source_receipt(self):
        from llm_tfp import Results
        result = export_results('unused.db', self.output, extras=['json'])
        self.assertEqual(result['extras'], ['json'])
        restored = Results.from_csv(self.output / 'results.csv', keep_default_na=False)
        self.assertEqual(len(restored), 2)
        self.assertEqual([r.evaluateResult.mape for r in restored], [12.5, 25.0])
        self.assertEqual([r.horizon for r in restored], [-1, -1])
        report = json.loads((self.output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual(report['mape_unit'], 'percent')
        self.assertEqual(report['rows'][1]['run_id'], 'run_two')
        self.assertEqual(result['rows'], 2)
        before = (self.output / 'results.csv').read_bytes()
        with self.assertRaises(ValueError):
            export_results('unused.db', self.output)
        self.assertEqual((self.output / 'results.csv').read_bytes(), before)

    def test_latex_and_excel_use_library_and_keep_all_runs(self):
        export_results('unused.db', self.output, 'latex')
        text = (self.output / 'comparison.tex').read_text(encoding='utf-8')
        self.assertIn(r'run\_one', text)
        self.assertIn(r'run\_two', text)
        from openpyxl import load_workbook
        excel_output = self.output.parent / 'excel'
        export_results('unused.db', excel_output, 'xlsx')
        book = load_workbook(excel_output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.active.max_row, 4)
        self.assertEqual(book.active.cell(3, 1).data_type, 's')

    def test_failures_do_not_publish_partial_export(self):
        with mock.patch('llm_tfp.pdDataFrame2excel', side_effect=RuntimeError('writer failed')):
            with self.assertRaisesRegex(RuntimeError, 'writer failed'):
                export_results('unused.db', self.output, 'xlsx')
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_export_comparison_defaults_to_excel_and_preserves_filters(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['export', '--format', 'comparison', '--db', 'unused.db',
                         '--dataset', 'SD', '--seed', '42', '--server', 'old', '--model', 'V3',
                         '--repo', str(self.output.parent), '--output', str(self.output)])
        self.assertEqual(code, 0)
        receipt = json.loads(stream.getvalue())
        self.assertEqual((receipt['format'], receipt['comparison_format'], receipt['rows']), ('comparison', 'xlsx', 1))
        self.assertEqual(receipt['extras'], [])
        self.assertEqual({path.name for path in self.output.iterdir()}, {'comparison.xlsx'})
        from deepsink import task_store
        task_store.select_tasks.assert_called_once_with(Path('unused.db'), ['old'], ['SD'], [42], ['V3'],
                                                       root=self.output.parent)

    def test_export_comparison_supports_explicit_scope_and_text_formats(self):
        for fmt, files in [('csv', {'results.csv', 'sources.json'}),
                           ('latex', {'comparison.tex', 'sources.json'})]:
            output = self.output.parent / fmt
            with self.subTest(fmt=fmt), contextlib.redirect_stdout(io.StringIO()) as stream:
                code = main(['export', '--format', 'comparison', '--comparison-format', fmt,
                             '--horizon', '3', '--extra', 'json', '--db', 'unused.db', '--output', str(output)])
            self.assertEqual(code, 0)
            receipt = json.loads(stream.getvalue())
            self.assertEqual((receipt['comparison_format'], receipt['extras']), (fmt, ['json']))
            self.assertEqual({path.name for path in output.iterdir()}, files)
            report = json.loads((output / 'sources.json').read_text(encoding='utf-8'))
            self.assertEqual(report['scope'], 'horizon_3')
            self.assertEqual(len(report['rows']), 1)

    def test_extra_selects_sources_and_rejects_unknown_names(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['export', '--format', 'comparison', '--extra', 'json', 'csv',
                         '--db', 'unused.db', '--output', str(self.output)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stream.getvalue())['extras'], ['json', 'csv'])
        self.assertEqual({path.name for path in self.output.iterdir()}, {'comparison.xlsx', 'results.csv', 'sources.json'})
        with self.assertRaisesRegex(ValueError, 'extras 仅支持 csv 或 json'):
            export_results('unused.db', self.output.parent / 'invalid', 'xlsx', extras=['yaml'])

    def test_default_output_refreshes_flat_files_in_shared_exports(self):
        exports = self.output.parent / 'exports'
        exports.mkdir()
        (exports / 'tasks.csv').write_bytes(b'tasks')
        with mock.patch('deepsink.comparison.DEFAULT_EXPORTS', exports), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['export', '--format', 'comparison', '--db', 'unused.db', '--extra', 'csv', 'json']), 0)
            self.assertEqual(main(['export', '--format', 'comparison', '--db', 'unused.db', '--horizon', '3']), 0)
        self.assertEqual({p.name for p in exports.iterdir()}, {'tasks.csv', 'comparison.xlsx', 'results.csv', 'sources.json'})
        self.assertEqual((exports / 'tasks.csv').read_bytes(), b'tasks')
        from openpyxl import load_workbook
        with (exports / 'comparison.xlsx').open('rb') as stream:
            book = load_workbook(stream, read_only=True)
            try:
                self.assertEqual(book.active['C3'].value, 1.5)
            finally:
                book.close()

    def test_failed_shared_export_restores_previous_report(self):
        exports = self.output.parent / 'exports'
        exports.mkdir()
        (exports / 'comparison.xlsx').write_bytes(b'previous')
        (exports / 'sources.json').mkdir()
        with mock.patch('deepsink.comparison.DEFAULT_EXPORTS', exports), self.assertRaises(OSError):
            export_results('unused.db', exports, 'xlsx', extras=['csv', 'json'])
        self.assertEqual((exports / 'comparison.xlsx').read_bytes(), b'previous')
        self.assertEqual({p.name for p in exports.iterdir()}, {'comparison.xlsx', 'sources.json'})

    def test_legacy_scan_database_cannot_be_compared(self):
        from deepsink import task_store
        task_store.is_legacy.return_value = True
        with contextlib.redirect_stderr(io.StringIO()) as error:
            code = main(['export', '--format', 'comparison', '--db', 'unused.db', '--output', str(self.output)])
        self.assertEqual(code, 2)
        self.assertIn('迁移', error.getvalue())
        task_store.select_tasks.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_plan_export_has_one_sheet_each_and_reuses_shared_baseline(self):
        plans = [dict(plan_id='planA', title='尺度对照', task_ids=['task-one']), dict(plan_id='planB', title='可靠性对照', task_ids=['task-one', 'task-two'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans), contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['export', '--format', 'comparison', '--plan', 'planB', 'planA', 'planB', '--extra', 'json', '--db', 'unused.db', '--output', str(self.output)])
        self.assertEqual(code, 0)
        receipt = json.loads(stream.getvalue())
        self.assertEqual(receipt['rows'], 2)
        self.assertEqual([(p['plan_id'], p['rows']) for p in receipt['plans']], [('planB', 2), ('planA', 1)])
        from openpyxl import load_workbook
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ['planB', 'planA'])
        for name, count in [('planB', 2), ('planA', 1)]:
            sheet = book[name]
            self.assertEqual(sheet.max_row, 2 + count)
            self.assertEqual(sheet.freeze_panes, 'D3' if name == 'planB' else 'C3')
            self.assertTrue(sheet['C1' if name == 'planA' else 'D1'].font.bold)
            self.assertEqual(sheet['C3' if name == 'planA' else 'D3'].number_format, '0.000')
        self.assertEqual(book['planA']['A3'].value, 'V3')
        self.assertIn('run_one', book['planA']['C3'].comment.text)
        self.assertEqual(book['planA']['C3'].value, 2.5)
        self.assertEqual(book['planA']['D3'].value, 12.5)
        report = json.loads((self.output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual([p['plan_id'] for p in report['plans']], ['planB', 'planA'])
        self.assertEqual(report['plans'][1]['rows'][0]['run_id'], 'run_one')
        self.assertEqual(len(report['rows']), 2)
        self.assertEqual({p.name for p in self.output.iterdir()}, {'comparison.xlsx', 'sources.json'})

    def test_excel_defaults_to_same_plan_sheets_as_bare_plan_flag(self):
        plans = [dict(plan_id='planA', title='尺度对照', task_ids=['task-one']), dict(plan_id='planB', title='可靠性对照', task_ids=['task-two'])]
        bare = self.output.parent / 'bare'
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans), contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['export', '--format', 'comparison', '--plan', '--db', 'unused.db', '--output', str(bare)])
        self.assertEqual(code, 0)
        self.assertEqual([p['plan_id'] for p in json.loads(stream.getvalue())['plans']], ['planA', 'planB'])
        omitted = self.output.parent / 'omitted'
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans), contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['export', '--format', 'comparison', '--db', 'unused.db', '--output', str(omitted)])
        self.assertEqual(code, 0)
        self.assertEqual([p['plan_id'] for p in json.loads(stream.getvalue())['plans']], ['planA', 'planB'])

    def test_single_sheet_unifies_shared_runs_and_tracks_plan_per_dataset(self):
        from openpyxl import load_workbook
        tasks = sample()
        tasks[1]['dataset'] = 'PEMS08'
        other = copy.deepcopy(tasks[1])
        other['task_id'] = 'task-perf'
        other['runs'][0]['run_id'] = 'run_perf'
        plans = [dict(plan_id='a', title='主对比', task_ids=['task-one', 'task-two']), dict(plan_id='b', title='消融', task_ids=['task-one']), dict(plan_id='perf', title='性能', task_ids=['task-perf'], include_in_comparison=False)]
        with mock.patch('deepsink.task_store.select_tasks', return_value=[*tasks, other]), mock.patch('deepsink.plan_store.select_plans', return_value=plans), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['export', '--format', 'comparison', '--single-sheet', '--db', 'unused.db', '--output', str(self.output), '--extra', 'json']), 0)
        book = load_workbook(self.output / 'comparison_merged.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ['comparison'])
        sheet = book.active
        self.assertEqual(sheet.max_row, 3)
        self.assertEqual((sheet['I1'].value, sheet['I3'].value), ('Plan', 'a\nb'))
        self.assertIn('run_one', sheet['C3'].comment.text)
        self.assertIn('Plan: a, b', sheet['C3'].comment.text)
        self.assertEqual((sheet['C3'].value, sheet['F3'].value), (2.5, 6.5))
        self.assertTrue(sheet['F3'].comment.text.endswith('Plan: a'))
        metadata = json.loads((self.output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual([p['sheet_name'] for p in metadata['plans']], ['comparison', 'comparison'])
        self.assertEqual(len(metadata['rows']), 2)

    def test_single_sheet_preserves_plan_factors_and_same_seed_servers(self):
        from openpyxl import load_workbook
        plans = [dict(plan_id='a', title='计划', body='```comparison\n{"factors":{"LR":{"task-one":0.1,"task-two":0.1}}, "summary_seeds":[42,43]}\n```', task_ids=['task-one', 'task-two'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            export_results('unused.db', self.output, 'xlsx', plans=['a'], single_sheet=True)
        book = load_workbook(self.output / 'comparison_merged.xlsx')
        self.addCleanup(book.close)
        sheet = book.active
        self.assertEqual([c.value for c in sheet[1]][:4], ['Model', 'Condition', 'LR', 'Server'])
        self.assertEqual({(sheet.cell(i, 3).value, sheet.cell(i, 4).value, sheet.cell(i, 5).value) for i in (3, 4)}, {(0.1, 'old', 2.5), (0.1, 'new', 6.5)})

    def test_all_plans_alias_expands_and_deduplicates(self):
        plans = [dict(plan_id='planA', title='尺度对照', task_ids=['task-one']), dict(plan_id='planB', title='可靠性对照', task_ids=['task-two'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            receipt = export_results('unused.db', self.output, 'xlsx', plans=['0'], extras=['json'])
        self.assertEqual([p['plan_id'] for p in receipt['plans']], ['planA', 'planB'])
        from openpyxl import load_workbook
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ['planA', 'planB'])
        mixed = self.output.parent / 'mixed'
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            receipt = export_results('unused.db', mixed, 'xlsx', plans=['planB', '0'])
        self.assertEqual([p['plan_id'] for p in receipt['plans']], ['planB', 'planA'])

    def test_plan_filter_excludes_unlinked_tasks_and_reports_unknown_id(self):
        plans = [dict(plan_id='selected', title='只选一个实验', task_ids=['task-one'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            receipt = export_results('unused.db', self.output, 'xlsx', plans=['selected'], servers=['old'], horizon=3, extras=['json'])
        self.assertEqual(receipt['rows'], 1)
        report = json.loads((self.output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual(report['scope'], 'horizon_3')
        self.assertEqual(report['plans'][0]['rows'][0]['server_id'], 'old')
        missing_output = self.output.parent / 'missing'
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans), contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(main(['export', '--format', 'comparison', '--plan', 'selected', 'typo', '--db', 'unused.db', '--output', str(missing_output)]), 2)
        self.assertIn('计划不存在：typo', error.getvalue())
        self.assertFalse(missing_output.exists())

    def test_empty_plans_are_omitted_and_missing_metrics_are_explained(self):
        plans = [dict(plan_id='empty', title='没有任务', task_ids=[]), dict(plan_id='no-h3', title='缺指标', task_ids=['task-two']), dict(plan_id='valid', title='有结果', task_ids=['task-one'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            receipt = export_results('unused.db', self.output, 'xlsx', plans=['empty', 'no-h3', 'valid'], horizon=3, extras=['json'])
        self.assertEqual(receipt['rows'], 1)
        self.assertEqual([plan['plan_id'] for plan in receipt['plans']], ['valid'])
        self.assertEqual([plan['plan_id'] for plan in receipt['skipped_plans']], ['empty', 'no-h3'])
        from openpyxl import load_workbook
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ['valid'])
        report = json.loads((self.output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual(report['plans'][1]['skipped'][0]['reason'], '没有 horizon_3 指标')
        self.assertEqual(report['plans'][0]['skipped'][0]['reason'], '计划没有关联任务')

    def test_export_with_only_empty_plans_does_not_create_placeholder_workbook(self):
        plans = [dict(plan_id='empty', title='没有任务', task_ids=[]), dict(plan_id='no-h3', title='缺指标', task_ids=['task-two'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            with self.assertRaisesRegex(ValueError, '均没有符合筛选条件的完整指标'):
                export_results('unused.db', self.output, 'xlsx', plans=['empty', 'no-h3'], horizon=3)
        self.assertFalse(self.output.exists())

    def test_plan_csv_and_latex_apply_same_filter_and_deduplicate_shared_tasks(self):
        plans = [dict(plan_id='a', title='a', task_ids=['task-one']), dict(plan_id='b', title='b', task_ids=['task-one'])]
        for fmt in ('csv', 'latex'):
            output = self.output.parent / fmt
            with self.subTest(fmt=fmt), mock.patch('deepsink.plan_store.select_plans', return_value=plans):
                receipt = export_results('unused.db', output, fmt, plans=['a', 'b'], extras=['json'])
            self.assertEqual(receipt['rows'], 1)
            report = json.loads((output / 'sources.json').read_text(encoding='utf-8'))
            self.assertEqual([p['rows'][0]['run_id'] for p in report['plans']], ['run_one', 'run_one'])

    def test_server_filter_with_no_remaining_plan_results_skips_workbook(self):
        plans = [dict(plan_id='=empty', title='=1+1', task_ids=['task-one'])]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            with self.assertRaisesRegex(ValueError, '均没有符合筛选条件的完整指标'):
                export_results('unused.db', self.output, 'xlsx', plans=['=empty'], servers=['new'])
        self.assertFalse(self.output.exists())

    def test_comparison_flag_excludes_only_tasks_exclusive_to_disabled_plans(self):
        from deepsink.comparison import load_results
        plans = [dict(plan_id='perf', title='性能', task_ids=['task-one', 'task-two'], include_in_comparison=False), dict(plan_id='acc', title='精度', task_ids=['task-two'], include_in_comparison=True)]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            for selection in ([], ['0'], ['perf', 'acc']):
                _, rows, _ = load_results('unused.db', plans=selection)
                self.assertEqual([r['task_id'] for r in rows], ['task-two'])
            with self.assertRaisesRegex(ValueError, '均未参与'):
                load_results('unused.db', plans=['perf'])
            receipt = export_results('unused.db', self.output, 'xlsx', plans=['0'], extras=['csv', 'json'])
        self.assertEqual([p['plan_id'] for p in receipt['plans']], ['acc'])
        self.assertEqual(receipt['rows'], 1)

    def test_plan_sheet_names_handle_excel_limits_and_case_insensitive_collisions(self):
        identities = ['long/' + 'a' * 40, 'long:' + 'a' * 40, 'CASE', 'case', 'History', "'quoted'"]
        plans = [dict(plan_id=identity, title='计划', task_ids=['task-one']) for identity in identities]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans):
            receipt = export_results('unused.db', self.output, 'xlsx', plans=identities)
        from openpyxl import load_workbook
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(len(book.sheetnames), len(identities))
        self.assertEqual(book.sheetnames, [p['sheet_name'] for p in receipt['plans']])
        self.assertEqual(len({name.casefold() for name in book.sheetnames}), len(identities))
        self.assertTrue(all(len(name) <= 31 and '/' not in name and ':' not in name for name in book.sheetnames))

    def test_later_plan_writer_failure_does_not_publish_partial_workbook(self):
        from llm_tfp import pdDataFrame2excel
        plans = [dict(plan_id='a', title='a', task_ids=['task-one']), dict(plan_id='b', title='b', task_ids=['task-two'])]
        calls = []
        def fail_second(*args, **kwargs):
            calls.append(kwargs.get('sheet_name'))
            if len(calls) == 2:
                raise RuntimeError('第二张表写入失败')
            return pdDataFrame2excel(*args, **kwargs)
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans), mock.patch('llm_tfp.pdDataFrame2excel', side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, '第二张表'):
                export_results('unused.db', self.output, 'xlsx', plans=['a', 'b'])
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_compact_duplicate_labels_keep_each_run_and_original_csv(self):
        tasks = sample()
        tasks[1]['runs'][0].update(server_id='old', input_len=12)
        with mock.patch('deepsink.task_store.select_tasks', return_value=tasks):
            export_results('unused.db', self.output, 'xlsx', extras=['csv'])
        from openpyxl import load_workbook
        from llm_tfp import Results
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        sheet = book.active
        self.assertEqual([sheet.cell(1, c).value for c in range(1, 6)], ['Model', 'Condition', 'run_id', 'SD', None])
        self.assertEqual([sheet.cell(r, 1).value for r in (3, 4)], ['V3', 'V3'])
        self.assertEqual([sheet.cell(r, 2).value for r in (3, 4)], ['no_smoother', 'no_smoother'])
        self.assertEqual({sheet.cell(r, 3).value: sheet.cell(r, 4).value for r in (3, 4)}, {'run_one': 2.5, 'run_two': 6.5})
        self.assertEqual(sheet['C3'].data_type, 's')
        self.assertFalse(sheet['C3'].font.bold)
        restored = Results.from_csv(self.output / 'results.csv', keep_default_na=False)
        self.assertEqual(len({result.model for result in restored}), 2)
        self.assertTrue(all('run_' in result.model for result in restored))

    def test_display_preserves_database_conditions_and_never_infers_from_config_paths(self):
        from deepsink.comparison_layout import comparison_view
        results, rows, _ = build_results(sample())
        rows[0].update(model='FutureModel', condition='去 smoother，去 reliability', seed=None, config_path='checkpoints/A0_gwnet_only/cfg.txt')
        rows[1].update(model='STMetaRAFTFusionReliabilityV3', condition=None, config_path='checkpoints/STMetaRAFTFusionReliabilityV3_strict_ablation/A7_full_v3/seed_42/cfg.txt')
        _, labels, _, _ = comparison_view(results, rows, {}, ())
        self.assertEqual(list(labels['Model']), ['FutureModel', 'STMetaRAFTFusionReliabilityV3'])
        self.assertEqual(list(labels['Condition']), ['去 smoother，去 reliability', None])
        self.assertEqual(labels.iloc[1]['run_id'], 'run_two')

    def test_datasets_share_rows_with_different_metadata_and_preserve_each_source(self):
        tasks = sample()
        tasks[1].update(dataset='PEMS08', seed=44)
        tasks[0]['dataset'] = 'PEMS03'
        for task in copy.deepcopy(tasks):
            task.update(condition='三尺度', task_id=task['task_id'] + '-multi')
            task['runs'][0]['run_id'] += '-multi'
            tasks.append(task)
        with mock.patch('deepsink.task_store.select_tasks', return_value=tasks):
            export_results('unused.db', self.output, 'xlsx')
        from openpyxl import load_workbook
        with (self.output / 'comparison.xlsx').open('rb') as source:
            book = load_workbook(source)
        self.addCleanup(book.close)
        sheet = book.active
        self.assertEqual(sheet.max_row, 4)
        self.assertEqual([sheet[c].value for c in ('C1', 'F1')], ['PEMS03', 'PEMS08'])
        for index, suffix in ((3, ''), (4, '-multi')):
            self.assertEqual([cell.value for cell in sheet[index][2:]], [2.5, 12.5, 4.5, 6.5, 25, 8.5])
            self.assertIn('run_one' + suffix + ' | seed=42 | old', sheet.cell(index, 3).comment.text)
            self.assertIn('run_two' + suffix + ' | seed=44 | new', sheet.cell(index, 6).comment.text)

    def test_plan_rules_split_by_factor_and_aggregate_only_declared_repeats(self):
        from openpyxl import load_workbook
        tasks = sample()
        tasks[1]['seed'] = 44
        tasks[1]['runs'][0].update(server_id='old', input_len=12)
        tasks.append(copy.deepcopy(tasks[0]))
        rules = {'raw': {}, 'summary': {'summary_seeds': [42, 44]}, 'unpaired': {'summary_seeds': [42, 43, 44]}, 'by-lr': {'factors': {'LR': {'task-one': 0.1, 'task-two': 0.2}}, 'summary_seeds': [42, 44]}}
        plans = [dict(plan_id=name, title=name, task_ids=['task-one', 'task-two'], body='```comparison\n' + json.dumps(rule) + '\n```') for name, rule in rules.items()]
        with mock.patch('deepsink.plan_store.select_plans', return_value=plans), mock.patch('deepsink.task_store.select_tasks', return_value=tasks):
            receipt = export_results('unused.db', self.output, 'xlsx', plans=['0'])
        self.assertEqual(receipt['rows'], 2)
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual([book['raw'][c].value for c in ('C3', 'C4')], [42, 44])
        self.assertEqual(book['unpaired'].max_row, 4)
        self.assertEqual(book['by-lr'].max_row, 4)
        self.assertEqual([book['by-lr'][c].value for c in ('C3', 'C4')], [0.1, 0.2])
        summary = book['summary']
        stats = {summary.cell(2, cell.column).value: cell for cell in summary[3] if summary.cell(2, cell.column).value}
        self.assertEqual((summary.max_row, stats['MAE'].value, stats['n'].value), (3, 4.5, 2))
        self.assertAlmostEqual(stats['MAE SD'].value, 8 ** 0.5)
        self.assertIn('run_one', stats['MAE'].comment.text)
        self.assertIn('run_two', stats['MAE'].comment.text)

    def test_full_labels_preserve_legacy_excel_layout(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['export', '--format', 'comparison', '--labels', 'full', '--db', 'unused.db', '--output', str(self.output)]), 0)
        from openpyxl import load_workbook
        book = load_workbook(self.output / 'comparison.xlsx')
        self.addCleanup(book.close)
        self.assertEqual(book.active['A1'].value, 'model')
        self.assertIn('run_', book.active['A3'].value)
        self.assertEqual(book.active.freeze_panes, 'B3')

    def test_explicit_labels_cannot_silently_affect_text_exports(self):
        with contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(main(['export', '--format', 'comparison', '--comparison-format', 'csv', '--labels', 'compact', '--db', 'unused.db', '--output', str(self.output)]), 2)
        self.assertIn('Excel', error.getvalue())
        self.assertFalse(self.output.exists())

    def test_old_library_has_upgrade_hint_and_no_partial_output(self):
        def old_writer(frame, output, sheet_name='baselines'):
            raise AssertionError('应在未知关键字参数处失败')
        with mock.patch('llm_tfp.pdDataFrame2excel', side_effect=old_writer), self.assertRaisesRegex(ValueError, 'llm_tfp.*更新'):
            export_results('unused.db', self.output, 'xlsx')
        self.assertFalse(self.output.exists())


class SingleSheetRuleTests(unittest.TestCase):
    def test_conflicting_seed_declarations_keep_runs_expanded(self):
        """多个计划对重复组的声明不一致时不跨声明混算，保留逐运行展开。"""
        from deepsink.comparison_layout import single_sheet_rules

        def group(plan_id, seeds):
            body = '' if seeds is None else '```comparison\n' + json.dumps({'summary_seeds': seeds}) + '\n```'
            return dict(plan_id=plan_id, body=body, rows=[dict(run_id='run-' + plan_id, task_id='task-one', seed=42, server_id='old', input_len=12, output_len=12)])

        self.assertEqual(single_sheet_rules([group('a', [42, 43]), group('b', [42, 44])]), ({}, ()))
        factors, seeds = single_sheet_rules([group('a', [42, 43]), group('b', None)])
        self.assertEqual((factors, seeds), ({}, (42, 43)))


def custom_sample():
    """三条同 seed 运行、缺一侧 horizon、同 seed 多条与未知窗口的自选样例。"""
    def task(task_id, seed, run_id, server, metrics=None):
        return dict(task_id=task_id, name=task_id, model='V3', dataset='SD', seed=seed, status='completed', condition='full', runs=[dict(run_id=run_id, server_id=server, metrics={'overall': {'MAE': 2.0, 'MAPE': 0.1, 'RMSE': 3.0}, 'horizon_3': {'MAE': 1.0, 'MAPE': 0.05, 'RMSE': 2.0}} if metrics is None else metrics, input_len=12, output_len=12, epoch_budget=200, status='completed', audit_meta={'passed': True}, resumed_from=None)])
    return [task('base', 42, 'run-base', 'old'), task('seed43', 43, 'run-43', 'old'), task('seed42b', 42, 'run-42b', 'new'), task('half', 42, 'run-half', 'old', metrics={'overall': {'MAE': 4.0, 'MAPE': 0.2, 'RMSE': 5.0}}), task('empty', 42, 'run-none', 'old', metrics={}), task('unknown', None, 'run-unknown', 'old')]


class CustomComparisonTests(unittest.TestCase):
    def test_same_seed_pairs_and_mismatch_is_reported_not_silent(self):
        """同 seed 候选与基准配对；seed 不一致或未知时只列数值并明确说明原因。"""
        from deepsink.comparison import custom_comparison
        data = custom_comparison(custom_sample(), runs=['run-base', 'run-43', 'run-42b', 'run-half', 'run-unknown'], base='run-base')
        self.assertEqual(data['scopes'], ['overall', 'horizon_3'])
        self.assertEqual(data['mape_unit'], 'percent')
        rows = {row['run_id']: row for row in data['runs']}
        self.assertTrue(rows['run-base']['baseline'])
        self.assertFalse(rows['run-43']['paired'])
        self.assertIn('seed 不一致：候选 43，基准 42', rows['run-43']['pair_reason'])
        self.assertIsNone(rows['run-43']['deltas']['overall'])
        self.assertFalse(rows['run-42b']['paired'])
        self.assertIn('执行机 不一致', rows['run-42b']['pair_reason'])
        self.assertIsNone(rows['run-42b']['deltas']['overall'])
        self.assertTrue(rows['run-half']['paired'])
        self.assertEqual(rows['run-half']['deltas']['overall'], {'MAE': 2.0, 'MAPE': 10.0, 'RMSE': 2.0})
        self.assertFalse(rows['run-unknown']['paired'])
        self.assertIn('seed 未知', rows['run-unknown']['pair_reason'])
        self.assertEqual(rows['run-base']['deltas']['overall'], None)

    def test_incompatible_and_unknown_conditions_never_produce_deltas(self):
        """跨数据集、执行机、窗口、预算或未知元数据保留原值，所有预测步的差值均留空。"""
        from deepsink.comparison import custom_comparison
        for key, value, label in [('dataset', 'GLA', '数据集'), ('dataset', None, '数据集'), ('server_id', 'new', '执行机'), ('server_id', None, '执行机'), ('input_len', 6, '输入长度'), ('input_len', 0, '输入长度'), ('output_len', 6, '输出长度'), ('output_len', None, '输出长度'), ('epoch_budget', 100, '训练预算'), ('epoch_budget', None, '训练预算')]:
            with self.subTest(key=key, value=value):
                tasks = custom_sample()
                target = tasks[3] if key == 'dataset' else tasks[3]['runs'][0]
                target[key] = value
                row = custom_comparison(tasks, runs=['run-base', 'run-half'])['runs'][1]
                self.assertFalse(row['paired'])
                self.assertIn(label, row['pair_reason'])
                if value is not None or key != 'dataset':
                    self.assertEqual(row['values']['overall']['MAE'], 4.0)
                self.assertTrue(all(value is None for value in row['deltas'].values()))

    def test_pair_kind_separates_unknown_metadata_from_mismatch(self):
        """配对不合格分两类：判据取值未知属元数据不足，取值不同属口径不同，供页面分色与分组计数。"""
        from deepsink.comparison import custom_comparison
        tasks = custom_sample()
        tasks[3]['runs'][0]['input_len'] = None
        tasks[2]['runs'][0]['server_id'] = 'new'
        rows = {row['run_id']: row for row in custom_comparison(tasks, runs=['run-base', 'run-43', 'run-42b', 'run-half'], base='run-base')['runs']}
        self.assertEqual((rows['run-43']['pair_kind'], rows['run-43']['pair_label']), ('mismatch', 'seed'))
        self.assertEqual((rows['run-42b']['pair_kind'], rows['run-42b']['pair_label']), ('mismatch', '执行机'))
        self.assertEqual((rows['run-half']['pair_kind'], rows['run-half']['pair_label']), ('unknown', '输入长度'))
        self.assertIsNone(rows['run-base']['pair_kind'])
        self.assertIsNone(rows['run-base']['pair_label'])

    def test_duplicate_seed_only_counts_compatible_candidates(self):
        """跨服同 seed 不冒充同条件重复，兼容的重复则各自保留。"""
        from deepsink.comparison import custom_comparison
        tasks = custom_sample()
        first = custom_comparison(tasks, runs=['run-base', 'run-half', 'run-42b'])
        self.assertFalse(first['runs'][1]['duplicate_seed'])
        tasks[2]['runs'][0]['server_id'] = 'old'
        second = custom_comparison(tasks, runs=['run-base', 'run-half', 'run-42b'])
        self.assertTrue(all(row['duplicate_seed'] for row in second['runs'][1:]))

    def test_missing_side_unknown_window_and_missing_runs_are_explained(self):
        """基准或候选缺某个 horizon 时差值留空并给出原因；窗口未知照常展示；库外运行单列。"""
        from deepsink.comparison import custom_comparison
        tasks = custom_sample()
        tasks[0]['runs'][0]['input_len'] = None
        data = custom_comparison(tasks, runs=['run-base', 'run-half', 'run-none', 'ghost'], base='run-base')
        rows = {row['run_id']: row for row in data['runs']}
        self.assertEqual([item['run_id'] for item in data['missing']], ['ghost'])
        self.assertIsNone(rows['run-base']['input_len'])
        self.assertFalse(rows['run-half']['paired'])
        self.assertIn('输入长度 未知', rows['run-half']['pair_reason'])
        self.assertIsNone(rows['run-half']['deltas']['overall'])
        self.assertIsNone(rows['run-half']['values']['horizon_3'])
        self.assertEqual(rows['run-half']['reasons']['horizon_3'], '没有 horizon_3 指标')
        self.assertIsNone(rows['run-half']['deltas']['horizon_3'])
        self.assertIsNone(rows['run-none']['values']['overall'])
        self.assertIsNone(rows['run-none']['deltas']['overall'])
        with self.assertRaisesRegex(ValueError, '基准运行不在自选集合'):
            custom_comparison(tasks, runs=['run-43'], base='run-base')
        with self.assertRaisesRegex(ValueError, '请先选择'):
            custom_comparison(tasks, runs=[])

    def test_custom_matrix_ignores_conditions_only_without_conflicts(self):
        """忽略 condition 时无冲突的模型合成一行并说明合并了哪些 condition；有冲突的模型仍逐 condition 分行并说明原因。"""
        from deepsink.comparison import custom_comparison, custom_matrix, custom_matrix_markdown
        tasks = [self.custom_task(0, 'SD', 42, 'run-sd', 'old', 2.0, '三尺度'), self.custom_task(1, 'GBA', 42, 'run-gba', 'old', 4.0, '去 smoother')]
        data = custom_comparison(tasks, runs=['run-sd', 'run-gba'], base='run-sd')
        merged = custom_matrix(data, scope='overall', view='value', ignore_condition=True)
        self.assertEqual(len(merged['rows']), 1)
        # 合并成功的行键只剩模型，Condition 列整体收起；悬停用行级列表说明合并了哪些 condition。
        self.assertNotIn('Condition', merged['rows'][0]['label'])
        self.assertEqual(merged['rows'][0]['conditions'], ['三尺度', '去 smoother'])
        self.assertNotIn('Condition', custom_matrix_markdown(dict(merged, view='value')).splitlines()[0])
        conflict = [self.custom_task(0, 'SD', 42, 'run-a', 'old', 2.0, 'full'), self.custom_task(1, 'SD', 43, 'run-b', 'old', 4.0, 'light')]
        blocked = custom_matrix(custom_comparison(conflict, runs=['run-a', 'run-b'], base='run-a'), scope='overall', view='value', ignore_condition=True)
        self.assertEqual(sorted(row['label']['Condition'] for row in blocked['rows']), ['full', 'light'])
        self.assertIn('SD 数据集存在多个 condition 未忽略', blocked['rows'][0]['note'])
        self.assertEqual(blocked['rows'][0]['conditions'], [])
        # 不勾选时仍按 condition 分行，也不给「未忽略」说明，只有勾选且冲突时才提示。
        plain = custom_matrix(data, scope='overall', view='value')
        self.assertEqual(len(plain['rows']), 2)
        self.assertEqual(plain['rows'][0]['conditions'], [])
        split_plain = custom_matrix(custom_comparison(conflict, runs=['run-a', 'run-b'], base='run-a'), scope='overall', view='value')
        self.assertTrue(all(not row['note'] for row in split_plain['rows']))

    def test_custom_matrix_marks_by_displayed_value_and_ties(self):
        """最优/次优按显示值排名：两位小数后相同的两行并列最优，不因原始精度被拆开。"""
        from deepsink.comparison import custom_comparison, custom_matrix, custom_matrix_markdown
        tasks = [self.custom_task(0, 'SD', 42, 'run-a', 'old', 1.004, model='A'), self.custom_task(1, 'SD', 43, 'run-b', 'old', 1.0031, model='B'), self.custom_task(2, 'SD', 44, 'run-c', 'old', 3.0, model='C')]
        data = custom_comparison(tasks, runs=['run-a', 'run-b', 'run-c'], base='run-a')
        markdown = custom_matrix_markdown(dict(custom_matrix(data, scope='overall', view='value'), view='value'))
        self.assertEqual(markdown.count('**1.00**'), 2)
        self.assertIn('<u>3.00</u>', markdown)

    def test_custom_api_export_and_download_share_one_payload(self):
        """页面接口、JSON 导出与下载接口使用同一份自选口径；Excel 首张合并表与页面同构，另附逐运行与差值页。"""
        from deepsink.comparison import export_custom
        from deepsink.web.service import custom_data, export_download
        runs = ['run-base', 'run-43', 'run-42b']
        with mock.patch('deepsink.task_store.is_legacy', return_value=False), mock.patch('deepsink.task_store.select_tasks', return_value=custom_sample()), mock.patch('deepsink.plan_store.select_plans', return_value=[]):
            payload = custom_data('unused.db', {'runs': [','.join(runs)], 'base': ['run-base'], 'icond': ['0']})
            name, media, body = export_download('unused.db', {'mode': ['custom'], 'format': ['json'], 'runs': [','.join(runs)], 'base': ['run-base'], 'icond': ['0']})
            md_name, md_media, md_body = export_download('unused.db', {'mode': ['custom'], 'format': ['markdown'], 'runs': [','.join(runs)], 'base': ['run-base'], 'digits': ['2'], 'custom_view': ['value'], 'icond': ['0']})
            csv_body = export_custom('unused.db', runs=runs, base='run-base', fmt='csv').decode('utf-8-sig')
            book = export_custom('unused.db', runs=runs, base='run-base', fmt='xlsx')
            # 缺 icond 时按不忽略 condition 处理：同一模型的 Condition 列按条件分行保留。
            self.assertIn('Condition', custom_data('unused.db', {'runs': [','.join(runs)]})['rows'][0]['label'])
            for params, reason in [({'mode': ['custom'], 'format': ['markdown'], 'runs': [','.join(runs)], 'custom_view': ['raw']}, '自选视图'), ({'mode': ['custom'], 'format': ['markdown'], 'runs': [','.join(runs)], 'digits': ['1']}, 'digits')]:
                with self.subTest(params=params), self.assertRaisesRegex(ValueError, reason):
                    export_download('unused.db', params)
        self.assertEqual(json.loads(body), payload)
        self.assertEqual((name, media), ('custom-3-runs-overall-matrix-value.json', 'application/json; charset=utf-8'))
        self.assertEqual((md_name, md_media), ('custom-3-runs-overall-matrix-value.md', 'text/markdown; charset=utf-8'))
        self.assertEqual(payload['columns'], [['SD', 'MAE'], ['SD', 'MAPE'], ['SD', 'RMSE']])
        # 默认按执行机分行：同一（模型 × 条件）在新旧两台机器上各占一行，server 列用于区分行。
        self.assertEqual([row['label'] for row in payload['rows']], [{'Model': 'V3', 'Condition': 'full', 'Server': 'new'}, {'Model': 'V3', 'Condition': 'full', 'Server': 'old'}])
        self.assertFalse(any(row['mixed'] for row in payload['rows']))
        self.assertEqual([row['seeds'] for row in payload['rows']], [{'SD': [42]}, {'SD': [42, 43]}])
        self.assertIn('SD MAE', md_body.decode('utf-8'))
        self.assertIn('| V3 | full | old |', md_body.decode('utf-8'))
        self.assertNotIn('（混机）', md_body.decode('utf-8'))
        # 合并表 CSV 与页面同列：固定标签列后按数据集并排指标，缺值留空，不再带 n 与差值列。
        header = csv_body.splitlines()[0].split(',')
        self.assertEqual(header, ['Model', 'Condition', 'Server', 'SD-MAE', 'SD-MAPE (%)', 'SD-RMSE'])
        self.assertNotIn('delta', csv_body)
        self.assertIn('V3,full,old', csv_body)
        from io import BytesIO
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(book))
        self.addCleanup(workbook.close)
        self.assertEqual(workbook.sheetnames, ['merged', 'values', 'deltas'])
        self.assertEqual([workbook['merged'].cell(1, column).value for column in (1, 2, 3, 4)], ['Model', 'Condition', 'Server', 'SD'])
        self.assertEqual({str(item) for item in workbook['merged'].merged_cells.ranges}, {'A1:A2', 'B1:B2', 'C1:C2', 'D1:F1'})
        self.assertEqual([workbook['merged'].cell(2, column).value for column in (4, 5, 6)], ['MAE', 'MAPE (%)', 'RMSE'])
        self.assertEqual(workbook['values'].cell(2, 1).value, 'run-base')
        self.assertEqual(workbook['values'].cell(2, 12).value, '基准')
        self.assertEqual([cell.value for cell in workbook['deltas'][2]][:4], ['run-43', 43, '否', 'seed 不一致：候选 43，基准 42'])
        self.assertEqual([cell.value for cell in workbook['deltas'][3]][:4], ['run-42b', 42, '否', '执行机 不一致：候选 new，基准 old'])
        self.assertTrue(all(cell.value is None for cell in list(workbook['deltas'][3])[4:]))

    def test_custom_export_follows_baseline_switch(self):
        """关闭基准时导出与页面一致：合并表只给原值，文件名标 value；按运行视图仍可单独导出并省掉配对列。"""
        from deepsink.comparison import custom_comparison, custom_run_markdown, export_custom
        from deepsink.web.service import export_download
        runs = ['run-base', 'run-half', 'run-43']
        with mock.patch('deepsink.task_store.is_legacy', return_value=False), mock.patch('deepsink.task_store.select_tasks', return_value=custom_sample()), mock.patch('deepsink.plan_store.select_plans', return_value=[]):
            csv_body = export_custom('unused.db', runs=runs, base='run-base', fmt='csv', baseline=False).decode('utf-8-sig')
            name, media, body = export_download('unused.db', {'mode': ['custom'], 'format': ['markdown'], 'runs': [','.join(runs)], 'base': ['run-base'], 'baseline': ['0'], 'custom_view': ['delta'], 'digits': ['2']})
        self.assertEqual(csv_body.splitlines()[0].split(',')[:2], ['Model', 'Condition'])
        # 三条运行都在同一台机器上时服务器列不占位；Server 列只在跨机时出现。
        self.assertNotIn('Server', csv_body.splitlines()[0].split(','))
        self.assertNotIn('Δ', csv_body)
        self.assertTrue(name.endswith('-value.md'), name)
        self.assertIn('| Model |', body.decode('utf-8'))
        data = custom_comparison(custom_sample(), runs=runs, base='run-base')
        fixed = [cell.strip() for cell in custom_run_markdown(data, view='value', show_pairing=False).splitlines()[0].strip().strip('|').split('|')]
        self.assertEqual(fixed[:2], ['运行', 'Seed'])
        self.assertNotIn('角色', fixed)
        self.assertNotIn('配对', fixed)
        # 机器与开始时间是证据视图的固定列，关闭基准开关也不收起。
        self.assertIn('服务器', fixed)
        self.assertIn('时间', fixed)
        self.assertIn('Overall MAE', fixed)

    def test_custom_markdown_export_follows_page_values_and_marks(self):
        """自选合并表 Markdown 与页面同源：一个（模型 × 条件）一行，同机同 seed 先取均值再按 seed 聚合，不再单列 n。"""
        from deepsink.comparison import custom_comparison, custom_matrix, custom_matrix_markdown
        data = custom_comparison(custom_sample(), runs=['run-base', 'run-half', 'run-43'], base='run-base')
        cells = lambda line: [cell.strip() for cell in line.strip().strip('|').split('|')]
        lines = custom_matrix_markdown(dict(custom_matrix(data, scope='overall', view='value'), view='value')).splitlines()
        self.assertEqual(cells(lines[0]), ['Model', 'Condition', 'SD MAE', 'SD MAPE (%)', 'SD RMSE'])
        # seed 42 的两条同机运行先均值到 3，再与 seed 43 的 2 聚成 2.50；单行因此都是最优标注。
        self.assertEqual(cells(lines[2])[2:], ['**2.50**', '**12.50**', '**3.50**'])
        delta = custom_matrix_markdown(dict(custom_matrix(data, scope='overall', view='delta'), view='delta'))
        self.assertEqual(cells(delta.splitlines()[0]), ['Model', 'Condition', 'SD ΔMAE', 'SD MAPE Δ (pp)', 'SD ΔRMSE'])
        self.assertIn('**+2.00**', delta)
        zero = custom_matrix_markdown(dict(custom_matrix(data, scope='overall', view='value'), view='value'), digits=0)
        self.assertIn('**2.5** | **12.5** | **3.5**', zero)
        empty = custom_comparison(custom_sample(), runs=['run-none'])
        with self.assertRaisesRegex(ValueError, '可并排的指标'):
            custom_matrix_markdown(dict(custom_matrix(empty, scope='overall', view='value'), view='value'))

    def custom_task(self, index, dataset, seed, run_id, server, mae, condition='full', model='V3'):
        """造一条自选运行：指标由 MAE 推出来，便于核对并排、均值与标注。"""
        return dict(task_id=f't{index}', name=f't{index}', model=model, dataset=dataset, seed=seed, status='completed', condition=condition, runs=[dict(run_id=run_id, server_id=server, metrics={'overall': {'MAE': mae, 'MAPE': mae * 0.05, 'RMSE': mae + 1}}, input_len=12, output_len=12, epoch_budget=200, status='completed', audit_meta={'passed': True}, resumed_from=None)])

    def test_custom_matrix_puts_datasets_side_by_side_and_leaves_missing_cells_blank(self):
        """同一行里数据集并排显示，没有运行的数据集留破折号。"""
        from deepsink.comparison import custom_comparison, custom_matrix, custom_matrix_markdown
        tasks = [self.custom_task(0, 'SD', 42, 'run-sd', 'old', 2.0), self.custom_task(1, 'CA', 42, 'run-ca', 'old', 1.0)]
        data = custom_comparison(tasks, runs=['run-sd', 'run-ca'], base='run-sd')
        matrix = custom_matrix(data, scope='overall', view='value')
        self.assertEqual(matrix['columns'], [['SD', 'MAE'], ['SD', 'MAPE'], ['SD', 'RMSE'], ['CA', 'MAE'], ['CA', 'MAPE'], ['CA', 'RMSE']])
        self.assertEqual(len(matrix['rows']), 1)
        self.assertEqual(matrix['rows'][0]['values'], [2.0, 10.0, 3.0, 1.0, 5.0, 2.0])
        apart = custom_comparison([self.custom_task(0, 'SD', 42, 'run-sd', 'old', 2.0), self.custom_task(1, 'CA', 42, 'run-ca', 'old', 1.0, 'other')], runs=['run-sd', 'run-ca'], base='run-sd')
        blank = custom_matrix(apart, scope='overall', view='value')
        self.assertEqual(len(blank['rows']), 2)
        self.assertEqual(blank['rows'][0]['values'][3:], [None, None, None])
        markdown = custom_matrix_markdown(dict(blank, view='value'))
        self.assertIn('| — | — | — |', markdown)

    def test_custom_matrix_splits_machines_by_default_and_merges_on_demand(self):
        """默认按执行机分行（不标混机），合并后跨机聚成一行、记录来源机器并参与最优/次优排名。"""
        from deepsink.comparison import custom_comparison, custom_matrix, custom_matrix_markdown
        tasks = [self.custom_task(0, 'SD', 42, 'run-old', 'old', 2.0), self.custom_task(1, 'SD', 42, 'run-new', 'new', 1.0), self.custom_task(2, 'SD', 42, 'run-solo', 'solo', 5.0, 'other')]
        data = custom_comparison(tasks, runs=['run-old', 'run-new', 'run-solo'], base='run-old')
        split = custom_matrix(data, scope='overall', view='value')
        self.assertEqual([(row['label']['Server'], row['values'][0], row['mixed']) for row in split['rows']], [('new', 1.0, False), ('old', 2.0, False), ('solo', 5.0, False)])
        markdown = custom_matrix_markdown(dict(split, view='value'))
        self.assertIn('| **1.00** |', markdown)
        self.assertIn('<u>2.00</u>', markdown)
        merged = custom_matrix(data, scope='overall', view='value', merge_servers=True)
        mixed = [row for row in merged['rows'] if row['mixed']][0]
        # 合并开启时整列服务器收起，来源机器只留在行元数据里。
        self.assertNotIn('Server', mixed['label'])
        self.assertEqual((mixed['values'][0], mixed['servers'], mixed['n']), (1.5, ['new', 'old'], {'SD': 2}))
        self.assertAlmostEqual(mixed['sd'][0], 0.7071067811865476)
        # 跨机合并行同样参与排名：1.50 加粗为最优，单机行 5.00 下划线为次优。
        text = custom_matrix_markdown(dict(merged, view='value'))
        self.assertIn('| **1.50** |', text)
        self.assertIn('<u>5.00</u>', text)
        self.assertNotIn('**5.00**', text)
        self.assertNotIn('（混机）', text)

    def test_custom_matrix_aggregates_duplicates_before_merging_seeds(self):
        """同一执行机同一 seed 的重复运行先取均值再参与 seed 聚合，样本数与标准差都按组后口径。"""
        from deepsink.comparison import custom_comparison, custom_matrix
        tasks = [self.custom_task(0, 'SD', 42, 'run-a', 'old', 2.0), self.custom_task(1, 'SD', 42, 'run-b', 'old', 4.0), self.custom_task(2, 'SD', 43, 'run-c', 'old', 6.0), self.custom_task(3, 'SD', 42, 'run-d', 'new', 1.0)]
        data = custom_comparison(tasks, runs=['run-a', 'run-b', 'run-c', 'run-d'], base='run-a')
        merged = custom_matrix(data, scope='overall', view='value', merge_servers=True)['rows'][0]
        # (old,42) 重复运行先均值到 3，(old,43) 为 6，(new,42) 为 1，再三个组等权平均。
        self.assertAlmostEqual(merged['values'][0], 10 / 3)
        self.assertEqual((merged['n'], merged['seeds'], merged['servers']), ({'SD': 3}, {'SD': [42, 43]}, ['new', 'old']))
        self.assertAlmostEqual(merged['sd'][0], 2.516611478423583)
        split = [row for row in custom_matrix(data, scope='overall', view='value')['rows'] if row['label'].get('Server') == 'old'][0]
        self.assertAlmostEqual(split['values'][0], 4.5)
        self.assertAlmostEqual(split['sd'][0], 2.1213203435596424)
        self.assertFalse(split['mixed'])

    def test_custom_matrix_condition_falls_back_to_plan_rule_then_original_model(self):
        """条件依次取运行登记、所属计划的 comparison 规则，最后落到「原始模型」并在行尾标注未标注。"""
        from deepsink.comparison import custom_comparison, custom_matrix
        tasks = [self.custom_task(0, 'SD', 42, 'run-solo', 'old', 2.0, None)]
        data = custom_comparison(tasks, runs=['run-solo'])
        plain = custom_matrix(data, scope='overall', view='value')
        self.assertEqual(plain['rows'][0]['label']['Condition'], '原始模型')
        self.assertEqual(plain['rows'][0]['note'], '条件未标注')
        plans = [dict(plan_id='plan-one', body='```comparison\n' + json.dumps({'factors': {'配置': {'t0': 'V3 输入 [0,1]'}}}) + '\n```')]
        ruled = custom_matrix(data, plans=plans, scope='overall', view='value')
        self.assertEqual(ruled['rows'][0]['label']['Condition'], 'V3 输入 [0,1]')
        self.assertEqual(ruled['rows'][0]['note'], '')

    def test_custom_filters_narrow_runs_and_server_column_follows_scope(self):
        """页头的 seed、实验模型、数据集与服务器筛选只收窄结果行；只剩一台机器时 Server 列自动收起。"""
        from deepsink.comparison import custom_comparison, custom_matrix, load_custom_view
        data = custom_comparison(custom_sample(), runs=['run-base', 'run-42b', 'run-43'], base='run-base')
        labels = custom_matrix(data, scope='overall', view='value')['rows']
        self.assertEqual([row['label'].get('Server') for row in labels], ['new', 'old'])
        self.assertNotIn('Seed', labels[0]['label'])
        single = [row for row in data['runs'] if row['seed'] == 43]
        single_labels = custom_matrix(dict(data, runs=single), scope='overall', view='value')['rows'][0]['label']
        self.assertNotIn('Server', single_labels)
        self.assertNotIn('Seed', single_labels)
        with mock.patch('deepsink.task_store.is_legacy', return_value=False), mock.patch('deepsink.task_store.select_tasks', return_value=custom_sample()), mock.patch('deepsink.plan_store.select_plans', return_value=[]):
            narrowed = load_custom_view('unused.db', runs=['run-base', 'run-43'], base='run-base', seeds=(43,))
            only_new = load_custom_view('unused.db', runs=['run-base', 'run-42b'], base='run-base', servers=('new',))
            empty = load_custom_view('unused.db', runs=['run-base', 'run-43'], base='run-base', datasets=('GLA',))
        self.assertEqual([row['run_id'] for row in narrowed['runs']], ['run-43'])
        self.assertEqual(narrowed['columns'], [['SD', 'MAE'], ['SD', 'MAPE'], ['SD', 'RMSE']])
        self.assertEqual([row['run_id'] for row in only_new['runs']], ['run-42b'])
        self.assertEqual(only_new['rows'][0]['label'], {'Model': 'V3', 'Condition': 'full'})
        self.assertEqual(empty['columns'], [])

    def test_custom_data_reads_merge_and_server_scope(self):
        """页面接口按 smerge 切换跨机合并，server 只保留勾选机器；合并行回传来源机器与 seed 列表。"""
        from deepsink.web.service import custom_data
        runs = ['run-base', 'run-43', 'run-42b']
        with mock.patch('deepsink.task_store.is_legacy', return_value=False), mock.patch('deepsink.task_store.select_tasks', return_value=custom_sample()), mock.patch('deepsink.plan_store.select_plans', return_value=[]):
            split = custom_data('unused.db', {'runs': [','.join(runs)], 'base': ['run-base']})
            merged = custom_data('unused.db', {'runs': [','.join(runs)], 'base': ['run-base'], 'smerge': ['1']})
            only_new = custom_data('unused.db', {'runs': [','.join(runs)], 'base': ['run-base'], 'server': ['new']})
        self.assertEqual([row['label'].get('Server') for row in split['rows']], ['new', 'old'])
        self.assertFalse(any(row['mixed'] for row in split['rows']))
        self.assertTrue(all(row['mixed'] for row in merged['rows']))
        self.assertEqual(merged['rows'][0]['servers'], ['new', 'old'])
        self.assertEqual(merged['rows'][0]['seeds'], {'SD': [42, 43]})
        self.assertEqual(only_new['rows'][0]['values'], [2.0, 10.0, 3.0])
        self.assertEqual(only_new['rows'][0]['n'], {'SD': 1})

    def test_custom_exports_show_sample_std_when_switched_on(self):
        """显示标准差时四种导出与页面同源：主数值下补 ±样本标准差（n−1），不足两个样本不加。"""
        from deepsink.comparison import _custom_workbook, custom_comparison, custom_matrix, custom_matrix_csv, custom_matrix_latex, custom_matrix_markdown
        tasks = [self.custom_task(0, 'SD', 42, 'run-a', 'old', 2.0), self.custom_task(1, 'SD', 43, 'run-b', 'old', 4.0)]
        full = custom_comparison(tasks, runs=['run-a', 'run-b'])
        data = dict(custom_matrix(full, scope='overall', view='value'), view='value', scopes=full['scopes'], metrics=full['metrics'], runs=full['runs'])
        self.assertIn('**3.00<br>±1.41**', custom_matrix_markdown(data, show_std=True))
        self.assertIn('3.0±1.4142135623730951', custom_matrix_csv(data, show_std=True).splitlines()[1])
        self.assertIn(r'3.00 $\pm$ 1.41', custom_matrix_latex(data, show_std=True))
        from io import BytesIO
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(_custom_workbook(data, show_std=True)))
        self.addCleanup(workbook.close)
        self.assertEqual(workbook['merged'].cell(3, 3).value, '3.00\n±1.41')
        self.assertEqual(workbook['merged'].cell(3, 5).value, '4.00\n±1.41')
        # 关闭开关时导出保持原来的单行数值，不带 ±。
        self.assertNotIn('±', custom_matrix_markdown(data))

    def test_custom_matrix_merges_selected_baselines_into_the_same_columns(self):
        """勾选的文献基准与自选运行合进同一张表，参与同列最优/次优，并标注来源。"""
        from deepsink.comparison import custom_comparison, custom_matrix, custom_matrix_markdown
        tasks = [self.custom_task(0, 'SD', 42, 'run-solo', 'old', 2.0)]
        data = custom_comparison(tasks, runs=['run-solo'])
        score = types.SimpleNamespace(evaluateResult=types.SimpleNamespace(mae=1.0, mape=5.0, rmse=2.0))
        sources = [dict(run_id=None, task_id=None, model='GWNet', dataset='SD', condition='2023AAAI基准模型', seed=None, server_id=None, status='文献', origin='baseline', scope='overall', year=2024, venue='AAAI')]
        matrix = custom_matrix(data, scope='overall', view='value', baselines=([score], sources))
        self.assertEqual([row['origin'] for row in matrix['rows']], ['baseline', 'own'])
        self.assertEqual(matrix['rows'][0]['values'], [1.0, 5.0, 2.0])
        markdown = custom_matrix_markdown(dict(matrix, view='value'))
        self.assertIn('GWNet（文献）', markdown)
        self.assertIn('| **1.00** | **5.00** | **2.00** |', markdown)
        self.assertIn('<u>2.00</u>', markdown)
        # 不展示 Condition 列时，文献基准模型名补年份与会议；Condition 可见时保持原名。
        merged = custom_matrix(data, scope='overall', view='value', baselines=([score], sources), ignore_condition=True)
        self.assertNotIn('Condition', merged['rows'][0]['label'])
        self.assertEqual(merged['rows'][0]['label']['Model'], 'GWNet（2024 AAAI）')
        bare = custom_matrix(data, scope='overall', view='value', baselines=([score], [dict(sources[0], year=None, venue=None)]), ignore_condition=True)
        self.assertEqual(bare['rows'][0]['label']['Model'], 'GWNet')


class ComparisonRulesPreviewTests(unittest.TestCase):
    def test_valid_rules_preview_lists_factors_and_seeds(self):
        from deepsink.web.service import plan_rules_preview
        plan = dict(plan_id='p', body='说明\n```comparison\n{"factors":{"LR":{"task-a":0.1},"Server":"server_id"},"summary_seeds":[42,43]}\n```\n结尾')
        preview = plan_rules_preview(plan)
        self.assertIsNone(preview['error'])
        self.assertEqual([(item['title'], item['field'], item['values']) for item in preview['factors']], [('LR', None, [dict(task_id='task-a', value=0.1)]), ('Server', 'server_id', [])])
        self.assertEqual(preview['seeds'], [42, 43])

    def test_invalid_rules_report_line_and_column_on_both_sides(self):
        """解析失败的具体错误与行列位置由同一函数生成，计划详情和结果页展示同一段文字。"""
        from deepsink.web.service import plan_rules_preview
        plan = dict(plan_id='p', body='说明\n```comparison\n{"factors": {,}}\n```')
        first, second = plan_rules_preview(plan), plan_rules_preview(plan)
        self.assertEqual(first, second)
        self.assertIn('comparison 规则无效', first['error'])
        self.assertRegex(first['error'], r'第 3 行第 \d+ 列')
        self.assertIn('JSON 解析失败', first['error'])
        broken = dict(plan_id='q', body='```comparison\n{"summary_seeds":[42]}\n```')
        self.assertRegex(plan_rules_preview(broken)['error'], r'第 1 行 comparison 代码块')
        self.assertIn('summary_seeds', plan_rules_preview(broken)['error'])
        unclosed = dict(plan_id='r', body='```comparison\n{"summary_seeds":[42,43]}\n')
        self.assertIn('结束', plan_rules_preview(unclosed)['error'])


if __name__ == '__main__':
    unittest.main()
