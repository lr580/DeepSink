"""核对单实验状态文件的归属及预检归档与正式任务的边界。"""

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.dispatch_store import SCHEMA
from deepsink.task_store import connect, select_tasks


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

    def dispatched_pair(self, phase):
        """先登记计划，再由本机派发记录和远端回执共同指认实际执行清单。"""
        self.repo = self.root / 'pair'
        job = dict(self.manifest, name='trial', dataset='GLA')
        self.write('logs/plan/manifest.json', {'jobs': [job]})
        import_tasks(self.db, [asdict(scan(self.repo, 'new'))])
        task, = select_tasks(self.db)
        token = 'a' * 32
        identity = dict(token=token, server_id='new', task_id=task['task_id'], name=job['name'])
        request = dict(identity, target=dict(output_dir=self.output))
        receipt = dict(identity, state=phase, output_dir=self.output)
        with connect(self.db, True) as con:
            for statement in SCHEMA:
                con.execute(statement)
            con.execute("INSERT INTO dispatches(token,task_id,server_id,gpu,state,request,receipt,created_at,updated_at) VALUES (?,?,'new',0,?,?,?,'t','t')", (token,task['task_id'],phase,json.dumps(request),json.dumps(receipt)))
        base = 'logs/board_worker/' + token + '/'
        self.write(base + 'manifest.json', dict(name='trial', tag=token, board_task_id=task['task_id'], log=base+'train.log', checkpoint=self.output))
        self.write(base + 'train.log', 'train')
        self.write(base + 'worker_state.json', dict(job='trial', log=base+'train.log', phase=phase))
        self.write(base + 'trial_worker_state.json', dict(job='trial', log=base+'train.log', phase='training_started', checkpoint=self.output))
        self.write(self.output + '/cfg.txt', 'DATASET:\n  NAME: GLA\nMODEL:\n  NAME: GraphWaveNet\nENV:\n  SEED: 43\n')
        if phase == 'completed':
            path = self.output + '/test_metrics.json'
            self.write(path, {'overall': {'MAE': 17.8, 'RMSE': 30.2, 'MAPE': 0.115}})
            self.write(base + 'trial.audit.json', dict(passed=True, metrics=path, metrics_sha256=hashlib.sha256((self.repo / path).read_bytes()).hexdigest()))
        return 'run-' + token

    def test_dispatch_verifies_writer_and_rechecks_digest_on_rescan(self):
        run_id = self.dispatched_pair('completed')
        self.assertFalse(self.preview()['review'])
        for _ in range(2):
            import_tasks(self.db, [asdict(scan(self.repo, 'new'))])
            task, = select_tasks(self.db)
            run, = task['runs']
            self.assertEqual((run['run_id'],run['status'],run['metrics']['overall']['MAE']), (run_id,'audit_passed',17.8))
        self.write(self.output + '/test_metrics.json', {'overall': {'MAE': 18.3}})
        history = self.db.parent / 'attribution_reviews.json'
        history.write_text(json.dumps({run_id: {'output_dir': self.output}}), encoding='utf-8')
        receipt, = import_tasks(self.db, [asdict(scan(self.repo, 'new'))])
        self.assertTrue(any(item.get('disputed_output') == self.output for item in receipt['review']))
        run, = select_tasks(self.db)[0]['runs']
        self.assertEqual((run['status'],run['metrics']), ('output_ambiguous',None))

    def test_failed_dispatch_keeps_failure_without_metrics(self):
        run_id = self.dispatched_pair('failed')
        import_tasks(self.db, [asdict(scan(self.repo, 'new'))])
        run, = select_tasks(self.db)[0]['runs']
        self.assertEqual((run['run_id'],run['status'],run['metrics']), (run_id,'failed',None))

    def test_explicit_failed_audit_is_imported_as_failure(self):
        """训练已结束但审核报告未通过时直接失败，不产生待人工审核阶段。"""
        self.write('logs/run/worker_state.json',dict(self.state,phase='completed',epoch=200))
        self.write(self.output+'/test_metrics.json',dict(overall=dict(MAE=1.0,MAPE=0.1,RMSE=2.0)))
        self.manifest['audit'] = 'logs/run/review.audit.json'
        self.write('logs/run/manifest.json',self.manifest)
        self.write('logs/run/review.audit.json',dict(passed=False,metrics=self.output+'/test_metrics.json',error='最终测试次数为2'))
        import_tasks(self.db,[asdict(scan(self.repo,'new'))])
        run, = select_tasks(self.db)[0]['runs']
        self.assertEqual(run['status'],'failed')
        self.assertFalse(run['audit_meta']['passed'])
        self.assertEqual(run['audit_meta']['error'],'最终测试次数为2')

    def test_failed_dispatched_review_keeps_failure_when_metrics_exist(self):
        """失败回执已经确定写入者，保留指标排查，不改成输出归属待核对。"""
        run_id = self.dispatched_pair('failed')
        self.write(self.output+'/test_metrics.json',dict(overall=dict(MAE=1.0,MAPE=0.1,RMSE=2.0)))
        import_tasks(self.db,[asdict(scan(self.repo,'new'))])
        run, = select_tasks(self.db)[0]['runs']
        self.assertEqual((run['run_id'],run['status']),(run_id,'failed'))
        self.assertEqual(run['metrics']['overall']['MAE'],1.0)

    def test_wrong_receipt_cannot_claim_metrics(self):
        self.dispatched_pair('completed')
        with connect(self.db, True) as con:
            con.execute("UPDATE dispatches SET receipt='{}'")
        receipt = self.preview()
        self.assertTrue(any(item.get('disputed_output') == self.output for item in receipt['review']))
        self.assertFalse(any(run['metrics'] for task in receipt['tasks'] for run in task['runs']))


if __name__ == '__main__':
    unittest.main()
