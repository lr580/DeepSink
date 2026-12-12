"""使用临时库验证导出内容、筛选、来源追溯和表格写入，不访问真实实验或服务器。"""

import builtins
import contextlib
import csv
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deepsink.scan import legacy_db as export, legacy_db as scan_store
from deepsink.main import main
from .fixtures import report_sample


HAS_OPENPYXL = importlib.util.find_spec('openpyxl') is not None




class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.db = self.root / 'board.sqlite3'
        self.receipt = scan_store.import_reports(self.db, [report_sample()])[0]

    def read_csv(self, output, table):
        with (output / (table + '.csv')).open(encoding='utf-8-sig', newline='') as stream:
            return list(csv.DictReader(stream))

    def test_csv_suffix_infers_directory_export(self):
        output = self.root / 'board.csv'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['export', '--db', str(self.db), '--output', str(output)]), 0)
        self.assertTrue(output.is_dir())
        self.assertEqual({p.name for p in output.iterdir()}, {name + '.csv' for name in export.HEADERS})

    def test_csv_content_provenance_and_read_only_database(self):
        before, mtime = self.db.read_bytes(), self.db.stat().st_mtime_ns
        output = self.root / 'csv'
        result = export.export_database(self.db, output, 'csv')
        self.assertEqual(result['rows'], dict(records=4, metrics=3, reports=1, issues=1, sources=1, servers=1))
        self.assertEqual({p.name for p in output.iterdir()}, {name + '.csv' for name in export.HEADERS})
        self.assertTrue((output / 'records.csv').read_bytes().startswith(b'\xef\xbb\xbf'))
        records = self.read_csv(output, 'records')
        row = next(row for row in records if row['kind'] == 'output')
        self.assertEqual(row['name'], "'=SUM(1,2)")
        self.assertEqual(row['report_id'], self.receipt['report_id'])
        self.assertTrue(any('展示名' in note for note in json.loads(row['notes_json'])))
        self.assertNotIn('config_values', json.loads(row['values_json']))
        self.assertEqual(json.loads(row['field_sources_json'])['metrics']['path'],
                         'checkpoints/demo/test_metrics.json')
        self.assertEqual(next(r for r in records if r['kind'] == 'audit')['passed_reported'], 'True')
        metrics = {row['scope']: row for row in self.read_csv(output, 'metrics')}
        self.assertEqual(metrics['overall']['mae'], '1.234567890123')
        self.assertEqual(metrics['overall']['rmse'], '0')
        self.assertEqual(metrics['overall']['mape_ratio'], '0.125')
        self.assertEqual(metrics['overall']['mape_pct'], '12.5')
        self.assertEqual(metrics['overall']['horizon'], '')
        self.assertEqual(metrics['horizon_3']['horizon'], '3')
        self.assertEqual(metrics['horizon_3']['rmse'], '')
        self.assertEqual(metrics['horizon_6']['mae'], '')
        self.assertEqual(json.loads(metrics['horizon_6']['metrics_json'])['MAE'], 'unknown')
        self.assertEqual(self.read_csv(output, 'sources')[0]['mtime_ns'], '1796720000123456789')
        self.assertTrue(self.read_csv(output, 'reports')[0]['exported_at'].endswith('+08:00'))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.db.stat().st_mtime_ns, mtime)
        self.assertEqual(sorted(p.name for p in self.root.glob('board.sqlite3*')), ['board.sqlite3'])

    def test_latest_and_explicit_historical_reports(self):
        newer = report_sample(minute='03', seed=43)
        partial = report_sample(minute='05', seed=44)
        partial['issues'][0]['severity'] = 'error'
        receipts = scan_store.import_reports(self.db, [newer, partial, report_sample('old', seed=None)])
        current = scan_store.export_snapshot(self.db)
        self.assertEqual({r['report_id'] for r in current}, {receipts[0]['report_id'], receipts[2]['report_id']})
        old_ids = [self.receipt['report_id'], receipts[1]['report_id']]
        historical = scan_store.export_snapshot(self.db, report_ids=old_ids)
        self.assertEqual(len(historical), 2)
        self.assertTrue(all(not r['active'] for r in historical))
        self.assertEqual({record['values']['seed'] for r in historical for record in r['records']
                          if record['kind'] == 'output'}, {42, 44})
        self.assertEqual(historical[1]['summary']['errors'], 1)

    def test_export_computes_full_summary_before_filtering_and_recreates_notes(self):
        report = report_sample(minute='03')
        receipt = scan_store.import_reports(self.db, [report])[0]
        before = self.db.read_bytes()
        snapshot = scan_store.export_snapshot(self.db, kinds=['output'])
        self.assertEqual(len(snapshot[0]['records']), 1)
        self.assertEqual(snapshot[0]['summary']['records'], {'audit': 1, 'job': 1, 'output': 1, 'state': 1})
        output = self.root / 'derived-csv'
        export.export_database(self.db, output, 'csv', report_ids=[receipt['report_id']])
        rows = self.read_csv(output, 'records')
        state = next(row for row in rows if row['kind'] == 'state')
        self.assertTrue(any('没有核验' in note for note in json.loads(state['notes_json'])))
        reports = self.read_csv(output, 'reports')
        self.assertEqual(json.loads(reports[0]['summary_json'])['records']['audit'], 1)
        self.assertEqual(self.db.read_bytes(), before)

    @unittest.skipUnless(HAS_OPENPYXL, '当前解释器未安装 openpyxl')
    def test_excel_report_has_only_current_fields(self):
        from openpyxl import load_workbook
        scan_store.import_reports(self.db, [report_sample(minute='03')])
        output = self.root / 'current.xlsx'
        export.export_database(self.db, output)
        workbook = load_workbook(output)
        self.addCleanup(workbook.close)
        rows = list(workbook['reports'].values)
        report = dict(zip(rows[0], rows[1]))
        self.assertNotIn('repo_root', report)
        self.assertEqual(report['server'], 'new')
        self.assertEqual(json.loads(report['summary_json'])['records']['output'], 1)

    def test_cli_repeated_filters_and_report_selection(self):
        scan_store.import_reports(self.db, [report_sample('old', seed=None)])
        output = self.root / 'filtered'
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['export', '--db', str(self.db), '--output', str(output), '--format', 'csv',
                         '--server', 'old', '--server', 'new', '--dataset', 'SD', '--dataset', 'GLA',
                         '--seed', '41', '--seed', '42', '--kind', 'output'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stream.getvalue())['rows']['records'], 1)
        self.assertEqual(self.read_csv(output, 'records')[0]['server'], 'new')
        reports = self.read_csv(output, 'reports')
        self.assertEqual(len(reports), 2)
        self.assertEqual(json.loads(reports[0]['filters_json'])['seeds'], [41, 42])
        self.assertEqual(len(self.read_csv(output, 'issues')), 2)
        self.assertEqual(len(self.read_csv(output, 'sources')), 2)
        newer = scan_store.import_reports(self.db, [report_sample(minute='03', seed=43)])[0]
        with contextlib.redirect_stdout(io.StringIO()):
            code = main(['export', '--db', str(self.db), '--output', str(self.root / 'historical'),
                         '--format', 'csv', '--report-id', self.receipt['report_id'],
                         '--report-id', newer['report_id'], '--kind', 'output'])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.read_csv(self.root / 'historical', 'records')), 2)

    def test_legacy_cli_rejects_model_filter_without_output_or_writes(self):
        before = self.db.read_bytes()
        output = self.root / 'unsupported'
        for command in (['list'], ['export', '--format', 'csv', '--output', str(output)]):
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(command=command), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main([*command, '--db', str(self.db), '--model', 'V3'])
            self.assertEqual(code, 2)
            self.assertIn('不支持 --model', stderr.getvalue())
            self.assertEqual(stdout.getvalue(), '')
            self.assertFalse(output.exists())
            self.assertEqual(self.db.read_bytes(), before)

    def test_empty_records_keep_headers_and_report_context(self):
        output = self.root / 'empty'
        result = export.export_database(self.db, output, 'csv', datasets=['not-found'])
        self.assertEqual(result['rows']['records'], 0)
        self.assertEqual(result['rows']['reports'], 1)
        self.assertEqual(self.read_csv(output, 'records'), [])
        self.assertEqual(self.read_csv(output, 'reports')[0]['selected_records'], '0')
        with (output / 'records.csv').open(encoding='utf-8-sig', newline='') as stream:
            self.assertEqual(next(csv.reader(stream)), list(export.HEADERS['records']))

    def test_invalid_input_creates_no_output(self):
        for kwargs in ({'report_ids': ['missing']}, {'format': 'invalid'}):
            output = self.root / 'absent'
            with self.assertRaises(ValueError):
                export.export_database(self.db, output, **dict({'format': 'csv'}, **kwargs))
            self.assertFalse(output.exists())
        missing = self.root / 'missing.sqlite3'
        with self.assertRaises(ValueError):
            export.export_database(missing, self.root / 'missing-csv', 'csv')
        self.assertFalse(missing.exists())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(['export', '--db', str(self.db), '--output', str(self.root / 'no-extension')]), 2)
        self.assertFalse((self.root / 'no-extension').exists())

    def test_existing_paths_are_never_overwritten(self):
        output = self.root / 'existing'
        output.mkdir()
        marker = output / 'keep'
        marker.write_text('preserve')
        for target in (output, marker, self.db):
            with self.assertRaises(ValueError):
                export.export_database(self.db, target, 'csv')
        self.assertEqual(marker.read_text(), 'preserve')

    def test_existing_symlink_is_never_overwritten(self):
        link = self.root / 'dangling'
        try:
            link.symlink_to(self.root / 'not-here')
        except OSError as exc:
            if getattr(exc, 'winerror', None) == 1314:
                self.skipTest('当前 Windows 用户没有创建符号链接的权限')
            raise
        with self.assertRaises(ValueError):
            export.export_database(self.db, link, 'csv')
        self.assertTrue(link.is_symlink())

    def test_csv_does_not_require_openpyxl(self):
        original_import = builtins.__import__
        def without_excel(name, *args, **kwargs):
            if name.startswith('openpyxl'):
                raise ImportError('not installed')
            return original_import(name, *args, **kwargs)
        with mock.patch('builtins.__import__', side_effect=without_excel):
            export.export_database(self.db, self.root / 'csv', 'csv')
            with contextlib.redirect_stderr(io.StringIO()) as stream:
                code = main(['export', '--db', str(self.db), '--output', str(self.root / 'absent.xlsx')])
            self.assertEqual(code, 2)
            self.assertIn('openpyxl', stream.getvalue())
            self.assertFalse((self.root / 'absent.xlsx').exists())

    @unittest.skipUnless(HAS_OPENPYXL, '当前解释器未安装 openpyxl')
    def test_excel_types_precision_and_shared_table_content(self):
        from openpyxl import load_workbook
        output = self.root / 'board.xlsx'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['export', '--db', str(self.db), '--output', str(output)]), 0)
        workbook = load_workbook(output)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook.sheetnames, list(export.HEADERS))
        for name in workbook.sheetnames:
            sheet = workbook[name]
            self.assertEqual(tuple(c.value for c in sheet[1]), export.HEADERS[name])
            self.assertEqual(sheet.freeze_panes, 'A2')
            self.assertIsNotNone(sheet.auto_filter.ref)
        rows = list(workbook['records'].iter_rows(min_row=2))
        name_index = export.HEADERS['records'].index('name')
        formulas = [row[name_index] for row in rows if row[name_index].value == '=SUM(1,2)']
        self.assertEqual(len(formulas), 1)
        self.assertEqual(formulas[0].data_type, 's')
        metric_rows = [dict(zip(export.HEADERS['metrics'], row)) for row in workbook['metrics'].iter_rows(min_row=2, values_only=True)]
        overall = next(r for r in metric_rows if r['scope'] == 'overall')
        self.assertAlmostEqual(overall['mae'], 1.234567890123)
        self.assertEqual(overall['mape_ratio'], 0.125)
        self.assertEqual(overall['mape_pct'], 12.5)
        source = dict(zip(export.HEADERS['sources'], next(workbook['sources'].iter_rows(min_row=2, values_only=True))))
        self.assertEqual(source['mtime_ns'], '1796720000123456789')

    @unittest.skipUnless(HAS_OPENPYXL, '当前解释器未安装 openpyxl')
    def test_excel_long_text_is_preserved_in_continuation_columns(self):
        from openpyxl import load_workbook
        text = '长' * 100000
        report = report_sample(minute='02')
        report['records'][0]['values']['name'] = text
        scan_store.import_reports(self.db, [report])
        output = self.root / 'long.xlsx'
        export.export_database(self.db, output)
        workbook = load_workbook(output)
        self.addCleanup(workbook.close)
        rows = list(workbook['records'].values)
        row = next(dict(zip(rows[0], r)) for r in rows[1:]
                   if dict(zip(rows[0], r))['kind'] == 'output')
        self.assertEqual(''.join(row.get('name' + suffix) or '' for suffix in ('', '_part_2', '_part_3', '_part_4')), text)
        restored_json = ''.join(row.get('values_json' + suffix) or '' for suffix in ('', '_part_2', '_part_3', '_part_4'))
        self.assertEqual(json.loads(restored_json)['name'], text)
        csv_output = self.root / 'full'
        export.export_database(self.db, csv_output, 'csv')
        csv_row = next(r for r in self.read_csv(csv_output, 'records') if r['kind'] == 'output')
        self.assertEqual(csv_row['name'], text)
        self.assertEqual(json.loads(csv_row['values_json'])['name'], text)

    @unittest.skipUnless(HAS_OPENPYXL, '当前解释器未安装 openpyxl')
    def test_excel_rejects_unsupported_control_characters(self):
        report = report_sample(minute='02')
        report['records'][0]['values']['name'] = '非法\x01字符'
        scan_store.import_reports(self.db, [report])
        output = self.root / 'invalid.xlsx'
        with self.assertRaisesRegex(ValueError, '--format csv'):
            export.export_database(self.db, output)
        self.assertFalse(output.exists())
        csv_output = self.root / 'full'
        export.export_database(self.db, csv_output, 'csv')
        row = next(r for r in self.read_csv(csv_output, 'records') if r['kind'] == 'output')
        self.assertEqual(row['name'], '非法\x01字符')


if __name__ == '__main__':
    unittest.main()
