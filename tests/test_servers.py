"""服务器共享配置与 SSH 包装器的回归测试；拦截连接，不访问执行机。"""

import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from deepsink import servers
from deepsink.scan import remote as scanner


ROOT = Path(__file__).resolve().parents[1]
""" DeepSink 仓库根目录。 """


class ServerConfigTests(unittest.TestCase):
    def test_shared_config_drives_connection_and_remote_scan(self):
        server = replace(servers.SERVERS['old'], ssh_target='tester@192.0.2.10:6000',
                         repo_root='/research path/BasicTS', python_bin='/env path/bin/python')
        report = {'server_id': 'old', 'repo_root': server.repo_root,
                  'sources': [], 'records': [], 'issues': []}
        result = subprocess.CompletedProcess([], 0, json.dumps(report), '')
        with patch.dict(servers.SERVERS, old=server):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(servers.main(['--server', 'old']), 0)
            self.assertEqual(output.getvalue(), '6000\ttester@192.0.2.10')
            with patch.object(scanner, 'remote', return_value=result) as remote:
                self.assertEqual(scanner.scan_server(Path('wrapper.sh'), server, b'package'), report)
        bootstrap = remote.call_args_list[1].args[2]
        self.assertIn(repr(server.repo_root), bootstrap)
        self.assertIn(repr(server.python_bin), bootstrap)
        self.assertTrue(all(call.args[1] is server for call in remote.call_args_list))

    def test_relay_preserves_code_and_selects_server_by_id(self):
        server = servers.SERVERS['old']
        code = 'print("quoted value", "你好", "$HOME")'
        with patch.object(scanner.subprocess, 'run') as run:
            scanner.remote(Path('wrapper.sh'), server, code)
        args = run.call_args.args[0]
        self.assertEqual(args[-3:-1], ['--server', 'old'])
        self.assertEqual(shlex.split(args[-1]), ['python3', '-c', code])
        self.assertEqual(run.call_args.kwargs['env']['BOARD_PYTHON_BIN'], sys.executable)
        # Windows 上必须携带隐藏控制台标志，避免采样与扫描连续弹出 cmd 窗口。
        self.assertEqual(run.call_args.kwargs['creationflags'], servers.HIDDEN_CONSOLE)

    def test_local_config_file_overrides_shipped_example(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'servers.json'
            path.write_text(json.dumps({'old': {'ssh_target': 'tester@192.0.2.30:6022', 'repo_root': '/srv/BasicTS', 'python_bin': '/srv/python', 'reserved_idle_gpus': 1}}), encoding='utf-8')
            loaded = servers.load_servers(path)
        self.assertEqual(list(loaded), ['old'])
        self.assertEqual(servers.ssh_connection(loaded['old']), ('tester@192.0.2.30', 6022))
        self.assertEqual(loaded['old'].reserved_idle_gpus, 1)

    def test_invalid_connection_fails_before_shell_arguments_are_emitted(self):
        for target in ('user@host', 'user@host:0', 'user@host:65536',
                       'user@host:abc', '-oProxyCommand=x@host:22', 'user@bad host:22'):
            with self.subTest(target=target):
                server = replace(servers.SERVERS['old'], ssh_target=target)
                with self.assertRaises(ValueError):
                    servers.ssh_connection(server)


class WindowsSshWrapperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name == 'nt':
            bash = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Git/bin/bash.exe'
            cls.bash = str(bash) if bash.is_file() else None
        else:
            cls.bash = shutil.which('bash')
        if not cls.bash:
            raise unittest.SkipTest('本机没有可用于包装器测试的 Bash')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='board ssh ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.wrapper = ROOT / 'scripts/windows_sysu_ssh.sh'

    def run_wrapper(self, args, wrapper=None, ssh_status=0):
        # 覆盖 Bash 的 exec 命令，只记录最终参数；真实 SSH 绝不会执行。
        stub = ('exec() { printf "%s\\0" "$@"; return "$SSH_TEST_STATUS"; }; '
                'wrapper=$1; shift; source "$wrapper" "$@"')
        env = dict(os.environ, BOARD_PYTHON_BIN=sys.executable,
                   SSH_TEST_STATUS=str(ssh_status))
        return subprocess.run([self.bash, '-c', stub, 'wrapper-test',
                               (wrapper or self.wrapper).as_posix(), *args],
                              cwd=self.root, env=env, capture_output=True, timeout=20)

    def test_default_legacy_and_explicit_server_preserve_remote_command(self):
        command = 'printf "%s\\n" "$HOME"; echo \'quoted value\'\nprintf "你好"'
        for options, server_id in (([], 'new'), (['--legacy'], 'old'), (['--server', 'old'], 'old')):
            with self.subTest(options=options):
                destination, port = servers.ssh_connection(servers.SERVERS[server_id])
                result = self.run_wrapper([*options, command])
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
                args = result.stdout.decode('utf-8').split('\0')[:-1]
                self.assertTrue(args[0].endswith('/Windows/System32/OpenSSH/ssh.exe'))
                self.assertEqual(args[1:], ['-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
                                          '-p', str(port), destination, command])

    def test_wrapper_reads_local_config_from_its_own_checkout(self):
        checkout = self.root / 'checkout with spaces'
        deepsink = checkout / 'deepsink'
        (checkout / 'scripts').mkdir(parents=True)
        (checkout / 'config').mkdir()
        deepsink.mkdir()
        for name in ('config.py', 'models.py', 'servers.py'):
            shutil.copyfile(ROOT / 'deepsink' / name, deepsink / name)
        shutil.copyfile(ROOT / 'config/servers.example.json', checkout / 'config/servers.example.json')
        local = checkout / '.local'
        local.mkdir()
        (local / 'servers.json').write_text(json.dumps({'old': {'ssh_target': 'tester@192.0.2.20:6010', 'repo_root': '/srv/BasicTS', 'python_bin': '/srv/python'}}), encoding='utf-8')
        wrapper = checkout / 'scripts' / self.wrapper.name
        shutil.copyfile(self.wrapper, wrapper)
        result = self.run_wrapper(['--legacy', 'echo value'], wrapper)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
        args = result.stdout.decode('utf-8').split('\0')[:-1]
        self.assertEqual(args[-3:], ['6010', 'tester@192.0.2.20', 'echo value'])

    def test_unknown_or_incomplete_selector_never_reaches_ssh(self):
        for args in ([], ['--server'], ['--server', 'missing', 'echo value'],
                     ['--legacy', 'echo one', 'echo two']):
            with self.subTest(args=args):
                result = self.run_wrapper(args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b'')

    def test_ssh_exit_status_is_preserved(self):
        result = self.run_wrapper(['echo value'], ssh_status=37)
        self.assertEqual(result.returncode, 37)


if __name__ == '__main__':
    unittest.main()
