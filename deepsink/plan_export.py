"""把当前计划及关联任务的最新采样导出为只读 Markdown 视图。"""

import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit, urlunsplit

from . import plan_store
from .task_store import REPO, read_snapshot, select_tasks


def _link_target(raw, source_dir, output_dir):
    """把正文链接从首次录入目录转成导出文件目录下的相对位置。"""
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc or not parts.path:
        return raw
    source = (REPO / source_dir / unquote(parts.path)).resolve()
    if not source.is_relative_to(REPO.resolve()):
        return raw
    relative = Path(os.path.relpath(source, REPO / output_dir)).as_posix()
    return urlunsplit(('', '', relative, parts.query, parts.fragment))


def _rewrite_links(text, source_dir, output_dir):
    """重写行内链接，代码围栏中的示例保持原文。"""
    result = []
    fenced = False
    marker = None
    for line in text.splitlines():
        fence = re.match(r'^\s*(\x60{3,}|~{3,})', line)
        if fence:
            token = fence.group(1)
            if not fenced:
                fenced, marker = True, token[0]
            elif token[0] == marker:
                fenced, marker = False, None
            result.append(line)
            continue
        if fenced:
            result.append(line)
            continue
        rewritten = []
        cursor = 0
        while True:
            start = line.find('](', cursor)
            if start < 0:
                rewritten.append(line[cursor:])
                break
            rewritten.append(line[cursor:start + 2])
            target_start = start + 2
            angled = target_start < len(line) and line[target_start] == '<'
            if angled:
                target_start += 1
            end = target_start
            depth = 0
            while end < len(line):
                char = line[end]
                if char == '\\' and end + 1 < len(line):
                    end += 2
                    continue
                if not angled and char == '(':
                    depth += 1
                elif not angled and char == ')':
                    if depth == 0:
                        break
                    depth -= 1
                elif angled and char == '>':
                    break
                end += 1
            if end >= len(line):
                rewritten.append(line[target_start:])
                break
            raw = line[target_start:end]
            target = _link_target(raw, source_dir, output_dir)
            rewritten.append('<' + target + '>' if angled else target)
            if angled:
                end += 1
            rewritten.append(line[end:end + 1])
            cursor = end + 1
        result.append(''.join(rewritten))
    return '\n'.join(result).strip()


def _nested_headings(body):
    """把计划正文标题降到计划标题以下，代码围栏保持原样。"""
    result = []
    fenced = False
    marker = None
    for line in body.splitlines():
        fence = re.match(r'^\s*(\x60{3,}|~{3,})', line)
        if fence:
            token = fence.group(1)
            if not fenced:
                fenced, marker = True, token[0]
            elif token[0] == marker:
                fenced, marker = False, None
            result.append(line)
            continue
        heading = re.match(r'^(#{1,6})(\s+.*)$', line) if not fenced else None
        result.append('#' * min(6, len(heading.group(1)) + 2) + heading.group(2) if heading else line)
    return '\n'.join(result)


def _repo_relative_path(path):
    """相对路径一律相对于仓库根目录解释。"""
    result = Path(path)
    return result if result.is_absolute() else REPO / result


def render_plans(db, *, output='docs/RESEARCH_BOARD.md', sampled_at=None, connection=None):
    """从 SQLite 渲染所有计划和关联任务，不修改数据库。"""
    output_path = _repo_relative_path(output)
    if output_path.suffix.lower() != '.md' or output_path.resolve() == Path(db).resolve():
        raise ValueError('计划导出目标必须为仓库内的 .md 文件，且不能覆盖数据库')
    output_relative = output_path.resolve().relative_to(REPO.resolve()).as_posix()
    output_dir = PurePosixPath(output_relative).parent.as_posix()
    with read_snapshot(db, connection) as con:
        plans = plan_store.select_plans(db, connection=con)
        task_ids = sorted({task_id for plan in plans for task_id in plan['task_ids']})
        tasks = {task['task_id']: task for task in select_tasks(db, identities=task_ids, connection=con)} if task_ids else {}
        servers = {row['server_id']: dict(row) for row in con.execute('SELECT * FROM servers')}
    stamp = sampled_at or datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    db_path = Path(db).resolve()
    try:
        db_label = db_path.relative_to(REPO.resolve()).as_posix()
    except ValueError:
        db_label = db_path.as_posix()
    lines = [
        '# Research board',
        '',
        f'> 此页由 `{db_label}` 导出，仅供查看。请使用 `deepsink plan` 命令更新计划、正文或任务关联。',
        '',
        f'- 导出时间（北京时间）：{stamp}',
        f'- 进行中：{sum(plan["status"] == "active" for plan in plans)} 份',
        f'- 已完成：{sum(plan["status"] == "closed" for plan in plans)} 份',
        '',
        '## 计划目录',
        '',
    ]
    for plan in sorted(plans, key=lambda item: (item['status'] != 'active', item['started_at'] or '9999', item['title'])):
        lines.append(f'- [{plan["title"]}](#{plan["plan_id"]})，{plan["status"]}，开始于 {plan["started_at"] or "未记录"}，关联 {len(plan["task_ids"])} 项任务')
    for plan in plans:
        title = plan['title'].replace('\n', ' ').strip()
        lines.extend(('', f'<a id="{plan["plan_id"]}"></a>', f'## {title}', '', f'- 计划编号：{plan["plan_id"]}', f'- 状态：{plan["status"]}', f'- 开始时间：{plan["started_at"] or "未记录"}', f'- 最近编辑：{plan["updated_at"]}（UTC）'))
        if plan['source_path']:
            relative = Path(os.path.relpath(REPO / plan['source_path'], REPO / output_dir)).as_posix()
            lines.append(f'- 首次来源：[{plan["source_path"]}](<{relative}>)')
        body = _rewrite_links(plan['body'], str(PurePosixPath(plan['source_path']).parent) if plan['source_path'] else '.', output_dir)
        if body:
            lines.extend(('', _nested_headings(body)))
        lines.extend(('', '### 关联任务', ''))
        for task_id in plan['task_ids']:
            task = tasks.get(task_id)
            if task is None:
                lines.append(f'- {task_id}，任务记录当前不可用。')
                continue
            lines.append(f'- **{task["name"]}**，{task_id}，{task["server_id"]}，{task["dataset"] or "数据集未知"}，seed {task["seed"] if task["seed"] is not None else "未知"}，{task["status"]}。')
            if task['queue_position'] is not None:
                lines.append(f'  - 全局队列第 {task["queue_position"]} 位。')
            if not task['runs']:
                lines.append('  - 尚无可辨认的运行。')
            for run in task['runs']:
                server = servers.get(run['server_id'], {})
                metrics = (run.get('metrics') or {}).get('overall') or {}
                audit = (run.get('audit_meta') or {}).get('passed')
                audit_label = '通过' if audit is True else '未通过' if audit is False else '缺少审计'
                mae = f'{metrics["MAE"]:.6f}' if isinstance(metrics.get('MAE'), (int, float)) else '无'
                lines.append(f'  - 运行 {run["run_id"]}，{run["server_id"]}，{run["status"]}，轮次 {run["epoch"] if run["epoch"] is not None else "未知"}/{run["epoch_budget"] if run["epoch_budget"] is not None else "未知"}，MAE {mae}，审计{audit_label}，运行记录更新 {run["updated_at"]}（UTC），服务器扫描 {server.get("last_scan_finished_at") or "无"}（UTC）。')
                for field, label in (('log_path', '日志'), ('result_path', '指标'), ('audit_path', '审计')):
                    if run.get(field):
                        lines.append(f'    - {label}：{run[field]}（执行机原件）')
    return '\n'.join(lines).rstrip() + '\n'


def export_plans(db, output='docs/RESEARCH_BOARD.md', *, sampled_at=None):
    """原子更新 Markdown 视图；内容未变化时不改写文件。"""
    target = _repo_relative_path(output)
    with read_snapshot(db) as con:
        content = render_plans(db, output=target, sampled_at=sampled_at, connection=con).encode('utf-8')
        return write_plan_view(target, content)


def write_plan_view(target, content):
    """发布已渲染的 Markdown，供单独导出和整组刷新共用。"""
    if target.is_file() and target.read_bytes() == content:
        return {'output': str(target.resolve()), 'changed': False, 'bytes': len(content)}
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, target)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()
    return {'output': str(target.resolve()), 'changed': True, 'bytes': len(content)}
