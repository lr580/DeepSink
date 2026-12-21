"""核对本机唯一认领、资源选择、执行失败与原始扫描归属。"""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock, patch

from deepsink.controller import Controller, adopt_waiting, claim, dispatch_preview, record_receipt, tick
from deepsink.dispatch_store import control_data, save_spec
from deepsink.queue import edit_queue
from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.task_store import connect, insert_row, select_tasks


class ControllerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / 'board.db'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo',NULL)")
            for identity in ('a', 'b', 'baseline'):
                insert_row(con, 'tasks', dict(task_id=identity, origin_id=identity, server_id='new', source_path='logs/original/manifest.json', name=identity, updated_at='2026-12-08'))
        self.target = dict(cwd='source', argv=['{python}', 'train.py', '--gpu', '{gpu}'], env={}, checks={'source/train.py': 'a' * 64}, output_dir='checkpoints/unique-run', audit_argv=['{python}', 'audit.py'])
        self.spec = dict(targets={identity: dict(self.target) for identity in ('new', 'old')})
        self.cards = [dict(gpu=card, free_mib=24000, busy=False, locked=False) for card in (0, 1)]

    def prepare(self, identity='a', **fields):
        save_spec(self.db, identity, dict(self.spec, **fields))
        edit_queue(self.db, 'add', [identity], min_free_mib=16000)

    def preview(self):
        with patch('deepsink.queue_preview.sample', return_value=dict(sampled_at='now', requirements={}, gpus=self.cards)):
            return dispatch_preview(self.db)

    def request(self, identity='a'):
        candidate = next(row for row in self.preview()['tasks'] if row['task_id'] == identity)
        return claim(self.db, candidate, 'old', 0)

    def test_any_server_selects_old_when_new_must_reserve_two_cards(self):
        self.prepare()
        candidate, = self.preview()['tasks']
        self.assertEqual(candidate['candidates'], {'old': [0, 1]})
        with patch('deepsink.queue_preview.sample', return_value=dict(sampled_at='now', requirements={}, gpus=self.cards)), patch('deepsink.controller.worker_call', side_effect=lambda server, action, request: dict(token=request['token'], state='submitted')):
            result = tick(self.db)
        row, = control_data(self.db)['dispatches']
        self.assertEqual((row['token'], row['server_id'], row['state']), (result['dispatched'], 'old', 'claimed'))
        task, = select_tasks(self.db, identities=['a'])
        self.assertFalse(task['runs'])
        self.assertIsNotNone(task['queue_position'])

    def test_only_one_atomic_claim_and_claimed_queue_cannot_be_edited(self):
        self.prepare()
        candidate, = self.preview()['tasks']
        def attempt(_):
            try:
                return claim(self.db, candidate, 'old', 0)['token']
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(attempt, range(2)))
        self.assertEqual(sum(token is not None for token in result), 1)
        for action in ('add', 'remove'):
            with self.assertRaises(ValueError):
                edit_queue(self.db, action, ['a'])

    def test_uncertain_launch_stays_claimed_and_never_dispatches_to_other_server(self):
        self.prepare()
        with patch('deepsink.queue_preview.sample', return_value=dict(sampled_at='now', requirements={}, gpus=self.cards)), patch('deepsink.controller.worker_call', side_effect=ValueError('SSH lost')) as worker:
            first = tick(self.db)
            second = tick(self.db)
        self.assertIsNone(second['dispatched'])
        self.assertEqual(worker.call_count, 2)
        row, = control_data(self.db)['dispatches']
        self.assertEqual((row['token'], row['state']), (first['dispatched'], 'uncertain'))
        self.assertEqual(select_tasks(self.db, identities=['a'])[0]['runs'][0]['status'], 'unknown')

    def test_confirmed_prelaunch_rejection_keeps_queue_and_allows_new_claim(self):
        self.prepare()
        request = self.request()
        record_receipt(self.db, request['token'], dict(token=request['token'], state='rejected'))
        self.assertNotEqual(self.request()['token'], request['token'])
        task, = select_tasks(self.db, identities=['a'])
        self.assertFalse(task['runs'])

    def test_legacy_waiting_and_paused_runs_are_not_silently_restarted(self):
        for status in ('queued_after', 'paused', 'completed', 'training_started'):
            with self.subTest(status=status):
                with connect(self.db, write=True) as con:
                    con.execute('DELETE FROM runs')
                    insert_row(con, 'runs', dict(run_id='r', origin_id='r', task_id='a', server_id='new', source_path='logs/original/manifest.json', status=status, updated_at='2026-12-08'))
                self.prepare()
                candidate, = self.preview()['tasks']
                self.assertFalse(candidate['candidates'])

    def test_dependency_success_and_same_host_baseline_are_required(self):
        self.prepare(depends_on=['b'], same_server_as='baseline')
        self.assertFalse(self.preview()['tasks'][0]['candidates'])
        with connect(self.db, write=True) as con:
            for identity in ('b', 'baseline'):
                insert_row(con, 'runs', dict(run_id='r-' + identity, origin_id='r-' + identity, task_id=identity, server_id='new', source_path='manifest.json', status='audit_passed', updated_at='2026-12-08'))
        self.assertFalse(self.preview()['tasks'][0]['candidates'])
        self.cards.append(dict(gpu=2, free_mib=24000, busy=False, locked=False))
        self.assertEqual(set(self.preview()['tasks'][0]['candidates']), {'new'})

    def test_rejects_dependency_cycles_and_changes_after_preview(self):
        self.prepare(depends_on=['b'])
        with self.assertRaises(ValueError):
            save_spec(self.db, 'b', dict(self.spec, depends_on=['a']))
        self.prepare()
        candidate, = self.preview()['tasks']
        save_spec(self.db, 'a', dict(self.spec, targets={'old': dict(self.target, argv=['different'])}))
        with self.assertRaises(ValueError):
            claim(self.db, candidate, 'old', 0)

    def test_controller_os_lock_is_unique_and_released_on_stop(self):
        controller = Controller(self.db)
        other = Controller(self.db)
        with patch('deepsink.controller.tick', return_value={}):
            controller.start()
            try:
                with self.assertRaises(ValueError):
                    other.start()
            finally:
                controller.stop()
                controller.thread.join(timeout=3)
            other.start()
            other.stop()
            other.thread.join(timeout=3)
        self.assertFalse(other.thread.is_alive())

    def test_page_can_observe_and_stop_a_controller_started_by_local_cli(self):
        controller = Controller(self.db, interval=0.01)
        page = Controller(self.db)
        with patch('deepsink.controller.tick', return_value={}):
            controller.start()
            try:
                controller.publish(True)
                self.assertTrue(page.status()['running'])
                self.assertTrue(page.status()['external'])
                page.stop()
                controller.thread.join(timeout=3)
                self.assertFalse(controller.thread.is_alive())
                self.assertFalse(page.status()['running'])
            finally:
                controller.stop()
                controller.thread.join(timeout=3)

    def test_lost_rejection_receipt_restores_queue_after_confirmed_non_launch(self):
        self.prepare()
        request = self.request()
        record_receipt(self.db, request['token'], error='SSH lost')
        record_receipt(self.db, request['token'], dict(token=request['token'], state='rejected'))
        task, = select_tasks(self.db, identities=['a'])
        self.assertFalse(task['runs'])
        self.assertIsNotNone(task['queue_position'])
        self.assertNotEqual(self.request()['token'], request['token'])

    def test_windows_status_file_contention_does_not_stop_scheduling(self):
        controller = Controller(self.db)
        with patch('deepsink.controller.os.replace', side_effect=PermissionError('occupied')):
            self.assertFalse(controller.publish(True))
        self.assertTrue(controller.publish(True))
        self.assertIsNone(controller.publish_error)

    def test_status_omits_frozen_definitions_without_changing_dispatch_preview(self):
        self.prepare()
        report = self.preview()
        controller = Controller(self.db)
        controller.latest = dict(preview=report, reconciled=[], dispatched=None)
        self.assertTrue(controller.publish(True))
        saved = json.loads(controller.state_path.read_text(encoding='utf-8'))['latest']['preview']
        self.assertEqual(saved['sampled_at'], report['sampled_at'])
        self.assertEqual(saved['tasks'][0]['candidates'], report['tasks'][0]['candidates'])
        self.assertNotIn('execution_spec', saved['tasks'][0])
        self.assertIn('execution_spec', report['tasks'][0])
        self.assertEqual(self.request()['target'], self.target)

    def test_temporary_memory_error_in_status_publication_recovers(self):
        controller = Controller(self.db)
        with patch('deepsink.controller.json.dumps', side_effect=MemoryError()):
            self.assertFalse(controller.publish(True))
        self.assertEqual(controller.publish_error, 'MemoryError')
        self.assertTrue(controller.publish(True))
        self.assertIsNone(controller.publish_error)

    def test_controller_releases_lease_even_when_final_status_cannot_be_published(self):
        controller = Controller(self.db)
        controller.lease = Mock()
        controller.stop_event.set()
        lease = controller.lease
        with patch.object(controller, 'publish', side_effect=RuntimeError('unavailable')):
            with self.assertRaises(RuntimeError):
                controller.run()
        lease.close.assert_called_once()
        self.assertIsNone(controller.lease)

    def test_scan_of_dispatched_manifest_keeps_original_task_and_one_run(self):
        self.prepare()
        request = self.request()
        record_receipt(self.db, request['token'], dict(token=request['token'], state='running'))
        remote = self.root / 'remote'
        directory = remote / 'logs/board_worker' / request['token']
        directory.mkdir(parents=True)
        (directory / 'manifest.json').write_text(json.dumps(dict(name='a', checkpoint=self.target['output_dir'], tag=request['token'], board_task_id='a')), encoding='utf-8')
        (directory / 'worker_state.json').write_text(json.dumps(dict(job='a', phase='training_started', epoch=2)), encoding='utf-8')
        with connect(self.db, write=True) as con:
            con.execute('UPDATE servers SET repo_root=? WHERE server_id=?', (str(remote), 'old'))
        report = asdict(scan(remote, 'old'))
        import_tasks(self.db, [report])
        import_tasks(self.db, [report])
        tasks = select_tasks(self.db)
        self.assertEqual(len(tasks), 3)
        task = next(task for task in tasks if task['task_id'] == 'a')
        self.assertEqual(len(task['runs']), 1)
        self.assertEqual(task['runs'][0]['epoch'], 2)
        self.assertEqual(task['source_path'], 'logs/original/manifest.json')

    def test_explicit_handoff_accepts_only_released_unstarted_run_and_preserves_identity(self):
        with connect(self.db, write=True) as con:
            insert_row(con, 'runs', dict(run_id='legacy', origin_id='legacy', task_id='a', server_id='new', source_path='logs/original/manifest.json', status='queued_after', updated_at='2026-12-08'))
        with patch('deepsink.controller.worker_call', return_value=dict(run_id='legacy', released=True)) as remote:
            adopt_waiting(self.db, 'a', self.spec, 'a' * 64)
            adopt_waiting(self.db, 'a', self.spec, 'a' * 64)
            self.assertEqual(remote.call_count, 1)
        edit_queue(self.db, 'add', ['a'], min_free_mib=16000)
        request = self.request()
        self.assertEqual(request['existing_run_id'], 'legacy')
        record_receipt(self.db, request['token'], dict(token=request['token'], state='running'))
        task, = select_tasks(self.db, identities=['a'])
        self.assertEqual(len(task['runs']), 1)
        self.assertEqual(task['runs'][0]['run_id'], 'legacy')
        self.assertEqual(task['runs'][0]['status'], 'training_started')
