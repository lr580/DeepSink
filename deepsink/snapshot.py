"""从默认看板库的同一份快照刷新计划页和五张明细 CSV。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from . import plan_export
from .export import export_tasks
from .plan_export import render_plans, write_plan_view
from .task_store import read_snapshot


def refresh_exports(db):
    """先生成全部内容，再逐文件原子替换本机导出；计划快照写回研究工作区。"""
    db = Path(db).resolve()
    markdown = plan_export.REPO / 'docs' / 'RESEARCH_BOARD.md'
    directory = db.parent / 'exports'
    # 在发布前保持同一读事务，避免较早的快照覆盖随后提交的数据。
    with read_snapshot(db) as con:
        content = render_plans(db, output=markdown, connection=con).encode('utf-8')
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=directory) as temporary:
            staging = Path(temporary) / 'csv'
            result = export_tasks(db, staging, 'csv', connection=con)
            for source in staging.iterdir():
                target = directory / source.name
                if not target.is_file() or source.read_bytes() != target.read_bytes():
                    os.replace(source, target)
            plan_view = write_plan_view(markdown, content)
    return {'markdown': plan_view, 'csv': {'output': str(directory), 'rows': result['rows']}}
