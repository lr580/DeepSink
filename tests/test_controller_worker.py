"""在 Linux 上隔离验证独立 worker；资源探针替身不使用真实 GPU 或训练数据。"""

import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

try:
    import worker
except ImportError:
    from deepsink import worker


@unittest.skipIf(os.name == 'nt', 'worker 仅在 Linux 执行机运行')
class ControllerWorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / 'source'
        source.mkdir()
        self.script = source / 'train.py'
        self.script.write_text("from pathlib import Path\nimport sys\np=Path(sys.argv[1]);p.mkdir(parents=True);(p/'once').open('x').write('done')\n", encoding='utf-8')
        self.token = __import__('uuid').uuid4().hex
        self.directory = self.root / 'logs/board_worker' / self.token
        self.directory.mkdir(parents=True)
        self.gpu = 985321
        self.cards = [dict(gpu=self.gpu, free_mib=24000, busy=False, locked=False)]
        self.target = dict(cwd='source', argv=['{python}', 'train.py', '{output_dir}'], env={}, checks={'source/train.py': hashlib.sha256(self.script.read_bytes()).hexdigest()}, output_dir='checkpoints/unique', audit_argv=['{python}', '-c', "import json,hashlib;from pathlib import Path;p=Path('{output_dir}');assert (p/'once').read_text()=='done';v={'overall':{'MAE':1.0}};m=p/'test_metrics.json';m.write_text(json.dumps(v));Path('{run_dir}/test.audit.json').write_text(json.dumps({'passed':True,'metrics':str(m),'metrics_sha256':hashlib.sha256(m.read_bytes()).hexdigest(),'values':v}))"])
        self.request = dict(token=self.token, task_id=self.token, name='test', server_id='old', repo_root=str(self.root), python_bin=sys.executable, gpu=self.gpu, min_free_mib=16000, reserved_idle_gpus=0, target=self.target)
        worker.event(self.directory, 'submitted', token=self.token, name='test')

    def execute(self):
        return worker.execute(self.request, self.directory, snapshot=lambda: self.cards)

    def test_executes_exactly_once_and_audit_evidence_is_retained(self):
        result = self.execute()
        self.assertEqual(result['state'], 'completed')
        self.assertTrue((self.directory / 'train.log').is_file())
        self.assertTrue((self.directory / 'audit.log').is_file())
        self.assertEqual((self.root / 'checkpoints/unique/once').read_text(), 'done')
        self.assertEqual(json.loads((self.directory / 'worker_state.json').read_text())['phase'], 'completed')
        self.assertEqual(self.execute()['state'], 'failed')

    def test_resource_reserve_and_foreign_process_reject_before_launch(self):
        self.request['reserved_idle_gpus'] = 1
        self.assertEqual(self.execute()['state'], 'rejected')
        self.request['reserved_idle_gpus'] = 0
        self.cards[0]['busy'] = True
        self.assertEqual(self.execute()['state'], 'rejected')
        self.assertFalse((self.directory / 'train.log').exists())

    def test_existing_gpu_lock_rejects_and_releases_admission_lock(self):
        import fcntl
        with open('/tmp/basicts_granularity_gpu_' + str(self.gpu) + '.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.execute()['state'], 'rejected')
        self.assertEqual(self.execute()['state'], 'completed')

    def test_changed_input_or_existing_output_never_runs_training(self):
        self.script.write_text('changed')
        self.assertEqual(self.execute()['state'], 'failed')
        self.assertFalse((self.directory / 'train.log').exists())

    def test_audit_failure_preserves_output_and_never_reports_completed(self):
        self.target['audit_argv'] = ['{python}', '-c', 'raise SystemExit(4)']
        result = self.execute()
        self.assertEqual((result['state'], result['exit_code']), ('failed', 4))
        self.assertTrue((self.root / 'checkpoints/unique/once').is_file())

    def test_audit_zero_exit_without_a_report_is_failed(self):
        """防止审核脚本只返回零就把缺报告的结果标成成功。"""
        self.target['audit_argv'] = ['{python}', '-c', 'pass']
        result = self.execute()
        self.assertEqual((result['state'],result['failed_stage']),('failed','audit'))
        self.assertTrue((self.directory/'audit.log').is_file())

    def test_launch_is_idempotent_and_status_uses_original_process_identity(self):
        # 该测试用假资源探针替换 standalone 包内入口，不调用 nvidia-smi。
        source = Path(worker.__file__).read_text().replace('snapshot = gpu_snapshot', 'snapshot = lambda: ' + repr(self.cards))
        probe = 'def gpu_snapshot():\n    raise AssertionError("不应调用真实 GPU")\n'
        another = self.root / 'other'
        another.mkdir()
        (another / 'source').mkdir()
        (another / 'source/train.py').write_bytes(self.script.read_bytes())
        self.request['repo_root'] = str(another)
        first = worker.launch(self.request, source, probe)
        second = worker.launch(self.request, source, probe)
        self.assertEqual(first['token'], second['token'])
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = worker.status(another, self.token)
            if result['state'] not in ('submitted', 'running'):
                break
            time.sleep(0.05)
        self.assertEqual(result['state'], 'completed', result)
        self.assertEqual(worker.launch(self.request, source, probe)['state'], 'completed')
        value = dict(result, state='running', worker_start='wrong-process')
        worker.atomic(another / 'logs/board_worker' / self.token / 'receipt.json', value)
        self.assertEqual(worker.status(another, self.token)['state'], 'uncertain')

    def test_handoff_only_stops_verified_waiting_process_and_keeps_receipt(self):
        import subprocess
        manifest = self.root / 'logs/legacy/manifest.json'
        manifest.parent.mkdir(parents=True)
        legacy = manifest.parent / 'worker.py'
        state_path = manifest.parent / 'test_worker_state.json'
        legacy.write_text("import os,json,time,fcntl\nfrom pathlib import Path\np=Path(__file__).parent\nlock=(p/'condition.worker.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX)\n(p/'test_worker_state.json').write_text(json.dumps({'supervisor_pid':os.getpid(),'phase':'queued_after'}))\nwhile True: time.sleep(0.1)\n", encoding='utf-8')
        manifest.write_text(json.dumps({'jobs': [dict(name='test', condition='condition', checkpoint='checkpoints/never-started')]}))
        process = subprocess.Popen([sys.executable, '-u', str(legacy), str(manifest), 'condition'])
        try:
            deadline = time.monotonic() + 3
            while not state_path.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            request = dict(run_id='run-test', task_id='test', name='test', manifest='logs/legacy/manifest.json', worker_sha256=worker.file_hash(legacy))
            proof = worker.handoff(self.root, request)
            process.wait(timeout=3)
            self.assertTrue(proof['released'])
            self.assertEqual(proof['previous_state']['phase'], 'queued_after')
            self.assertEqual(json.loads(state_path.read_text())['phase'], 'paused')
            self.assertEqual(worker.handoff(self.root, request), proof)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()

    def test_handoff_refuses_running_worker_and_resumes_it_after_check(self):
        import subprocess
        manifest = self.root / 'logs/running/manifest.json'
        manifest.parent.mkdir(parents=True)
        legacy = manifest.parent / 'worker.py'
        state_path = manifest.parent / 'test_worker_state.json'
        legacy.write_text("import os,json,time,fcntl\nfrom pathlib import Path\np=Path(__file__).parent\nlock=(p/'condition.worker.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX)\n(p/'test_worker_state.json').write_text(json.dumps({'supervisor_pid':os.getpid(),'phase':'training_started'}))\nwhile True: time.sleep(0.1)\n", encoding='utf-8')
        manifest.write_text(json.dumps({'jobs': [dict(name='test', condition='condition', checkpoint='checkpoints/never-started')]}))
        process = subprocess.Popen([sys.executable, str(legacy), str(manifest), 'condition'])
        try:
            deadline = time.monotonic() + 3
            while not state_path.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            with self.assertRaises(ValueError):
                worker.handoff(self.root, dict(run_id='run-test', task_id='test', name='test', manifest='logs/running/manifest.json', worker_sha256=worker.file_hash(legacy)))
            self.assertIsNone(process.poll())
            self.assertNotEqual(Path('/proc/' + str(process.pid) + '/stat').read_text().rsplit(')', 1)[1].split()[0], 'T')
        finally:
            process.kill()
            process.wait()


if __name__ == '__main__':
    unittest.main()
