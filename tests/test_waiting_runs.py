"""核对尚无训练产物的等待阶段不会被丢弃，也不会改变手工队列。"""

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.queue import edit_queue
from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.task_store import select_tasks


class WaitingRunTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / 'remote'
        self.db = self.root / 'board.sqlite3'
        self.group = self.repo / 'logs/group'
        self.group.mkdir(parents=True)

    def write(self, name, value):
        (self.group / name).write_text(json.dumps(value), encoding='utf-8')

    def import_scan(self):
        report = asdict(scan(self.repo, 'old'))
        return import_tasks(self.db, [report])

    def test_named_state_without_log_or_output_creates_one_run_and_keeps_queue(self):
        phases = ['queued', 'queued_after', 'cache_preparing', 'cache_ready', 'waiting_for_gpu', 'blocked_cache', 'blocked_stage', 'preflight_revised', 'future_phase']
        self.write('manifest.json', {'jobs': [dict(name=phase, seed=43, epochs=200) for phase in phases] + [dict(name='planned', phase='queued')]})
        self.import_scan()
        before = {task['name']: task for task in select_tasks(self.db)}
        self.assertTrue(all(task['status'] == 'defined' and not task['runs'] for task in before.values()))
        edit_queue(self.db, 'add', [before['queued_after']['task_id']], allowed_server_ids=['old'], gpu_ids=[5])
        for phase in phases:
            self.write(phase + '_worker_state.json', dict(job=phase, phase=phase, predecessor='previous'))
        originals = {path.name: path.read_bytes() for path in self.group.iterdir()}
        self.import_scan()
        after = {task['name']: task for task in select_tasks(self.db)}
        for phase in phases:
            with self.subTest(phase=phase):
                task = after[phase]
                run, = task['runs']
                self.assertEqual(task['task_id'], before[phase]['task_id'])
                self.assertEqual(run['status'], 'unknown' if phase == 'future_phase' else phase)
                self.assertEqual(run['source_phase'], phase)
                self.assertIsNone(run['epoch'])
                self.assertIsNone(run['metrics'])
                self.assertIsNone(run['log_path'])
                self.assertIsNone(run['output_dir'])
                self.assertEqual(run['epoch_budget'], 200)
                self.assertEqual(task['queue_position'], 1 if phase == 'queued_after' else None)
        self.assertEqual(after['queued_after']['gpu_ids'], [5])
        self.assertEqual(after['queued_after']['allowed_server_ids'], ['old'])
        self.assertFalse(after['planned']['runs'])
        self.import_scan()
        self.assertEqual({task['name']: task for task in select_tasks(self.db)}, after)
        self.assertEqual({path.name: path.read_bytes() for path in self.group.iterdir()}, originals)

    def test_waiting_to_training_keeps_the_same_run_and_unmatched_states_stay_unassigned(self):
        self.write('manifest.json', {'jobs': [dict(name='one'), dict(name='two')]})
        self.write('one_worker_state.json', dict(job='one', phase='queued_after'))
        self.write('foreign_worker_state.json', dict(job='other', phase='queued_after'))
        self.write('worker_state.json', dict(phase='queued_after'))
        self.import_scan()
        before = {task['name']: task for task in select_tasks(self.db)}
        old_run, = before['one']['runs']
        self.assertFalse(before['two']['runs'])
        self.write('one_worker_state.json', dict(job='one', phase='training_started', epoch=1))
        self.import_scan()
        after = {task['name']: task for task in select_tasks(self.db)}
        new_run, = after['one']['runs']
        self.assertEqual(new_run['run_id'], old_run['run_id'])
        self.assertEqual((new_run['status'], new_run['epoch']), ('training_started', 1))
        self.assertFalse(after['two']['runs'])

    def test_model_alias_uses_explicit_training_class_without_importing_config(self):
        jobs = [dict(name='v3', model='v3', training_parameters={'model': 'examples.arch.v3.STMetaRAFTFusionReliabilityV3'}), dict(name='gwnet', model='gwnet', training_parameters={'model': 'baselines.GWNet.arch.GraphWaveNet'}), dict(name='plain', model='HistoricalModel'), dict(name='invalid', model='KeepAlias', training_parameters={'model': 'not a class path'})]
        self.write('manifest.json', {'jobs': jobs})
        self.import_scan()
        tasks = {task['name']: task for task in select_tasks(self.db)}
        self.assertEqual({name: task['model'] for name, task in tasks.items()}, dict(v3='STMetaRAFTFusionReliabilityV3', gwnet='GraphWaveNet', plain='HistoricalModel', invalid='KeepAlias'))
        self.assertTrue(all(not task['runs'] for task in tasks.values()))

    def test_actual_output_model_overrides_manifest_config_module(self):
        output = self.repo / 'checkpoints/gwnet/run'
        output.mkdir(parents=True)
        (output / 'cfg.txt').write_text('DATASET:\n  NAME: GBA\nMODEL:\n  NAME: GraphWaveNet\nTRAIN:\n  NUM_EPOCHS: 200\n', encoding='utf-8')
        self.write('manifest.json', {'jobs': [dict(name='gwnet', checkpoint='checkpoints/gwnet/run', training_parameters={'model': 'baselines.GWNet.GBA'})]})
        self.import_scan()
        task, = select_tasks(self.db)
        self.assertEqual(task['model'], 'GraphWaveNet')
