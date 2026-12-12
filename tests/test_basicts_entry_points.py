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
        for item in package['plans']:
            plan = item['plan']
            self.assertIn(plan['plan_id'], plans)
            self.assertEqual(plans[plan['plan_id']]['original_body'], plan['original_body'])
            self.assertEqual(hashlib.sha256(plan['original_body'].encode('utf-8')).hexdigest(), mapping['sources'][plan['source_path']]['sha256'])
        shared = select_plans(self.db, task_id='task-810bf5d1552c514fbe6b04c3e23525ad')
        self.assertTrue({'gla-scale', 'gla-reliability'} <= {plan['plan_id'] for plan in shared})


if __name__ == '__main__':
    unittest.main()
