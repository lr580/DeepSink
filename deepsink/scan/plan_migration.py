"""整理旧研究文档并按执行来源匹配现有任务，写入统一调用当前库接口。"""

import hashlib
import os
from dataclasses import asdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .. import plan_store
from ..models import Plan
from ..task_store import REPO, contained, select_tasks
from .research_docs import _links, read_research_index, read_research_status


def _same_source(data, info):
    """原件按字节核对，也兼容 Git 在跨系统检出时转换的换行。"""
    return hashlib.sha256(data).hexdigest() == info['sha256'] or bool(info.get('text_sha256') and hashlib.sha256(data.decode('utf-8-sig').replace('\r\n', '\n').encode('utf-8')).hexdigest() == info['text_sha256'])


def _read(root, name, sources):
    """读取冻结来源，原路径退役后从登记的归档位置读取。"""
    info = sources[name]
    path = contained(root, name)
    if (not path.is_file() or not _same_source(path.read_bytes(), info)) and info.get('archived_path'):
        path = contained(root, info['archived_path'])
    data = path.read_bytes()
    if not _same_source(data, info):
        raise ValueError('来源内容已变化，请重新核对映射：' + name)
    reader = read_research_index if name.endswith('RESEARCH_INDEX.md') else read_research_status
    return reader(path)


def _rewrite(text, origin, root, sources, base):
    """将各来源的链接改为计划来源目录下的定位，退役入口转到归档。"""
    source = root / origin
    for link in _links(text, 1, source):
        parts = urlsplit(link.target)
        if parts.scheme or parts.netloc:
            continue
        target = (source.parent / unquote(parts.path)).resolve() if parts.path else source
        if not target.is_relative_to(root):
            continue
        relative = target.relative_to(root).as_posix()
        relative = sources.get(relative, {}).get('archived_path', relative)
        resolved = Path(os.path.relpath(root / relative, base)).as_posix() + ('?' + parts.query if parts.query else '') + ('#' + parts.fragment if parts.fragment else '')
        text = text.replace('](' + link.target + ')', '](<' + resolved + '>)').replace('](<' + link.target + '>)', '](<' + resolved + '>)')
    return text


def _match(selector, tasks):
    """按服务器及唯一文件定位匹配，整批 manifest 可显式选择全部任务。"""
    if not selector.get('server_id') or not selector.get('path'):
        raise ValueError('任务定位必须包含 server_id 和 path')
    matched = []
    for task in tasks:
        locations = [task, *task['runs']]
        for location in locations:
            paths = [location.get(key) for key in ('source_path', 'config_path', 'output_dir', 'log_path', 'result_path', 'audit_path')]
            if location['server_id'] == selector['server_id'] and selector['path'] in paths and ('entry_key' not in selector or location.get('entry_key') == selector['entry_key']):
                matched.append(task['task_id'])
                break
    return sorted(set(matched))


def prepare_plans(db, mapping, *, root=REPO):
    """只读生成可审阅迁移包，保留来源、行范围、匹配结果及覆盖缺口。"""
    root = Path(root).resolve()
    sources = mapping['sources']
    documents = {name: _read(root, name, sources) for name in sources}
    tasks = select_tasks(db)
    package = {'sources': sources, 'plans': [], 'review': [], 'coverage': [dict(item) for item in mapping.get('navigation', [])]}
    seen = set()
    for spec in mapping['plans']:
        identity = spec['plan_id']
        if identity in seen:
            raise ValueError('迁移包有重复计划编号：' + identity)
        seen.add(identity)
        original = documents[spec['source_path']].original_body
        base = (root / spec['source_path']).parent
        body = '# ' + spec['title'] + '\n\n' + spec.get('note', '') + '\n\n'
        for fragment in spec['fragments']:
            name = fragment['path']
            lines = documents[name].original_body.splitlines(keepends=True)
            start, end = fragment.get('start', 1), fragment.get('end', len(lines))
            if not 1 <= start <= end <= len(lines):
                raise ValueError('文档行范围无效：' + name)
            text = ''.join(lines[start - 1:end])
            target = Path(os.path.relpath(root / sources[name].get('archived_path', name), base)).as_posix()
            body += '[来源原文](<' + target + '>)\n\n' + _rewrite(text, name, root, sources, base) + '\n\n'
            package['coverage'].append(dict(fragment, plan_id=identity))
        task_ids = set()
        for selector in spec.get('tasks', []):
            matches = _match(selector, tasks)
            if not matches or len(matches) > 1 and not selector.get('all'):
                package['review'].append({'plan_id': identity, 'selector': selector, 'candidates': matches, 'reason': '未匹配' if not matches else '匹配到多个任务'})
            else:
                task_ids.update(matches)
        plan = Plan(identity, spec['title'], original, body.strip() + '\n', spec['status'], spec['source_path'], spec.get('started_at'), include_in_comparison=spec.get('include_in_comparison', True))
        package['plans'].append({'plan': asdict(plan), 'task_ids': sorted(task_ids)})
    for name in mapping.get('entry_documents', []):
        document = documents[name]
        covered = set()
        for fragment in package['coverage']:
            if fragment['path'] == name:
                covered.update(range(fragment['start'], fragment['end'] + 1))
        for section in document.sections:
            for entry in section.entries:
                if not set(range(entry.line, entry.end_line + 1)) <= covered:
                    package['review'].append({'path': name, 'line': entry.line, 'reason': '入口条目缺少迁移去向'})
    return package


def import_plans(db, package):
    """一次事务应用核对后的迁移包，同一份包重试保留日常编辑。"""
    if package.get('review'):
        raise ValueError('迁移包仍有待核对项，请修正映射后重新预览')
    created = []
    existing = []
    with plan_store.connect(db, write=True) as con:
        for item in package['plans']:
            plan = Plan(**item['plan'])
            (created if plan_store.create_plan(con, plan, item['task_ids']) else existing).append(plan.plan_id)
    return {'created': created, 'existing': existing, 'plans': len(package['plans'])}
