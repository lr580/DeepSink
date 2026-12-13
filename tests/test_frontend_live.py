"""核验改写进程名后的实验识别，以及现场日志与任务的唯一关联。"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deepsink.web import live_probe
from deepsink.web.service import live_server
from deepsink.task_store import connect, insert_row


class LiveProbeTests(unittest.TestCase):
    def test_titled_cache_uses_stage_log_and_training_reads_current_epoch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            directory = root / 'logs/board_worker/token'
            directory.mkdir(parents=True)
            cache = directory / 'cache.log'
            cache.write_text('RAG cache[train]: 20%')
            (directory / 'task_worker_state.json').write_text(json.dumps(dict(phase='cache_preparing', cache_log=str(cache))))
            title = 'STMetaRAFTFusionReliabilityV3(GLA)@BasicTS'
            self.assertEqual(live_probe.log_progress(root, 'logs/board_worker/token/cache.log', title), dict(phase='cache_preparing'))
            cache.write_text('RAG cache[train]: 37%|xxx| 246/657 [36:58<1:01:43, 9.01s/it]\rRAG cache[train]: 38%|xxx| 247/657 [37:07<1:01:30, 9.01s/it]')
            progress = live_probe.log_progress(root, 'logs/board_worker/token/cache.log', title)
            self.assertEqual(progress['cache_progress'], dict(mode='train', completed=247, total=657, percent=37.6, elapsed='37:07', remaining='1:01:30'))
            with cache.open('a') as stream:
                stream.write('\rRAG cache[valid]: 0%| | 0/219 [00:00<?, ?it/s]')
            self.assertEqual(live_probe.log_progress(root, 'logs/board_worker/token/cache.log', title)['cache_progress']['mode'], 'valid')
            (directory / 'train.log').write_text('Epoch 1 / 200\ntraining batch 100\n')
            self.assertEqual(live_probe.log_progress(root, 'logs/board_worker/token/train.log', title), dict(phase='training_started', epoch=1, epoch_budget=200, epoch_seconds=None, epoch_finished_at=None))

    def test_epoch_seconds_averages_the_last_three_logged_epochs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lines = [f'2026-12-11 05:5{index}:00,000 - easytorch-training - INFO - Epoch {index + 1} / 10\n' for index in range(5)]
            lines.append('2026-12-11 05:54:30,000 - easytorch-training - INFO - Result <train>: [MAE: 1.0]\n')
            (root / 'train.log').write_text(''.join(lines))
            progress = live_probe.log_progress(root, 'train.log', 'train.py')
            self.assertEqual((progress['epoch'], progress['epoch_budget']), (5, 10))
            self.assertEqual(progress['epoch_seconds'], 60.0)
            self.assertEqual(progress['epoch_finished_at'], '2026-12-11 05:54:30')

    def test_titled_processes_collapse_children_and_keep_other_gpu_users(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'repo'
            proc = Path(folder) / 'proc'
            cases = {101: (1, root, ['GraphWaveNet(GLA)@BasicTS']), 102: (101, root, ['GraphWaveNet(GLA)@BasicTS']), 201: (1, Path(folder) / 'other', ['/usr/bin/python', 'train.py']), 202: (1, Path(folder) / 'other', ['GraphWaveNet(GLA)@BasicTS']), 301: (1, root, ['/usr/bin/python', 'scripts/prepare_rag_cache.py', '-c', 'demo']), 302: (1, root, ['/usr/bin/python', 'experiments/train.py', '-c', 'legacy'])}
            for pid, (parent, cwd, argv) in cases.items():
                directory = proc / str(pid)
                directory.mkdir(parents=True)
                (directory / 'cmdline').write_bytes(('\0'.join(argv) + '\0\0').encode())
                (directory / 'stat').write_text(f'{pid} (worker) S {parent} 0 0')
                (directory / 'comm').write_text('worker')
            original_resolve = Path.resolve

            def resolve(path, strict=False):
                if path.name == 'cwd' and path.parent.parent == proc:
                    return cases[int(path.parent.name)][1]
                if path.parent.name == 'fd' and path.parent.parent.parent == proc:
                    return root / 'logs/demo/train.log'
                return original_resolve(path, strict=strict)

            cards = [dict(gpu=0, pids=[101, 102]), dict(gpu=1, pids=[201, 202])]
            with patch.object(live_probe, 'Path', side_effect=lambda value, *parts: proc.joinpath(*parts) if value == '/proc' else Path(value, *parts)), patch.object(Path, 'resolve', autospec=True, side_effect=resolve), patch('deepsink.queue_probe.gpu_snapshot', return_value=cards):
                sample = live_probe.live_snapshot(root)
            rows = {row['pid']: row for row in sample['processes']}
            self.assertEqual(set(rows), {101, 201, 202, 301, 302})
            self.assertTrue(rows[101]['training'])
            self.assertEqual(rows[101]['gpus'], [0])
            self.assertEqual(rows[101]['log_path'], 'logs/demo/train.log')
            self.assertFalse(rows[201]['training'])
            self.assertFalse(rows[202]['training'])
            self.assertEqual(rows[301]['phase'], 'cache_preparing')
            self.assertEqual(rows[302]['config'], 'legacy')


class LiveTaskLinkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'board.db'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo',NULL)")
            con.execute("INSERT INTO servers VALUES ('old','/other',NULL)")
            for identity, directory, server in [('single', 'single', 'new'), ('a', 'group', 'new'), ('b', 'group', 'new'), ('foreign', 'single', 'old')]:
                insert_row(con, 'tasks', dict(task_id=identity, origin_id=identity, name=identity, server_id=server, source_path=f'logs/{directory}/manifest.json', updated_at='2026-12-11'))
            insert_row(con, 'runs', dict(run_id='run-a', origin_id='run-a', task_id='a', server_id='new', source_path='logs/group/manifest.json', status='training_started', updated_at='2026-12-11'))

    def sample(self, log):
        payload = dict(processes=[dict(pid=101, training=True, log_path=log)])
        result = subprocess.CompletedProcess([], 0, json.dumps(payload), '')
        with patch('deepsink.web.service.remote_command', return_value=result):
            return live_server(self.db, 'new')['processes'][0]

    def test_unique_manifest_directory_links_even_without_a_run(self):
        row = self.sample('logs/single/train.log')
        self.assertEqual(row['task_id'], 'single')
        self.assertIsNone(row['run_id'])
        self.assertEqual(row['log_path'], 'logs/single/train.log')

    def test_controller_cache_log_links_to_dispatched_run_with_batch_definition(self):
        from deepsink.task_store import encode
        with connect(self.db, write=True) as con:
            con.execute("UPDATE tasks SET source_path='logs/batch/batch.json' WHERE task_id='a'")
            con.execute("INSERT INTO dispatches(token,task_id,server_id,gpu,state,request,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)", ('dispatch-a', 'a', 'new', 1, 'running', encode({}), '2026-12-12', '2026-12-12'))
        row = self.sample('logs/board_worker/dispatch-a/cache.log')
        self.assertEqual((row['task_id'], row['run_id'], row['name']), ('a', 'run-dispatch-a', 'a'))
        self.assertNotIn('task_id', self.sample('logs/board_worker/unknown/cache.log'))

    def test_shared_manifest_requires_a_matching_job_log(self):
        self.assertEqual(self.sample('logs/group/train.log')['ambiguous'], '同目录存在多条候选任务')
        row = self.sample('logs/group/a.log')
        self.assertEqual((row['task_id'], row['run_id']), ('a', 'run-a'))

    def test_ambiguous_explicit_logs_remain_unlinked(self):
        with connect(self.db, write=True) as con:
            con.execute("UPDATE runs SET log_path='logs/single/train.log'")
            insert_row(con, 'runs', dict(run_id='run-b', origin_id='run-b', task_id='b', server_id='new', source_path='logs/group/manifest.json', log_path='logs/single/train.log', status='training_started', updated_at='2026-12-11'))
        row = self.sample('logs/single/train.log')
        self.assertNotIn('task_id', row)
        self.assertEqual(row['ambiguous'], '同一条日志对应多条运行')

    def test_directory_with_multiple_runs_never_inherits_the_latest_run(self):
        with connect(self.db, write=True) as con:
            for run_id, day in [('run-s1', '2026-12-11'), ('run-s2', '2026-12-12')]:
                insert_row(con, 'runs', dict(run_id=run_id, origin_id=run_id, task_id='single', server_id='new', source_path='logs/single/manifest.json', status='training_started', updated_at=day))
        row = self.sample('logs/single/train.log')
        self.assertNotIn('task_id', row)
        self.assertNotIn('run_id', row)
        self.assertEqual(row['ambiguous'], '同目录任务已有多次运行')

    def test_single_run_is_the_only_equivalent_evidence(self):
        with connect(self.db, write=True) as con:
            insert_row(con, 'runs', dict(run_id='run-only', origin_id='run-only', task_id='single', server_id='new', source_path='logs/single/manifest.json', status='training_started', updated_at='2026-12-11'))
        row = self.sample('logs/single/other-name.log')
        self.assertEqual((row['task_id'], row['run_id']), ('single', 'run-only'))

    def test_sampling_failure_raises_without_creating_rows(self):
        result = subprocess.CompletedProcess([], 1, '', 'ssh: connect failed')
        with patch('deepsink.web.service.remote_command', return_value=result), self.assertRaisesRegex(ValueError, 'connect failed'):
            live_server(self.db, 'new')
