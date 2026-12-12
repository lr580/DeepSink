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
