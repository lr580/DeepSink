"""数据库持久化测试，使用临时数据库和构造报告，不连接真实服务器。

验证配置全文不入库、批量导入原子性、重复导入、采样时序、单服错误隔离、
多条件查询、未知字段、只读打开和事务冲突回滚；不操作真实实验或 Git 历史。
"""

from contextlib import closing
import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path

from deepsink.scan import legacy_db as scan_store
from deepsink.scan.report import _location
from deepsink.scan import record_notes, summarize_report
from .fixtures import sample




class ScanStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.db = Path(self.temporary.name) / 'db.sqlite3'

    def test_config_fulltext_never_enters_database(self):
        report = sample()
        before = copy.deepcopy(report)
        receipt = scan_store.import_reports(self.db, [report])[0]
        restored = scan_store.export_report(self.db, receipt['report_id'])
        record = restored['records'][0]
        self.assertNotIn('config_values', record['values'])
        self.assertNotIn('config_values', record['field_sources'])
        self.assertEqual(record['artifacts']['config'][0]['path'], 'checkpoints/demo/cfg.txt')
        self.assertEqual(report, before)
        self.assertNotIn(b'SECRET_FULL_CONFIG_MARKER', self.db.read_bytes())
        self.assertEqual(scan_store.list_records(self.db)[0]['record']['values']['seed'], 42)

    def test_report_paths_do_not_depend_on_import_host(self):
        for index, root in enumerate((
            '/data2/tanzixin/BasicTS', '/home/tanzixin/BasicTS',
            'D:/research/BasicTS', r'D:\research\BasicTS',
            r'\\server\share\BasicTS',
        )):
            with self.subTest(root=root):
                report = sample()
                report['repo_root'] = root
                record = report['records'][0]
                database = self.db.with_name('paths-%d.sqlite3' % index)
                receipt = scan_store.import_reports(database, [report])[0]
                restored = scan_store.export_report(database, receipt['report_id'])
                self.assertEqual(restored['repo_root'], root)
                self.assertEqual(restored['records'][0]['location'], record['location'])
                self.assertEqual(scan_store.list_records(database)[0]['record']['values']['seed'], 42)

    def test_relative_repository_roots_are_rejected(self):
        for root in ('', 'repo', 'data/repo', r'D:research\BasicTS', r'\research\BasicTS'):
            with self.subTest(root=root):
                report = sample()
                report['repo_root'] = root
                with self.assertRaisesRegex(ValueError, 'repo_root 必须为绝对路径'):
                    scan_store.import_reports(self.db, [report])
                self.assertFalse(self.db.exists())

    def test_source_paths_must_stay_relative_to_repository(self):
        cases = (
            ('/data2/tanzixin/BasicTS', ('', '/etc/passwd', '../outside', 'logs/../outside')),
            (r'D:\research\BasicTS', (
                '', '/outside', '../outside', 'logs/../outside', r'..\outside',
                r'logs\..\outside', r'D:\outside', r'D:outside', r'\outside',
                r'\\server\share\outside',
            )),
        )
        for root, paths in cases:
            for path in paths:
                with self.subTest(root=root, path=path):
                    with self.assertRaisesRegex(ValueError, '来源路径必须是仓库内相对路径'):
                        _location({'server_id': 'new', 'path': path},
                                        'new', root)

    def test_repeated_import_is_idempotent(self):
        report = sample()
        a = scan_store.import_reports(self.db, [report])[0]
        b = scan_store.import_reports(self.db, [report])[0]
        self.assertEqual(a['report_id'], b['report_id'])
        self.assertTrue(b['already_imported'])
        self.assertTrue(b['active'])
        self.assertEqual(len(scan_store.list_reports(self.db)), 1)
        self.assertEqual(len(scan_store.list_records(self.db)), 1)

    def test_display_is_derived_and_report_round_trip_is_idempotent(self):
        receipt = scan_store.import_reports(self.db, [sample()])[0]
        restored = scan_store.export_report(self.db, receipt['report_id'])
        self.assertNotIn('summary', restored)
        self.assertNotIn('notes', restored['records'][0])
        shown = scan_store.show_records(self.db, ['scan-new'])[0]['record']
        self.assertEqual(shown['notes'], record_notes(restored['records'][0]))
        self.assertEqual(scan_store.list_reports(self.db)[0]['summary'], summarize_report(restored))
        self.assertTrue(scan_store.import_reports(self.db, [restored])[0]['already_imported'])

    def test_unsupported_report_fields_are_rejected(self):
        report = sample()
        report['summary'] = summarize_report(report)
        with self.assertRaises(ValueError):
            scan_store.import_reports(self.db, [report])
        report.pop('summary')
        report['records'][0]['notes'] = ['展示提示']
        with self.assertRaises(ValueError):
            scan_store.import_reports(self.db, [report])

    def test_older_and_partial_reports_preserve_latest_complete_sample(self):
        good = sample(minute='03', seed=43)
        old = sample(minute='01', seed=41)
        partial = sample(minute='05', seed=45)
        partial['issues'] = [{'location': partial['records'][0]['location'],
                              'code': 'read_error', 'severity': 'error', 'message': 'failure'}]
        scan_store.import_reports(self.db, [good, old, partial])
        self.assertEqual(scan_store.list_records(self.db)[0]['record']['values']['seed'], 43)
        self.assertEqual(len(scan_store.list_reports(self.db)), 3)
        self.assertEqual(sum(row['active'] for row in scan_store.list_reports(self.db)), 1)

    def test_same_time_does_not_silently_replace_current(self):
        scan_store.import_reports(self.db, [sample(seed=42), sample(seed=44)])
        self.assertEqual(scan_store.list_records(self.db)[0]['record']['values']['seed'], 42)

    def test_partial_first_import_has_no_query_head(self):
        report = sample()
        report['issues'] = [{'location': report['records'][0]['location'],
                             'code': 'read_error', 'severity': 'error', 'message': 'failure'}]
        scan_store.import_reports(self.db, [report])
        self.assertEqual(scan_store.list_records(self.db), [])
        self.assertEqual(len(scan_store.list_reports(self.db)), 1)

    def test_multi_server_filters_and_missing_seed(self):
        new, old = sample(), sample('old', seed=None)
        scan_store.import_reports(self.db, [new, old])
        self.assertEqual(len(scan_store.list_records(self.db, datasets=['SD'])), 2)
        self.assertEqual(len(scan_store.list_records(self.db, seeds=[42])), 1)
        self.assertEqual(len(scan_store.list_records(self.db, servers=['old'], seeds=[42])), 0)
        self.assertEqual(len(scan_store.list_records(self.db, datasets=['SD', 'GLA'])), 2)
        rows = scan_store.show_records(self.db, ['scan-new', 'missing', 'scan-old'])
        self.assertIn('error', rows[1])
        self.assertNotIn('error', rows[2])

    def test_bad_batch_changes_nothing(self):
        bad = sample('old')
        bad['records'][0]['related_records'] = {'output': ['missing']}
        with self.assertRaises(ValueError):
            scan_store.import_reports(self.db, [sample(), bad])
        self.assertFalse(self.db.exists())

    def test_database_constraint_failure_rolls_back_entire_batch(self):
        scan_store.import_reports(self.db, [sample()])
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("CREATE TRIGGER block_old BEFORE INSERT ON reports WHEN NEW.server_id='old' BEGIN SELECT RAISE(ABORT,'blocked'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            scan_store.import_reports(self.db, [sample(minute='02'), sample('old')])
        self.assertEqual(len(scan_store.list_reports(self.db)), 1)
        self.assertEqual(scan_store.list_reports(self.db)[0]['finished_at'], sample()['finished_at'])

    def test_missing_db_query_does_not_create_file(self):
        with self.assertRaises(ValueError):
            scan_store.list_records(self.db)
        self.assertFalse(self.db.exists())

    def test_unknown_database_not_modified(self):
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute('CREATE TABLE other (value TEXT)')
        with self.assertRaises(ValueError):
            scan_store.import_reports(self.db, [sample()])
        with closing(sqlite3.connect(self.db)) as connection, connection:
            tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        self.assertEqual(tables, [('other',)])

    def test_times_compare_as_instants_not_lexical_strings(self):
        a, b = sample(), sample(seed=43)
        b['started_at'] = '2026-12-08T02:01:00+00:00'
        b['finished_at'] = '2026-12-08T02:01:31+00:00'
        scan_store.import_reports(self.db, [a, b])
        self.assertEqual(scan_store.list_records(self.db)[0]['record']['values']['seed'], 43)

    def test_no_sidecar_after_commit_and_integrity_passes(self):
        scan_store.import_reports(self.db, [sample()])
        with closing(sqlite3.connect(self.db)) as connection, connection:
            self.assertEqual(connection.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(connection.execute('PRAGMA journal_mode').fetchone()[0], 'delete')
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
        for suffix in ('-wal', '-shm', '-journal'):
            self.assertFalse(Path(str(self.db) + suffix).exists())

    def test_duplicate_json_keys_rejected(self):
        report = Path(self.temporary.name) / 'bad.json'
        report.write_text('{"records": [], "records": [1]}')
        with self.assertRaises(ValueError):
            scan_store.load_report(report)


if __name__ == '__main__':
    unittest.main()
