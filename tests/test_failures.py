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
        row = next(item for item in self.rows() if item['run_id'] == 'run-token')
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

    def test_linked_retry_archives_after_start_and_new_failure_is_the_only_pending_row(self):
        with connect(self.db, write=True) as con:
            insert_row(con, 'tasks', dict(task_id='retry', origin_id='retry', server_id='old', source_path='retry.json', name='实验重跑', updated_at='2026-12-19'))
            insert_row(con, 'runs', dict(run_id='retry-run', origin_id='retry-run', task_id='retry', server_id='old', source_path='retry.json', status='queued', updated_at='2026-12-19'))
        review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', retry_task_id='retry', note='关联独立重跑'))
        row = next(item for item in self.rows() if item['run_id'] == 'run-token')
        self.assertTrue(row['pending'])
        self.assertEqual(row['disposition_label'], '已关联重跑，等待启动')
        with connect(self.db, write=True) as con:
            con.execute("UPDATE runs SET status='training_started' WHERE run_id='retry-run'")
        row = next(item for item in self.rows() if item['run_id'] == 'run-token')
        self.assertFalse(row['pending'])
        self.assertEqual(row['disposition_label'], '已接续，重跑中')
        with connect(self.db, write=True) as con:
            con.execute("UPDATE runs SET status='failed' WHERE run_id='retry-run'")
        row = next(item for item in self.rows() if item['run_id'] == 'run-token')
        self.assertFalse(row['pending'])
        self.assertEqual(row['disposition_label'], '已接续，重跑失败待处理')
        self.assertEqual([item['run_id'] for item in self.rows() if item['pending']], ['retry-run'])

    def test_claim_or_ambiguous_output_alone_does_not_archive_but_worker_receipt_does(self):
        with connect(self.db, write=True) as con:
            insert_row(con, 'tasks', dict(task_id='retry', origin_id='retry', server_id='old', source_path='retry.json', name='实验重跑', updated_at='2026-12-19'))
            insert_row(con, 'runs', dict(run_id='retry-run', origin_id='retry-run', task_id='retry', server_id='old', source_path='retry.json', status='output_ambiguous', updated_at='2026-12-19'))
        review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', retry_task_id='retry', note='关联独立重跑'))
        retry_dispatch = dict(self.dispatch, task_id='retry', token='retry-token', request={'existing_run_id': 'retry-run'}, state='claimed', receipt={'state': 'submitted'})
        for state in ('claimed', 'uncertain', 'rejected'):
            retry_dispatch['state'] = state
            rows = failure_rows(select_tasks(self.db), [retry_dispatch, self.dispatch], failure_reviews(self.db))
            self.assertTrue(next(row for row in rows if row['run_id'] == 'run-token')['pending'])
        retry_dispatch.update(state='running', receipt={'state': 'running'})
        rows = failure_rows(select_tasks(self.db), [retry_dispatch, self.dispatch], failure_reviews(self.db))
        self.assertFalse(next(row for row in rows if row['run_id'] == 'run-token')['pending'])
        retry_dispatch['state'] = 'uncertain'
        rows = failure_rows(select_tasks(self.db), [retry_dispatch, self.dispatch], failure_reviews(self.db))
        self.assertEqual(next(row for row in rows if row['run_id'] == 'run-token')['disposition_label'], '已接续，重跑状态待核对')
        retry_dispatch.update(state='failed', receipt={'state': 'failed'})
        rows = failure_rows(select_tasks(self.db), [retry_dispatch, self.dispatch], failure_reviews(self.db))
        self.assertEqual([row['run_id'] for row in rows if row['pending']], ['retry-run'])

    def test_link_updates_preserve_history_reject_cycles_and_allow_explicit_unlink(self):
        with connect(self.db, write=True) as con:
            insert_row(con, 'tasks', dict(task_id='retry', origin_id='retry', server_id='old', source_path='retry.json', name='实验重跑', updated_at='2026-12-19'))
            insert_row(con, 'runs', dict(run_id='retry-run', origin_id='retry-run', task_id='retry', server_id='old', source_path='retry.json', status='failed', updated_at='2026-12-19'))
        review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', retry_task_id='retry', note='关联独立重跑'))
        review_failure(self.db, dict(run_id='run-token', disposition='investigating', note='只更新说明'))
        self.assertEqual(failure_reviews(self.db)['run-token']['retry_task_id'], 'retry')
        with self.assertRaisesRegex(ValueError, '循环'):
            review_failure(self.db, dict(run_id='retry-run', disposition='retry_planned', retry_task_id='t', note='不能关联回原任务'))
        with self.assertRaisesRegex(ValueError, '相同'):
            review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', retry_task_id='t', note='不能关联自己'))
        review_failure(self.db, dict(run_id='run-token', disposition='investigating', retry_task_id=None, note='解除错误关联'))
        self.assertTrue(next(row for row in self.rows() if row['run_id'] == 'run-token')['pending'])
        with connect(self.db) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM failure_reviews').fetchone()[0], 3)
            self.assertEqual(con.execute("SELECT status FROM runs WHERE run_id='run-token'").fetchone()[0], 'failed')

    def test_retry_must_match_experiment_and_old_review_schema_is_migrated_on_write(self):
        with connect(self.db, write=True) as con:
            con.execute("UPDATE tasks SET dataset='SD',seed=43 WHERE task_id='t'")
            insert_row(con, 'tasks', dict(task_id='retry', origin_id='retry', server_id='old', dataset='GLA', seed=43, source_path='retry.json', name='错误重跑', updated_at='2026-12-19'))
            con.execute('ALTER TABLE failure_reviews DROP COLUMN retry_task_id')
        self.assertEqual(failure_reviews(self.db), {})
        with self.assertRaisesRegex(ValueError, '匹配'):
            review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', retry_task_id='retry', note='不能用其他实验代替'))
        review_failure(self.db, dict(run_id='run-token', disposition='investigating', note='迁移后可继续记录'))
        self.assertIsNone(failure_reviews(self.db)['run-token']['retry_task_id'])

    def test_retry_link_must_point_to_another_existing_task(self):
        with self.assertRaises(ValueError):
            review_failure(self.db, dict(run_id='run-token', disposition='retry_planned', retry_task_id='missing', note='关联不存在任务'))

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
