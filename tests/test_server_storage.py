"""验证服务器映射去重、引用完整性和导出来源，全部使用临时数据库。"""

import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from deepsink.scan import legacy_db as export, legacy_db as scan_store
from deepsink.scan import scan
from .fixtures import report_sample, sample


class ServerStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / 'board.sqlite3'

    def test_server_table_has_two_columns_and_locations_only_reference_id(self):
        report = report_sample()
        report['records'][0]['values']['original_data'] = {'repo_root': '业务原值'}
        before = copy.deepcopy(report)
        receipt = scan_store.import_reports(self.db, [report])[0]
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual([row[1] for row in connection.execute('PRAGMA table_info(servers)')],
                             ['server_id', 'repo_root'])
            self.assertEqual(connection.execute('SELECT * FROM servers').fetchall(),
                             [('new', '/repo')])
            self.assertNotIn('repo_root', [row[1] for row in connection.execute('PRAGMA table_info(reports)')])
            for table in ('records', 'sources', 'issues'):
                for row in connection.execute('SELECT payload_json FROM ' + table):
                    location = json.loads(row[0])['location']
                    self.assertEqual(location['server_id'], 'new')
                    self.assertNotIn('repo_root', location)
        restored = scan_store.export_report(self.db, receipt['report_id'])
        self.assertEqual(restored['records'][0]['values']['original_data']['repo_root'], '业务原值')
        self.assertEqual(restored['records'][0]['field_sources']['metrics'],
                         report['records'][0]['field_sources']['metrics'])
        shown = scan_store.show_records(self.db, ['scan-new'])[0]['record']
        self.assertNotIn('repo_root', shown['location'])
        self.assertEqual(report, before)

    def test_report_round_trip_and_export_server_lookup(self):
        report = report_sample()
        receipt = scan_store.import_reports(self.db, [report])[0]
        restored = scan_store.export_report(self.db, receipt['report_id'])
        self.assertEqual(restored['repo_root'], '/repo')
        self.assertNotIn('repo_root', restored['records'][0]['location'])
        self.assertTrue(scan_store.import_reports(self.db, [restored])[0]['already_imported'])
        tables = export.build_tables(scan_store.export_snapshot(self.db), {})
        self.assertEqual(tables['servers'], [{'server_id': 'new', 'repo_root': '/repo'}])
        for name, headers in export.HEADERS.items():
            if name != 'servers':
                self.assertNotIn('repo_root', headers)
        output = next(row for row in tables['records'] if row['kind'] == 'output')
        location = json.loads(output['field_sources_json'])['metrics']
        self.assertEqual(location['server_id'], 'new')
        self.assertNotIn('repo_root', location)

    def test_conflicting_root_rolls_back_whole_import(self):
        scan_store.import_reports(self.db, [sample()])
        other = sample(minute='02')
        other['repo_root'] = '/other'
        with self.assertRaisesRegex(ValueError, '其他仓库'):
            scan_store.import_reports(self.db, [sample('old'), other])
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute('SELECT * FROM servers').fetchall(), [('new', '/repo')])
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM reports').fetchone()[0], 1)

    def test_scan_to_import_registers_the_source_server(self):
        root = self.db.parent / 'workspace'
        logs = root / 'logs'
        logs.mkdir(parents=True)
        (logs / 'manifest.json').write_text(json.dumps({
            'jobs': [{'name': 'demo', 'dataset': 'SD', 'seed': 42}]
        }), encoding='utf-8')
        report = asdict(scan(root, 'local'))
        scan_store.import_reports(self.db, [report])
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute('SELECT * FROM servers').fetchall(),
                             [('local', str(root.resolve()))])
        record = scan_store.list_records(self.db)[0]['record']
        self.assertEqual(record['values']['name'], 'demo')
        self.assertNotIn('repo_root', record['location'])

if __name__ == '__main__':
    unittest.main()
