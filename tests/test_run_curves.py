"""训练曲线接口的回归测试；拦截 SSH，只核对路径白名单、解析、最优轮次与缓存行为。"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from deepsink.models import ServerConfig
from deepsink.scan.importer import import_tasks
from deepsink.web import service
from tests.fixtures import report_sample

try:
    from tensorboard.compat.proto.event_pb2 import Event
    from tensorboard.compat.proto.summary_pb2 import Summary
    from tensorboard.summary.writer.event_file_writer import EventFileWriter
    HAVE_TENSORBOARD = True
except ImportError:
    HAVE_TENSORBOARD = False


def write_events(directory, values):
    """在 directory/tensorboard 下写一个事件文件；values 形如 {标签: [(step, 值), ...]}。"""
    events = Path(directory) / 'tensorboard'
    events.mkdir(parents=True, exist_ok=True)
    writer = EventFileWriter(str(events))
    for tag, items in values.items():
        for step, value in items:
            writer.add_event(Event(wall_time=time.time(), step=step, summary=Summary(value=[Summary.Value(tag=tag, simple_value=value)])))
    writer.flush()
    writer.close()


def local_remote(wrapper, server, command, stdin=None, timeout=None):
    """用本机解释器执行同一段只读脚本，替代 SSH；编码固定 UTF-8，避免 Windows 管道按本地码页输出。"""
    return subprocess.run([sys.executable, '-'], input=stdin, text=True, encoding='utf-8', capture_output=True, env=dict(os.environ, PYTHONIOENCODING='utf-8'))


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

    def local_curve(self, values, best_name='Example_best_val_MAE.pt', budget=None, status=None):
        """起一个临时仓库根和执行目录，写入给定标量后在本机执行同一段只读脚本。"""
        service.CURVE_CACHE.clear()
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        output = root / 'checkpoints' / 'demo'
        output.mkdir(parents=True)
        write_events(output, values)
        if best_name is not None:
            (output / best_name).write_bytes(b'checkpoint')
        service.SERVERS['new'] = ServerConfig(server_id='new', ssh_target='tester@192.0.2.10:6000', repo_root=str(root), python_bin=sys.executable)
        if budget is not None or status is not None:
            with service.connect(self.db, write=True) as con:
                if budget is not None:
                    con.execute('UPDATE runs SET epoch_budget=?', (budget,))
                if status is not None:
                    con.execute('UPDATE runs SET status=?', (status,))
        with patch.object(service, 'remote_command', side_effect=local_remote):
            return self.call()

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

    @unittest.skipUnless(HAVE_TENSORBOARD, '需要 tensorboard 生成事件文件')
    def test_best_epoch_is_the_smallest_validation_metric(self):
        values = {'train/loss': [(step, 5.0) for step in range(1, 201)],
                  'val/MAE': [(step, 10 + abs(step - 143) * 0.5) for step in range(1, 201)]}
        best = self.local_curve(values, budget=200)['best']
        self.assertEqual((best['metric'], best['step'], best['epoch'], best['interval'], best['last_step']), ('val/MAE', 143, 143, 1, 200))
        self.assertAlmostEqual(best['value'], 10.0, places=6)

    @unittest.skipUnless(HAVE_TENSORBOARD, '需要 tensorboard 生成事件文件')
    def test_best_epoch_is_computed_before_points_are_decimated(self):
        values = {'train/loss': [(step, 5.0) for step in range(1, 4101)],
                  'val/MAE': [(step, 10 + abs(step - 4100) * 0.001) for step in range(1, 4101)]}
        result = self.local_curve(values, budget=4100)
        self.assertEqual(result['best']['step'], 4100)
        self.assertNotIn(4100, result['series']['val/MAE']['step'])

    @unittest.skipUnless(HAVE_TENSORBOARD, '需要 tensorboard 生成事件文件')
    def test_best_epoch_is_scaled_back_by_validation_interval(self):
        values = {'train/loss': [(step, 5.0) for step in range(1, 201)],
                  'val/MAE': [(step, 10 + abs(step - 12) * 0.5) for step in range(1, 41)]}
        best = self.local_curve(values, budget=200)['best']
        self.assertEqual((best['step'], best['interval'], best['epoch']), (12, 5, 60))

    @unittest.skipUnless(HAVE_TENSORBOARD, '需要 tensorboard 生成事件文件')
    def test_best_is_unknown_without_best_checkpoint_or_known_target(self):
        values = {'train/loss': [(1, 5.0), (2, 4.0)], 'val/MAE': [(1, 2.0), (2, 1.0)]}
        self.assertIn('最优权重文件', self.local_curve(values, best_name=None, budget=2)['best']['reason'])
        self.assertIn('不在可按最小值判定的范围内', self.local_curve(values, best_name='Example_best_val_Accuracy.pt', budget=2)['best']['reason'])
        self.assertIn('事件文件里没有', self.local_curve({'train/loss': [(1, 5.0), (2, 4.0)]}, budget=2)['best']['reason'])

    @unittest.skipUnless(HAVE_TENSORBOARD, '需要 tensorboard 生成事件文件')
    def test_best_is_unknown_when_curve_starts_late_or_stops_early(self):
        late = {'train/loss': [(step, 5.0) for step in range(51, 201)], 'val/MAE': [(step, float(step)) for step in range(51, 201)]}
        self.assertIn('自第 51 轮开始', self.local_curve(late, budget=200)['best']['reason'])
        short = {'train/loss': [(step, 5.0) for step in range(1, 121)], 'val/MAE': [(step, float(step)) for step in range(1, 121)]}
        self.assertIn('曲线只到第 120 轮', self.local_curve(short, budget=200)['best']['reason'])

    @unittest.skipUnless(HAVE_TENSORBOARD, '需要 tensorboard 生成事件文件')
    def test_running_run_keeps_current_best_instead_of_reporting_unknown(self):
        values = {'train/loss': [(step, 5.0) for step in range(1, 121)],
                  'val/MAE': [(step, 10 + abs(step - 100) * 0.5) for step in range(1, 121)]}
        best = self.local_curve(values, budget=200, status='training_started')['best']
        self.assertEqual((best['epoch'], best['last_step']), (100, 120))


if __name__ == '__main__':
    unittest.main()
