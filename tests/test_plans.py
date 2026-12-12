"""核对原文保护、基准复用、事务和日常命令。"""

import contextlib
import csv
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deepsink import plan_store
from deepsink.main import main
from deepsink.models import Plan
from deepsink.task_store import connect, insert_row
from deepsink.export import export_tasks


class PlanTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / 'db.sqlite3'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo','2026-12-08T14:00:00+00:00')")
            for identity in ('baseline', 'control'):
                insert_row(con, 'tasks', {'task_id': identity, 'origin_id': identity, 'server_id': 'new', 'source_path': 'logs/' + identity, 'name': identity, 'updated_at': '2026-12-08T14:00:00+00:00'})

    def create(self, identity='scale', task_ids=('baseline',)):
        with connect(self.db, write=True) as con:
            return plan_store.create_plan(con, Plan(identity, identity, '原文\r\n', '当前正文', source_path='docs/plan.md'), task_ids)

    def cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = main(['plan', *args, '--db', str(self.db)])
        return code, output.getvalue()

    def test_shared_baseline_and_retry_preserve_edits_and_unlinked_task(self):
        self.create()
        self.create('reliability', ('baseline', 'control'))
        self.assertEqual({r['plan_id'] for r in plan_store.select_plans(self.db, task_id='baseline')}, {'scale', 'reliability'})
        with connect(self.db, write=True) as con:
            plan_store.edit_plan(con, 'scale', {'body': '补入结论', 'status': 'closed'})
            plan_store.change_links(con, 'scale', ['baseline'], remove=True)
        before = plan_store.show_plan(self.db, 'scale')
        self.assertFalse(self.create())
        self.assertEqual(plan_store.show_plan(self.db, 'scale'), before)
        self.assertEqual(before['original_body'], '原文\r\n')
        self.assertEqual(before['link_base'], 'docs')

    def test_invalid_task_rolls_back_entire_creation_and_batch_link(self):
        with self.assertRaisesRegex(ValueError, '任务不存在'):
            self.create(task_ids=('baseline', 'missing'))
        self.assertEqual(plan_store.select_plans(self.db), [])
        self.create()
        with self.assertRaisesRegex(ValueError, '任务不存在'):
            with connect(self.db, write=True) as con:
                plan_store.change_links(con, 'scale', ['control', 'missing'])
        self.assertEqual(plan_store.select_plans(self.db)[0]['task_ids'], ['baseline'])

    def test_original_protected_in_api_and_database(self):
        self.create()
        with self.assertRaisesRegex(ValueError, '只可编辑'):
            with connect(self.db, write=True) as con:
                plan_store.edit_plan(con, 'scale', {'original_body': '替换'})
        for field in ('original_body', 'source_path'):
            with self.assertRaises(sqlite3.IntegrityError):
                with connect(self.db, write=True) as con:
                    con.execute('UPDATE plans SET ' + field + '=?', ('替换',))
        with self.assertRaisesRegex(ValueError, '另一份原文'):
            with connect(self.db, write=True) as con:
                plan_store.create_plan(con, Plan('scale', '改名', '另一份原文', '正文'))
        self.assertEqual(plan_store.show_plan(self.db, 'scale')['original_body'], '原文\r\n')

    def test_cli_create_edit_original_reverse_lookup_and_errors(self):
        source = self.root / 'plan.md'
        source.write_bytes('初始内容\r\n'.encode('utf-8'))
        self.assertEqual(self.cli('create', '--id', 'manual', '--title', '手动计划', '--file', str(source), '--task', 'baseline')[0], 0)
        source.write_text('修改正文', encoding='utf-8')
        self.assertEqual(self.cli('edit', 'manual', '--file', str(source), '--status', 'closed')[0], 0)
        code, text = self.cli('list', '--task', 'baseline', '--status', 'closed', '--json')
        self.assertEqual((code, json.loads(text)[0]['body']), (0, '修改正文'))
        self.assertIn('初始内容', self.cli('show', 'manual', '--original')[1])
        self.assertIn('2026-12-08T14:00:00+00:00', self.cli('show', 'manual')[1])
        self.assertEqual(self.cli('show', 'missing')[0], 2)
        self.assertEqual(self.cli('link', 'manual', '--task', 'missing')[0], 2)

    def test_daily_api_is_independent_of_scan(self):
        self.create()
        code = """import importlib.abc,sys
class BlockScan(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith('deepsink.scan'):
            raise ImportError(fullname)
sys.meta_path.insert(0, BlockScan())
from deepsink.plan_store import show_plan
assert show_plan(sys.argv[1], 'scale')['tasks'][0]['task_id']=='baseline'
"""
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, str(self.db)], capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cli_writes_publish_receipts_only_after_transaction_success(self):
        self.create()
        source = self.root / 'plan.md'
        source.write_text('新计划', encoding='utf-8')
        before = plan_store.show_plan(self.db, 'scale')

        @contextlib.contextmanager
        def fail_on_exit(db, write=False):
            with connect(db, write=write) as con:
                yield con
                if write:
                    raise sqlite3.OperationalError('模拟提交失败')

        operations = (['create', '--id', 'new', '--title', '新计划', '--file', str(source)], ['edit', 'scale', '--title', '新标题'], ['link', 'scale', '--task', 'control'], ['unlink', 'scale', '--task', 'baseline'])
        for operation in operations:
            output, error = io.StringIO(), io.StringIO()
            with self.subTest(operation=operation), mock.patch.object(plan_store, 'connect', side_effect=fail_on_exit), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main(['plan', *operation, '--db', str(self.db)])
            self.assertEqual(code, 2)
            self.assertEqual(output.getvalue(), '')
            self.assertIn('模拟提交失败', error.getvalue())
            self.assertEqual(plan_store.show_plan(self.db, 'scale'), before)
            self.assertEqual(len(plan_store.select_plans(self.db)), 1)

    def test_cli_receipt_can_read_the_committed_plan(self):
        source = self.root / 'plan.md'
        source.write_text('新计划', encoding='utf-8')
        observations = []

        def capture_receipt(receipt):
            observations.append(plan_store.show_plan(self.db, receipt['plan_id'])['body'])

        with mock.patch('deepsink.main._dump', side_effect=capture_receipt):
            self.assertEqual(main(['plan', 'create', '--id', 'visible', '--title', '已提交', '--file', str(source), '--db', str(self.db)]), 0)
        self.assertEqual(observations, ['新计划'])

    def test_export_includes_original_current_body_and_shared_baseline_links(self):
        self.create()
        self.create('reliability', ('baseline', 'control'))
        with connect(self.db, write=True) as con:
            plan_store.edit_plan(con, 'scale', {'body': '新的结论', 'started_at': '2026-12-01T14:27:10.123456+08:00'})
        output = self.root / 'export'
        receipt = export_tasks(self.db, output, 'csv')
        self.assertEqual((receipt['rows']['plans'], receipt['rows']['plan_tasks']), (2, 3))
        with (output / 'plans.csv').open(encoding='utf-8-sig', newline='') as stream:
            plans = {p['plan_id']: p for p in csv.DictReader(stream)}
        self.assertEqual((plans['scale']['original_body'], plans['scale']['body']), ('原文\r\n', '新的结论'))
        self.assertEqual(plans['scale']['started_at'], '2026-12-01T14:27:10.123456+08:00')
        filtered = self.root / 'filtered'
        self.assertEqual(export_tasks(self.db, filtered, 'csv', servers=['missing'])['rows']['plans'], 0)

    def test_started_at_create_edit_clear_and_invalid_values(self):
        source = self.root / 'start.md'
        source.write_text('计划原文', encoding='utf-8')
        self.assertEqual(self.cli('create', '--id', 'dated', '--title', '有起始日期', '--file', str(source), '--started-at', '2026-12-01')[0], 0)
        row = plan_store.show_plan(self.db, 'dated')
        self.assertEqual(row['started_at'], '2026-12-01')
        self.assertIn('2026-12-01', self.cli('list')[1])
        self.assertEqual(self.cli('edit', 'dated', '--started-at', '2026-12-01T14:27:10.123456+08:00')[0], 0)
        self.assertEqual(plan_store.show_plan(self.db, 'dated')['started_at'], '2026-12-01T14:27:10.123456+08:00')
        for invalid in ('', '2026-02-30', '2026-12-01T14:27:10', '2026-12-01Tbad', 123):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'started_at'):
                with connect(self.db, write=True) as con:
                    plan_store.edit_plan(con, 'dated', {'started_at': invalid})
        self.assertEqual(self.cli('edit', 'dated', '--clear-started-at')[0], 0)
        row = plan_store.show_plan(self.db, 'dated')
        self.assertIsNone(row['started_at'])
        self.assertEqual(row['original_body'], '计划原文')

    def test_cli_omitted_edit_fields_remain_and_explicit_clear_only_removes_started_at(self):
        self.create()
        with connect(self.db, write=True) as con:
            plan_store.edit_plan(con, 'scale', {'status': 'closed', 'started_at': '2026-12-01'})
        before = plan_store.show_plan(self.db, 'scale')
        self.assertEqual(json.loads(self.cli('edit', 'scale')[1])['changed'], False)
        self.assertEqual(plan_store.show_plan(self.db, 'scale'), before)
        self.assertEqual(self.cli('edit', 'scale', '--title', '新标题')[0], 0)
        renamed = plan_store.show_plan(self.db, 'scale')
        self.assertEqual((renamed['status'], renamed['started_at'], renamed['body'], renamed['original_body']), (before['status'], before['started_at'], before['body'], before['original_body']))
        self.assertEqual(self.cli('edit', 'scale', '--clear-started-at')[0], 0)
        cleared = plan_store.show_plan(self.db, 'scale')
        self.assertIsNone(cleared['started_at'])
        self.assertEqual((cleared['title'], cleared['status'], cleared['body'], cleared['task_ids']), (renamed['title'], renamed['status'], renamed['body'], renamed['task_ids']))

    def test_old_plan_schema_is_readable_and_upgraded_without_rewriting_original(self):
        self.create()
        with connect(self.db, write=True) as con:
            con.execute('ALTER TABLE plans DROP COLUMN started_at')
            con.execute('ALTER TABLE plans DROP COLUMN include_in_comparison')
        before = self.db.read_bytes()
        self.assertIsNone(plan_store.show_plan(self.db, 'scale')['started_at'])
        self.assertIs(plan_store.show_plan(self.db, 'scale')['include_in_comparison'], True)
        self.assertEqual(self.db.read_bytes(), before)
        with connect(self.db, write=True) as con:
            plan_store.edit_plan(con, 'scale', {'started_at': '2026-12-01'})
        row = plan_store.show_plan(self.db, 'scale')
        self.assertEqual((row['started_at'], row['body'], row['original_body']), ('2026-12-01', '当前正文', '原文\r\n'))
        self.assertEqual(self.cli('edit', 'scale', '--no-include-in-comparison')[0], 0)
        self.assertIs(json.loads(self.cli('show', 'scale', '--json')[1])['include_in_comparison'], False)
        self.assertEqual(self.cli('edit', 'scale', '--include-in-comparison')[0], 0)
        self.assertIs(plan_store.show_plan(self.db, 'scale')['include_in_comparison'], True)
