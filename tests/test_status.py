"""核对状态枚举、迁移和面向人的状态显示。"""

import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from deepsink.export import export_tasks
from deepsink.models import BoardStatus, FileLocation, RunRef
from deepsink.scan import scan
from deepsink.task_store import connect, select_tasks
from deepsink.scan.importer import import_tasks


class StatusTests(unittest.TestCase):
    def test_status_values_are_exact_and_have_no_display_alias(self):
        for phase, expected in (('queued', BoardStatus.QUEUED), ('cache_preparing', BoardStatus.PREPARING), ('cache_ready', BoardStatus.CACHE_READY), ('waiting_for_gpu', BoardStatus.WAITING_GPU), ('training_started', BoardStatus.TRAINING), ('queued_after', BoardStatus.QUEUED_AFTER), ('preflight_revised', BoardStatus.PREFLIGHT_REVISED)):
            with self.subTest(phase=phase):
                self.assertIs(BoardStatus.from_source_phase(phase), expected)
                self.assertEqual(expected.value, phase)
        for phase in ('training', 'pending', 'preparing', 'waiting_gpu', 'ready', 'cache_reused', '已有指标', 'typo', {'invalid': 'phase'}):
            with self.subTest(phase=phase):
                self.assertIs(BoardStatus.from_source_phase(phase), BoardStatus.UNKNOWN)
        for value in ('training', 'typo', '已记录训练开始', BoardStatus.DEFINED):
            with self.subTest(value=value), self.assertRaises(ValueError):
                RunRef('run', FileLocation('old', 'logs/test'), status=value)
        self.assertIs(RunRef('run', FileLocation('old', 'logs/test'), status='training_started').status, BoardStatus.TRAINING)

    def test_completion_metrics_and_audit_remain_distinct(self):
        for phase, metrics, passed, expected in (('completed', False, True, BoardStatus.COMPLETED), ('completed', True, False, BoardStatus.COMPLETED), (None, True, False, BoardStatus.METRICS_AVAILABLE), (None, False, True, BoardStatus.OBSERVED), ('training_started', True, True, BoardStatus.AUDIT_PASSED), ('future_phase', True, False, BoardStatus.UNKNOWN), ('audit_passed', False, False, BoardStatus.UNKNOWN)):
            with self.subTest(phase=phase, metrics=metrics, passed=passed):
                self.assertIs(BoardStatus.from_evidence(phase, has_metrics=metrics, audit_passed=passed), expected)


class StatusLabelTests(unittest.TestCase):
    def test_labels_cover_every_status_and_are_chinese(self):
        from deepsink.models import STATUS_LABELS, status_label
        self.assertEqual({status.value for status in BoardStatus} | {'defined', 'active', 'closed'}, set(STATUS_LABELS))
        for value, label in STATUS_LABELS.items():
            with self.subTest(value=value):
                self.assertTrue(label)
                self.assertFalse(label.isascii(), '状态标签应为中文')
        self.assertEqual(status_label('training_started'), '训练中')
        self.assertEqual(status_label('audit_passed'), '已完成')
        self.assertEqual(status_label('preflight_revised'), '方案已改未训练')
        self.assertEqual(status_label('future_phase'), 'future_phase')
        self.assertEqual(status_label(None), '未知')


class StatusStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / 'preview.sqlite3'
        self.source = self.root / 'source'
        self.write('checkpoints/demo/cfg.txt', 'DATASET:\n    NAME: SD\nMODEL:\n    NAME: Example\n')
        self.write('checkpoints/demo/test_metrics.json', '{"overall":{"MAE":2.5,"MAPE":0.1}}')
        self.write('logs/batch/manifest.json', json.dumps({'jobs': [{'name': 'sd42', 'checkpoint': 'checkpoints/demo'}, {'name': 'planned', 'config': 'configs.other'}]}))

    def write(self, name, content):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def test_extraction_preserves_exact_and_unknown_source_phase(self):
        for phase, expected in (('training_started', BoardStatus.TRAINING), ('queued_after', BoardStatus.QUEUED_AFTER), ('preflight_revised', BoardStatus.PREFLIGHT_REVISED), ('training', BoardStatus.UNKNOWN), ('future_worker_phase', BoardStatus.UNKNOWN)):
            with self.subTest(phase=phase):
                self.write('logs/batch/sd42_worker_state.json', json.dumps({'job': 'sd42', 'state': phase, 'checkpoint': 'checkpoints/demo'}))
                receipt, = import_tasks(self.db, [asdict(scan(self.source, 'old'))], preview=True)
                run, = next(task['runs'] for task in receipt['tasks'] if task['runs'])
                self.assertIs(run['status'], expected)
                self.assertEqual(run['source_phase'], phase)

    def test_one_time_old_database_migration_is_transactional_and_strict(self):
        cases = (('已有指标', BoardStatus.METRICS_AVAILABLE, None), ('已观察到执行', BoardStatus.OBSERVED, None), ('审计报告通过', BoardStatus.AUDIT_PASSED, None), ('输出归属待核对', BoardStatus.OUTPUT_AMBIGUOUS, None), ('training_started', BoardStatus.TRAINING, 'training_started'), ('paused', BoardStatus.PAUSED, 'paused'), ('future_worker_phase', None, None))
        for index, (raw, expected, phase) in enumerate(cases):
            with self.subTest(raw=raw):
                db = self.root / ('legacy_%d.sqlite3' % index)
                import_tasks(db, [asdict(scan(self.source, 'old'))])
                with closing(sqlite3.connect(db)) as con, con:
                    con.execute('ALTER TABLE runs DROP COLUMN source_phase')
                    con.execute('UPDATE runs SET status=?', (raw,))
                    stamp, = con.execute('SELECT updated_at FROM runs').fetchone()
                before, mtime = db.read_bytes(), db.stat().st_mtime_ns
                if expected is not None and raw != expected.value:
                    with self.assertRaises(ValueError):
                        select_tasks(db)
                    with self.assertRaisesRegex(RuntimeError, '回滚'):
                        with connect(db, True):
                            raise RuntimeError('回滚迁移')
                    self.assertEqual((db.read_bytes(), db.stat().st_mtime_ns), (before, mtime))
                if expected is None:
                    with self.assertRaises(ValueError):
                        with connect(db, True):
                            pass
                    self.assertEqual((db.read_bytes(), db.stat().st_mtime_ns), (before, mtime))
                    return
                with connect(db, True) as con:
                    stored, = con.execute('SELECT * FROM runs')
                    self.assertEqual((stored['status'], stored['source_phase'], stored['updated_at']), (expected.value, phase, stamp))
                tasks = select_tasks(db)
                task, = [task for task in tasks if task['runs']]
                run, = task['runs']
                self.assertEqual((run['status'], run['source_phase'], run['updated_at']), (expected.value, phase, stamp))
                migrated, mtime = db.read_bytes(), db.stat().st_mtime_ns
                self.assertEqual(select_tasks(db), tasks)
                with connect(db, True):
                    pass
                self.assertEqual((db.read_bytes(), db.stat().st_mtime_ns), (migrated, mtime))

    def test_csv_export_uses_canonical_values_without_chinese_aliases(self):
        db = self.root / 'export.sqlite3'
        self.write('logs/batch/sd42_worker_state.json', '{"job":"sd42","phase":"training_started"}')
        import_tasks(db, [asdict(scan(self.source, 'old'))])
        before = db.read_bytes()
        output = self.root / 'csv'
        export_tasks(db, output, 'csv')
        with (output / 'tasks.csv').open(encoding='utf-8-sig') as stream:
            tasks = {row['name']: row for row in csv.DictReader(stream)}
        self.assertEqual(tasks['planned']['status'], BoardStatus.DEFINED.value)
        self.assertEqual(tasks['sd42']['status'], BoardStatus.TRAINING.value)
        self.assertNotIn('status_label', tasks['sd42'])
        with (output / 'runs.csv').open(encoding='utf-8-sig') as stream:
            run, = csv.DictReader(stream)
        self.assertEqual(run['status'], BoardStatus.TRAINING.value)
        self.assertEqual(run['source_phase'], 'training_started')
        self.assertNotIn('status_label', run)
        task, = select_tasks(db, identities=[tasks['sd42']['task_id']])
        self.assertEqual(task['status'], BoardStatus.TRAINING.value)
        self.assertEqual(db.read_bytes(), before)
