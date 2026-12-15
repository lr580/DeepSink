"""安装或更新 DeepSink 的命令行入口；实现位于 deepsink.install。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
""" DeepSink 仓库根目录；首次克隆还没装命令入口时也能导入本地包。 """
sys.path.insert(0, str(ROOT))

from deepsink.install import main

if __name__ == '__main__':
    sys.exit(main())
