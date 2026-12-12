"""核对研究文档的层级、来源、混合任务上下文和独立调用。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from deepsink.scan.research_docs import read_research_index, read_research_status


class ResearchDocumentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'docs' / 'research.md'
        self.path.parent.mkdir()

    def test_status_preserves_shared_observation_next_steps_and_source_lines(self):
        body = '# 研究状态\r\n\r\n时间均为北京时间。\r\n\r\n## 接下来要跟进\r\n\r\n- **旧服 · SD 的 V3/GWNet 主对比**\r\n  - 12月8日11:24核验，V3第3轮，GWNet第6轮。[快照](evidence/run.json#old)\r\n  - 下一步收齐审计。\r\n    - 按相同 seed 配对。\r\n\r\n## 已有结果\r\n\r\n完成记录仍需核对来源。\r\n'
        self.path.write_bytes(body.encode('utf-8'))
        before = self.path.stat().st_mtime_ns
        result = read_research_status(self.path)
        self.assertEqual((result.kind, result.original_body), ('status', body))
        section = result.sections[1]
        self.assertEqual(section.heading_path, ('研究状态', '接下来要跟进'))
        entry, = section.entries
        observation, = entry.observations
        self.assertEqual(observation.observed_times, ['12月8日11:24'])
        self.assertIn('V3第3轮，GWNet第6轮', observation.text)
        self.assertEqual((entry.line, observation.line), (7, 8))
        next_step, = entry.next_steps
        self.assertEqual(next_step.children[0].text, '按相同 seed 配对。')
        link, = observation.links
        self.assertEqual((link.target, link.line), ('evidence/run.json#old', 8))
        self.assertEqual(link.resolved_target, str(self.path.parent / 'evidence/run.json') + '#old')
        self.assertIn('完成记录仍需核对来源。', result.sections[-1].body)
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_index_keeps_heading_paths_continuations_and_link_targets(self):
        body = '# 研究索引\n\n## 预测效果\n\n- 主对比\n  续行保留。[计划](plans/run(1).md#配置)\n  - 同 seed。[远端](https://example.org/x?q=1#result)\n\n### 补充证据\n\n[带空格路径](<../result file.md#one>)\n'
        self.path.write_text(body, encoding='utf-8')
        result = read_research_index(self.path)
        section = result.sections[1]
        entry, = section.entries
        self.assertEqual(result.kind, 'index')
        self.assertIn('续行保留。', entry.text)
        self.assertEqual(entry.links[0].target, 'plans/run(1).md#配置')
        self.assertEqual(entry.children[0].links[0].resolved_target, 'https://example.org/x?q=1#result')
        self.assertEqual(result.sections[-1].heading_path, ('研究索引', '预测效果', '补充证据'))
        self.assertEqual(result.sections[-1].links[0].resolved_target, str(self.root / 'result file.md') + '#one')

    def test_fenced_examples_do_not_create_research_entries_or_headings(self):
        body = '# 状态\n\n```markdown\n## 示例标题\n- 示例列表。[示例](fake.md)\n```\n\n- 真实条目\n  ```text\n  - 嵌套示例\n  ```\n  - 下一步核验。\n'
        self.path.write_text(body, encoding='utf-8')
        result = read_research_status(self.path)
        self.assertEqual(len(result.sections), 1)
        entry, = result.sections[0].entries
        self.assertEqual(len(entry.children), 1)
        self.assertEqual(entry.children[0].text, '下一步核验。')
        self.assertEqual(result.sections[0].links, [])
        self.assertIn('## 示例标题', result.sections[0].body)

    def test_reader_runs_without_database_scanner_or_server_modules(self):
        self.path.write_text('# 状态\n\n- 下一步核验。\n', encoding='utf-8')
        code = '''import importlib.abc
import sys
class BlockExecution(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in ('sqlite3', 'deepsink.db', 'deepsink.task_store', 'deepsink.servers', 'deepsink.scan.local', 'deepsink.scan.remote', 'deepsink.scan.importer', 'deepsink.scan.legacy_db'):
            raise ImportError('文档提取加载了执行依赖：' + fullname)
sys.meta_path.insert(0, BlockExecution())
from deepsink.scan.research_docs import read_research_status
assert read_research_status(sys.argv[1]).sections[0].entries[0].next_steps
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', code, str(self.path)], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
