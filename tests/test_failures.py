"""核对失败回执、人工处理和历史归属，处理记录不能改写执行事实。"""

import tempfile
import unittest
from pathlib import Path

from deepsink.failures import failure_reviews, failure_rows, review_failure
from deepsink.task_store import connect, insert_row, select_tasks


class FailureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = Path(temporary.name) / 'board.db'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('old','/repo',NULL)")
            insert_row(con, 'tasks', dict(task_id='t', origin_id='t', server_id='old', source_path='manifest.json', name='实验', updated_at='2026-12-18'))
            insert_row(con, 'runs', dict(run_id='run-token', origin_id='run-token', task_id='t', server_id='old', source_path='manifest.json', status='failed', updated_at='2026-12-18', log_path='logs/train.log'))
        self.dispatch = dict(token='token', task_id='t', server_id='old', gpu=6, state='failed', request={}, receipt=dict(exit_code=-15, updated_at='2026-12-18T04:11:55Z'), error='执行命令退出失败；保留输出，不自动重跑', updated_at='2026-12-18T04:12:05Z')

    def rows(self, dispatch=None):
        return failure_rows(select_tasks(self.db), [dispatch or self.dispatch], failure_reviews(self.db))

    def test_receipt_failure_time_and_exit_code_are_preserved(self):
        row, = self.rows()
        self.assertTrue(row['pending'])
        self.assertEqual(row['exit_code'], -15)
        self.assertEqual(row['failed_at'], '2026-12-18T04:11:55Z')
        self.assertEqual(row['stage'], '执行')
        audited = dict(self.dispatch, error='审计命令失败；指标准入仍需原始审计', receipt=dict(exit_code=1))
        self.assertEqual(self.rows(audited)[0]['audit_log_path'], 'logs/board_worker/token/audit.log')

    def test_reviews_append_without_restarting_or_changing_failed_status(self):
        review_failure(self.db, dict(run_id='run-token', disposition='dismissed', note='不再运行，保留证据'))
        self.assertFalse(self.rows()[0]['pending'])
        review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', note='准备新运行，等待资源'))
        self.assertTrue(self.rows()[0]['pending'])
        with connect(self.db) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM failure_reviews').fetchone()[0], 2)
            self.assertEqual(con.execute('SELECT status FROM runs').fetchone()[0], 'failed')
            self.assertIsNone(con.execute('SELECT queue_order FROM tasks').fetchone()[0])
        with self.assertRaises(ValueError):
            review_failure(self.db, dict(run_id='run-token', disposition='dismissed', note=' '))

    def test_later_waiting_keeps_failure_visible_and_running_moves_it_to_history(self):
        with connect(self.db, write=True) as con:
            insert_row(con, 'runs', dict(run_id='later', origin_id='later', task_id='t', server_id='old', source_path='later.json', status='queued', updated_at='2026-12-19'))
        self.assertTrue(self.rows()[0]['pending'])
        with connect(self.db, write=True) as con:
            con.execute("UPDATE runs SET status='training_started' WHERE run_id='later'")
        self.assertFalse(self.rows()[0]['pending'])
        self.assertTrue(self.rows()[0]['superseded'])

    def test_missing_receipt_and_old_database_remain_readable(self):
        rows = failure_rows(select_tasks(self.db), [], {})
        self.assertIsNone(rows[0]['exit_code'])
        self.assertEqual(rows[0]['stage'], '待核对')
        with connect(self.db, write=True) as con:
            con.execute('DROP TABLE failure_reviews')
        self.assertEqual(failure_reviews(self.db), {})

    def test_success_cannot_be_marked_as_failed_by_manual_review(self):
        with connect(self.db, write=True) as con:
            con.execute("UPDATE runs SET status='audit_passed' WHERE run_id='run-token'")
        self.assertEqual(self.rows(), [])
        with self.assertRaises(ValueError):
            review_failure(self.db, dict(run_id='run-token', disposition='pending', note='错误操作'))
