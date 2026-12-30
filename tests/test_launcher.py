"""核对一键启动：前台 start 重启两者，-b 只补齐缺失的后台服务。"""

import contextlib
import io
import unittest
from unittest import mock

from deepsink import config, launcher


class FakeClock:
    """替身时钟：取时间时前进，等待循环不会真的阻塞，也不会无限重试。"""

    def __init__(self, step=1.0):
        self.now = 0.0
        self.step = step

    def monotonic(self):
        self.now += self.step
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeProcess:
    """替身进程：done 为 False 时表示仍在运行。"""

    def __init__(self, pid, done=False, returncode=0):
        self.pid = pid
        self.done = done
        self.returncode = returncode

    def poll(self):
        return self.returncode if self.done else None


class LauncherTests(unittest.TestCase):
    def setUp(self):
        logs = config.PROGRAM_ROOT / '.local' / 'logs'
        self.web_out = logs / 'web-20260101-000000-000000.out.log'
        self.web_err = logs / 'web-20260101-000000-000000.err.log'
        self.ctl_out = logs / 'controller-20260101-000000-000000.out.log'
        self.ctl_err = logs / 'controller-20260101-000000-000000.err.log'
        self.web_row = {'pid': 4321, 'started': '2026-01-01 00:00:00', 'command': 'python -X utf8 -u -m deepsink.web --port 8765'}

    def test_background_start_reports_running_services_only(self):
        """已在运行时只打印进程号与日志目录，不再拉起第二份。"""
        with mock.patch.object(launcher, 'time', FakeClock()), mock.patch.object(launcher.web_control, 'probe', return_value=(200, '{}')), mock.patch.object(launcher.web_control, 'processes', return_value=[self.web_row]), mock.patch.object(launcher.web_control, 'start') as web_start, mock.patch.object(launcher, 'ensure_database') as ensure_database, mock.patch.object(launcher, 'spawn') as spawn, mock.patch.object(launcher, 'Controller') as controller, contextlib.redirect_stdout(output := io.StringIO()):
            controller.return_value.status.return_value = {'running': True}
            launcher.start_background(port=8765, interval=30, python='python')
        web_start.assert_not_called()
        spawn.assert_not_called()
        ensure_database.assert_not_called()
        self.assertIn('看板已在运行：PID 4321', output.getvalue())
        self.assertIn('调度器已在运行，未重复启动', output.getvalue())

    def test_background_start_refuses_an_occupied_port(self):
        """端口被其他进程占用时不猜进程、不启动第二份，直接报错。"""
        with mock.patch.object(launcher, 'time', FakeClock()), mock.patch.object(launcher.web_control, 'probe', return_value=(None, '连接被拒绝')), mock.patch.object(launcher.web_control, 'port_free', return_value=False), mock.patch.object(launcher.web_control, 'processes', return_value=[]), mock.patch.object(launcher.web_control, 'start') as web_start, mock.patch.object(launcher, 'spawn') as spawn:
            with self.assertRaisesRegex(ValueError, '未启动第二份'):
                launcher.start_background(port=8765, interval=30, python='python')
        web_start.assert_not_called()
        spawn.assert_not_called()

    def test_background_start_launches_detached_web_and_controller(self):
        """没有服务时用脱离终端的方式拉起网页和调度器，打印进程号与两个日志路径。"""
        missing_db = config.PROGRAM_ROOT / '.local' / 'missing-test.sqlite3'
        with mock.patch.object(launcher, 'time', FakeClock()), mock.patch.object(launcher.config, 'DEFAULT_DB', missing_db), mock.patch.object(launcher.web_control, 'probe', side_effect=[(None, '连接被拒绝'), (200, '{}')]), mock.patch.object(launcher.web_control, 'port_free', return_value=True), mock.patch.object(launcher.web_control, 'start', return_value=(2468, self.web_out, self.web_err)) as web_start, mock.patch.object(launcher, 'ensure_database') as ensure_database, mock.patch.object(launcher, 'spawn', return_value=(FakeProcess(1357), self.ctl_out, self.ctl_err)) as spawn, mock.patch.object(launcher, 'Controller') as controller, contextlib.redirect_stdout(output := io.StringIO()):
            controller.return_value.status.return_value = {'running': False}
            launcher.start_background(port=8765, interval=30, python='python', wait=5)
        web_start.assert_called_once_with(8765, 'python')
        spawn.assert_called_once_with(['deepsink', 'controller', 'run', '--interval', '30'], 'controller', 'python')
        ensure_database.assert_called_once_with(missing_db)
        self.assertFalse(missing_db.exists())
        text = output.getvalue()
        self.assertIn('看板已在后台启动：PID 2468', text)
        self.assertIn('调度器已启动：PID 1357', text)
        self.assertIn(str(self.web_out.relative_to(config.PROGRAM_ROOT)), text)
        self.assertIn(str(self.ctl_err.relative_to(config.PROGRAM_ROOT)), text)

    def test_foreground_start_still_restarts_both_services(self):
        """前台 start 保持原行为：先停调度器，再换网页，最后拉起调度器。"""
        with mock.patch.object(launcher, 'time', FakeClock()), mock.patch.object(launcher, 'idle_controller') as idle, mock.patch.object(launcher, 'stop_web') as stop_web, mock.patch.object(launcher.web_control, 'start', return_value=(2468, self.web_out, self.web_err)) as web_start, mock.patch.object(launcher.web_control, 'probe', return_value=(200, '{}')), mock.patch.object(launcher, 'ensure_database'), mock.patch.object(launcher, 'spawn', return_value=(FakeProcess(1357), self.ctl_out, self.ctl_err)) as spawn, contextlib.redirect_stdout(output := io.StringIO()):
            launcher.start(port=8765, interval=30, python='python', wait=5)
        idle.assert_called_once_with(30)
        stop_web.assert_called_once_with(8765)
        web_start.assert_called_once_with(8765, 'python')
        spawn.assert_called_once()
        self.assertIn('看板已启动：PID 2468', output.getvalue())


if __name__ == '__main__':
    unittest.main()
