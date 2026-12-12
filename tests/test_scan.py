"""实验扫描及双服收集的回归测试。

在仓库根目录运行：python -m unittest tests.scripts_test.board_test.test_scan。
本文件使用临时目录构造清单、配置和结果；双服收集使用模拟连接，不访问真实
服务器、不启动训练，也不读取或修改真实实验目录。

测试覆盖旧清单缺 name/seed、续训与输出关联、工程阶段、文件读取错误、
重复名称、歧义保留、原文件只读、报告不覆盖，以及单服失败后继续另一台。
"""

import hashlib
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from deepsink.main import atomic_file, main
from deepsink.scan import scan, summarize_report
from deepsink import servers
from deepsink.scan import remote as scanner
from deepsink.scan.__main__ import main as scan_main


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'logs').mkdir()
        (self.root / 'checkpoints').mkdir()

    def write(self, path, value):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value) if not isinstance(value, str) else value)
        return target

    def output(self, path='checkpoints/model/run/hash', seed=43):
        seed_text = '' if seed is None else 'ENV:\n  SEED: %s\n' % seed
        self.write(path + '/cfg.txt', seed_text +
                   'DATASET:\n  NAME: GLA\nMODEL:\n  NAME: Example\n'
                   '  PARAM:\n    use_delta_smoother: False\nTRAIN:\n  NUM_EPOCHS: 200\n')
        self.write(path + '/test_metrics.json', {'overall': {'MAE': 19.25, 'MAPE': 0.12}})
        self.write(path + '/Model_134.pt', 'do not load')
        return path

    def test_legacy_resume_keeps_two_records_and_links_evidence(self):
        output = self.output()
        log = 'logs/wave4/original.log'
        resume_log = 'logs/wave4/resume/new.log'
        self.write(log, 'training')
        self.write(resume_log, 'resumed')
        job = {'config': 'gla_no_smoother', 'seed': 43, 'log': log,
               'checkpoint': 'checkpoints/model/run', 'state': 'queued'}
        self.write('logs/wave4/manifest.json', {'jobs': [job]})
        self.write('logs/wave4/resume/manifest.json', {'jobs': [dict(
            job, resume_log=resume_log, resume_epoch=134,
            latest_checkpoint=output + '/Model_134.pt')]})
        report = scan(self.root, 'old')
        jobs = [row for row in report.records if row.kind == 'job']
        self.assertEqual(len(jobs), 2)
        original = next(row for row in jobs if 'resume_log' not in row.values)
        resumed = next(row for row in jobs if 'resume_log' in row.values)
        self.assertEqual(resumed.related_records['resume_of'], [original.record_id])
        self.assertEqual(resumed.values['resume_epoch'], 134)
        self.assertIn('output', original.related_records)
        self.assertEqual(original.location.entry_key, '#/jobs/0')
        self.assertNotIn('name', original.field_sources)
        self.assertNotIn('status', original.values)

    def test_missing_seed_stays_missing_and_values_remain_typed(self):
        self.output(seed=None)
        report = scan(self.root, 'old')
        row = next(row for row in report.records if row.kind == 'output')
        self.assertNotIn('seed', row.values)
        self.assertNotIn('config_values', row.values)
        self.assertEqual(row.values['metrics']['overall']['MAE'], 19.25)
        self.assertEqual(report.summary['missing_seed'], 1)

    def test_config_preview_is_explicit_and_keeps_typed_values(self):
        self.output()
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            code = main(['scan', '--repo-root', str(self.root), '--server-id', 'new',
                         '--include-config', '--output', '-'])
        self.assertEqual(code, 0)
        report = json.loads(stream.getvalue())
        row = next(row for row in report['records'] if row['kind'] == 'output')
        self.assertIs(row['values']['config_values']['MODEL.PARAM.use_delta_smoother'], False)
        self.assertEqual(row['field_sources']['config_values']['path'], 'checkpoints/model/run/hash/cfg.txt')

    def test_report_derives_notes_and_summary_without_storing_them(self):
        self.write('logs/run/manifest.json', {'phases': [[{'config': 'baseline'}]]})
        report = scan(self.root, 'new')
        payload = asdict(report)
        self.assertNotIn('summary', payload)
        self.assertNotIn('code_sha256', payload)
        row = report.records[0]
        self.assertNotIn('notes', payload['records'][0])
        self.assertEqual(row.location.entry_key, '#/phases/0/0')
        self.assertNotIn('repo_root', payload['records'][0]['location'])
        self.assertTrue(any('并发' in note for note in row.notes))
        self.assertEqual(report.summary, summarize_report(payload))
        row.values['seed'] = 43
        self.assertEqual(report.summary['missing_seed'], 0)

    def test_audit_keeps_decisions_and_evidence_without_full_hash_inventory(self):
        audit = {'passed': False, 'epochs': 200, 'test_calls': 2, 'validation_calls': 200,
                 'best_val_load': ['load best_val_MAE'], 'cache_unchanged': True,
                 'errors': ['test_count'], 'source_sha256': {'unused.py': 'x' * 100000},
                 'dataset_sha256': {'data.dat': 'a' * 64}, 'resumed': False}
        self.write('logs/run/job.audit.json', audit)
        report = scan(self.root, 'new')
        row = next(row for row in report.records if row.kind == 'audit')
        self.assertIs(row.values['passed'], False)
        self.assertEqual(row.values['test_calls'], 2)
        self.assertEqual(row.values['validation_calls'], 200)
        self.assertEqual(row.values['errors'], ['test_count'])
        self.assertEqual(row.values['best_val_load'], audit['best_val_load'])
        self.assertEqual(row.field_sources['test_calls'].entry_key, '#/test_calls')
        for key in ('audit_fields', 'source_sha256', 'dataset_sha256'):
            self.assertNotIn(key, row.values)
        self.assertTrue(next(source for source in report.sources if source.kind == 'audit').sha256)
        self.assertLess(len(json.dumps(asdict(report))), 10000)

    def test_named_jobs_have_precise_field_origins(self):
        self.write('logs/run/manifest.json', {'seed': 42, 'jobs': [
            {'name': 'a', 'dataset': 'GLA'}, {'name': 'b', 'seed': 43}]})
        report = scan(self.root, 'new')
        a, b = [row for row in report.records if row.kind == 'job']
        self.assertEqual(a.field_sources['seed'].entry_key, '#/seed')
        self.assertEqual(b.field_sources['seed'].entry_key, '#/jobs/1/seed')
        self.assertEqual(a.field_sources['name'].entry_key, '#/jobs/0/name')

    def test_dictionary_keys_escape_json_pointer(self):
        self.write('logs/run/manifest.json', {'jobs': {'a/b~c': {'seed': 42}}})
        row = scan(self.root, 'new').records[0]
        self.assertEqual(row.location.entry_key, '#/jobs/a~1b~0c')
        self.assertEqual(row.values['name'], 'a/b~c')

    def test_conditions_and_parallel_phases_do_not_become_unrelated_jobs(self):
        self.write('logs/one/manifest.json', {'dataset': 'SD', 'conditions': {'baseline': {}, 'resident': {}}})
        self.write('logs/two/manifest.json', {'dataset': 'SD', 'phases': [['solo'], ['dual_a', 'dual_b']]})
        report = scan(self.root, 'new')
        rows = [row for row in report.records if row.kind == 'condition']
        self.assertEqual(len(rows), 5)
        dual = next(row for row in rows if row.values['name'] == 'dual_b')
        self.assertEqual(dual.location.entry_key, '#/phases/1/1')
        self.assertEqual(dual.values['phases'], [['solo'], ['dual_a', 'dual_b']])
        self.assertTrue(any('并发' in note for note in dual.notes))
        baseline = next(row for row in rows if row.values['name'] == 'baseline')
        self.assertEqual(baseline.field_sources['name'].entry_key, '#/conditions/baseline')

    def test_ambiguous_outputs_never_choose_latest_directory(self):
        self.output('checkpoints/model/a')
        self.output('checkpoints/model/b')
        self.write('logs/run/manifest.json', {'jobs': [{'name': 'job', 'checkpoint': 'checkpoints/model'}]})
        report = scan(self.root, 'new')
        job = next(row for row in report.records if row.kind == 'job')
        self.assertNotIn('output', job.related_records)
        self.assertEqual(len(job.related_records['output_candidates']), 2)
        self.assertIn('ambiguous_output', report.summary['issues'])

    def test_conflicting_seed_does_not_associate_output(self):
        output = self.output(seed=42)
        self.write('logs/run/manifest.json', {'jobs': [{'name': 'job', 'seed': 43, 'checkpoint': output}]})
        report = scan(self.root, 'new')
        job = next(row for row in report.records if row.kind == 'job')
        self.assertNotIn('output', job.related_records)
        self.assertIn('conflicting_output', report.summary['issues'])

    def test_unreadable_or_unknown_sources_do_not_drop_valid_records(self):
        self.write('logs/broken/manifest.json', '{broken')
        self.write('logs/unknown/manifest.json', {'purpose': 'microbenchmark'})
        self.write('logs/nonobject/manifest.json', '[]')
        self.output()
        report = scan(self.root, 'new')
        self.assertEqual(report.summary['errors'], 2)
        self.assertEqual(report.summary['records']['output'], 1)
        self.assertEqual(report.summary['records']['unclassified'], 1)
        self.assertEqual(report.summary['sources']['manifest'], 3)

    def test_state_is_reported_not_live_status(self):
        self.write('logs/run/manifest.json', {'jobs': [{'name': 'job'}]})
        self.write('logs/run/job_worker_state.json', {'job': 'job', 'pid': 99, 'phase': 'running'})
        report = scan(self.root, 'new')
        state = next(row for row in report.records if row.kind == 'state')
        job = next(row for row in report.records if row.kind == 'job')
        self.assertEqual(job.related_records['state'], [state.record_id])
        self.assertEqual(state.values['pid'], 99)
        self.assertNotIn('phase', job.values)
        self.assertTrue(any('没有核验' in note for note in state.notes))

    def test_excludes_cache_source_and_own_reports(self):
        for path in ('checkpoints/rag_cache/x/cfg.txt', 'logs/run/source/logs/manifest.json',
                     'logs/research_board/scans/manifest.json'):
            self.write(path, '{}')
        self.write('logs/real/manifest.json', {'jobs': [{'name': 'a'}]})
        report = scan(self.root, 'new')
        self.assertEqual([source.location.path for source in report.sources], ['logs/real/manifest.json'])

    def test_excludes_symlinks(self):
        original = self.write('logs/real/manifest.json', {'jobs': [{'name': 'a'}]})
        try:
            (self.root / 'logs/link.json').symlink_to(original)
            (self.root / 'logs/linked').symlink_to(original.parent, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, 'winerror', None) == 1314:
                self.skipTest('当前 Windows 用户没有创建符号链接的权限')
            raise
        report = scan(self.root, 'new')
        self.assertEqual([source.location.path for source in report.sources], ['logs/real/manifest.json'])

    def test_scan_is_repeatable_read_only_and_does_not_execute_config(self):
        path = self.output()
        self.write(path + '/cfg.txt', "ENV:\n  SEED: 43\nMODEL:\n  ARCH: __import__('os').system('false')\n")
        before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()}
        with patch('subprocess.run', side_effect=AssertionError('不得启动子进程')):
            first, second = scan(self.root, 'new'), scan(self.root, 'new')
        after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(first.records, second.records)
        self.assertEqual(first.summary, second.summary)
        self.assertIsNone(next(s for s in first.sources if s.kind == 'weight').sha256)
        json.dumps(asdict(first), allow_nan=False)

    def test_report_is_not_overwritten_and_errors_have_nonzero_exit(self):
        self.write('logs/bad/manifest.json', '{bad')
        target = self.root / 'logs/research_board/scans/test.json'
        args = ['scan', '--repo-root', str(self.root), '--server-id', 'new', '--output', str(target)]
        self.assertEqual(main(args), 1)
        before = target.read_bytes()
        self.assertEqual(main(args), 2)
        self.assertEqual(target.read_bytes(), before)

    def test_duplicate_name_preserves_both_entries(self):
        self.write('logs/run/manifest.json', {'jobs': [{'name': 'same'}, {'name': 'same'}]})
        report = scan(self.root, 'new')
        self.assertEqual(len(report.records), 2)
        self.assertNotEqual(report.records[0].record_id, report.records[1].record_id)
        self.assertIn('duplicate_name', report.summary['issues'])

    def test_invalid_root_does_not_look_like_successful_empty_scan(self):
        with self.assertRaises(ValueError):
            scan(self.root / 'checkpoints', 'new')

    def test_relay_keeps_other_server_and_preserves_previous_report(self):
        wrapper = self.write('wrapper.sh', '# mock')
        destination = self.root / 'collected'
        destination.mkdir()
        previous = destination / 'previous.json'
        previous.write_text('previous successful sample')
        old_report = {'server_id': 'old', 'repo_root': servers.SERVERS['old'].repo_root,
                      'finished_at': '2026-12-08T09:00:00+00:00',
                      'sources': [], 'records': [], 'issues': []}
        with patch.object(scanner, 'scan_server', side_effect=[RuntimeError('connection refused'), old_report]) as run:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = scan_main(['remote', '--ssh-wrapper', str(wrapper), '--output-dir', str(destination)])
        self.assertEqual(code, 1)
        self.assertEqual([call.args[1].server_id for call in run.call_args_list], ['new', 'old'])
        self.assertEqual(previous.read_text(), 'previous successful sample')
        self.assertEqual(len(list(destination.glob('new-*.error.json'))), 1)
        self.assertEqual(len(list(destination.glob('old-*.json'))), 1)

    def test_relay_uses_explicit_interpreter_and_explains_empty_stdout(self):
        class Result:
            returncode = 0
            stdout = ''
            stderr = 'Traceback: unavailable interpreter'
        with patch.object(scanner, 'remote', return_value=Result()) as run:
            with self.assertRaisesRegex(RuntimeError, 'unavailable interpreter'):
                scanner.scan_server(self.root / 'wrapper', servers.SERVERS['old'], b'package')
        bootstrap = run.call_args_list[1].args[2]
        self.assertIn(servers.SERVERS['old'].python_bin, bootstrap)
        self.assertIn("'board_scan.scan', 'local'", bootstrap)

    def test_local_cli_matches_board_entry_and_never_connects(self):
        self.output()
        args = ['--server-id', 'old', '--repo-root', str(self.root), '--output', '-', '--with-files']
        reports = []
        with patch.object(scanner, 'remote', side_effect=AssertionError('本机扫描不得连接服务器')):
            for entry, prefix in ((scan_main, ['local']), (main, ['scan'])):
                with contextlib.redirect_stdout(io.StringIO()) as stream:
                    self.assertEqual(entry(prefix + args), 0)
                payload = json.loads(stream.getvalue())
                for key in ('started_at', 'finished_at'):
                    payload['report'].pop(key)
                reports.append(payload)
        self.assertEqual(reports[0], reports[1])
        self.assertTrue(reports[0]['files'])

    def test_board_scan_forwards_help_and_rejects_unknown_arguments_without_scanning(self):
        with patch('deepsink.scan.local.scan', side_effect=AssertionError('帮助或无效参数不得扫描')):
            with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as raised:
                main(['scan', '--help'])
            self.assertEqual(raised.exception.code, 0)
            self.assertIn('--server-id', output.getvalue())
            self.assertIn('--with-files', output.getvalue())
            for args in (['scan'], ['scan', '--server-id', 'old', '--unknown'], ['list', '--unknown'], ['plan', 'list', '--unknown']):
                with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                    main(args)
                self.assertEqual(raised.exception.code, 2)

    def test_mode_is_explicit_and_rejects_mixed_arguments_before_connecting(self):
        wrapper = self.write('wrapper.sh', '# mock')
        destination = self.root / 'collected'
        arguments = [[], ['--server-id', 'old'],
                     ['local', '--server-id', 'old', '--servers', 'new'],
                     ['remote', '--ssh-wrapper', str(wrapper), '--output-dir', str(destination),
                      '--server-id', 'old']]
        with patch.object(scanner, 'remote') as remote:
            for args in arguments:
                with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        scan_main(args)
                    self.assertEqual(raised.exception.code, 2)
            remote.assert_not_called()
        self.assertFalse(destination.exists())

    def test_remote_selection_is_deduplicated_and_forwards_files(self):
        wrapper = self.write('wrapper.sh', '# mock')
        report = {'server_id': 'old', 'repo_root': servers.SERVERS['old'].repo_root,
                  'finished_at': '2026-12-08T09:00:00+00:00',
                  'sources': [], 'records': [], 'issues': []}
        package = {'report': report, 'files': {}}
        destination = self.root / 'collected'
        with patch.object(scanner, 'scan_server', return_value=package) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scan_main(['remote', '--ssh-wrapper', str(wrapper),
                                               '--output-dir', str(destination), '--servers', 'old', 'old',
                                               '--with-files']), 0)
        run.assert_called_once()
        self.assertIs(run.call_args.args[1], servers.SERVERS['old'])
        self.assertTrue(run.call_args.kwargs['with_files'])
        self.assertEqual(json.loads(next(destination.glob('old-*.json')).read_text()), package)

    def test_unknown_remote_server_fails_before_creating_output_or_connecting(self):
        wrapper = self.write('wrapper.sh', '# mock')
        destination = self.root / 'collected'
        with patch.object(scanner, 'remote') as remote, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(scan_main(['remote', '--ssh-wrapper', str(wrapper),
                                           '--output-dir', str(destination), '--servers', 'missing']), 2)
            remote.assert_not_called()
        self.assertFalse(destination.exists())

    def test_local_package_works_without_server_config(self):
        self.output()
        package_dir = self.root / 'isolated package'
        with zipfile.ZipFile(io.BytesIO(scanner.bundle())) as archive:
            self.assertEqual(set(archive.namelist()), {'board_scan/__init__.py', 'board_scan/config.py', 'board_scan/models.py', 'board_scan/manifest.py', 'board_scan/scan/__init__.py', 'board_scan/scan/__main__.py', 'board_scan/scan/report.py', 'board_scan/scan/local.py'})
            archive.extractall(package_dir)
        imported = subprocess.run([sys.executable, '-B', '-c',
                                   'import sys; import board_scan.scan; '
                                   'assert "board_scan.servers" not in sys.modules'],
                                  cwd=package_dir, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(imported.stdout, '')
        args = ['local', '--server-id', 'old', '--repo-root', str(self.root), '--output', '-']
        entries = [['-m', 'board_scan.scan']]
        expected = asdict(scan(self.root, 'old'))
        for key in ('started_at', 'finished_at'):
            expected.pop(key)
        for entry in entries:
            for with_files in (False, True):
                with self.subTest(entry=entry, with_files=with_files):
                    result = subprocess.run([sys.executable, '-X', 'utf8', '-B', *entry, *args,
                                             *(['--with-files'] if with_files else [])],
                                            cwd=package_dir, capture_output=True, text=True, encoding='utf-8')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    payload = json.loads(result.stdout)
                    report = payload['report'] if with_files else payload
                    for key in ('started_at', 'finished_at'):
                        report.pop(key)
                    self.assertEqual(report, expected)
                    if with_files:
                        self.assertTrue(payload['files'])

    def test_atomic_receipt_publishes_complete_content_without_temp_leftovers(self):
        target = self.root / 'receipts' / 'preview.json'
        first = b'{"server":"old"}'
        atomic_file(target, first)
        self.assertEqual(target.read_bytes(), first)
        self.assertEqual([p.name for p in target.parent.iterdir()], ['preview.json'])
        atomic_file(target, first)
        self.assertEqual([p.name for p in target.parent.iterdir()], ['preview.json'])
        second = b'{"server":"new"}'
        atomic_file(target, second)
        self.assertEqual(target.read_bytes(), second)
        self.assertEqual([p.name for p in target.parent.iterdir()], ['preview.json'])


if __name__ == '__main__':
    unittest.main()
