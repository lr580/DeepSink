"""核对旧文档提取、来源匹配、迁移覆盖和包导入重试。"""

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

from deepsink import plan_store
from deepsink.scan.plan_migration import import_plans, prepare_plans
from deepsink.task_store import connect, insert_row


class PlanMigrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / 'board.sqlite3'
        self.source = 'docs/RESEARCH_STATUS.md'
        path = self.root / self.source
        path.parent.mkdir()
        path.write_bytes('# 状态\r\n\r\n- 尺度。[报告](results/a.md#结果)\r\n- 可靠性。\r\n'.encode('utf-8'))
        self.mapping = {'sources': {self.source: {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'archived_path': 'docs/archived/status.md'}}, 'entry_documents': [self.source], 'plans': []}
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo',NULL)")
            for task, entry in (('baseline', '#/jobs/0'), ('control', '#/jobs/1')):
                insert_row(con, 'tasks', {'task_id': task, 'origin_id': task, 'server_id': 'new', 'source_path': 'logs/manifest.json', 'entry_key': entry, 'name': task, 'updated_at': '2026-12-08T14:00:00+00:00'})
        for identity, line in (('scale', 3), ('reliability', 4)):
            self.mapping['plans'].append({'plan_id': identity, 'title': identity, 'status': 'active', 'source_path': self.source, 'fragments': [{'path': self.source, 'start': line, 'end': line}], 'tasks': [{'server_id': 'new', 'path': 'logs/manifest.json', 'entry_key': '#/jobs/0'}]})

    def test_preview_is_read_only_reuses_baseline_and_preserves_relative_links(self):
        before = self.db.read_bytes()
        mapping = copy.deepcopy(self.mapping)
        package = prepare_plans(self.db, self.mapping, root=self.root)
        self.assertEqual(self.mapping, mapping)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(package['review'], [])
        self.assertEqual([p['task_ids'] for p in package['plans']], [['baseline'], ['baseline']])
        self.assertIn('](<results/a.md#结果>)', package['plans'][0]['plan']['body'])
        self.assertEqual(import_plans(self.db, package)['created'], ['scale', 'reliability'])
        with connect(self.db, write=True) as con:
            plan_store.edit_plan(con, 'scale', {'body': '人工整理'})
        self.assertEqual(import_plans(self.db, package)['existing'], ['scale', 'reliability'])
        self.assertEqual(plan_store.show_plan(self.db, 'scale')['body'], '人工整理')

    def test_ambiguous_source_and_missing_entry_coverage_are_reported(self):
        del self.mapping['plans'][0]['tasks'][0]['entry_key']
        self.mapping['plans'].pop()
        package = prepare_plans(self.db, self.mapping, root=self.root)
        self.assertEqual({r['reason'] for r in package['review']}, {'匹配到多个任务', '入口条目缺少迁移去向'})
        with self.assertRaisesRegex(ValueError, '待核对'):
            import_plans(self.db, package)
        self.assertEqual(plan_store.select_plans(self.db), [])

    def test_source_digest_and_archived_fallback(self):
        before = prepare_plans(self.db, self.mapping, root=self.root)
        source = self.root / self.source
        archived = self.root / 'docs/archived/status.md'
        archived.parent.mkdir()
        source.rename(archived)
        self.assertEqual(prepare_plans(self.db, self.mapping, root=self.root), before)
        archived.write_text('原文已变', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '来源内容已变化'):
            prepare_plans(self.db, self.mapping, root=self.root)

    def test_import_rolls_back_all_plans_when_later_task_is_missing(self):
        package = prepare_plans(self.db, self.mapping, root=self.root)
        package['plans'][1]['task_ids'] = ['missing']
        with self.assertRaisesRegex(ValueError, '任务不存在'):
            import_plans(self.db, package)
        self.assertEqual(plan_store.select_plans(self.db), [])

    def test_git_line_end_conversion_reuses_identity_and_keeps_initial_original(self):
        source = self.root / self.source
        initial = source.read_bytes()
        self.mapping['sources'][self.source]['text_sha256'] = hashlib.sha256(initial.replace(b'\r\n', b'\n')).hexdigest()
        import_plans(self.db, prepare_plans(self.db, self.mapping, root=self.root))
        source.write_bytes(initial.replace(b'\r\n', b'\n'))
        result = import_plans(self.db, prepare_plans(self.db, self.mapping, root=self.root))
        self.assertEqual(result['created'], [])
        self.assertEqual(plan_store.show_plan(self.db, 'scale')['original_body'], initial.decode('utf-8'))

    def test_migration_carries_started_at_and_reimport_preserves_manual_date(self):
        self.mapping['plans'][0]['started_at'] = '2026-12-01'
        package = prepare_plans(self.db, self.mapping, root=self.root)
        import_plans(self.db, package)
        self.assertEqual(plan_store.show_plan(self.db, 'scale')['started_at'], '2026-12-01')
        with connect(self.db, write=True) as con:
            plan_store.edit_plan(con, 'scale', {'started_at': '2026-11-30'})
        import_plans(self.db, package)
        self.assertEqual(plan_store.show_plan(self.db, 'scale')['started_at'], '2026-11-30')
