"""扫描库和任务库共用的 SQLite 连接、建库检查与事务管理。"""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterable, Iterator, Optional


# 旧扫描库在 SQLite 文件头登记的类型标识；任务库用 1112490324，两者不可混用。
LEGACY_SCAN_APPLICATION_ID = 1112490322

def read_application_id(path: Path) -> Optional[int]:
    """以只读方式识别已有数据库；文件不存在时返回 None。"""
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as con:
        return con.execute('PRAGMA application_id').fetchone()[0]


@contextmanager
def connect(path: Path, *, application_id: int, schema: Iterable[str], write: bool = False) -> Iterator[sqlite3.Connection]:
    """只读查询已有库，或在同一写事务内建库、核对类型并提交调用方的改动。"""
    path = path.expanduser().absolute()
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        raise ValueError('数据库尚不存在：' + str(path))
    mode = 'rwc' if write else 'ro'
    con = sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON')
        if write:
            con.execute('BEGIN IMMEDIATE')
        app = con.execute('PRAGMA application_id').fetchone()[0]
        if write and not app:
            existing = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 1").fetchone()
            if existing:
                raise ValueError('目标文件是其他数据库，拒绝写入')
            for statement in schema:
                con.execute(statement)
            con.execute('PRAGMA application_id=%d' % application_id)
        elif app != application_id:
            raise ValueError('数据库类型不匹配')
        if write and con.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
            raise ValueError('数据库必须使用 DELETE 日志模式，请先关闭写入者并转换')
        yield con
        if write:
            con.commit()
    except Exception:
        if write:
            con.rollback()
        raise
    finally:
        con.close()
