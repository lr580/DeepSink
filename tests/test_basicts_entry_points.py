"""BasicTS 迁移证据与本机控制库的衔接检查；缺少本机控制库时跳过。"""

import hashlib
import json
import unittest

from deepsink import config
from deepsink.plan_store import select_plans
from deepsink.scan.plan_migration import prepare_plans


class BasictsEntryTests(unittest.TestCase):
    def setUp(self):
        self.root = config.WORKSPACE
        self.db = config.DEFAULT_DB
        if not self.db.is_file():
            self.skipTest('本机控制库不存在：' + str(self.db))

    def test_migrated_entries_originals_and_shared_baseline_are_traceable(self):
        folder = self.root / 'docs/experiments/evidence/board/plan_migration_20261210'
        mapping = json.loads((folder / 'mapping.json').read_text(encoding='utf-8'))
        package = json.loads((folder / 'package.json').read_text(encoding='utf-8'))
        self.assertEqual(prepare_plans(self.db, mapping, root=self.root)['review'], [])
        plans = {plan['plan_id']: plan for plan in select_plans(self.db)}
        merged = {}
        for receipt_path in sorted((folder.parent).glob('plan_merge_*/receipt.json')):
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            before_path, history_path = receipt_path.parent / 'before.json', receipt_path.parent / 'history.md'
            self.assertEqual(hashlib.sha256(before_path.read_bytes()).hexdigest(), receipt['before_sha256'])
            self.assertEqual(hashlib.sha256(history_path.read_bytes()).hexdigest(), receipt['history_sha256'])
            archived = {plan['plan_id']: plan for plan in json.loads(before_path.read_text(encoding='utf-8'))['plans']}
            for group in receipt['groups']:
                self.assertIn(group['target'], plans)
                for source in group['sources']:
                    merged[source] = archived[source]
                    self.assertTrue(set(archived[source]['task_ids']) <= set(plans[group['target']]['task_ids']))
        for item in package['plans']:
            plan = item['plan']
            identity = plan['plan_id']
            self.assertTrue(identity in plans or identity in merged, identity)
            current = plans[identity] if identity in plans else merged[identity]
            self.assertEqual(current['original_body'], plan['original_body'])
            self.assertEqual(current['source_path'], plan['source_path'])
            self.assertEqual(hashlib.sha256(plan['original_body'].encode('utf-8')).hexdigest(), mapping['sources'][plan['source_path']]['sha256'])
        shared = select_plans(self.db, task_id='task-810bf5d1552c514fbe6b04c3e23525ad')
        self.assertTrue({'gla-scale', 'gla-reliability'} <= {plan['plan_id'] for plan in shared})


if __name__ == '__main__':
    unittest.main()
