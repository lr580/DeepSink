"""核对默认任务库写事务与六个视图的同步。"""

import contextlib
import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deepsink import plan_export, task_store
from deepsink.export import TASK_HEADERS
from deepsink.main import main
from deepsink.models import Plan
from deepsink.plan_store import create_plan, select_plans
from deepsink.scan.importer import import_tasks
from .fixtures import report_sample


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db = self.root / 'scripts' / 'board' / 'db.sqlite3'
        self.markdown = self.root / 'docs' / 'RESEARCH_BOARD.md'
        self.exports = self.db.parent / 'exports'
        patches = contextlib.ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(mock.patch.object(task_store, 'DEFAULT_DB', self.db))
        patches.enter_context(mock.patch.object(plan_export, 'REPO', self.root))
        patches.enter_context(mock.patch('deepsink.main.DEFAULT_DB', self.db))

    def read_csv(self, name):
        with (self.exports / (name + '.csv')).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, list(TASK_HEADERS[name]))
            return list(reader)

    def test_task_import_and_plan_commands_refresh_existing_outputs(self):
        import_tasks(self.db, [report_sample()])
        task = self.read_csv('tasks')[0]
        run = self.read_csv('runs')[0]
        self.assertEqual(run['task_id'], task['task_id'])
        self.assertEqual(self.read_csv('metrics')[0]['run_id'], run['run_id'])
        self.assertEqual(self.read_csv('plans'), [])
        self.assertEqual(self.read_csv('plan_tasks'), [])
        workbook = self.exports / 'comparison.xlsx'
        workbook.write_bytes(b'workbook')
        source = self.root / 'plan.md'
        source.write_text('实验方案', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['plan', 'create', '--id', 'new-plan', '--title', '研究计划', '--file', str(source), '--task', task['task_id']]), 0)
            self.assertEqual(main(['plan', 'edit', 'new-plan', '--status', 'closed']), 0)
        self.assertEqual(self.read_csv('plan_tasks'), [{'plan_id': 'new-plan', 'task_id': task['task_id']}])
        self.assertEqual(self.read_csv('plans')[0]['status'], 'closed')
        self.assertIn('实验方案', self.markdown.read_text(encoding='utf-8'))
        self.assertIn(run['run_id'], self.markdown.read_text(encoding='utf-8'))
        self.assertEqual(workbook.read_bytes(), b'workbook')

    def test_rollback_noop_and_other_database_do_not_refresh(self):
        import_tasks(self.db, [report_sample()])
        with mock.patch('deepsink.snapshot.refresh_exports') as refresh:
            with self.assertRaisesRegex(ValueError, '回滚'):
                with task_store.connect(self.db, write=True) as con:
                    create_plan(con, Plan('rollback', '回滚计划', '', ''))
                    raise ValueError('回滚')
            with task_store.connect(self.db, write=True):
                pass
            with task_store.connect(self.db.with_name('copy.sqlite3'), write=True) as con:
                create_plan(con, Plan('copy', '副本计划', '', ''))
            refresh.assert_not_called()
        self.assertEqual(select_plans(self.db), [])

    def test_failed_refresh_can_be_retried_after_commit(self):
        with mock.patch('deepsink.snapshot.export_tasks', side_effect=PermissionError('写入失败')):
            with self.assertRaisesRegex(ValueError, '数据库已提交.*refresh-exports'):
                with task_store.connect(self.db, write=True) as con:
                    create_plan(con, Plan('saved', '已保存计划', '', ''))
        before = self.db.read_bytes()
        self.assertFalse(self.markdown.exists())
        self.assertEqual(list(self.exports.iterdir()), [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['refresh-exports']), 0)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.read_csv('plans')[0]['plan_id'], 'saved')
        self.assertIn('已保存计划', self.markdown.read_text(encoding='utf-8'))
