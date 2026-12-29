"""核对自动审核、终态回执和结果入库，不调用真实训练或GPU。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from deepsink import worker
from deepsink.comparison import admission
from deepsink.controller import record_receipt
from deepsink.models import BoardStatus
from deepsink.task_store import connect, insert_row, select_tasks


class AutomaticReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.output = self.root/'checkpoints/run'
        self.directory = self.root/'logs/board_worker'/('a'*32)
        self.output.mkdir(parents=True)
        self.directory.mkdir(parents=True)
        self.metrics = dict(overall=dict(MAE=1.2,MAPE=0.1,RMSE=2.3),horizon_3=dict(MAE=1.1,MAPE=0.09,RMSE=2.1))
        self.metric_path = self.output/'test_metrics.json'
        self.metric_path.write_text(json.dumps(self.metrics),encoding='utf-8')
        self.audit_path = self.directory/'trial.audit.json'
        self.audit = dict(passed=True,epochs=200,validation_calls=200,test_calls=1,metrics='checkpoints/run/test_metrics.json',metrics_sha256=hashlib.sha256(self.metric_path.read_bytes()).hexdigest(),values=self.metrics,finished_at='2026-12-29T10:00:00+00:00')
        self.audit_path.write_text(json.dumps(self.audit),encoding='utf-8')
        (self.output/'cfg.txt').write_text('DATASET:\n  NAME: SD\n  PARAM:\n    input_len: 12\n    output_len: 12\nMODEL:\n  NAME: Example\nENV:\n  SEED: 42\nTRAIN:\n  NUM_EPOCHS: 200\n',encoding='utf-8')
        self.token = 'a'*32
        self.request = dict(token=self.token,name='trial',repo_root=str(self.root),target=dict(output_dir='checkpoints/run'))

    def rewrite_audit(self, **values):
        self.audit.update(values)
        self.audit_path.write_text(json.dumps(self.audit),encoding='utf-8')

    def test_passed_report_is_bound_to_metrics_and_contains_query_metadata(self):
        result = worker.completion_result(self.request,self.directory)
        self.assertEqual(result['metrics'],self.metrics)
        self.assertEqual((result['dataset'],result['model'],result['seed'],result['epoch_budget'],result['input_len'],result['output_len']),('SD','Example',42,200,12,12))
        self.assertTrue(result['audit_meta']['automatic_review'])
        self.assertEqual(result['audit_path'],'logs/board_worker/'+self.token+'/trial.audit.json')

    def test_exit_success_without_report_does_not_pass(self):
        self.audit_path.unlink()
        with self.assertRaisesRegex(ValueError,'没有唯一'):
            worker.completion_result(self.request,self.directory)

    def test_rejects_failed_report_changed_metrics_foreign_output_and_nonfinite_values(self):
        for change in (dict(passed=False,reason='重复测试'),dict(metrics_sha256='0'*64),dict(values={}),dict(metrics='checkpoints/other/test_metrics.json')):
            with self.subTest(change=change):
                before = dict(self.audit)
                self.rewrite_audit(**change)
                with self.assertRaises(ValueError):worker.completion_result(self.request,self.directory)
                self.audit = before
                self.rewrite_audit()
        self.metrics['overall']['MAE'] = float('inf')
        self.metric_path.write_text(json.dumps(self.metrics),encoding='utf-8')
        self.rewrite_audit(metrics_sha256=hashlib.sha256(self.metric_path.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError,'非有限值'):worker.completion_result(self.request,self.directory)

    def test_old_supervisor_completed_receipt_is_automatically_enriched_or_failed(self):
        (self.directory/'request.json').write_text(json.dumps(self.request),encoding='utf-8')
        worker.event(self.directory,'completed',token=self.token,name='trial')
        result = worker.status(self.root,self.token)
        self.assertEqual(result['state'],'completed')
        self.assertEqual(result['result']['metrics'],self.metrics)
        self.rewrite_audit(passed=False,reason='测试次数不符')
        result = worker.status(self.root,self.token)
        self.assertEqual((result['state'],result['failed_stage']),('failed','audit'))
        self.assertIn('测试次数不符',result['error'])
        self.assertEqual(json.loads((self.directory/'worker_state.json').read_text(encoding='utf-8'))['phase'],'failed')

    def prepare_database(self):
        db = self.root/'test.db'
        with connect(db,write=True) as con:
            con.execute("INSERT INTO servers VALUES ('old','/repo',NULL)")
            insert_row(con,'tasks',dict(task_id='trial',origin_id='trial',server_id='old',source_path='manifest.json',name='trial',updated_at='2026-12-28'))
            con.execute("INSERT INTO dispatches(token,task_id,server_id,gpu,state,request,created_at,updated_at) VALUES (?,'trial','old',0,'running',?,'t','t')",(self.token,json.dumps(self.request)))
        return db

    def test_completed_receipt_publishes_metrics_without_scan_and_failure_overrides_old_pass(self):
        db = self.prepare_database()
        result = worker.completion_result(self.request,self.directory)
        receipt = dict(token=self.token,state='completed',result=result)
        record_receipt(db,self.token,receipt)
        record_receipt(db,self.token,receipt)
        task, = select_tasks(db)
        run, = task['runs']
        self.assertEqual((task['dataset'],task['model'],task['seed']),('SD','Example',42))
        self.assertEqual((run['status'],run['metrics'],run['epoch'],run['epoch_budget']),('audit_passed',self.metrics,200,200))
        self.assertIsNone(admission(task,run,'overall')[1])
        record_receipt(db,self.token,dict(token=self.token,state='failed',failed_stage='audit',error='自动审核失败：测试次数不符'))
        task, = select_tasks(db)
        run, = task['runs']
        self.assertEqual(run['status'],'failed')
        self.assertFalse(run['audit_meta']['passed'])
        self.assertEqual(admission(task,run,'overall')[1]['category'],'failed_run')
        self.assertEqual(run['metrics'],self.metrics)

    def test_intermediate_metrics_are_not_published_before_automatic_review(self):
        db = self.prepare_database()
        record_receipt(db,self.token,dict(token=self.token,state='running',stage='auditing'))
        task, = select_tasks(db)
        run, = task['runs']
        run['metrics'] = self.metrics
        self.assertEqual(admission(task,run,'overall')[1]['category'],'incomplete_run')
        self.assertEqual(run['audit_meta']['stage'],'auditing')

    def test_malformed_completion_is_a_failure_instead_of_pending_review(self):
        for result in (None,dict(audit_meta=dict(passed=False)),dict(audit_meta=dict(passed=True),output_dir='checkpoints/other')):
            with self.subTest(result=result):
                db = self.prepare_database() if not (self.root/'test.db').exists() else self.root/'test.db'
                record_receipt(db,self.token,dict(token=self.token,state='completed',result=result))
                run, = select_tasks(db)[0]['runs']
                self.assertEqual(run['status'],'failed')
                self.assertEqual(run['audit_meta']['failed_stage'],'audit')

    def test_explicit_failure_wins_over_a_stale_passed_report(self):
        self.assertEqual(BoardStatus.from_evidence('failed',has_metrics=True,audit_passed=True),BoardStatus.FAILED)


if __name__=='__main__':
    unittest.main()
