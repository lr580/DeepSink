"""检查文献基准集的只读接口、口径标注，以及并入对比表与导出时的来源区分。"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deepsink.baselines import BASELINE_SETS, baseline_data, baseline_selection, extend_results


HAS_LIBRARY = importlib.util.find_spec('llm_tfp') is not None
HAS_OPENPYXL = importlib.util.find_spec('openpyxl') is not None


def task_sample():
    """一份自有运行：用于确认并入基准后覆盖数、待补项与来源行都不变。"""
    return [dict(task_id='task-one', name='V3 run', model='V3', dataset='GLA', seed=42, status='completed', condition='full', runs=[dict(run_id='run_one', server_id='new', metrics={'overall': {'MAE': 20.0, 'MAPE': 0.15, 'RMSE': 33.0}}, input_len=12, output_len=12, status='completed', audit_meta={'passed': True}, resumed_from=None)])]


def plan_sample():
    return [dict(plan_id='A', title='主对比', body='', task_ids=['task-one'])]


@unittest.skipUnless(HAS_LIBRARY, '当前环境未安装可选 llm_tfp 库')
class BaselineSetTests(unittest.TestCase):
    def test_largest_keeps_the_preset_conditions_and_percent_mape(self):
        data = baseline_data('largest')
        self.assertEqual(data['datasets'], ['SD', 'GBA', 'GLA', 'CA'])
        self.assertIn('6:2:2', data['filter_text'])
        self.assertIn('2019', data['filter_text'])
        self.assertIn('12→12', data['filter_text'])
        self.assertIn('overall', data['filter_text'])
        self.assertEqual(data['mape_unit'], 'percent')
        self.assertTrue(any(10 < row['mape'] < 50 for row in data['rows']))
        pairs = {(row['model'], row['dataset']) for row in data['rows']}
        self.assertEqual(len(pairs), len(data['rows']))
        gwnet = next(item for item in data['models'] if item['model'] == 'GWNet')
        self.assertEqual(gwnet['venue'], 'IJCAI')

    def test_pems_keeps_its_own_datasets_and_never_borrows_the_four_regions(self):
        largest = baseline_data('largest')
        pems = baseline_data('pems')
        self.assertEqual(pems['datasets'], ['PEMS03', 'PEMS04', 'PEMS07', 'PEMS08'])
        self.assertEqual(set(pems['datasets']) & set(largest['datasets']), set())
        self.assertTrue(all(row['dataset'] in pems['datasets'] for row in pems['rows']))
        self.assertIn('survey', pems['filter_text'])

    def test_unknown_set_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '基准集仅支持'):
            baseline_data('unknown')
        self.assertEqual(sorted(BASELINE_SETS), ['largest', 'pems'])

    def test_dataset_order_follows_the_preset_lists(self):
        from llm_tfp import COMPARISON_CONFIGS
        from deepsink.baselines import DATASET_ORDER, ordered_datasets
        self.assertEqual(list(COMPARISON_CONFIGS['LargeST'].datasets) + list(COMPARISON_CONFIGS['PEMS0x'].datasets), list(DATASET_ORDER))
        self.assertEqual(ordered_datasets(['CA', 'PEMS07', 'SD', 'OTHER', 'GLA', 'GBA']), ['SD', 'GBA', 'GLA', 'CA', 'PEMS07', 'OTHER'])


@unittest.skipUnless(HAS_LIBRARY, '当前环境未安装可选 llm_tfp 库')
class BaselineSelectionTests(unittest.TestCase):
    def test_selected_models_become_results_with_baseline_sources(self):
        meta, records, sources = baseline_selection('largest', ['GWNet'])
        self.assertEqual(meta['title'], 'LargeST 公开基线')
        self.assertEqual(len(records), len(sources))
        self.assertTrue(all(source['origin'] == 'baseline' for source in sources))
        self.assertTrue(all(source['condition'].endswith('基准模型') for source in sources))
        self.assertEqual(sources[0]['condition'], '2019IJCAI基准模型')
        self.assertTrue(all(source['run_id'] is None and source['server_id'] is None for source in sources))
        first = next(iter(records))
        self.assertTrue(first.tags.startswith('baseline,LargeST'))
        row = sources[0]
        source = json.loads(first.source)
        expected = next(item for item in baseline_data('largest')['rows'] if item['model'] == row['model'] and item['dataset'] == row['dataset'])
        self.assertEqual(source['baseline_filter'], meta['filter_text'])
        self.assertEqual((first.dataset, first.inLen, first.outLen), (row['dataset'], 12, 12))
        self.assertEqual(first.evaluateResult.mape, expected['mape'])

    def test_empty_selection_and_unknown_models(self):
        meta, records, sources = baseline_selection('pems', [])
        self.assertEqual(len(records), 0)
        self.assertEqual(sources, [])
        self.assertEqual(meta['datasets'], ['PEMS03', 'PEMS04', 'PEMS07', 'PEMS08'])
        with self.assertRaisesRegex(ValueError, 'PEMS0x 中没有这些模型'):
            baseline_selection('pems', ['HL'])

    def test_extend_results_keeps_the_original_collection(self):
        from llm_tfp import Results
        base = Results()
        _, records, _ = baseline_selection('largest', ['GWNet'])
        merged = extend_results(base, records)
        self.assertEqual(len(base), 0)
        self.assertEqual(len(merged), len(records))


@unittest.skipUnless(HAS_LIBRARY, '当前环境未安装可选 llm_tfp 库')
class ComparisonMergeTests(unittest.TestCase):
    def setUp(self):
        patches = [mock.patch('deepsink.task_store.is_legacy', return_value=False), mock.patch('deepsink.task_store.select_tasks', return_value=task_sample()), mock.patch('deepsink.plan_store.select_plans', return_value=plan_sample())]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_baseline_rows_keep_their_origin_without_touching_coverage_or_pending(self):
        from deepsink.web.service import comparison_data
        plain = comparison_data('unused.db', {'plan': ['A']})
        merged = comparison_data('unused.db', {'plan': ['A'], 'baseline': ['largest'], 'baseline_models': ['GWNet,STID']})
        self.assertEqual([row['origin'] for row in merged['rows']], ['baseline', 'baseline', 'own'])
        self.assertEqual(merged['coverage'], plain['coverage'])
        self.assertEqual(merged['pending'], plain['pending'])
        self.assertEqual(merged['skipped'], plain['skipped'])
        self.assertEqual(merged['baseline']['title'], 'LargeST 公开基线')
        self.assertIn('6:2:2', merged['baseline']['filter_text'])
        values = dict(zip(map(tuple, merged['columns']), merged['rows'][-1]['values']))
        self.assertEqual(values[('GLA', 'MAE')], 20.0)
        self.assertIsNone(values[('SD', 'MAE')])

    def test_dataset_columns_follow_preset_order(self):
        from deepsink.web.service import comparison_data
        result = comparison_data('unused.db', {'plan': ['A'], 'baseline': ['largest'], 'baseline_models': ['GWNet']})
        self.assertEqual(list(dict.fromkeys(column[0] for column in result['columns'])), ['SD', 'GBA', 'GLA', 'CA'])

    def test_pems_only_appears_on_its_own_dataset_columns(self):
        from deepsink.web.service import comparison_data
        result = comparison_data('unused.db', {'plan': ['A'], 'baseline': ['pems'], 'baseline_models': ['STSGCN']})
        columns = [list(column) for column in result['columns']]
        self.assertIn(['PEMS03', 'MAE'], columns)
        self.assertNotIn(['SD', 'MAE'], columns)
        baseline = next(row for row in result['rows'] if row['origin'] == 'baseline')
        own = next(row for row in result['rows'] if row['origin'] == 'own')
        pems_index = [index for index, column in enumerate(columns) if column[0] in ('PEMS03', 'PEMS04', 'PEMS07', 'PEMS08')]
        gl_index = [index for index, column in enumerate(columns) if column[0] == 'GLA']
        self.assertTrue(all(isinstance(baseline['values'][index], (int, float)) for index in pems_index))
        self.assertTrue(all(own['values'][index] is None for index in pems_index))
        self.assertTrue(all(baseline['values'][index] is None for index in gl_index))
        self.assertEqual(result['baseline']['set'], 'pems')


@unittest.skipUnless(HAS_LIBRARY, '当前环境未安装可选 llm_tfp 库')
class BaselineExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        patches = [mock.patch('deepsink.task_store.is_legacy', return_value=False), mock.patch('deepsink.task_store.select_tasks', return_value=task_sample()), mock.patch('deepsink.plan_store.select_plans', return_value=plan_sample())]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_csv_json_and_latex_carry_baseline_rows_with_their_source(self):
        from deepsink.comparison import export_results
        output = self.root / 'csv'
        export_results('unused.db', output, 'csv', plans=['A'], extras=['json'], baselines=('largest', ['GWNet']))
        import csv
        with (output / 'results.csv').open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        baseline = next(row for row in rows if row['model'] == 'GWNet')
        self.assertIn('baseline', baseline['tags'])
        self.assertEqual(json.loads(baseline['source'])['origin'], 'baseline')
        report = json.loads((output / 'sources.json').read_text(encoding='utf-8'))
        self.assertEqual(report['baseline']['title'], 'LargeST 公开基线')
        self.assertTrue(any(row.get('origin') == 'baseline' for row in report['rows']))
        latex = self.root / 'latex'
        export_results('unused.db', latex, 'latex', plans=['A'], baselines=('largest', ['GWNet']))
        text = (latex / 'comparison.tex').read_text(encoding='utf-8')
        self.assertIn('GWNet (baseline)', text)
        self.assertNotIn('V3 (baseline)', text)

    @unittest.skipUnless(HAS_OPENPYXL, '当前解释器未安装 openpyxl')
    def test_excel_sheets_include_baseline_rows_and_comments(self):
        from openpyxl import load_workbook
        from deepsink.comparison import export_results
        for single_sheet, name in ((False, 'comparison.xlsx'), (True, 'comparison_merged.xlsx')):
            with self.subTest(single_sheet=single_sheet):
                output = self.root / ('merged' if single_sheet else 'plan')
                export_results('unused.db', output, 'xlsx', plans=['0' if single_sheet else 'A'], single_sheet=single_sheet, baselines=('largest', ['GWNet']))
                workbook = load_workbook(output / name)
                self.addCleanup(workbook.close)
                sheet = workbook.active
                rows = list(sheet.iter_rows(values_only=True))
                self.assertIn('GWNet', [row[0] for row in rows])
                self.assertIn('2019IJCAI基准模型', [row[1] for row in rows])
                comments = [cell.comment.text for row in sheet.iter_rows() for cell in row if cell.comment]
                self.assertTrue(any(text.startswith('基准（文献）') for text in comments))
