"""核对补审计覆盖历史收尾失败的条件，以及重新扫描时的稳定性。"""

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.scan import scan
from deepsink.scan.importer import import_tasks
from deepsink.task_store import select_tasks


class PosthocAuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / 'remote'
        self.db = self.root / 'board.sqlite3'
        self.output = 'checkpoints/model/seed42/run/hash'
        self.metric = self.output + '/test_metrics.json'
        self.values = {'overall': {'MAE': 2.0, 'RMSE': 3.0}}
        self.state = dict(job='trial', phase='failed', time='2026-12-14T19:39:41+08:00', updated_at='2026-12-14T19:39:06+08:00', checkpoint=self.output, epoch=200)
        self.write(self.output + '/cfg.txt', 'DATASET:\n  NAME: GBA\nMODEL:\n  NAME: Example\nENV:\n  SEED: 42\n')
        self.write(self.metric, self.values)
        self.write('logs/run/manifest.json', {'jobs': [dict(name='trial', dataset='GBA', seed=42, checkpoint=self.output, audit='logs/run/trial.audit.json')]})
        self.audit = dict(job='trial', passed=True, audit_kind='posthoc_read_only', audited_at='2026-12-17T06:21:04+00:00', original_failure={key: self.state[key] for key in ('job', 'phase', 'time')}, checkpoint=self.output, metrics=self.metric, metrics_sha256=hashlib.sha256((self.repo / self.metric).read_bytes()).hexdigest(), values=self.values)

    def write(self, name, value):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')

    def report(self):
        self.write('logs/run/trial_worker_state.json', self.state)
        self.write('logs/run/trial.audit.json', self.audit)
        return asdict(scan(self.repo, 'old'))

    def test_posthoc_pass_survives_import_and_rescan_without_erasing_failure(self):
        for _ in range(2):
            import_tasks(self.db, [self.report()])
            run, = select_tasks(self.db)[0]['runs']
            self.assertEqual((run['status'], run['source_phase'], run['epoch']), ('audit_passed', 'failed', 200))
            self.assertEqual(run['audit_meta']['audit_kind'], 'posthoc_read_only')
            self.assertEqual(run['audit_meta']['audited_at'], self.audit['audited_at'])
            self.assertEqual(run['metrics'], self.values)
        self.assertEqual(json.loads((self.repo / 'logs/run/trial_worker_state.json').read_text()), self.state)

    def test_stale_incomplete_or_mismatched_posthoc_reports_cannot_override_failure(self):
        cases = [('ordinary_audit', dict(audit_kind='automatic')), ('missing_failure', dict(original_failure=None)), ('different_failure', dict(original_failure=dict(self.audit['original_failure'], time='2026-12-13T19:39:41+08:00'))), ('different_job', dict(original_failure=dict(self.audit['original_failure'], job='other'))), ('old_audit', dict(audited_at='2026-12-13T06:21:04+00:00')), ('naive_time', dict(audited_at='2026-12-17T06:21:04')), ('invalid_time', dict(audited_at='bad')), ('changed_metrics', dict(metrics_sha256='0' * 64)), ('different_values', dict(values={'overall': {'MAE': 9.0}})), ('failed_audit', dict(passed=False)), ('different_metric_path', dict(metrics='checkpoints/other/test_metrics.json'))]
        original = dict(self.audit)
        for label, changes in cases:
            with self.subTest(label=label):
                self.audit = dict(original, **changes)
                receipt, = import_tasks(self.db, [self.report()], preview=True)
                run, = receipt['tasks'][0]['runs']
                self.assertEqual((run['status'], run['source_phase']), ('failed', 'failed'))

    def test_later_failure_or_changed_metric_file_remains_failed(self):
        for changes in (dict(time='2026-12-18T00:00:00+00:00'), dict(updated_at='2026-12-18T00:00:00+00:00')):
            with self.subTest(changes=changes):
                original = self.state
                self.state = dict(original, **changes)
                receipt, = import_tasks(self.db, [self.report()], preview=True)
                self.assertEqual(receipt['tasks'][0]['runs'][0]['status'], 'failed')
                self.state = original
        self.write(self.metric, {'overall': {'MAE': 8.0}})
        receipt, = import_tasks(self.db, [self.report()], preview=True)
        self.assertEqual(receipt['tasks'][0]['runs'][0]['status'], 'failed')

    def test_unique_output_without_manifest_also_accepts_matching_posthoc_audit(self):
        (self.repo / 'logs/run/manifest.json').unlink()
        receipt, = import_tasks(self.db, [self.report()], preview=True)
        run, = receipt['tasks'][0]['runs']
        self.assertEqual((run['status'], run['source_phase']), ('audit_passed', 'failed'))

    def test_posthoc_audit_does_not_resolve_competing_output_writers(self):
        self.write('logs/other/manifest.json', {'jobs': [dict(name='repeat', dataset='GBA', seed=42, checkpoint=self.output)]})
        receipt, = import_tasks(self.db, [self.report()], preview=True)
        self.assertTrue(any(item.get('disputed_output') == self.output for item in receipt['review']))
        self.assertFalse(any(run['status'] == 'audit_passed' for task in receipt['tasks'] for run in task['runs']))
