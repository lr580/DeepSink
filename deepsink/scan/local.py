"""读取本机已有实验文件，生成报告及可选原件附件。"""

import argparse
import base64
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .. import config
from ..models import FileLocation
from ..manifest import definition_digest
from .report import ScanIssue, ScanRecord, ScanReport, ScanSource


# 冻结源码、检索缓存和预检归档不是独立实验；也排除扫描器自己的输出，避免重复扫描增长。
EXCLUDED_DIRS = frozenset({
    '.git', '__pycache__', 'source', 'v3_source', 'gwnet_source',
    'rag_cache', 'triton', 'triton_cache', 'torchinductor', 'research_board', 'preflight_attempts',
})
MAX_TEXT_BYTES = 16 * 1024 * 1024
IDENTITY_FIELDS = {
    'dataset': ('dataset', 'dataset_name'), 'seed': ('seed',),
    'epochs': ('epochs', 'epoch_budget'), 'config': ('config',),
    'model': ('model',), 'name': ('name',),
}
PATH_FIELDS = (
    'checkpoint', 'checkpoint_root', 'latest_checkpoint', 'log', 'resume_log',
    'audit', 'resume_from', 'metrics_path', 'config_path',
)
# 只摘录与实验查询、恢复和工程分组有关的内容，不复制源码、文件哈希表或 diff。
DETAIL_FIELDS = frozenset(PATH_FIELDS) | {
    'cmd', 'command', 'gpu', 'gpu_candidates', 'after', 'training_parameters',
    'resume_epoch', 'run_tag', 'tag', 'scope', 'purpose', 'phase', 'state',
    'board_task_id',
    'conditions', 'order', 'phases', 'n_period', 'use_delta_smoother',
    'batch_size', 'precision', 'cuda_mode', 'target', 'started_at', 'updated_at',
    'time', 'pid', 'exit_code', 'epoch', 'job', 'condition', 'passed',
    'metrics', 'overall', 'train_epochs', 'val_epochs', 'test_count',
    'train_epoch_count', 'val_epoch_count', 'final_test_count',
    'best_val', 'best_val_checkpoint', 'checks', 'errors', 'failures', 'reason',
}
# 审计仅保留查询与准入核对需要的摘录，源码/数据哈希清单仍通过原文件读取。
AUDIT_FIELDS = {
    'audit_kind', 'audited_at', 'original_failure',
    'automatic_review', 'failed_stage', 'error', 'reason',
    'test_calls', 'validation_calls', 'best_val_load', 'loaded_best_val_evidence',
    'own_best_val_checkpoint', 'cache_unchanged', 'source_and_dataset_unchanged',
    'resumed', 'finished_at', 'device', 'torch', 'wall_seconds',
    'cache_fingerprint', 'cache_bytes', 'source_commit', 'metrics_sha256',
}


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _pointer(key: Any) -> str:
    return str(key).replace('~', '~0').replace('/', '~1')


def _scalar(text: str) -> Any:
    """保留不能安全解释的文本；不用 eval，也不导入配置模块。"""
    if text in ('True', 'False', 'None'):
        return {'True': True, 'False': False, 'None': None}[text]
    try:
        value = json.loads(text, parse_constant=lambda value: value)
        if isinstance(value, float) and not math.isfinite(value):
            return text
        return value
    except (ValueError, TypeError):
        if len(text) >= 2 and text[0] == text[-1] == "'":
            return text[1:-1]
        return text


def read_config(text: str) -> dict[str, Any]:
    """读取 EasyDict 的缩进文本为点分隔字段；Python 对象表示保留为字符串。"""
    result = {}
    stack = []
    for line in text.splitlines():
        match = re.match(r'^( *)([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$', line)
        if not match:
            continue
        indent, key, value = len(match[1]), match[2], match[3].strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        name = '.'.join([item[1] for item in stack] + [key])
        if value:
            # 张量的多行打印不是可还原配置值；保留原文件引用，不伪装成完整标量。
            if not value.startswith(('tensor(', '[tensor(')):
                result[name] = _scalar(value)
        else:
            stack.append((indent, key))
    return result


def metric_values(document):
    """保存汇总及预测步的标量指标，逐样本预测、标签和其他明细留在原件。"""
    if not isinstance(document, dict):
        return None
    groups = {}
    for scope, values in document.items():
        if not isinstance(values, dict):
            continue
        scores = {k: v for k, v in values.items() if type(v) in (int, float)}
        if scores:
            groups[scope] = scores
    if not groups:
        scores = {k: v for k, v in document.items() if type(v) in (int, float)}
        if scores:
            groups['overall'] = scores
    return groups or None


class Scanner:
    """扫描期间的文件缓存和关联索引；一个实例只处理一台服务器。"""

    def __init__(self, repo_root: Path, server_id: str, *, include_config: bool = False):
        self.root = repo_root.expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError('仓库路径不是目录')
        if not server_id or not re.fullmatch(r'[A-Za-z0-9_-]+', server_id):
            raise ValueError('server_id 只能包含字母、数字、下划线和连字符')
        if not (self.root / 'logs').is_dir() and not (self.root / 'checkpoints').is_dir():
            raise ValueError('仓库中没有 logs 或 checkpoints 目录，不能将错误路径视为空扫描')
        self.report = ScanReport(server_id, str(self.root), _now())
        self.include_config = include_config
        self.sources = {}
        self.payloads = {}
        self.directories = defaultdict(list)

    def location(self, path: str, entry: Optional[str] = None) -> FileLocation:
        return FileLocation(self.report.server_id, path, entry)

    def issue(self, path: str, code: str, message: str, entry: Optional[str] = None,
              severity: str = 'warning') -> None:
        self.report.issues.append(ScanIssue(self.location(path, entry), code, message, severity))

    def record(self, kind: str, path: str, entry: Optional[str] = None) -> ScanRecord:
        identity = json.dumps([self.report.server_id, str(self.root), path, entry], ensure_ascii=False)
        record = ScanRecord('scan-' + hashlib.sha256(identity.encode()).hexdigest()[:24], kind, self.location(path, entry))
        self.report.records.append(record)
        return record

    @staticmethod
    def kind(name: str) -> Optional[str]:
        if name == 'manifest.json':
            return 'manifest'
        if name == 'cfg.txt':
            return 'config'
        if name == 'test_metrics.json' or name.endswith('.test_metrics.json'):
            return 'metrics'
        if name == 'worker_state.json' or name.endswith('_worker_state.json'):
            return 'state'
        if name.endswith('.audit.json') or name == 'audit.json':
            return 'audit'
        if name.endswith('.log'):
            return 'log'
        if name.endswith('.jsonl'):
            return 'events'
        if name.endswith(('.pt', '.pth')):
            return 'weight'
        if name.endswith('.json'):
            return 'metadata'
        return None

    def discover(self) -> None:
        for base_name in ('logs', 'checkpoints'):
            base = self.root / base_name
            if not base.exists():
                self.issue(base_name, 'missing_root', '扫描根目录不存在，已保留其他目录的结果')
                continue
            if base.is_symlink():
                self.issue(base_name, 'symlink_root', '不遍历作为符号链接的扫描根目录', severity='error')
                continue
            def walk_error(error):
                filename = os.path.relpath(error.filename or str(base), str(self.root))
                self.issue(filename, 'read_error', str(error), severity='error')
            for directory, dirs, files in os.walk(base, followlinks=False, onerror=walk_error):
                dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS and not d.endswith('_source') and not (Path(directory) / d).is_symlink())
                for name in sorted(files):
                    kind = self.kind(name)
                    path = Path(directory) / name
                    if not kind or path.is_symlink():
                        continue
                    relative = path.relative_to(self.root).as_posix()
                    try:
                        stat = path.stat()
                        if not path.is_file():
                            continue
                    except OSError as exc:
                        self.issue(relative, 'read_error', str(exc), severity='error')
                        continue
                    source = ScanSource(self.location(relative), kind, stat.st_size, stat.st_mtime_ns)
                    self.sources[relative] = source
                    self.directories[path.parent.relative_to(self.root).as_posix()].append(source)
        self.report.sources = sorted(self.sources.values(), key=lambda source: source.location.path)

    def read(self, source: ScanSource) -> Optional[Any]:
        path = source.location.path
        if path in self.payloads:
            return self.payloads[path]
        self.payloads[path] = None
        try:
            with (self.root / path).open('rb') as stream:
                data = stream.read(MAX_TEXT_BYTES + 1)
            if len(data) > MAX_TEXT_BYTES:
                raise ValueError('文本超过 16 MiB，保留来源但跳过内容')
            stat = (self.root / path).stat()
            if (stat.st_size, stat.st_mtime_ns) != (source.size_bytes, source.mtime_ns):
                raise ValueError('扫描期间文件发生变化，请重新扫描')
            text = data.decode('utf-8-sig')
            source.sha256 = hashlib.sha256(data).hexdigest()
            if source.kind == 'config':
                value = read_config(text)
                if not value:
                    raise ValueError('未识别到缩进配置字段')
            else:
                def reject_constant(value):
                    raise ValueError('JSON 含非有限数值：' + value)
                value = json.loads(text, parse_constant=reject_constant)
                if not isinstance(value, dict):
                    raise ValueError('JSON 顶层必须为对象')
                # 1e999 等合法数字文本也可能溢出为无穷值。
                json.dumps(value, allow_nan=False)
            self.payloads[path] = value
            return value
        except (OSError, ValueError, UnicodeError, RecursionError) as exc:
            self.issue(path, 'read_error', str(exc), severity='error')
            return None

    def fields(self, record: ScanRecord, data: dict, prefix: str,
               overwrite: bool = True) -> None:
        for target, choices in IDENTITY_FIELDS.items():
            if not overwrite and target in record.values:
                continue
            for key in choices:
                if key in data:
                    record.values[target] = data[key]
                    record.field_sources[target] = self.location(record.location.path, prefix + '/' + _pointer(key))
                    break
        for key in sorted(DETAIL_FIELDS & data.keys()):
            if overwrite or key not in record.values:
                record.values[key] = data[key]
                record.field_sources[key] = self.location(record.location.path, prefix + '/' + _pointer(key))

    def manifests(self) -> None:
        for path, source in sorted(self.sources.items()):
            if source.kind != 'manifest':
                continue
            data = self.read(source)
            if data is None:
                continue
            if 'jobs' in data:
                jobs = data['jobs']
                if isinstance(jobs, list):
                    entries = [(str(i), row) for i, row in enumerate(jobs)]
                elif isinstance(jobs, dict):
                    entries = list(jobs.items())
                else:
                    entries = []
                    self.issue(path, 'unknown_format', 'jobs 必须是列表或对象', '#/jobs')
                if not entries:
                    record = self.record('unclassified', path)
                    self.fields(record, data, '#')
                for key, row in entries:
                    pointer = '#/jobs/' + _pointer(key)
                    if not isinstance(row, dict):
                        self.record('unclassified', path, pointer)
                        self.issue(path, 'unknown_format', '实验条目不是对象', pointer)
                        continue
                    record = self.record('job', path, pointer)
                    self.fields(record, data, '#')
                    if isinstance(data.get('setup'), dict):
                        self.fields(record, data['setup'], '#/setup')
                    self.fields(record, row, pointer)
                    if 'name' not in row and isinstance(jobs, dict):
                        record.values['name'] = str(key)
                        record.field_sources['name'] = self.location(path, pointer)
                    elif 'name' not in row:
                        record.values.pop('name', None)
                        record.field_sources.pop('name', None)
                    self.display_name(record)
                names = Counter(row.get('name') for _, row in entries if isinstance(row, dict) and isinstance(row.get('name'), str))
                for name, count in names.items():
                    if count > 1:
                        self.issue(path, 'duplicate_name', '名称 %s 重复 %d 次，按各自 JSON Pointer 区分' % (name, count))
            else:
                group = next((key for key in ('conditions', 'order', 'phases') if key in data), None)
                if group and isinstance(data[group], (list, dict)):
                    entries = self.conditions(data[group], '#/' + group, group == 'phases')
                    if not entries:
                        self.issue(path, 'unknown_format', '工程分组为空或无法解释', '#/' + group)
                        record = self.record('unclassified', path)
                        self.fields(record, data, '#')
                    for pointer, row, entry_name in entries:
                        record = self.record('condition', path, pointer)
                        self.fields(record, data, '#')
                        if isinstance(row, dict):
                            self.fields(record, row, pointer)
                            if 'name' not in row and entry_name is not None:
                                record.values['name'] = str(entry_name)
                                record.field_sources['name'] = self.location(path, pointer)
                            self.display_name(record)
                        else:
                            record.values['name'] = str(row)
                            record.field_sources['name'] = self.location(path, pointer)
                else:
                    kind = 'experiment' if any(key in data for key in ('config', 'dataset', 'checkpoint')) else 'unclassified'
                    record = self.record(kind, path)
                    self.fields(record, data, '#')
                    self.display_name(record)
                    if kind == 'unclassified':
                        self.issue(path, 'unknown_format', '保留清单来源，暂未识别成独立训练实验')

    @staticmethod
    def conditions(data: Any, prefix: str, phases: bool = False) -> list:
        result = []
        items = data.items() if isinstance(data, dict) else enumerate(data)
        for key, value in items:
            pointer = prefix + '/' + _pointer(key)
            if phases and isinstance(value, list):
                result.extend((pointer + '/' + str(i), row, None) for i, row in enumerate(value))
            elif isinstance(data, dict) and isinstance(value, dict):
                # 字典键是条件名，内容仍从原对象读取；不改写来源。
                result.append((pointer, value, key))
            else:
                result.append((pointer, value, None))
        return result

    @staticmethod
    def display_name(record: ScanRecord) -> None:
        if record.values.get('name'):
            return
        config = record.values.get('config')
        if config:
            name = str(config).split('.')[-1]
            if record.values.get('seed') is not None:
                name += '_seed_' + str(record.values['seed'])
        else:
            name = Path(record.location.path).parent.name
        record.values['name'] = name
        record.field_sources.pop('name', None)

    def outputs(self) -> None:
        mapping = {
            'dataset': ('DATASET.NAME', 'DATASET.PARAM.dataset_name'),
            'seed': ('ENV.SEED', 'SEED'), 'model': ('MODEL.NAME', 'MODEL.ARCH'),
            'epochs': ('TRAIN.NUM_EPOCHS',),
            'input_len': ('DATASET.PARAM.input_len',), 'output_len': ('DATASET.PARAM.output_len',),
        }
        for directory, sources in sorted(self.directories.items()):
            # 前缀指标副本和审计不另当成模型输出，保留为辅助来源。
            if not any(source.kind in ('config', 'weight') or Path(source.location.path).name == 'test_metrics.json' for source in sources):
                continue
            record = self.record('output', directory)
            for source in sources:
                record.artifacts.setdefault(source.kind, []).append(source.location)
                if source.kind == 'config':
                    values = self.read(source)
                    if values is None:
                        continue
                    if self.include_config:
                        record.values['config_values'] = values
                        record.field_sources['config_values'] = source.location
                    for target, choices in mapping.items():
                        for key in choices:
                            if key in values:
                                record.values[target] = values[key]
                                record.field_sources[target] = self.location(source.location.path, key)
                                break
                elif source.kind == 'metrics' and Path(source.location.path).name == 'test_metrics.json':
                    values = self.read(source)
                    if values is not None:
                        record.values['metrics'] = metric_values(values)
                        record.field_sources['metrics'] = source.location
            self.display_name(record)

    def auxiliary(self) -> None:
        for path, source in sorted(self.sources.items()):
            if source.kind not in ('state', 'audit'):
                continue
            data = self.read(source)
            if data is None:
                continue
            record = self.record(source.kind, path)
            self.fields(record, data, '#')
            if source.kind == 'audit':
                if data.get('audit_kind') == 'posthoc_read_only':
                    record.values['audited_metrics'] = metric_values(data.get('values'))
                    record.field_sources['audited_metrics'] = self.location(path, '#/values')
                for key in sorted(AUDIT_FIELDS & data.keys()):
                    record.values[key] = data[key]
                    record.field_sources[key] = self.location(path, '#/' + _pointer(key))

    def reference(self, value: str) -> Optional[str]:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.root / path
        # 不解析符号链接，避免把冻结源码中的链接当成独立文件。
        normalized = Path(os.path.abspath(str(path)))
        try:
            return normalized.relative_to(self.root).as_posix()
        except ValueError:
            return None

    def associate(self) -> None:
        outputs = [record for record in self.report.records if record.kind == 'output']
        entries = [record for record in self.report.records if record.kind in ('job', 'condition', 'experiment')]
        auxiliary = [record for record in self.report.records if record.kind in ('state', 'audit')]
        entry_counts = Counter(Path(record.location.path).parent for record in entries)
        references = defaultdict(list)
        for record in entries + auxiliary:
            for key in PATH_FIELDS:
                value = record.values.get(key)
                if not isinstance(value, str) or not value:
                    continue
                path = self.reference(value)
                if path is None:
                    self.issue(record.location.path, 'external_reference', '%s 指向本仓库以外，保留原值：%s' % (key, value), record.location.entry_key)
                    continue
                record.artifacts.setdefault(key, []).append(self.location(path))
                absolute = self.root / path
                if not absolute.exists():
                    self.issue(record.location.path, 'missing_reference', '%s 引用不存在：%s' % (key, path), record.location.entry_key)
                if key not in ('checkpoint', 'checkpoint_root', 'latest_checkpoint'):
                    continue
                target = Path(path).parent.as_posix() if key == 'latest_checkpoint' else path.rstrip('/')
                candidates = [output for output in outputs if output.location.path == target or output.location.path.startswith(target + '/')]
                compatible = []
                for output in candidates:
                    conflicts = [name for name in ('dataset', 'seed') if record.values.get(name) is not None and output.values.get(name) is not None and record.values[name] != output.values[name]]
                    if conflicts:
                        self.issue(record.location.path, 'conflicting_output', '引用的输出 %s 与清单的 %s 不一致' % (output.location.path, ','.join(conflicts)), record.location.entry_key)
                    else:
                        compatible.append(output)
                if len(compatible) == 1:
                    output = compatible[0]
                    links = record.related_records.setdefault('output', [])
                    if output.record_id not in links:
                        links.append(output.record_id)
                        references[output.record_id].append(record)
                elif len(compatible) > 1:
                    record.related_records['output_candidates'] = [item.record_id for item in compatible]
                    self.issue(record.location.path, 'ambiguous_output', '%s 下有 %d 个候选输出，不按修改时间选取' % (key, len(compatible)), record.location.entry_key)
        for record in entries:
            for item in auxiliary:
                if Path(item.location.path).parent != Path(record.location.path).parent:
                    continue
                name = record.values.get('name')
                if item.kind == 'state':
                    matches = bool(name and item.values.get('job') == name)
                    if not matches and 'job' not in item.values and Path(item.location.path).name == 'worker_state.json':
                        # 无任务名的单实验状态必须与唯一清单引用同一输出，并核对可取得的数据集和种子。
                        matches = entry_counts[Path(record.location.path).parent] == 1 and bool(set(record.related_records.get('output', [])) & set(item.related_records.get('output', []))) and all(record.values.get(key) is None or item.values.get(key) is None or record.values[key] == item.values[key] for key in ('dataset', 'seed'))
                else:
                    audit_paths = [loc.path for loc in record.artifacts.get('audit', [])]
                    matches = item.location.path in audit_paths or bool(name and Path(item.location.path).name == name + '.audit.json')
                if matches:
                    record.related_records.setdefault(item.kind, []).append(item.record_id)
            if record.values.get('resume_log') or record.values.get('latest_checkpoint') or record.values.get('resume_from'):
                # 必须有恢复证据和精确的原日志引用；配置相同或输出目录相同不足以合并。
                old_log = record.values.get('log')
                candidates = [other for other in entries if other is not record and old_log and not other.values.get('resume_log') and self.reference(str(other.values.get('log', ''))) == self.reference(str(old_log)) and all(other.values.get(key) == record.values.get(key) for key in ('config', 'seed'))]
                if len(candidates) == 1:
                    record.related_records['resume_of'] = [candidates[0].record_id]
                else:
                    self.issue(record.location.path, 'unresolved_resume', '有恢复证据，但原始条目未能唯一对应，保留待关联', record.location.entry_key)
        for output_id, records in references.items():
            jobs = [record for record in records if record.kind in ('job', 'condition', 'experiment')]
            if len(jobs) > 1:
                output = next(item for item in outputs if item.record_id == output_id)
                self.issue(output.location.path, 'shared_output', '%d 个清单条目引用同一输出，保留各条目，不自动合并任务' % len(jobs))

    def task_metadata(self):
        """普通报告携带归属判据、计划配置位置和审计引用的指标，无需传输原件。"""
        for record in self.report.records:
            if record.kind == 'audit':
                metric = record.values.get('metrics')
                source = self.sources.get(self.reference(metric)) if isinstance(metric, str) else None
                if source and source.kind == 'metrics':
                    record.artifacts['metrics'] = [source.location]
                    record.values['result_metrics'] = metric_values(self.read(source))
                continue
            if record.kind not in ('job', 'condition', 'experiment'):
                continue
            manifest = self.payloads[record.location.path]
            record.values['definition_digest'] = definition_digest(manifest, record.location.entry_key)
            if manifest.get('resumed_from_checkpoints') is True:
                record.values['resumed_from_checkpoints'] = True
            config = record.values.get('config')
            if not isinstance(config, str) or not re.fullmatch(r'[\w.]+', config):
                continue
            setup = manifest.get('setup')
            runtime = setup.get('runtime_root') if isinstance(setup, dict) else None
            runtime = runtime or manifest.get('runtime_root')
            directory = self.root / runtime if isinstance(runtime, str) else self.root
            original = (directory / (config.removesuffix('.py').replace('.', '/') + '.py')).resolve()
            if not original.is_relative_to(self.root) or not original.is_file():
                continue
            path = original.relative_to(self.root).as_posix()
            if path not in self.sources:
                stat = original.stat()
                if stat.st_size > MAX_TEXT_BYTES:
                    continue
                digest = hashlib.sha256(original.read_bytes()).hexdigest()
                source = ScanSource(self.location(path), 'config', stat.st_size, stat.st_mtime_ns, digest)
                self.sources[path] = source
                self.report.sources.append(source)
            record.artifacts['plan_config'] = [self.sources[path].location]

    def finish(self) -> ScanReport:
        self.discover()
        self.manifests()
        self.outputs()
        self.auxiliary()
        self.associate()
        self.task_metadata()
        self.report.records.sort(key=lambda record: (record.location.path, record.location.entry_key or '', record.kind))
        self.report.issues.sort(key=lambda issue: (issue.location.path, issue.location.entry_key or '', issue.code, issue.message))
        self.report.finished_at = _now()
        return self.report


def with_files(report: ScanReport) -> dict:
    """随报告带回已核对的轻量原件，便于在另一台机器上登记任务。"""
    root = Path(report.repo_root)
    files = {}
    for source in report.sources:
        if source.kind not in ('config', 'metrics', 'audit', 'manifest') or not source.sha256:
            continue
        path = source.location.path
        original = root / path
        if not original.resolve().is_relative_to(root):
            raise ValueError('原件越出仓库：' + path)
        data = original.read_bytes()
        if hashlib.sha256(data).hexdigest() != source.sha256:
            raise ValueError('扫描后原件发生变化，请重扫：' + path)
        files[path] = base64.b64encode(data).decode('ascii')
    return {'report': asdict(report), 'files': files}


def scan(repo_root: Path, server_id: str, *, include_config: bool = False) -> ScanReport:
    """返回本地扫描报告；仅显式请求时附带全部配置摘录，不修改原文件或运行状态。"""
    return Scanner(repo_root, server_id, include_config=include_config).finish()


def add_local_arguments(parser: argparse.ArgumentParser) -> None:
    """供独立扫描入口和看板入口共用本机扫描参数。"""
    parser.add_argument('--server-id', required=True, help='报告中的执行机标签，不触发远程连接')
    parser.add_argument('--repo-root', type=Path, default=config.WORKSPACE, help='实际扫描的本机仓库根目录')
    parser.add_argument('--output', help='新报告路径；- 只输出 JSON；默认保存至本机数据目录的 logs/research_board/scans/')
    parser.add_argument('--include-config', action='store_true', help='在扫描报告中附带完整配置摘录')
    parser.add_argument('--with-files', action='store_true', help='附带配置、指标、审计和清单原件')


def run_local(args) -> int:
    """执行本机扫描并保存报告；退出码 1 表示报告含读取错误。"""
    report = scan(args.repo_root, args.server_id, include_config=args.include_config)
    summary = report.summary
    payload = json.dumps(with_files(report) if args.with_files else asdict(report), ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output == '-':
        sys.stdout.write(payload)
    else:
        timestamp = datetime.now().astimezone().strftime('%Y%m%dT%H%M%S%f%z')
        output = Path(args.output).expanduser() if args.output else Path(report.repo_root) / 'logs/research_board/scans' / (args.server_id + '-' + timestamp + '.json')
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('x', encoding='utf-8') as stream:
            stream.write(payload)
        print('报告：' + str(output.resolve()))
        print('执行机：%s；仓库：%s；采样：%s' % (report.server_id, report.repo_root, report.finished_at))
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
        print('记录数量不等于独立任务数；状态文件未经实时进程核验。')
    return 1 if summary['errors'] else 0
