"""验证全局排队、资源预览与原运行采样的边界。"""

import contextlib
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from deepsink.main import main
from deepsink.manifest import definition_digest
from deepsink.models import Plan
from deepsink.plan_store import create_plan
from deepsink.queue import edit_queue, list_queue
from deepsink.queue_preview import preview
from deepsink.queue_probe import manifest_memory, probe
from deepsink.task_store import connect, insert_row


class QueueTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / 'board.db'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo',NULL)")
            for identity in ('a', 'b', 'c', 'd'):
                insert_row(con, 'tasks', dict(task_id=identity, origin_id=identity, server_id='new', source_path='manifest.json', entry_key='#/jobs/0', name=identity, updated_at='2026-12-08'))
            insert_row(con, 'runs', dict(run_id='run-b', origin_id='run-b', task_id='b', server_id='new', source_path='manifest.json', status='paused', epoch=156, updated_at='2026-12-08'))
            for plan in ('scale', 'reliability'):
                create_plan(con, Plan(plan, plan, '正文', '正文'), ['b'])

    def cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(main([*args, '--db', str(self.db)]), 0, stderr.getvalue())
        return stdout.getvalue()

    def test_cli_edits_order_and_shared_plan_position(self):
        self.cli('queue', 'add', 'a', 'b', 'c', 'd', '--servers', 'old', '--min-free-mib', '2048')
        self.cli('queue', 'add', 'b', 'b')
        self.cli('queue', 'move', 'd', 'b', '--before', 'c')
        self.assertEqual([row['task_id'] for row in list_queue(self.db)], ['a', 'b', 'd', 'c'])
        for plan in ('scale', 'reliability'):
            row, = json.loads(self.cli('queue', 'list', '--plan', plan, '--json'))
            self.assertEqual((row['queue_position'], row['allowed_server_ids'], row['min_free_mib'], row['status'], row['epoch']), (2, ['old'], 2048, 'paused', 156))
            task, = json.loads(self.cli('plan', 'show', plan, '--json'))['tasks']
            self.assertEqual((task['queue_position'], task['updated_at']), (2, '2026-12-08'))
            self.assertIn('queue_position', self.cli('plan', 'show', plan))
        self.cli('queue', 'remove', 'a', 'b')
        self.cli('queue', 'remove', 'a')
        self.cli('queue', 'add', 'b', '--all-servers', '--use-manifest-memory')
        self.assertEqual([(row['task_id'], row['queue_position']) for row in list_queue(self.db)], [('d', 1), ('c', 2), ('b', 3)])
        row = list_queue(self.db)[-1]
        self.assertEqual((row['min_free_mib'], row['allowed_server_ids'], row['epoch']), (None, None, 156))

    def test_invalid_batches_rollback_and_concurrent_adds_do_not_lose_tasks(self):
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda group: edit_queue(self.db, 'add', group), [('a', 'b'), ('b', 'c')]))
        before = list_queue(self.db)
        self.assertEqual({row['task_id'] for row in before}, {'a', 'b', 'c'})
        self.assertEqual([row['queue_position'] for row in before], [1, 2, 3])
        for action, group, kwargs in [('add', ['a', 'missing'], {'min_free_mib': 20}), ('remove', ['b', 'missing'], {}), ('move', ['a', 'd'], {'before': 'c'}), ('move', ['c'], {'before': 'c'}), ('add', ['a'], {'allowed_server_ids': ['other']})]:
            with self.subTest(action=action, group=group), self.assertRaises(ValueError):
                edit_queue(self.db, action, group, **kwargs)
            self.assertEqual(list_queue(self.db), before)

    def test_gpu_binding_is_validated_persisted_and_limits_candidates(self):
        self.cli('queue', 'add', 'a', '--servers', 'old', '--min-free-mib', '2048', '--gpus', '1')
        row, = list_queue(self.db)
        self.assertEqual((row['gpu_ids'], row['allowed_server_ids'], row['min_free_mib']), ([1], ['old'], 2048))
        self.cli('queue', 'add', 'a', '--gpus', '1', '1', '0')
        self.assertEqual(list_queue(self.db)[0]['gpu_ids'], [1, 0])
        self.cli('queue', 'add', 'a', '--auto-gpus')
        self.assertIsNone(list_queue(self.db)[0]['gpu_ids'])
        for kwargs in ({'gpu_ids': []}, {'gpu_ids': [-1]}, {'gpu_ids': ['1']}, {'gpu_ids': [1.5]}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                edit_queue(self.db, 'add', ['a'], **kwargs)
        with self.assertRaises(ValueError):
            edit_queue(self.db, 'move', ['a'], before='b', gpu_ids=[0])
        edit_queue(self.db, 'add', ['a'], gpu_ids=[2])
        cards = [dict(gpu=i, free_mib=4096, busy=False, locked=False) for i in range(4)]
        with patch('deepsink.queue_preview.sample', return_value=dict(gpus=cards, sampled_at='stamp', requirements={})):
            report = preview(list_queue(self.db))
        self.assertEqual(report['tasks'][0]['candidates'], {'old': [2]})
        cards[2]['busy'] = True
        with patch('deepsink.queue_preview.sample', return_value=dict(gpus=cards, sampled_at='stamp', requirements={})):
            report = preview(list_queue(self.db))
        self.assertEqual(report['tasks'][0]['candidates'], {})
        self.assertIn('指定的 GPU 2 当前不空闲', ' '.join(report['tasks'][0]['explanations']))

    def test_preview_skips_blocked_head_and_preserves_queue(self):
        edit_queue(self.db, 'add', ['a'], allowed_server_ids=['new'])
        edit_queue(self.db, 'add', ['b'], allowed_server_ids=['old'], min_free_mib=2000)
        edit_queue(self.db, 'add', ['c'], allowed_server_ids=[])
        before = list_queue(self.db)
        cards = [dict(gpu=i, free_mib=2048, busy=i == 2, locked=i == 3) for i in range(4)]
        def sample(server, sources, sample_gpus):
            self.assertTrue(sample_gpus)
            self.assertEqual(sources, [('a', 'manifest.json', '#/jobs/0', None)] if server.server_id == 'new' else [])
            return dict(gpus=cards, sampled_at='stamp', requirements={'a': {'mib': 2048}} if sources else {})
        with patch('deepsink.queue_preview.sample', side_effect=sample):
            report = json.loads(self.cli('queue', 'preview', '--json'))
        self.assertEqual(report['first_candidate'], 'b')
        self.assertEqual(report['tasks'][0]['required_mib'], 2048)
        self.assertIn('须预留 2', report['tasks'][0]['explanations'][0])
        self.assertEqual(report['tasks'][1]['candidates'], {'old': [0, 1]})
        self.assertEqual(report['tasks'][2]['explanations'], ['没有允许的目标服务器'])
        self.assertEqual(list_queue(self.db), before)

    def test_missing_threshold_and_unreachable_source_preserve_other_candidates(self):
        edit_queue(self.db, 'add', ['a', 'b', 'c'], allowed_server_ids=['old'])
        edit_queue(self.db, 'add', ['b'], min_free_mib=6000)
        edit_queue(self.db, 'add', ['c'], min_free_mib=5000)
        def sample(server, sources, sample_gpus):
            if server.server_id == 'new':
                self.assertFalse(sample_gpus)
                raise OSError('来源机不可达')
            return dict(gpus=[dict(gpu=0, free_mib=5000, busy=False, locked=False)], sampled_at='stamp', requirements={})
        with patch('deepsink.queue_preview.sample', side_effect=sample):
            report = preview(list_queue(self.db))
        self.assertIn('new', report['errors'])
        self.assertIn('待核对', report['tasks'][0]['explanations'][0])
        self.assertIn('6000 MiB', report['tasks'][1]['explanations'][0])
        self.assertEqual(report['first_candidate'], 'c')
        with patch('deepsink.queue_preview.sample', side_effect=AssertionError):
            self.assertIsNone(preview([])['first_candidate'])

    def test_duplicate_edits_preserve_existing_sparse_order(self):
        with connect(self.db, write=True) as con:
            con.executemany('UPDATE tasks SET queue_order=? WHERE task_id=?', [(10, 'a'), (30, 'b')])
        self.cli('queue', 'add', 'b')
        self.cli('queue', 'move', 'a', '--before', 'b')
        self.cli('queue', 'remove', 'd')
        with connect(self.db) as con:
            self.assertEqual([row[0] for row in con.execute('SELECT queue_order FROM tasks WHERE queue_order IS NOT NULL ORDER BY queue_order')], [10, 30])
        self.cli('queue', 'remove', 'a')
        self.assertEqual(list_queue(self.db)[0]['queue_position'], 1)
        with connect(self.db) as con:
            self.assertEqual(con.execute("SELECT queue_order FROM tasks WHERE task_id='b'").fetchone()[0], 30)

    def test_queue_summary_reads_only_latest_status_and_ignores_result_details(self):
        self.cli('queue', 'add', 'a', 'b')
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO runs(run_id,origin_id,task_id,server_id,source_path,status,updated_at,metrics) VALUES ('run-a','run-a','a','new','manifest.json','paused','stamp','incomplete')")
            con.execute("UPDATE runs SET audit_meta='incomplete' WHERE run_id='run-b'")
            con.execute("INSERT INTO runs(run_id,origin_id,task_id,server_id,source_path,status,updated_at,epoch,resumed_from) VALUES ('resume-b','resume-b','b','new','manifest.json','training_started','stamp',157,'run-b')")
        all_rows = list_queue(self.db)
        self.assertEqual([(row['task_id'], row['queue_position']) for row in all_rows], [('a', 1), ('b', 2)])
        row, = json.loads(self.cli('queue', 'list', '--plan', 'scale', '--json'))
        self.assertEqual((row['task_id'], row['queue_position'], row['status'], row['epoch']), ('b', 2, 'training_started', 157))

    def test_invalid_stored_memory_cannot_match_or_hide_other_tasks(self):
        self.cli('queue', 'add', 'a', 'b', 'c', '--servers', 'old', '--min-free-mib', '2048')
        with connect(self.db, write=True) as con:
            con.executemany('UPDATE tasks SET min_free_mib=? WHERE task_id=?', [(-1, 'a'), ('invalid', 'b')])
        sample = dict(gpus=[dict(gpu=0, free_mib=4096, busy=False, locked=False)], sampled_at='stamp', requirements={})
        with patch('deepsink.queue_preview.sample', return_value=sample):
            report = json.loads(self.cli('queue', 'preview', '--json'))
        self.assertEqual(report['first_candidate'], 'c')
        for row in report['tasks'][:2]:
            self.assertEqual((row['candidates'], row['required_mib']), ({}, None))
            self.assertIn('显存覆盖值无效', ' '.join(row['explanations']))

    def test_cli_preserves_other_server_after_malformed_sample(self):
        self.cli('queue', 'add', 'a', '--min-free-mib', '2048')
        card = dict(gpu=0, free_mib=4096, busy=False, locked=False)
        valid = dict(gpus=[card], sampled_at='stamp', requirements={})
        for invalid in ({}, dict(valid, gpus=[card, card, card]), dict(valid, gpus=[dict(card, locked=None)]), dict(valid, requirements={'foreign': {'mib': 1}})):
            with self.subTest(invalid=invalid), patch('deepsink.queue_preview.sample', side_effect=[invalid, valid]), contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(main(['queue', 'preview', '--db', str(self.db), '--json']), 1)
                report = json.loads(stdout.getvalue())
                self.assertEqual(set(report['errors']), {'new'})
                self.assertEqual((report['first_candidate'], report['tasks'][0]['candidates']), ('a', {'old': [0]}))

    def test_reordered_manifest_cannot_supply_another_tasks_threshold(self):
        large = {'name': 'a', 'min_free_mib': 24576}
        small = {'name': 'b', 'min_free_mib': 4096}
        manifest = {'jobs': [large, small]}
        digest = definition_digest(manifest, '#/jobs/0')
        with connect(self.db, write=True) as con:
            con.execute('UPDATE tasks SET definition_digest=? WHERE task_id=?', (digest, 'a'))
        self.cli('queue', 'add', 'a', '--servers', 'old')
        path = self.root / 'manifest.json'
        card = dict(gpu=0, free_mib=8192, busy=False, locked=False)
        def sample(server, sources, sample_gpus):
            if server.server_id == 'new':
                return probe(self.root, sources, False)
            return dict(gpus=[card], sampled_at='stamp', requirements={})
        with patch('deepsink.queue_preview.sample', side_effect=sample):
            path.write_text(json.dumps(manifest), encoding='utf-8')
            before = json.loads(self.cli('queue', 'preview', '--json'))
            self.assertEqual(before['tasks'][0]['required_mib'], 24576)
            path.write_text(json.dumps({'jobs': [small, large]}), encoding='utf-8')
            after = json.loads(self.cli('queue', 'preview', '--json'))
        self.assertIsNone(after['first_candidate'])
        self.assertIsNone(after['tasks'][0]['required_mib'])
        self.assertIn('任务定义已变化', ' '.join(after['tasks'][0]['explanations']))

    def test_manifest_pointer_and_missing_or_invalid_requirement(self):
        manifest = {'gpu_min_free_mib': 2, 'jobs': {'a/b': {'min_free_mib': 3}, 'b': {}}}
        self.assertEqual(manifest_memory(manifest, '#/jobs/a~1b'), 3)
        self.assertEqual(manifest_memory(manifest, 'a/b'), 3)
        self.assertEqual(manifest_memory(manifest, '#/jobs/b'), 2)
        self.assertIsNone(manifest_memory({'jobs': [{}]}, '#/jobs/0'))
        with self.assertRaises(ValueError):
            manifest_memory({'min_free_mib': -1}, None)
        (self.root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        result = probe(self.root, [('a', 'manifest.json', '#/jobs/b', None), ('b', 'manifest.json', '#/jobs/missing', None), ('c', '../manifest.json', None, None)], False)
        self.assertEqual(result['requirements']['a'], {'mib': 2})
        self.assertIn('error', result['requirements']['b'])
        self.assertIn('error', result['requirements']['c'])
