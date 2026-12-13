"""核对看板重启脚本识别进程与读取日志横幅的规则。"""

import tempfile
import unittest
from pathlib import Path

from scripts import restart_web


class RestartWebTests(unittest.TestCase):
    def test_matches_web_processes_on_the_same_port(self):
        cases = {
            'python -m deepsink web --port 8765': True,
            'python -m deepsink.web --port 8765': True,
            'python -X utf8 -u -m deepsink.web --port=8765': True,
            'python -m deepsink web': True,
            'python -m deepsink.web --port 8770': False,
            'python -m deepsink web --port 87650': False,
            'python -m deepsink controller run --interval 30': False,
            'python -m deepsink.scan preview --report x.json': False,
            '': False,
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertIs(restart_web.matches(command, 8765), expected)

    def test_other_port_default_rule_only_applies_to_8765(self):
        self.assertTrue(restart_web.matches('python -m deepsink web', 8765))
        self.assertFalse(restart_web.matches('python -m deepsink web', 8770))

    def test_first_line_skips_blank_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'web.out.log'
            log.write_text('\n\nDeepSink  http://127.0.0.1:8765  ·  代码 ad2b028\n第二行\n', encoding='utf-8')
            self.assertEqual(restart_web.first_line(log), 'DeepSink  http://127.0.0.1:8765  ·  代码 ad2b028')
            self.assertEqual(restart_web.first_line(Path(folder) / 'missing.log'), '')


if __name__ == '__main__':
    unittest.main()
