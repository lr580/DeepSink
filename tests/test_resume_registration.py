"""核验补登记的接续记录能恢复同一任务的历史与指标归属。"""

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.task_store import select_tasks


class ResumeRegistrationTests(unittest.TestCase):
    def test_registered_continuation_keeps_paused_run_and_owns_final_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / 'remote'
            db = root / 'board.sqlite3'
            group = 'logs/reliability'
            output = 'checkpoints/reliability/seed_43/run/hash'
            job = dict(name='reliability_43', config='configs.reliability', seed=43, epochs=200, checkpoint=output, log=group + '/original.log', model='v3')
            files = {group + '/manifest.json': {'jobs': [job]}, group + '/reliability_43_worker_state.json': dict(job=job['name'], phase='paused', epoch=156), output + '/cfg.txt': 'DATASET:\n  NAME: GLA\nENV:\n  SEED: 43\nMODEL:\n  NAME: STMetaRAFTFusionReliabilityV3\nTRAIN:\n  NUM_EPOCHS: 200\n', output + '/training_log_original.log': 'Epoch 156 / 200', output + '/training_log_resume.log': 'Resume training\nEpoch 200 / 200', output + '/test_metrics.json': {'overall': {'MAE': 19.9, 'RMSE': 32.9, 'MAPE': 0.12}}, group + '/original.log': 'Epoch 156 / 200'}
            for name, value in files.items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
            import_tasks(db, [asdict(scan(repo, 'new'))])
            original, = select_tasks(db)
            self.assertEqual(original['model'], 'STMetaRAFTFusionReliabilityV3')
            old_run, = original['runs']
            self.assertEqual(old_run['status'], 'output_ambiguous')
            self.assertIsNone(old_run['metrics'])
            registration = repo / group / 'resume_record_20261212'
            registration.mkdir()
            manifest = {'resumed_from_checkpoints': True, 'jobs': [dict(job, resume_from=output + '/checkpoint_156.pt', resume_log=output + '/training_log_resume.log')]}
            (registration / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            (registration / 'reliability_43_worker_state.json').write_text(json.dumps(dict(job=job['name'], phase='completed', epoch=200, checkpoint=output)), encoding='utf-8')
            report = asdict(scan(repo, 'new'))
            receipt, = import_tasks(db, [report])
            current, = select_tasks(db)
            first, resumed = current['runs']
            self.assertEqual(current['task_id'], original['task_id'])
            self.assertEqual((first['run_id'], first['status'], first['epoch'], first['metrics']), (old_run['run_id'], 'paused', 156, None))
            self.assertEqual((resumed['status'], resumed['epoch'], resumed['resumed_from']), ('completed', 200, first['run_id']))
            self.assertEqual(resumed['log_path'], output + '/training_log_resume.log')
            self.assertEqual(resumed['metrics']['overall']['MAE'], 19.9)
            self.assertIsNone(current['queue_order'])
            self.assertFalse(any(item.get('disputed_output') == output for item in receipt['review']))
            import_tasks(db, [report])
            self.assertEqual(select_tasks(db), [current])
