"""待核对来源落库测试：同步产生的清单、首次发现时间、人工处理与回执计数。

用临时目录构造两清单指向同一输出的冲突来源，不连接真实服务器，也不改动研究工作区。
"""

import contextlib
import io
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from deepsink.main import main
from deepsink.review_store import PENDING, RESOLVED, select_reviews, set_review_status
from deepsink.scan import scan
from deepsink.scan.importer import import_tasks


class ReviewStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / 'remote'
        self.db = self.root / 'board.sqlite3'
        self.output = 'checkpoints/gwnet/seed43/run/hash'
        self.manifest = {'config': 'configs.gwnet', 'seed': 43, 'epochs': 200, 'checkpoint': self.output}
        self.write(self.output + '/cfg.txt', 'DATASET:\n  NAME: GLA\nMODEL:\n  NAME: GraphWaveNet\nENV:\n  SEED: 43\n')
        self.write('logs/run/manifest.json', self.manifest)
        self.write('logs/run/train.log', 'Epoch 93 / 200')
        self.write('logs/run/worker_state.json', {'seed': 43, 'checkpoint': self.output, 'log': str(self.repo / 'logs/run/train.log'), 'phase': 'training_started', 'epoch': 93})
        # 第二个清单引用同一输出目录，扫描时形成归属冲突，产生待人工核对的来源。
        self.write('logs/run/independent_repeat/manifest.json', self.manifest)

    def write(self, name, value):
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')

    def report(self, minute):
        data = asdict(scan(self.repo, 'new'))
        data['started_at'] = '2026-12-20T10:' + minute + ':00+08:00'
        data['finished_at'] = '2026-12-20T10:' + minute + ':30+08:00'
        return data

    def import_report(self, minute):
        receipt, = import_tasks(self.db, [self.report(minute)])
        return receipt

    def test_sync_records_reviews_and_receipt_counts_the_same_list(self):
        receipt = self.import_report('00')
        rows = select_reviews(self.db, status=PENDING)
        self.assertTrue(rows)
        self.assertEqual(receipt['review_count'], len(rows))
        row = next(item for item in rows if item['source_path'] == self.output)
        self.assertEqual((row['server_id'], row['status']), ('new', PENDING))
        self.assertEqual(row['reason'], '输出归属存在多个候选，等待核对')
        self.assertEqual(row['first_seen_at'], row['last_seen_at'])
        self.assertTrue(row['first_seen_at'].startswith('2026-12-20'))
        self.assertEqual(row['disputed_output'], self.output)
        self.assertTrue(row['files'])

    def test_rescan_keeps_first_seen_and_updates_last_seen(self):
        first = self.import_report('00')
        before = {row['review_id']: row for row in select_reviews(self.db)}
        second = self.import_report('05')
        after = {row['review_id']: row for row in select_reviews(self.db)}
        self.assertEqual(set(before), set(after))
        for identity, row in after.items():
            self.assertEqual(row['first_seen_at'], before[identity]['first_seen_at'])
            self.assertGreater(row['last_seen_at'], before[identity]['last_seen_at'])
        self.assertEqual(second['review_count'], first['review_count'])

    def test_manual_confirmation_changes_status_and_receipt_count(self):
        self.import_report('00')
        row = next(item for item in select_reviews(self.db) if item['source_path'] == self.output)
        result = set_review_status(self.db, {'review_id': row['review_id'], 'action': 'resolve', 'note': '按日志确认写入者'})
        self.assertEqual(result['status'], RESOLVED)
        resolved = next(item for item in select_reviews(self.db, status=RESOLVED) if item['review_id'] == row['review_id'])
        self.assertEqual((resolved['note'], resolved['status']), ('按日志确认写入者', RESOLVED))
        self.assertTrue(resolved['resolved_at'])
        # 人工确认后重扫不会把这条来源改回待核对，回执数字随之减少。
        receipt = self.import_report('05')
        pending = select_reviews(self.db, status=PENDING)
        self.assertEqual(receipt['review_count'], len(pending))
        self.assertNotIn(row['review_id'], {item['review_id'] for item in pending})
        self.assertEqual(len(select_reviews(self.db, status=RESOLVED)), 1)
        set_review_status(self.db, {'review_id': row['review_id'], 'action': 'reopen'})
        self.assertEqual(len(select_reviews(self.db, status=PENDING)), len(pending) + 1)

    def test_cli_lists_and_resolves_the_same_records(self):
        self.import_report('00')
        row = next(item for item in select_reviews(self.db) if item['source_path'] == self.output)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['review', 'list', '--json', '--db', str(self.db)]), 0)
        listed, = json.loads(output.getvalue())
        self.assertEqual((listed['review_id'], listed['status']), (row['review_id'], PENDING))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['review', 'resolve', row['review_id'], '--note', '命令核对', '--db', str(self.db)]), 0)
        self.assertEqual(select_reviews(self.db, status=PENDING), [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['review', 'reopen', row['review_id'], '--db', str(self.db)]), 0)
        self.assertEqual([item['review_id'] for item in select_reviews(self.db, status=PENDING)], [row['review_id']])


if __name__ == '__main__':
    unittest.main()
