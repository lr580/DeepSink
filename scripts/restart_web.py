"""重启本机看板后端的命令行入口；实现位于 deepsink.web_control。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
""" DeepSink 仓库根目录；直接用源码运行本脚本时也能导入本地包。 """
sys.path.insert(0, str(ROOT))

from deepsink.web_control import LOG_DIR, WEB_MARKERS, first_line, main, matches, port_free, processes, probe, start, terminate

if __name__ == '__main__':
    main()
