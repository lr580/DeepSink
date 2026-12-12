"""历史来源采集、提取和导入；公开本机扫描与报告摘要接口。"""

from .report import ScanIssue, ScanRecord, ScanReport, ScanSource, record_notes, summarize_report


def scan(repo_root, server_id, *, include_config=False):
    """按需加载本机扫描器，保留既有 Python 调用入口。"""
    from .local import scan as scan_local
    return scan_local(repo_root, server_id, include_config=include_config)


def with_files(report):
    """按需附带扫描原件，供历史导入兼容旧采集包。"""
    from .local import with_files as attach_files
    return attach_files(report)
