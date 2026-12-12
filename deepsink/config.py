"""运行期路径与连接配置：程序目录、研究工作区和本机数据目录互相独立。

- 程序目录为 DeepSink 仓库根，随 Git 发布代码、前端和文档。
- 研究工作区为被管理的实验仓库（当前是 BasicTS），计划正文里的相对链接和

  `/files/` 路由按它解析，计划 Markdown 快照也写回它的 `docs/`。
- 本机数据目录默认 `board/.local/`，保存数据库、连接配置、导出产物和扫描材料，
  不纳入 Git；可用环境变量 `DEEPSINK_LOCAL_DIR` 指向别处。
"""

import json
import os
from pathlib import Path

PROGRAM_ROOT = Path(__file__).resolve().parents[1]
""" DeepSink 仓库根目录。 """

LOCAL_DIR = Path(os.environ.get('DEEPSINK_LOCAL_DIR') or PROGRAM_ROOT / '.local').expanduser().resolve()
""" 本机状态目录；数据库、连接配置、导出和扫描材料都写在这里。 """

CONFIG_FILE = LOCAL_DIR / 'config.json'
""" 本机配置文件；缺失时使用内置默认值，格式与内容见 `config/config.example.json`。 """

DEFAULTS = {
    'workspace': str(PROGRAM_ROOT.parent),
    'ssh_wrapper': 'scripts/windows_sysu_ssh.sh',
    'verified_writers': 'docs/experiments/evidence/board/verified_output_writers.json',
}
""" 工作区为缺省配置的上级目录；两项证据路径均相对工作区解析。 """


def settings() -> dict:
    """合并内置默认值与本机配置；工作区允许用环境变量临时覆盖。"""
    data = dict(DEFAULTS)
    if CONFIG_FILE.is_file():
        data.update(json.loads(CONFIG_FILE.read_text(encoding='utf-8')))
    if os.environ.get('DEEPSINK_WORKSPACE'):
        data['workspace'] = os.environ['DEEPSINK_WORKSPACE']
    return data


def workspace() -> Path:
    """当前研究工作区根目录。"""
    return Path(settings()['workspace']).expanduser().resolve()


WORKSPACE = workspace()
""" 研究工作区根目录；计划相对链接、`/files/` 和计划快照按它解析。 """

DEFAULT_DB = LOCAL_DIR / 'db.sqlite3'
""" 唯一控制数据库的默认位置；CLI 和网页共用。 """

EXPORTS_DIR = LOCAL_DIR / 'exports'
""" 明细 CSV 与对比 Excel 的默认输出目录。 """

LOGS_DIR = LOCAL_DIR / 'logs'
""" 扫描采集包、回执等本机运行材料的根目录。 """

SERVER_CONFIG = LOCAL_DIR / 'servers.json'
""" 本机服务器连接配置；随仓只保留 `config/servers.example.json` 示例。 """

SETTINGS = settings()
SSH_WRAPPER = WORKSPACE / SETTINGS['ssh_wrapper']
""" Windows SSH 包装器入口；仍放在研究工作区 `scripts/` 下。 """

VERIFIED_WRITERS = WORKSPACE / SETTINGS['verified_writers']
""" 人工核对过的历史输出写入者证据，属于研究工作区的数据。 """

FRONTEND_DIST = PROGRAM_ROOT / 'frontend' / 'dist'
""" Vue 构建产物目录。 """
