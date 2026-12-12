"""核验在线数据库快照、完整归档和双服接收失败的处理。"""

import contextlib
import hashlib
import io
import json
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import backup_local as backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='deepsink backup ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.local = self.root / '.local'
        self.local.mkdir()
        self.output = self.root / 'backups'
        self.writer = sqlite3.connect(self.local / 'db.sqlite3')
        self.addCleanup(self.writer.close)
        self.writer.execute('PRAGMA journal_mode=WAL')
        self.writer.execute('CREATE TABLE plans (body TEXT)')
        self.writer.execute('INSERT INTO plans VALUES (?)', ('已提交计划',))
        self.writer.commit()
        (self.local / 'config.json').write_text('{"workspace":"研究目录"}', encoding='utf-8')
        (self.local / 'logs').mkdir()
        (self.local / 'logs' / 'scan.json').write_text('{"evidence":true}', encoding='utf-8')

    def test_live_wal_snapshot_is_restorable_and_excludes_uncommitted_data_and_locks(self):
        self.writer.execute('INSERT INTO plans VALUES (?)', ('未提交内容',))
        (self.local / 'db.sqlite3.controller.lock').write_bytes(b'0')
        (self.local / 'db.sqlite3.controller.json').write_text('{"running":true}', encoding='utf-8')
        result = backup.create_backup(self.local, self.output)
        archive = Path(result['archive'])
        self.assertEqual(result['sha256'], backup.sha256(archive))
        with zipfile.ZipFile(archive) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            names = bundle.namelist()
            self.assertIn('.local/logs/scan.json', names)
            self.assertNotIn('.local/db.sqlite3-wal', names)
            self.assertNotIn('.local/db.sqlite3.controller.lock', names)
            self.assertNotIn('.local/db.sqlite3.controller.json', names)
            for item in manifest['files']:
                self.assertEqual(hashlib.sha256(bundle.read(item['path'])).hexdigest(), item['sha256'])
            restored = self.root / 'restored.sqlite3'
            restored.write_bytes(bundle.read('.local/db.sqlite3'))
        with contextlib.closing(sqlite3.connect(restored)) as connection:
            self.assertEqual(connection.execute('PRAGMA quick_check').fetchall(), [('ok',)])
            self.assertEqual(connection.execute('SELECT body FROM plans').fetchall(), [('已提交计划',)])
        second = backup.create_backup(self.local, self.output)
        self.assertNotEqual(result['archive'], second['archive'])
        self.assertTrue(archive.exists())

    def test_output_inside_source_is_rejected_before_recursion(self):
        with self.assertRaisesRegex(ValueError, '不能放在'):
            backup.create_backup(self.local, self.local / 'backups')

    def receive(self, payload, expected, name='backup.zip'):
        directory = self.root / 'remote with spaces'
        result = subprocess.run([sys.executable, '-c', backup.REMOTE_RECEIVER, str(directory), name, expected, str(len(payload))], input=payload, capture_output=True, timeout=10)
        return directory, result

    def test_remote_receiver_verifies_bytes_publishes_checksum_and_refuses_overwrite(self):
        payload = bytes(range(256)) * 100
        digest = hashlib.sha256(payload).hexdigest()
        directory, result = self.receive(payload, digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((directory / 'backup.zip').read_bytes(), payload)
        self.assertEqual(json.loads(result.stdout)['sha256'], digest)
        self.assertEqual((directory / 'backup.zip.sha256').read_text(encoding='utf-8'), digest + '  backup.zip\n')
        _, repeated = self.receive(b'changed', hashlib.sha256(b'changed').hexdigest())
        self.assertNotEqual(repeated.returncode, 0)
        self.assertEqual((directory / 'backup.zip').read_bytes(), payload)
        self.assertEqual(list(directory.glob('*.partial')), [])

    def test_failed_remote_checksum_never_publishes_archive(self):
        directory, result = self.receive(b'incomplete', '0' * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(directory.iterdir()), [])

    def test_upload_uses_existing_wrapper_binary_input_and_quoted_remote_arguments(self):
        result = backup.create_backup(self.local, self.output)
        directory = "/archive/a quote' and $literal"
        receipt = {'path': directory + '/' + Path(result['archive']).name, 'sha256': result['sha256'], 'bytes': result['bytes']}

        def run(args, **kwargs):
            self.assertEqual(args[-3:-1], ['--server', 'old'])
            self.assertEqual(Path(args[-4]).resolve(), backup.config.SSH_WRAPPER.resolve())
            self.assertEqual(shlex.split(args[-1])[-4:], [directory, Path(result['archive']).name, result['sha256'], str(result['bytes'])])
            self.assertEqual(kwargs['stdin'].read(), Path(result['archive']).read_bytes())
            self.assertEqual(kwargs['env']['BOARD_PYTHON_BIN'], sys.executable)
            self.assertEqual(kwargs['creationflags'], backup.servers.HIDDEN_CONSOLE)
            return subprocess.CompletedProcess(args, 0, json.dumps(receipt).encode('utf-8'), b'')

        with patch.object(backup.subprocess, 'run', side_effect=run):
            self.assertEqual(backup.upload_backup(result, 'old', directory), receipt)

    def test_one_upload_failure_preserves_local_backup_and_attempts_other_server(self):
        def upload(result, server_id, directory):
            if server_id == 'new':
                raise RuntimeError('新服暂时离线')
            return {'path': directory + '/' + Path(result['archive']).name, 'sha256': result['sha256'], 'bytes': result['bytes']}

        with patch.object(backup.config, 'LOCAL_DIR', self.local), patch.object(backup, 'upload_backup', side_effect=upload) as sender, contextlib.redirect_stdout(io.StringIO()) as output:
            status = backup.main(['--output-dir', str(self.output), '--remote', 'new=/archive/new', '--remote', 'old=/archive/old'])
        self.assertEqual(status, 1)
        self.assertEqual(sender.call_count, 2)
        receipt = json.loads(output.getvalue())
        self.assertTrue(Path(receipt['archive']).exists())
        self.assertEqual(receipt['uploads']['new']['status'], 'failed')
        self.assertEqual(receipt['uploads']['old']['status'], 'ok')
        self.assertEqual(json.loads(Path(receipt['archive']).with_suffix('.zip.receipt.json').read_text(encoding='utf-8')), receipt)


if __name__ == '__main__':
    unittest.main()
