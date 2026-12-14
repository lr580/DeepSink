"""训练曲线接口的回归测试；拦截 SSH，只核对路径白名单、解析与缓存行为。"""

import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deepsink.models import ServerConfig
from deepsink.scan.importer import import_tasks
from deepsink.web import service
from tests.fixtures import report_sample


class RunCurvesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = Path(temporary.name) / 'board.sqlite3'
        import_tasks(self.db, [report_sample()])
        self.server = ServerConfig(server_id='new', ssh_target='tester@192.0.2.10:6000',
                                   repo_root='/repo root/BasicTS', python_bin='/env/bin/python')
        patcher = patch.dict(service.SERVERS, {'new': self.server})
        patcher.start()
        self.addCleanup(patcher.stop)
        service.CURVE_CACHE.clear()
        self.addCleanup(service.CURVE_CACHE.clear)
        self.run_id = 'run-73658ef6afea5a23ad0f12ea0fe07ffd'

    def result(self, payload, returncode=0, stderr=''):
        return subprocess.CompletedProcess([], returncode, json.dumps(payload, ensure_ascii=False), stderr)

    def payload(self):
        return {'source': 'tensorboard', 'files': 2, 'bytes': 61063, 'mtime': 1793983122.8,
                'missing': [],
                'series': {'val/MAE': {'step': [1, 2], 'value': [33.8, 30.1]},
                           'train/loss': {'step': [1, 2], 'value': [40.2, 31.9]},
                           'val/RMSE': {'step': [1], 'value': [52.5]},
                           'train/lr': {'step': [1], 'value': [0.002]}}}

    def call(self, **params):
        return service.run_curves(self.db, {'run_id': [self.run_id], **params})

    def test_whitelist_covers_all_thirteen_scalars(self):
        self.assertEqual(len(service.CURVE_TAGS), 13)
        for tag in ('train/loss', 'train/MAE', 'train/MAPE', 'train/RMSE', 'train/lr', 'val/loss', 'val/MAE', 'val/MAPE', 'val/RMSE', 'test/loss', 'test/MAE', 'test/MAPE', 'test/RMSE'):
            self.assertIn(tag, service.CURVE_TAGS)

    def test_reads_whitelisted_series_from_run_output_dir_and_caches(self):
        with patch.object(service, 'remote_command', return_value=self.result(self.payload())) as remote:
            first = self.call(tags=['../../etc/passwd'])
            second = self.call()
        self.assertEqual(remote.call_count, 1)
        args = remote.call_args.args
        self.assertIs(args[1], self.server)
        self.assertEqual(args[2], shlex.quote(self.server.python_bin) + ' -')
        script = remote.call_args.kwargs['stdin']
        self.assertIn("root = '/repo root/BasicTS'", script)
        self.assertIn("relative = 'checkpoints/demo'", script)
        self.assertIn('val/MAE', script)
        self.assertIn('test/MAPE', script)
        self.assertNotIn('passwd', script)
        self.assertEqual(remote.call_args.kwargs['timeout'], 20)
        self.assertEqual(first['source'], 'tensorboard')
        self.assertEqual(first['series']['val/MAE'], {'step': [1, 2], 'value': [33.8, 30.1]})
        self.assertEqual(first['sampled_at'].endswith('+00:00'), True)
        self.assertFalse(first['cached'])
        self.assertTrue(second['cached'])
        self.assertEqual(second['series'], first['series'])

    def test_run_without_output_dir_reports_no_records_without_ssh(self):
        with patch.object(service, 'remote_command') as remote:
            with service.connect(self.db, write=True) as con:
                con.execute('UPDATE runs SET output_dir=NULL')
            result = self.call()
        self.assertFalse(remote.called)
        self.assertEqual(result['source'], 'none')
        self.assertIn('没有登记执行目录', result['reason'])

    def test_paths_outside_whitelist_or_repository_are_rejected_before_ssh(self):
        with patch.object(service, 'remote_command') as remote:
            for output_dir in ('outputs/demo', 'checkpoints/../../etc', '/etc/passwd', 'logs/../board'):
                with self.subTest(output_dir=output_dir):
                    with service.connect(self.db, write=True) as con:
                        con.execute('UPDATE runs SET output_dir=?', (output_dir,))
                    with self.assertRaises(ValueError):
                        self.call()
        self.assertFalse(remote.called)

    def test_remote_failure_and_error_payload_surface_as_value_errors(self):
        with patch.object(service, 'remote_command', return_value=self.result({}, 1, 'SSH 不可用')):
            with self.assertRaisesRegex(ValueError, 'SSH 不可用'):
                self.call()
        with patch.object(service, 'remote_command', return_value=self.result({'error': '读取 tensorboard 失败：missing module'})):
            with self.assertRaisesRegex(ValueError, 'missing module'):
                self.call()
        with patch.object(service, 'remote_command', return_value=subprocess.CompletedProcess([], 0, 'not json', '')):
            with self.assertRaisesRegex(ValueError, '不是 JSON'):
                self.call()

    def test_missing_run_or_unconfigured_server_is_a_value_error(self):
        with patch.object(service, 'remote_command') as remote:
            with self.assertRaisesRegex(ValueError, '运行记录不存在'):
                service.run_curves(self.db, {'run_id': ['run-missing']})
            with self.assertRaisesRegex(ValueError, '需要 run_id'):
                service.run_curves(self.db, {})
            with patch.dict(service.SERVERS, {}, clear=True):
                with self.assertRaisesRegex(ValueError, '未在连接配置中'):
                    self.call()
        self.assertFalse(remote.called)

    def test_no_tensorboard_payload_is_returned_as_no_records(self):
        payload = {'source': 'none', 'reason': '该运行没有 tensorboard 事件文件'}
        with patch.object(service, 'remote_command', return_value=self.result(payload)):
            result = self.call()
        self.assertEqual(result, dict(payload, run_id=self.run_id, server_id='new',
                                      sampled_at=result['sampled_at'], cached=False))


if __name__ == '__main__':
    unittest.main()
