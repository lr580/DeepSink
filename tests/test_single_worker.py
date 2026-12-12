"""核对单实验状态文件的归属及预检归档与正式任务的边界。"""

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.task_store import select_tasks


class SingleWorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / 'remote'
        self.db = self.root / 'board.sqlite3'
        self.output = 'checkpoints/gwnet/seed43/run/hash'
        self.manifest = {'config': 'configs.gwnet', 'seed': 43, 'epochs': 200, 'checkpoint': self.output}
        self.state = {'seed': 43, 'checkpoint': self.output, 'log': str(self.repo / 'logs/run/train.log'), 'phase': 'training_started', 'epoch': 93}
        self.write(self.output + '/cfg.txt', 'DATASET:\n  NAME: GLA\nMODEL:\n  NAME: GraphWaveNet\nENV:\n  SEED: 43\nTRAIN:\n  NUM_EPOCHS: 200\n')
        self.write('logs/run/manifest.json', self.manifest)
        self.write('logs/run/train.log', 'Epoch 93 / 200')
        self.write('logs/run/worker_state.json', self.state)

    def write(self, name, value):
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')

    def preview(self):
        return import_tasks(self.db, [asdict(scan(self.repo, 'new'))], preview=True)[0]

    def test_single_worker_imports_epoch_and_log_without_changing_originals(self):
        archive = 'logs/run/preflight_attempts/attempt1/'
        self.write(archive + 'manifest.json', self.manifest)
        self.write(archive + 'worker_state.json', self.state)
        self.write(archive + 'cfg.txt', 'DATASET:\n  NAME: GLA\nMODEL:\n  NAME: GraphWaveNet\n')
        before = {p.relative_to(self.repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.repo.rglob('*') if p.is_file()}
        report = asdict(scan(self.repo, 'new'))
        receipt, = import_tasks(self.db, [report])
        task, = select_tasks(self.db)
        run, = task['runs']
        self.assertEqual(receipt['extracted_tasks'], 1)
        self.assertFalse(receipt['review'])
        self.assertEqual((run['status'], run['epoch'], run['epoch_budget']), ('training_started', 93, 200))
        self.assertEqual(run['log_path'], 'logs/run/train.log')
        self.assertEqual(run['output_dir'], self.output)
        self.assertFalse(any('preflight_attempts' in row['location']['path'] for row in report['sources']))
        import_tasks(self.db, [report])
        self.assertEqual(select_tasks(self.db), [task])
        self.write('logs/run/worker_state.json', dict(self.state, epoch=94))
        import_tasks(self.db, [asdict(scan(self.repo, 'new'))])
        refreshed, = select_tasks(self.db)
        self.assertEqual(refreshed['task_id'], task['task_id'])
        self.assertEqual(refreshed['runs'][0]['run_id'], run['run_id'])
        self.assertEqual(refreshed['runs'][0]['epoch'], 94)
        self.write('logs/run/worker_state.json', self.state)
        after = {p.relative_to(self.repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.repo.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_unscoped_worker_requires_unique_consistent_output(self):
        cases = [('missing_checkpoint', self.manifest, {k: v for k, v in self.state.items() if k != 'checkpoint'}), ('other_checkpoint', self.manifest, dict(self.state, checkpoint='checkpoints/other')), ('conflicting_seed', self.manifest, dict(self.state, seed=42)), ('different_job', self.manifest, dict(self.state, job='another')), ('multiple_jobs', {'jobs': [dict(self.manifest, name='one'), dict(self.manifest, name='two')]}, self.state)]
        for label, manifest, state in cases:
            with self.subTest(label=label):
                self.write('logs/run/manifest.json', manifest)
                self.write('logs/run/worker_state.json', state)
                receipt = self.preview()
                self.assertFalse(any(run['epoch'] is not None for task in receipt['tasks'] for run in task['runs']))

    def test_named_worker_still_matches_an_explicit_job_in_shared_directory(self):
        self.write('logs/run/manifest.json', {'jobs': [dict(self.manifest, name='one'), {'name': 'two', 'config': 'configs.other'}]})
        self.write('logs/run/worker_state.json', dict(self.state, job='one'))
        receipt = self.preview()
        one = next(task for task in receipt['tasks'] if task['name'] == 'one')
        two = next(task for task in receipt['tasks'] if task['name'] == 'two')
        self.assertEqual(one['runs'][0]['epoch'], 93)
        self.assertFalse(two['runs'])

    def test_other_manifests_sharing_output_remain_ambiguous(self):
        self.write('logs/run/independent_repeat/manifest.json', self.manifest)
        receipt = self.preview()
        self.assertEqual(receipt['extracted_tasks'], 2)
        self.assertTrue(any(item.get('disputed_output') == self.output for item in receipt['review']))
        self.assertFalse(any(run['output_dir'] for task in receipt['tasks'] for run in task['runs']))


if __name__ == '__main__':
    unittest.main()
