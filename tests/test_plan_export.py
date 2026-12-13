"""核对 Markdown 导出只读取数据库并保留计划和运行采样。"""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deepsink.main import main
from deepsink.models import Plan
from deepsink.plan_export import export_plans, render_plans
from deepsink.plan_store import create_plan
from deepsink.task_store import connect, insert_row


class PlanExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / 'board.sqlite3'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo','2026-12-08T14:00:00+00:00')")
            insert_row(con, 'tasks', {'task_id': 'task-1', 'origin_id': 'origin-1', 'server_id': 'new', 'source_path': 'logs/job/manifest.json', 'name': 'gla_seed_43', 'dataset': 'GLA', 'seed': 43, 'updated_at': '2026-12-08T14:00:00+00:00'})
            con.execute("INSERT INTO runs(run_id,origin_id,task_id,server_id,source_path,status,updated_at,metrics,audit_meta,epoch,epoch_budget,result_path) VALUES ('run-1','run-origin-1','task-1','new','logs/job/manifest.json','audit_passed','2026-12-08T13:50:00+00:00','{\"overall\":{\"MAE\":20.25}}','{\"passed\":true}',200,200,'checkpoints/GLA/test_metrics.json')")
            plan = Plan('gla-scale', 'GLA 尺度与 smoother', '原文', '目标与[报告](results/report.md#summary)。\n\n# 方案\n\n## 边界\n正文。', 'active', 'docs/experiments/gla_scale.md', '2026-12-01')
            create_plan(con, plan, ['task-1'])

    def test_render_is_read_only_and_links_and_sampled_results_are_visible(self):
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        with mock.patch('deepsink.plan_export.REPO', self.root):
            rendered = render_plans(self.db, output='docs/RESEARCH_BOARD.md', sampled_at='2026-12-10T12:00:00+08:00')
        self.assertIn('导出时间（北京时间）：2026-12-10T12:00:00+08:00', rendered)
        self.assertIn('由 `board.sqlite3` 导出', rendered)
        self.assertIn('[报告](experiments/results/report.md#summary)', rendered)
        self.assertIn('gla_seed_43', rendered)
        self.assertIn('MAE 20.250000', rendered)
        self.assertNotIn('审计通过', rendered)
        self.assertIn('服务器扫描 2026-12-08T14:00:00+00:00', rendered)
        self.assertIn('<a id="gla-scale"></a>', rendered)
        self.assertIn('仅供查看', rendered)
        self.assertIn('\n### 方案\n', rendered)
        self.assertIn('\n#### 边界\n', rendered)
        self.assertNotIn('\n## 方案\n', rendered)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)

    def test_invalid_export_target_cannot_overwrite_database_or_other_file(self):
        marker = self.root / 'notes.txt'
        marker.write_text('保留原文件', encoding='utf-8')
        markdown_db = self.root / 'database.md'
        markdown_db.write_bytes(self.db.read_bytes())
        for output in (self.db, marker, markdown_db):
            before = output.read_bytes()
            selected_db = markdown_db if output == markdown_db else self.db
            with self.subTest(output=output), mock.patch('deepsink.plan_export.REPO', self.root), self.assertRaisesRegex(ValueError, '不能覆盖数据库'):
                export_plans(selected_db, output)
            self.assertEqual(output.read_bytes(), before)

    def test_export_is_repeatable_and_cli_runs_it(self):
        output = self.root / 'docs' / 'RESEARCH_BOARD.md'
        output.parent.mkdir()
        with mock.patch('deepsink.plan_export.REPO', self.root):
            first = export_plans(self.db, 'docs/RESEARCH_BOARD.md', sampled_at='2026-12-10T12:00:00+08:00')
            second = export_plans(self.db, 'docs/RESEARCH_BOARD.md', sampled_at='2026-12-10T12:00:00+08:00')
        self.assertTrue(first['changed'])
        self.assertFalse(second['changed'])
        with mock.patch('deepsink.plan_export.REPO', self.root):
            self.assertEqual(main(['plan', 'export', '--db', str(self.db), '--output', str(output)]), 0)
        text = output.read_text(encoding='utf-8')
        self.assertIn('仅供查看', text)
        self.assertIn('deepsink plan` 命令更新', text)
