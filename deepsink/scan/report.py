"""扫描报告的数据结构、校验、摘要和安全 JSON 读取。"""

import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Optional

from ..models import FileLocation


PRIMARY_KINDS = ('job', 'condition', 'experiment', 'output', 'unclassified')
SOURCE_KINDS = {'manifest', 'config', 'metrics', 'state', 'audit', 'log', 'events', 'weight', 'metadata'}
RECORD_KINDS = set(PRIMARY_KINDS) | {'state', 'audit'}


@dataclass
class ScanSource:
    """发现的一个原文件；权重和日志仅记录位置及文件属性。"""

    location: FileLocation
    """ 原文件位置；文件内条目在 ScanRecord 中另行定位。 """

    kind: str
    """ 文件类别：manifest、config、metrics、state、audit、log、events、weight 或 metadata。 """

    size_bytes: int
    """ 扫描时文件大小，单位字节；不表示已经读取全部内容。 """

    mtime_ns: int
    """ 扫描时修改时间，Unix 纳秒；不能用来推断运行身份或完成状态。 """

    sha256: Optional[str] = None
    """ 已读取的小型文本文件的内容摘要；未读取文件内容时为 None。 """


@dataclass
class ScanIssue:
    """扫描中需保留的读取错误、信息冲突或关联歧义。"""

    location: FileLocation
    """ 出现问题的原文件、目录或文件内条目。 """

    code: str
    """ 可统计的问题代号，例如 read_error、ambiguous_output、missing_reference。 """

    message: str
    """ 中文解释；原文件缺字段不是扫描异常，不补造默认值。 """

    severity: str = "warning"
    """ warning 表示仍可读取部分信息；error 表示对应内容未能完整读取。 """


@dataclass
class ScanRecord:
    """一个清单条目、输出目录或辅助记录；尚未登记为 Task/RunRef。"""

    record_id: str
    """ 由服务器、仓库及条目位置计算的扫描关联编号；不是稳定的 task_id。 """

    kind: str
    """ job、condition、experiment、unclassified、output、state 或 audit。 """

    location: FileLocation
    """ 该条记录的原始位置；无名称的清单条目仍可用 JSON Pointer 精确定位。 """

    values: dict[str, Any] = field(default_factory=dict)
    """ 查询摘录，如 name/dataset/seed/config、metrics；config_values 仅按需附带，缺项省略或保留原 null。 """

    field_sources: dict[str, FileLocation] = field(default_factory=dict)
    """ 提取字段到原始文件字段的映射；生成的展示名没有原始字段，不写入此映射。 """

    artifacts: dict[str, list[FileLocation]] = field(default_factory=dict)
    """ 日志、配置、权重等位置，按用途分组；引用缺失时仍保留位置并报告问题。 """

    related_records: dict[str, list[str]] = field(default_factory=dict)
    """ output、state、audit、resume_of 等关系，值引用同份报告中的 record_id；不自动合并任务。 """

    @property
    def notes(self) -> list[str]:
        """根据记录类别及来源生成展示提示，不重复写入扫描报告。"""
        return record_notes(asdict(self))


@dataclass
class ScanReport:
    """一台服务器的一次只读扫描；不包含队列控制数据。"""

    server_id: str
    """ 执行扫描的服务器代号；只标识本地仓库，不触发远程连接。 """

    repo_root: str
    """ 本次实际扫描的仓库绝对路径。 """

    started_at: str
    """ 扫描开始时间，带时区的 ISO 8601 字符串。 """

    finished_at: str = ""
    """ 扫描结束时间；扫描期间各文件并非同一瞬间的快照。 """

    sources: list[ScanSource] = field(default_factory=list)
    """ 已发现文件；未被实验条目关联的日志等也保留。 """

    records: list[ScanRecord] = field(default_factory=list)
    """ 提取记录；数量不能直接解释为独立任务数量。 """

    issues: list[ScanIssue] = field(default_factory=list)
    """ 逐项问题；一项失败不删除其他有效记录。 """

    @property
    def summary(self) -> dict[str, Any]:
        """按当前报告内容计算类别、缺项及问题计数，不另存一份可过期的摘要。"""
        return summarize_report(asdict(self))


def record_notes(record: dict) -> list[str]:
    """按已有字段生成名称、分组和采样边界提示。"""
    notes = []
    kind = record['kind']
    if record['values'].get('name') and 'name' not in record['field_sources']:
        notes.append('name 为生成的展示名，不是原文件字段，也不是任务唯一编号')
    pointer = record['location'].get('entry_key') or ''
    parts = pointer.split('/')
    if kind == 'condition' and len(parts) == 4 and parts[:2] == ['#', 'phases']:
        group = parts[2].replace('~1', '/').replace('~0', '~')
        notes.append('属于 phases 分组 %s；保留同组并发关系，不独立调度' % group)
    if kind == 'unclassified':
        notes.append('尚未识别成独立训练实验，保留原始来源')
    if kind == 'state':
        notes.append('phase/state/pid 是文件中记录的值，本扫描没有核验进程存活')
    if kind == 'audit':
        notes.append('保留审计摘录；本扫描不重新执行审计，也不据此自动认定任务完成')
    return notes


def summarize_report(report: dict) -> dict[str, Any]:
    """从完整报告计算摘要；记录筛选应在调用后进行，避免改变整次扫描的统计。"""
    sources, records, issues = report['sources'], report['records'], report['issues']
    primary = [row for row in records if row['kind'] in ('job', 'condition', 'experiment', 'output')]
    linked_paths = {row['location']['path'] for row in records}
    for row in records:
        linked_paths.update(location['path'] for locations in row['artifacts'].values() for location in locations)
    return {
        'sources': dict(sorted(Counter(row['kind'] for row in sources).items())),
        'records': dict(sorted(Counter(row['kind'] for row in records).items())),
        'issues': dict(sorted(Counter(row['code'] for row in issues).items())),
        'errors': sum(row['severity'] == 'error' for row in issues),
        'missing_seed': sum(row['values'].get('seed') is None for row in primary),
        'generated_names': sum('name' not in row['field_sources'] for row in primary),
        'unassociated_sources': sum(row['location']['path'] not in linked_paths for row in sources),
    }


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _timestamp(value: Any) -> int:
    if not isinstance(value, str):
        raise ValueError('扫描时间必须为带时区的 ISO 8601 字符串')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('扫描时间格式错误：' + value) from exc
    if parsed.utcoffset() is None:
        raise ValueError('扫描时间缺少时区：' + value)
    delta = parsed.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def _report_path_type(root: str):
    """按报告仓库根目录选择路径格式，不依赖导入机器的操作系统。"""
    return PureWindowsPath if PureWindowsPath(root).is_absolute() else PurePosixPath


def _location(value: Any, server: str, root: str) -> None:
    if not isinstance(value, dict) or value.get('server_id') != server:
        raise ValueError('记录位置与报告服务器或仓库不一致')
    if set(value) - {'server_id', 'path', 'entry_key'}:
        raise ValueError('文件位置仅支持 server_id、path 和 entry_key')
    path = value.get('path')
    if not isinstance(path, str) or not path:
        raise ValueError('来源路径必须是仓库内相对路径')
    relative = _report_path_type(root)(path)
    if relative.anchor or '..' in relative.parts:
        raise ValueError('来源路径必须是仓库内相对路径')
    if value.get('entry_key') is not None and not isinstance(value['entry_key'], str):
        raise ValueError('entry_key 必须为字符串或 null')


def validate_report(report: dict) -> tuple[str, int, int]:
    """校验整份报告后返回内容摘要、结束时间及读取错误数；不访问原始实验文件。"""
    if not isinstance(report, dict):
        raise ValueError('扫描报告必须为对象')
    allowed = {'server_id', 'repo_root', 'started_at', 'finished_at', 'sources', 'records', 'issues'}
    if set(report) - allowed:
        raise ValueError('扫描报告包含不支持的字段')
    server, root = report.get('server_id'), report.get('repo_root')
    if not isinstance(server, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', server):
        raise ValueError('server_id 无效')
    if not isinstance(root, str) or not _report_path_type(root)(root).is_absolute():
        raise ValueError('repo_root 必须为绝对路径')
    finish = _timestamp(report.get('finished_at'))
    if _timestamp(report.get('started_at')) > finish:
        raise ValueError('扫描结束时间早于开始时间')
    for key in ('sources', 'records', 'issues'):
        if not isinstance(report.get(key), list):
            raise ValueError(key + ' 必须是数组')
    paths, ids = set(), set()
    for source in report['sources']:
        _location(source.get('location'), server, root)
        path = source['location']['path']
        if path in paths or source.get('kind') not in SOURCE_KINDS:
            raise ValueError('来源路径重复或类别未知：' + path)
        paths.add(path)
        for key in ('size_bytes', 'mtime_ns'):
            if type(source.get(key)) is not int or source[key] < 0:
                raise ValueError('来源文件属性必须为非负整数：' + key)
    for row in report['records']:
        _location(row.get('location'), server, root)
        identity = row.get('record_id')
        if not isinstance(identity, str) or not identity or identity in ids or row.get('kind') not in RECORD_KINDS:
            raise ValueError('扫描记录编号重复、缺失或类别未知')
        ids.add(identity)
        for key in ('values', 'field_sources', 'artifacts', 'related_records'):
            if not isinstance(row.get(key), dict):
                raise ValueError('记录字段必须为对象：' + key)
        if 'notes' in row:
            raise ValueError('notes 由查询生成，不写入扫描报告')
        for location in row['field_sources'].values():
            _location(location, server, root)
        for locations in row['artifacts'].values():
            if not isinstance(locations, list):
                raise ValueError('artifacts 的值必须为位置数组')
            for location in locations:
                _location(location, server, root)
    for row in report['records']:
        for related in row['related_records'].values():
            if not isinstance(related, list) or any(not isinstance(item, str) or item not in ids for item in related):
                raise ValueError('关联记录不在同一份报告中')
    errors = 0
    for issue in report['issues']:
        _location(issue.get('location'), server, root)
        if issue.get('severity') not in ('warning', 'error') or not isinstance(issue.get('message'), str) or not isinstance(issue.get('code'), str):
            raise ValueError('问题记录的类别、级别或说明无效')
        errors += issue['severity'] == 'error'
    return hashlib.sha256(_json(report).encode()).hexdigest(), finish, errors


def load_report(path: Path) -> dict:
    """读取扫描报告 JSON；拒绝非有限数值和重复键，避免导入时静默丢失字段。"""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('JSON 键重复：' + key)
            result[key] = value
        return result
    def constant(value):
        raise ValueError('JSON 含非有限数值：' + value)
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=pairs, parse_constant=constant)
