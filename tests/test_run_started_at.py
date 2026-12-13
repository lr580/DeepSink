"""核对运行开始时间来自执行状态文件、统一存 UTC，且重扫不覆盖已有值。"""

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.task_store import connect, select_tasks, update_row


class RunStartedAtTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / 'remote'
        self.db = self.root / 'board.sqlite3'
        self.group = self.repo / 'logs/group'
        self.group.mkdir(parents=True)
        (self.group / 'manifest.json').write_text(json.dumps({'jobs': [dict(name='one'), dict(name='two')]}), encoding='utf-8')

    def write(self, name, value):
        (self.group / name).write_text(json.dumps(value), encoding='utf-8')

    def ingest(self):
        return import_tasks(self.db, [asdict(scan(self.repo, 'old'))])

    def runs(self):
        return {task['name']: (task['runs'][0] if task['runs'] else None) for task in select_tasks(self.db)}

    def test_state_time_is_converted_to_utc_and_naive_time_kept_as_is(self):
        self.write('one_worker_state.json', dict(job='one', phase='training_started', started_at='2026-12-11T13:57:28.610586+08:00'))
        self.write('two_worker_state.json', dict(job='two', phase='training_started', started_at='2026-12-11 13:57:28'))
        self.ingest()
        runs = self.runs()
        self.assertEqual(runs['one']['started_at'], '2026-12-11T05:57:28.610586+00:00')
        self.assertEqual(runs['two']['started_at'], '2026-12-11 13:57:28')

    def test_missing_or_unreadable_time_stays_empty(self):
        self.write('one_worker_state.json', dict(job='one', phase='training_started'))
        self.write('two_worker_state.json', dict(job='two', phase='training_started', started_at='不是时间'))
        self.ingest()
        runs = self.runs()
        self.assertIsNone(runs['one']['started_at'])
        self.assertIsNone(runs['two']['started_at'])

    def test_rescan_keeps_registered_time_when_state_file_loses_it(self):
        self.write('one_worker_state.json', dict(job='one', phase='training_started', epoch=1, started_at='2026-12-11T13:57:28+08:00'))
        self.ingest()
        before = self.runs()['one']
        self.write('one_worker_state.json', dict(job='one', phase='training_started', epoch=2))
        self.ingest()
        after = self.runs()['one']
        self.assertEqual(after['run_id'], before['run_id'])
        self.assertEqual(after['started_at'], '2026-12-11T05:57:28.000000+00:00')
        self.assertEqual(after['epoch'], 2)

    def test_old_run_table_gains_column_without_rebuilding(self):
        self.write('one_worker_state.json', dict(job='one', phase='training_started'))
        self.ingest()
        with connect(self.db, True) as con:
            con.execute('ALTER TABLE runs DROP COLUMN started_at')
        with connect(self.db, True) as con:
            self.assertIn('started_at', {row['name'] for row in con.execute('PRAGMA table_info(runs)')})
            update_row(con, 'runs', self.runs()['one']['run_id'], dict(started_at='2026-12-11T05:57:28+00:00'))
        self.assertEqual(self.runs()['one']['started_at'], '2026-12-11T05:57:28+00:00')


if __name__ == '__main__':
    unittest.main()
