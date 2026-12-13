"""核对任务登记、续训归属、文件完整性和离线导出。"""

import copy
import contextlib
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from deepsink.export import export_tasks
from deepsink.scan import scan, with_files
from deepsink.task_store import connect, contained, select_tasks, update_row, utc
from deepsink.scan.importer import import_tasks
from deepsink.main import main
from deepsink.task_store import summarize_tasks


class TaskBoardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'remote'
        self.repo = self.root / 'portable'
        self.db = self.repo / 'db.sqlite3'
        self.write('checkpoints/demo/cfg.txt', 'DATASET:\n    NAME: SD\nMODEL:\n    NAME: Example\nENV:\n    SEED: 42\n')
        self.write('checkpoints/demo/test_metrics.json', '{"overall":{"MAE":2.5,"MAPE":0.1}}')
        self.job = {'name': 'sd42', 'config': 'configs.demo', 'seed': 42,
                    'checkpoint': 'checkpoints/demo', 'log': 'logs/batch/train.log'}
        self.write('logs/batch/train.log', 'Epoch 1')
        self.write('configs/demo.py', '# 配置示例\nSEED = 42\n')

    def write(self, name, content):
        target = self.source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')

    def batch(self, server='old'):
        return with_files(scan(self.source, server))

    def manifest(self, jobs, name='logs/batch/manifest.json'):
        self.write(name, json.dumps({'jobs': jobs}))

    def ingest(self, package, **kwargs):
        return import_tasks(self.db, [package], root=self.repo, **kwargs)

    def at(self, hour):
        package = self.batch()
        stamp = f'2099-01-01T{hour:02d}:00:00+00:00'
        package['report']['started_at'] = stamp
        package['report']['finished_at'] = stamp
        return package

    def test_no_change_rescan_advances_only_server_cursor(self):
        self.manifest([self.job])
        self.ingest(self.at(10))
        initial, = select_tasks(self.db)
        self.ingest(self.at(12))
        self.assertEqual(select_tasks(self.db), [initial])
        self.write('logs/batch/sd42_worker_state.json', '{"job":"sd42","phase":"failed","epoch":9}')
        self.assertTrue(self.ingest(self.at(11))[0]['skipped'])
        self.assertEqual(select_tasks(self.db), [initial])

    def test_edited_condition_survives_rescan_and_source_updates_other_fields(self):
        self.manifest([self.job])
        self.ingest(self.at(10))
        original, = select_tasks(self.db)
        self.assertEqual(original['condition'], 'configs.demo')
        with connect(self.db, True) as con:
            update_row(con, 'tasks', original['task_id'], {'condition': '单尺度，去 smoother'})
        self.ingest(self.at(11))
        unchanged, = select_tasks(self.db)
        self.assertEqual(unchanged['condition'], '单尺度，去 smoother')
        self.assertEqual(unchanged['updated_at'], original['updated_at'])
        self.write('logs/batch/sd42_worker_state.json', '{"job":"sd42","phase":"training_started","epoch":9}')
        self.ingest(self.at(12))
        refreshed, = select_tasks(self.db)
        self.assertEqual(refreshed['condition'], '单尺度，去 smoother')
        self.assertEqual(refreshed['task_id'], original['task_id'])
        self.assertEqual(refreshed['runs'][0]['epoch'], 9)
        with connect(self.db, True) as con:
            update_row(con, 'tasks', original['task_id'], {'condition': None})
        self.ingest(self.at(13))
        self.assertEqual(select_tasks(self.db)[0]['condition'], 'configs.demo')

    def test_current_edits_clear_explicit_null_and_rescan_preserves_control_fields(self):
        self.manifest([self.job])
        self.ingest(self.at(10))
        initial, = select_tasks(self.db)
        run, = initial['runs']
        with connect(self.db, True) as con:
            update_row(con, 'tasks', initial['task_id'], dict(queue_order=3, allowed_server_ids='["old"]'))
            update_row(con, 'runs', run['run_id'], dict(run_tag='manual', epoch=12))
            update_row(con, 'runs', run['run_id'], dict(run_tag=None))
        edited, = select_tasks(self.db)
        self.assertIsNone(edited['runs'][0]['run_tag'])
        self.assertEqual(edited['runs'][0]['epoch'], 12)
        (self.source / 'checkpoints/demo/test_metrics.json').unlink()
        self.ingest(self.at(12))
        refreshed, = select_tasks(self.db)
        self.assertEqual([refreshed[key] for key in ('queue_order', 'allowed_server_ids')], [3, ['old']])
        self.assertEqual(refreshed['runs'][0]['metrics'], run['metrics'])
        self.assertEqual(refreshed['runs'][0]['epoch'], 12)
        with self.assertRaisesRegex(RuntimeError, '回滚'):
            with connect(self.db, True) as con:
                update_row(con, 'tasks', initial['task_id'], dict(queue_order=None))
                raise RuntimeError('回滚当前编辑')
        self.assertEqual(select_tasks(self.db)[0]['queue_order'], 3)

    def test_current_cli_and_exports_work_with_scan_imports_blocked(self):
        self.manifest([self.job])
        self.write('checkpoints/demo/test_metrics.json', '{"overall":{"MAE":2.5,"MAPE":0.1,"RMSE":4.5}}')
        self.ingest(self.at(10))
        task, = select_tasks(self.db)
        code = '''import importlib.abc
import importlib.util
import sys
class BlockScan(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "deepsink.scan" or fullname.startswith("deepsink.scan."):
            raise ImportError("当前库路径加载了扫描模块：" + fullname)
sys.meta_path.insert(0, BlockScan())
from deepsink.main import main
from deepsink.task_store import connect, select_tasks, update_row
db, task_id, output, comparison = sys.argv[1:]
with connect(db, True) as con:
    update_row(con, 'tasks', task_id, dict(queue_order=2))
assert select_tasks(db)[0]['queue_order'] == 2
for command in (['report'], ['list', '--json'], ['show', task_id], ['export', '--format', 'csv', '--output', output]):
    assert main([*command, '--db', db]) == 0
if importlib.util.find_spec('llm_tfp'):
    assert main(['export', '--format', 'comparison', '--comparison-format', 'csv', '--output', comparison, '--db', db]) == 0
assert not any(name == 'deepsink.scan' or name.startswith('deepsink.scan.') for name in sys.modules)
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', code, str(self.db), task['task_id'], str(self.root / 'isolated-export'), str(self.root / 'isolated-comparison')], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_task_note_is_added_by_migration_and_written_by_cli(self):
        self.manifest([self.job])
        self.ingest(self.at(10))
        before, = select_tasks(self.db)
        with connect(self.db, True) as con:
            con.execute('ALTER TABLE tasks DROP COLUMN note')
        with connect(self.db, True):
            # 写入连接按现有加列机制补回备注列，历史任务保持空备注。
            pass
        self.assertIsNone(select_tasks(self.db)[0]['note'])
        self.assertEqual(main(['note', before['task_id'], '--text', '人工核验：指标与日志一致', '--db', str(self.db)]), 0)
        after, = select_tasks(self.db)
        self.assertEqual(after['note'], '人工核验：指标与日志一致')
        self.assertEqual(after['updated_at'], before['updated_at'])
        self.assertEqual(main(['note', before['task_id'], '--db', str(self.db)]), 0)
        self.assertIsNone(select_tasks(self.db)[0]['note'])

    def test_legacy_attachment_recovery_and_schema_upgrade_roll_back_together(self):
        self.manifest([self.job])
        first = self.at(10)
        self.ingest(first)
        with connect(self.db, True) as con:
            for table in ('tasks', 'runs'):
                for column in ('definition_digest', 'config_sha256'):
                    con.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
            for column in ('metrics', 'audit_meta', 'epoch_budget', 'input_len', 'output_len'):
                con.execute(f'ALTER TABLE runs DROP COLUMN {column}')
            for table, column in (('tasks', 'definition_path'), ('runs', 'manifest_path')):
                con.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT')
                con.execute(f'UPDATE {table} SET {column}=?', ('old-manifest.json',))
            con.execute("UPDATE runs SET result_path='old-results.json'")
        (self.repo / 'old-manifest.json').write_text(json.dumps({'jobs': [self.job]}), encoding='utf-8')
        before = self.db.read_bytes()
        report = dict(first['report'], started_at='2099-01-01T12:00:00+00:00', finished_at='2099-01-01T12:00:00+00:00', records=[], sources=[], issues=[])
        with self.assertRaisesRegex(ValueError, '无法迁移已有指标'):
            self.ingest(report)
        self.assertEqual(self.db.read_bytes(), before)
        (self.repo / 'old-results.json').write_text('{"overall":{"MAE":2.5,"MAPE":0.1}}', encoding='utf-8')
        self.ingest(report)
        migrated, = select_tasks(self.db)
        self.assertEqual(migrated['runs'][0]['metrics'], {'overall': {'MAE': 2.5, 'MAPE': 0.1}})
        self.assertIsNone(migrated['runs'][0]['result_path'])
        self.assertTrue(migrated['definition_digest'])
        self.assertEqual(migrated['definition_digest'], migrated['runs'][0]['definition_digest'])
        self.assertNotIn('definition_path', migrated)
        self.assertNotIn('manifest_path', migrated['runs'][0])

    def test_run_epoch_and_new_result_update_run_and_parent(self):
        self.manifest([self.job])
        for hour, epoch in ((10, 20), (11, 21)):
            self.write('logs/batch/sd42_worker_state.json', json.dumps({'job': 'sd42', 'phase': 'training_started', 'epoch': epoch}))
            package = self.at(hour)
            self.ingest(package)
            task, = select_tasks(self.db)
            run, = task['runs']
            self.assertEqual(run['epoch'], epoch)
            self.assertEqual(run['updated_at'], utc(package['report']['finished_at']))
            self.assertEqual(task['updated_at'], run['updated_at'])
        self.write('checkpoints/demo/test_metrics.json', '{"overall":{"MAE":1.5}}')
        self.ingest(self.at(12))
        changed, = select_tasks(self.db)
        self.assertEqual(changed['updated_at'], utc('2099-01-01T12:00:00Z'))
        self.assertEqual(changed['runs'][0]['updated_at'], changed['updated_at'])
        self.assertEqual(changed['runs'][0]['result_path'], run['result_path'])
        self.assertEqual(changed['runs'][0]['metrics'], {'overall': {'MAE': 1.5}})

    def test_rename_only_updates_one_task_in_shared_manifest(self):
        other = {'name': 'other', 'config': 'configs.other', 'seed': 43}
        self.manifest([self.job, other])
        self.write('logs/batch/sd42_worker_state.json', '{"job":"sd42","phase":"paused","epoch":20}')
        self.ingest(self.at(10))
        before = {t['name']: t for t in select_tasks(self.db)}
        self.manifest([dict(self.job, name='new_name'), other])
        self.ingest(self.at(11))
        renamed, unchanged = select_tasks(self.db)
        self.assertEqual(renamed['name'], 'new_name')
        self.assertEqual(renamed['task_id'], before['sd42']['task_id'])
        self.assertEqual(renamed['updated_at'], utc('2099-01-01T11:00:00Z'))
        self.assertEqual(renamed['runs'][0]['run_id'], before['sd42']['runs'][0]['run_id'])
        self.assertEqual(renamed['runs'][0]['updated_at'], before['sd42']['runs'][0]['updated_at'])
        self.assertEqual(renamed['runs'][0]['status'], 'paused')
        self.assertEqual(unchanged['updated_at'], before['other']['updated_at'])

    def test_later_manifest_reuses_output_identity_and_survives_partial_visibility(self):
        first = self.batch()
        self.ingest(first)
        original = select_tasks(self.db)[0]
        self.manifest([self.job])
        enriched = self.batch()
        self.ingest(enriched)
        self.ingest(enriched)
        task, = select_tasks(self.db, ['old'], ['SD'], [42])
        self.assertEqual((task['task_id'], task['runs'][0]['run_id']),
                         (original['task_id'], original['runs'][0]['run_id']))
        self.assertEqual(task['name'], 'sd42')
        self.assertEqual(task['config_path'], 'configs/demo.py')
        self.assertEqual(task['runs'][0]['config_path'], 'checkpoints/demo/cfg.txt')
        self.assertEqual(task['runs'][0]['metrics']['overall']['MAE'], 2.5)
        self.assertFalse((self.repo / 'docs').exists())
        self.assertTrue(self.ingest(first)[0]['skipped'])
        # 部分目录不可见时仍复用已登记清单身份。
        later = copy.deepcopy(enriched)
        r = later['report']
        r['finished_at'] = '2099-01-01T10:00:00+08:00'
        r['records'] = [record for record in r['records'] if record['kind'] == 'job']
        r['records'][0]['related_records'] = {}
        self.ingest(later)
        self.assertEqual(len(select_tasks(self.db)), 1)

    def test_resume_has_two_runs_one_final_result_and_export_works_offline(self):
        self.manifest([self.job])
        self.ingest(self.batch())
        self.write('logs/batch/resume.log', 'resumed')
        self.manifest([dict(self.job, resume_log='logs/batch/resume.log')], 'logs/batch/resume/manifest.json')
        self.ingest(self.batch())
        task, = select_tasks(self.db)
        first, second = task['runs']
        self.assertEqual(second['resumed_from'], first['run_id'])
        self.assertIsNone(first['result_path'])
        self.assertIsNone(first['metrics'])
        self.assertIsNotNone(second['result_path'])
        self.source.rename(self.root / 'offline')
        result = export_tasks(self.db, self.root / 'csv', 'csv', root=self.repo)
        self.assertEqual(result['rows'], {'tasks': 1, 'runs': 2, 'metrics': 1, 'plans': 0, 'plan_tasks': 0})
        with (self.root / 'csv/metrics.csv').open(encoding='utf-8-sig') as f:
            row, = csv.DictReader(f)
        self.assertEqual((float(row['mape_pct']), row['run_id']), (10.0, second['run_id']))
        self.assertNotIn('result_path', row)

    def test_first_write_merges_legacy_source_paths_and_drops_empty_active_run(self):
        self.manifest([self.job])
        self.ingest(self.batch())
        task, = select_tasks(self.db)
        run, = task['runs']
        with connect(self.db, True) as con:
            con.execute('ALTER TABLE tasks ADD COLUMN definition_path TEXT')
            con.execute('ALTER TABLE tasks ADD COLUMN active_run_id TEXT REFERENCES runs')
            con.execute('ALTER TABLE runs ADD COLUMN manifest_path TEXT')
            con.execute('UPDATE tasks SET definition_path=source_path WHERE task_id=?', (task['task_id'],))
            con.execute('UPDATE runs SET manifest_path=source_path WHERE run_id=?', (run['run_id'],))
        with connect(self.db, True) as con:
            con.execute('UPDATE tasks SET queue_order=2 WHERE task_id=?', (task['task_id'],))
            columns = {table: {row['name'] for row in con.execute(f'PRAGMA table_info({table})')} for table in ('tasks', 'runs')}
            refreshed_task = con.execute('SELECT * FROM tasks WHERE task_id=?', (task['task_id'],)).fetchone()
            refreshed_run = con.execute('SELECT * FROM runs WHERE run_id=?', (run['run_id'],)).fetchone()
        self.assertTrue({'source_path', 'entry_key', 'queue_order'} <= columns['tasks'])
        self.assertTrue({'source_path', 'entry_key'} <= columns['runs'])
        self.assertFalse({'definition_path', 'active_run_id'} & columns['tasks'])
        self.assertNotIn('manifest_path', columns['runs'])
        self.assertEqual(refreshed_task['source_path'], task['source_path'])
        self.assertEqual(refreshed_run['source_path'], run['source_path'])
        self.assertEqual(refreshed_task['queue_order'], 2)

    def test_ambiguous_output_suppressed_preview_read_only_and_independent_jobs_preserved(self):
        self.manifest([self.job, dict(self.job, name='sd42_repeat')])
        package = self.batch()
        receipt, = self.ingest(package, preview=True)
        self.assertFalse(self.db.exists())
        self.assertFalse(self.repo.exists())
        self.assertTrue(receipt['review'])
        self.ingest(package)
        tasks = select_tasks(self.db)
        self.assertEqual(len(tasks), 2)
        self.assertFalse(any(r['result_path'] for t in tasks for r in t['runs']))

    def test_verified_writer_survives_rescan_and_changed_metrics_require_review(self):
        directory = 'checkpoints/demo'
        writer = 'training_log_20260210000000.log'
        other = 'training_log_20260211000000.log'
        for name in (writer, other):
            self.write(directory + '/' + name, '训练日志')
        package = self.at(10)
        files = {s['location']['path']: s for s in package['report']['sources']}
        logs = {name: {k: files[directory + '/' + name][k] for k in ('size_bytes', 'mtime_ns')} for name in (writer, other)}
        proof = dict(writer=writer, logs=logs, config_sha256=files[directory + '/cfg.txt']['sha256'], metrics_sha256=files[directory + '/test_metrics.json']['sha256'])
        register = self.root / 'writers.json'
        register.write_text(json.dumps({'old': {directory: proof}}), encoding='utf-8')
        with patch('deepsink.scan.extract.VERIFIED_WRITERS', register):
            self.ingest(package)
            task, = select_tasks(self.db)
            run, = task['runs']
            self.assertEqual(run['log_path'], directory + '/' + writer)
            self.assertEqual(run['metrics']['overall']['MAE'], 2.5)
            self.ingest(self.at(11))
            self.assertEqual(select_tasks(self.db), [task])
            self.write(directory + '/test_metrics.json', '{"overall":{"MAE":3.5}}')
            receipt, = self.ingest(self.at(12))
            self.assertIn(directory, [item.get('disputed_output') for item in receipt['review']])
            changed, = select_tasks(self.db)[0]['runs']
            self.assertEqual(changed['run_id'], run['run_id'])
            self.assertIsNone(changed['metrics'])

    def test_plain_remote_report_preserves_results_and_metadata_without_source_files(self):
        self.manifest([self.job])
        self.write('checkpoints/demo/cfg.txt', 'DATASET:\n    NAME: SD\n    PARAM:\n'
                   '        input_len: 12\n        output_len: 6\nMODEL:\n    NAME: Example\n')
        self.write('checkpoints/demo/test_metrics.json', json.dumps({
            'overall': {'MAE': 2.5, 'MAPE': 0.1}, 'predictions': [1, 2, 3]}))
        self.write('logs/batch/sd42.audit.json', json.dumps({
            'passed': True, 'epochs': 200, 'test_calls': 1, 'metrics': 'checkpoints/demo/test_metrics.json',
            'checks': {'details': ['原始长日志']}}))
        report = asdict(scan(self.source, 'old'))
        self.source.rename(self.root / 'offline')
        self.ingest(report)
        task, = select_tasks(self.db)
        run, = task['runs']
        self.assertEqual(task['config_path'], 'configs/demo.py')
        self.assertEqual(run['result_path'], 'checkpoints/demo/test_metrics.json')
        self.assertEqual(run['metrics'], {'overall': {'MAE': 2.5, 'MAPE': 0.1}})
        self.assertEqual((run['input_len'], run['output_len']), (12, 6))
        self.assertEqual(run['audit_meta'], {'passed': True, 'epochs': 200, 'test_calls': 1})
        self.assertEqual(list(self.repo.iterdir()), [self.db])
        result = export_tasks(self.db, self.root / 'csv', 'csv')
        self.assertEqual(result['rows'], {'tasks': 1, 'runs': 1, 'metrics': 1, 'plans': 0, 'plan_tasks': 0})

    def test_attachment_corruption_rolls_back_and_other_root_is_rejected(self):
        self.ingest(self.batch())
        package = self.batch('new')
        package['files']['checkpoints/demo/cfg.txt'] = 'YWJj'
        with self.assertRaisesRegex(ValueError, '摘要'):
            self.ingest(package)
        self.assertEqual(len(select_tasks(self.db)), 1)
        with connect(self.db) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM servers').fetchone()[0], 1)
        valid = self.batch()
        valid['report']['repo_root'] += '-other'
        with self.assertRaisesRegex(ValueError, '根目录'):
            self.ingest(valid)

    def test_cross_server_verified_binding_preserves_original_task(self):
        self.manifest([self.job])
        self.ingest(self.batch())
        original, = select_tasks(self.db)
        new = self.batch('new')
        candidate = self.ingest(new, preview=True)[0]['tasks'][0]
        self.ingest(new, bindings={candidate['task_id']: original['runs'][0]['run_id']})
        self.ingest(new)
        task, = select_tasks(self.db)
        self.assertEqual(task['task_id'], original['task_id'])
        self.assertEqual(task['server_id'], 'old')
        first, second = task['runs']
        self.assertEqual((second['server_id'], second['resumed_from']), ('new', first['run_id']))
        self.assertEqual(len(select_tasks(self.db, ['new'])), 1)

    def test_contained_keeps_paths_inside_repo(self):
        self.assertEqual(contained(self.repo, 'checkpoints/demo/cfg.txt'), (self.repo / 'checkpoints/demo/cfg.txt').resolve())
        for invalid in ('', '../cfg.txt', 'checkpoints/../cfg.txt', '/etc/passwd', 'C:/Windows/win.ini'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                contained(self.repo, invalid)

    def test_report_counts_metrics_read_only_and_supports_old_path_schema(self):
        self.manifest([self.job])
        self.ingest(self.batch())
        task, = select_tasks(self.db)
        with connect(self.db, write=True) as con:
            run = dict(con.execute('SELECT * FROM runs').fetchone())
            run.update(run_id='run-no-results', origin_id='run-no-results', metrics=None)
            con.execute('INSERT INTO runs (' + ','.join(run) + ') VALUES (' + ','.join('?' for _ in run) + ')', tuple(run.values()))
            update_row(con, 'runs', task['runs'][0]['run_id'], {'result_path': None})
        before = self.db.read_bytes()
        self.assertEqual(summarize_tasks(self.db), {'tasks': 1, 'runs': 2, 'with_results': 1})
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(['report', '--db', str(self.db)]), 0)
        self.assertEqual(json.loads(output.getvalue()), summarize_tasks(self.db))
        self.assertEqual(self.db.read_bytes(), before)
        with connect(self.db, write=True) as con:
            con.execute('ALTER TABLE runs DROP COLUMN metrics')
        before = self.db.read_bytes()
        self.assertEqual(summarize_tasks(self.db), {'tasks': 1, 'runs': 2, 'with_results': 1})
        self.assertEqual(self.db.read_bytes(), before)

    def test_daily_cli_and_help_do_not_load_scan_or_optional_export_dependencies(self):
        self.manifest([self.job])
        self.ingest(self.batch())
        code = '''import contextlib,importlib.abc,io,sys
class BlockExecution(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(('deepsink.scan', 'deepsink.comparison', 'deepsink.servers', 'llm_tfp', 'openpyxl')):
            raise ImportError('日常查询加载了无关依赖：' + fullname)
sys.meta_path.insert(0, BlockExecution())
from deepsink.main import main
with contextlib.redirect_stdout(io.StringIO()):
    for args in (['--help'], ['list', '--help'], ['export', '--help'], ['plan', '--help'], ['plan', 'create', '--help']):
        try:
            main(args)
        except SystemExit as exc:
            assert exc.code == 0
        else:
            raise AssertionError('帮助请求未退出')
    for args in (['report'], ['list', '--json'], ['show', sys.argv[2]], ['plan', 'list', '--json']):
        assert main([*args, '--db', sys.argv[1]]) == 0
    assert main(['export', '--db', sys.argv[1], '--format', 'csv', '--output', sys.argv[3]]) == 0
'''
        identity = select_tasks(self.db)[0]['task_id']
        result = subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', code, str(self.db), identity, str(self.root / 'isolated-csv')], capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
