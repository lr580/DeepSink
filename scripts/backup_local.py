"""生成本机状态的完整归档，并经现有 SSH 包装器上传到指定服务器。"""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deepsink import config, servers


REMOTE_RECEIVER = '''import hashlib, json, os, sys, uuid
from pathlib import Path
directory, name, expected, expected_size = sys.argv[1:]
root = Path(directory)
root.mkdir(parents=True, exist_ok=True, mode=0o700)
target = root / name
partial = root / (name + '.' + uuid.uuid4().hex + '.partial')
try:
    digest = hashlib.sha256()
    size = 0
    with partial.open('xb') as output:
        os.chmod(partial, 0o600)
        while True:
            block = sys.stdin.buffer.read(1024 * 1024)
            if not block:
                break
            output.write(block)
            digest.update(block)
            size += len(block)
        output.flush()
        os.fsync(output.fileno())
    if digest.hexdigest() != expected or size != int(expected_size):
        raise ValueError('backup checksum or size mismatch')
    os.link(partial, target)
    with (root / (name + '.sha256')).open('x', encoding='utf-8') as checksum:
        checksum.write(expected + '  ' + name + '\\n')
    print(json.dumps({'path': str(target), 'sha256': expected, 'bytes': size}))
finally:
    partial.unlink(missing_ok=True)
'''
""" 远端只接收离线归档；校验完成后原子发布，已有归档不覆盖。 """


def utc_now():
    """返回带时区的 UTC 时间，便于跨机核对备份区间。"""
    return datetime.now(timezone.utc).isoformat()


def sha256(path):
    """分块计算文件摘要，避免把全部备份加载进内存。"""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def runtime_file(relative):
    """锁、控制端现场状态和 SQLite 事务旁文件不作为可恢复数据。"""
    return relative.parent == Path('.') and (relative.name.startswith('db.sqlite3.controller.') or relative.name in ('db.sqlite3-wal', 'db.sqlite3-shm', 'db.sqlite3-journal'))


def snapshot_database(source, target):
    """只读在线库，通过 SQLite 接口取得包含已提交事务的一致快照。"""
    deadline = time.monotonic() + 60

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError('数据库备份超过 60 秒，请稍后重试')

    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=30)) as reader, closing(sqlite3.connect(target)) as writer:
        reader.backup(writer, pages=256, progress=progress)
        if writer.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('数据库快照完整性检查失败')


def create_backup(local_dir, output_dir):
    """保留完整数据和逐文件摘要；输出目录必须位于被备份目录之外。"""
    local_dir, output_dir = Path(local_dir).resolve(), Path(output_dir).resolve()
    if not (local_dir / 'db.sqlite3').is_file():
        raise ValueError('待备份目录中没有 db.sqlite3')
    if output_dir == local_dir or local_dir in output_dir.parents:
        raise ValueError('备份输出目录不能放在 .local 内部')
    output_dir.mkdir(parents=True, exist_ok=True)
    started = utc_now()
    name = 'deepsink-local-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8] + '.zip'
    archive = output_dir / name
    excluded = []
    with tempfile.TemporaryDirectory(prefix='.backup-', dir=output_dir) as temporary:
        staging = Path(temporary)
        snapshot = staging / '.local'
        snapshot.mkdir()
        for source in sorted(local_dir.rglob('*')):
            relative = source.relative_to(local_dir)
            if runtime_file(relative):
                excluded.append(relative.as_posix())
                continue
            if source.is_symlink() or (hasattr(source, 'is_junction') and source.is_junction()):
                raise ValueError('备份目录含链接，请先核对：' + str(source))
            if source.is_file() and relative != Path('db.sqlite3'):
                target = snapshot / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        snapshot_database(local_dir / 'db.sqlite3', snapshot / 'db.sqlite3')
        files = [{'path': path.relative_to(staging).as_posix(), 'bytes': path.stat().st_size, 'sha256': sha256(path)} for path in sorted(snapshot.rglob('*')) if path.is_file()]
        manifest = {'format_version': 1, 'started_at': started, 'finished_at': utc_now(), 'source': str(local_dir), 'database_check': 'ok', 'excluded_runtime_files': excluded, 'files': files}
        (staging / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        with zipfile.ZipFile(staging / name, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for path in [*(snapshot / Path(item['path']).relative_to('.local') for item in files), staging / 'manifest.json']:
                bundle.write(path, path.relative_to(staging).as_posix())
        with zipfile.ZipFile(staging / name) as bundle:
            if bundle.testzip() is not None:
                raise ValueError('压缩归档 CRC 检查失败')
        os.link(staging / name, archive)
    digest = sha256(archive)
    archive.with_suffix('.zip.sha256').write_text(digest + '  ' + name + '\n', encoding='utf-8')
    return {'archive': str(archive), 'sha256': digest, 'bytes': archive.stat().st_size, 'source_bytes': sum(item['bytes'] for item in files), 'file_count': len(files), 'started_at': started, 'finished_at': utc_now()}


def upload_backup(backup, server_id, directory, timeout=300):
    """通过现有 Windows SSH 入口传输同一归档，并核对远端接收回执。"""
    server = servers.SERVERS[server_id]
    command = shlex.join([server.python_bin, '-c', REMOTE_RECEIVER, directory, Path(backup['archive']).name, backup['sha256'], str(backup['bytes'])])
    wrapper = Path(config.SSH_WRAPPER)
    args = [str(wrapper), '--server', server_id, command]
    if os.name == 'nt' and wrapper.suffix == '.sh':
        args.insert(0, str(Path(os.environ['ProgramFiles']) / 'Git/bin/bash.exe'))
    with Path(backup['archive']).open('rb') as stream:
        result = subprocess.run(args, stdin=stream, capture_output=True, timeout=timeout, env=dict(os.environ, BOARD_PYTHON_BIN=sys.executable), creationflags=servers.HIDDEN_CONSOLE)
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf-8', errors='replace').strip() or 'SSH 上传失败')
    receipt = json.loads(result.stdout.decode('utf-8'))
    if receipt.get('sha256') != backup['sha256'] or receipt.get('bytes') != backup['bytes'] or receipt.get('path') != str(PurePosixPath(directory) / Path(backup['archive']).name):
        raise ValueError('远端备份回执不匹配')
    return receipt


def main(argv=None):
    """每次创建独立本地备份，再分别上传；任何目标失败均返回非零退出码。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=config.LOCAL_DIR.parent / 'backups', help='本地归档目录，默认 board/backups，必须在 .local 外')
    targets = parser.add_mutually_exclusive_group(required=True)
    targets.add_argument('--remote', action='append', metavar='SERVER=/ABSOLUTE/DIR', help='服务器编号及绝对目录；双服上传时分别提供两次')
    targets.add_argument('--local-only', action='store_true', help='只生成本地备份，不连接服务器')
    args = parser.parse_args(argv)
    destinations = {}
    for item in args.remote or []:
        server_id, separator, directory = item.partition('=')
        if not separator or server_id not in servers.SERVERS or not directory.startswith('/') or '..' in PurePosixPath(directory).parts or server_id in destinations:
            parser.error('--remote 必须是已配置且不重复的服务器编号和绝对目录：SERVER=/ABSOLUTE/DIR')
        destinations[server_id] = directory
    try:
        backup = create_backup(config.LOCAL_DIR, args.output_dir)
    except (OSError, ValueError, sqlite3.Error, TimeoutError) as exc:
        print('本地备份失败：' + str(exc), file=sys.stderr)
        return 1
    backup['uploads'] = {}
    receipt_path = Path(backup['archive']).with_suffix('.zip.receipt.json')

    def save_receipt():
        receipt_path.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding='utf-8')

    save_receipt()
    for server_id, directory in destinations.items():
        try:
            backup['uploads'][server_id] = {'status': 'ok', **upload_backup(backup, server_id, directory)}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            backup['uploads'][server_id] = {'status': 'failed', 'error': str(exc)}
        save_receipt()
    print(json.dumps(backup, ensure_ascii=False, indent=2))
    return int(any(item['status'] != 'ok' for item in backup['uploads'].values()))


if __name__ == '__main__':
    raise SystemExit(main())
