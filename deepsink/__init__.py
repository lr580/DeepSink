"""DeepSink 的 Python 包。

当前包括本机扫描、双服原件采集、任务归并、运行登记、查询、导出与本机 controller。
包导入不触发扫描或连接。命令行入口为 `deepsink`（也可 `python -m deepsink`），
扫描子命令为 `deepsink scan local|remote`，网页入口为 `deepsink web`。
本机 controller 管理双服单次 worker，执行端不维护 DeepSink 数据库。
"""

from . import config

DEFAULT_DB = config.DEFAULT_DB
""" 唯一控制数据库的默认路径；本机数据目录下的 db.sqlite3。 """
