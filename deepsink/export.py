"""只读导出当前任务库，Excel 与 CSV 共用列定义和数值规则。"""

import csv
import json
import math
import re
import shutil
from pathlib import Path

from .models import BoardStatus


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _number(value):
    return value if type(value) is int or (type(value) is float and math.isfinite(value)) else None


def _cell(value):
    return _json(value) if isinstance(value, (dict, list)) else value


def _csv_cell(value):
    value = _cell(value)
    # 防止电子表格把来源文本当成公式；数值本身（包括负数）不加前缀。
    if isinstance(value, str) and (value.startswith(('\t', '\r', '\n')) or value.lstrip().startswith(('=', '+', '-', '@'))):
        return "'" + value
    return value


def _write_csv(output: Path, tables: dict, definitions) -> None:
    output.mkdir()
    try:
        for name, headers in definitions.items():
            with (output / (name + '.csv')).open('x', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(headers)
                writer.writerows([_csv_cell(row.get(key)) for key in headers] for row in tables[name])
    except BaseException:
        shutil.rmtree(output)
        raise


def _write_xlsx(output: Path, tables: dict, definitions) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    except ImportError as exc:
        raise ValueError('Excel 导出需要 openpyxl；请在当前环境安装 openpyxl，或使用 --format csv') from exc

    workbook = Workbook()
    workbook.remove(workbook.active)
    try:
        for name, headers in definitions.items():
            if len(tables[name]) + 1 > 1048576:
                raise ValueError(name + ' 超出 Excel 行数上限，请使用 --format csv')
            # 审计 JSON 可能超过单元格限制；保留首列并追加续列，不丢弃或截断摘录。
            columns = [(key, 0) for key in headers]
            for key in headers:
                longest = max((len(value) for row in tables[name] if isinstance(value := _cell(row.get(key)), str)), default=0)
                columns.extend((key, part) for part in range(1, (longest + 32766) // 32767))
            if len(columns) > 16384:
                raise ValueError(name + ' 超出 Excel 列数上限，请使用 --format csv')
            excel_headers = [key if part == 0 else key + '_part_' + str(part + 1) for key, part in columns]
            sheet = workbook.create_sheet(name)
            sheet.append(excel_headers)
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            for row_index, row in enumerate(tables[name], 2):
                cells = []
                for key, part in columns:
                    value = _cell(row.get(key))
                    # Excel 只保留十五位有效数字，纳秒时间戳及大整数用文本保全。
                    if type(value) is int and abs(value) >= 10**15:
                        value = str(value)
                    if isinstance(value, str):
                        if ILLEGAL_CHARACTERS_RE.search(value):
                            raise ValueError('%s.%s 含 Excel 无法保存的控制字符，请使用 --format csv' % (name, key))
                        value = value[part * 32767:(part + 1) * 32767] or None
                    elif part:
                        value = None
                    cells.append(value)
                sheet.append(cells)
                for column_index, value in enumerate(cells, 1):
                    if isinstance(value, str):
                        # 显式文本类型，包含等号的原始命令和名称也不会成为公式。
                        sheet.cell(row_index, column_index).data_type = 's'
            sheet.freeze_panes = 'A2'
            sheet.auto_filter.ref = sheet.dimensions
            for index, (key, part) in enumerate(columns, 1):
                sheet.column_dimensions[get_column_letter(index)].width = 48 if part or key.endswith('_json') or key in ('path', 'repo_root') else 22
        stream = output.open('xb')
        try:
            with stream:
                workbook.save(stream)
        except BaseException:
            output.unlink()
            raise
    finally:
        workbook.close()


TASK_HEADERS = {
    'tasks': ('task_id', 'name', 'dataset', 'model', 'seed', 'condition', 'note', 'status', 'updated_at',
              'server_id', 'source_path', 'entry_key', 'config_path', 'queue_order'),
    'runs': ('task_id', 'run_id', 'resumed_from', 'server_id', 'run_tag', 'status', 'source_phase', 'epoch', 'started_at', 'finished_at', 'updated_at',
             'source_path', 'entry_key', 'output_dir', 'log_path', 'config_path', 'result_path', 'audit_path',
             'epoch_budget', 'input_len', 'output_len', 'audit_meta'),
    'metrics': ('task_id', 'run_id', 'server_id', 'name', 'dataset', 'model', 'seed', 'scope',
                'horizon', 'mae', 'rmse', 'mape_ratio', 'mape_pct'),
    'plans': ('plan_id', 'title', 'status', 'started_at', 'include_in_comparison', 'source_path', 'original_body', 'body', 'updated_at'),
    'plan_tasks': ('plan_id', 'task_id'),
}


def export_tasks(db, output, fmt=None, *, root=None, servers=(), datasets=(), seeds=(), models=(), connection=None):
    """任务一行，运行逐次列出，从 SQLite 展开已登记的各预测步指标。"""
    from .plan_store import select_plans
    from .task_store import REPO, select_tasks
    suffix = output.suffix.lower()
    fmt = fmt or ('xlsx' if suffix == '.xlsx' else 'csv' if suffix == '.csv' else None)
    if fmt not in ('csv', 'xlsx') or output.exists() or output.is_symlink():
        raise ValueError('请指定新的 .xlsx 路径、新的 .csv 目录，或显式指定 --format csv')
    tasks = select_tasks(db, servers, datasets, seeds, models, root=REPO if root is None else root, connection=connection)
    plans = select_plans(db, connection=connection)
    task_ids = {task['task_id'] for task in tasks}
    if servers or datasets or seeds or models:
        plans = [plan for plan in plans if task_ids.intersection(plan['task_ids'])]
    tables = {'tasks': tasks, 'runs': [], 'metrics': [], 'plans': plans, 'plan_tasks': [dict(plan_id=plan['plan_id'], task_id=task_id) for plan in plans for task_id in plan['task_ids'] if task_id in task_ids]}
    for task in tasks:
        task['status'] = BoardStatus(task['status']).value
        for run in task['runs']:
            run['status'] = BoardStatus(run['status']).value
            if servers and run['server_id'] not in servers:
                continue
            tables['runs'].append(run)
            for scope, group in (run.get('metrics') or {}).items():
                if not isinstance(group, dict):
                    continue
                match = re.fullmatch(r'horizon_(\d+)', scope)
                mape = _number(group.get('MAPE'))
                tables['metrics'].append(dict(task_id=task['task_id'], run_id=run['run_id'],
                    server_id=run['server_id'], name=task['name'], dataset=task['dataset'], model=task['model'],
                    seed=task['seed'], scope=scope, horizon=int(match[1]) if match else None,
                    mae=_number(group.get('MAE')), rmse=_number(group.get('RMSE')), mape_ratio=mape,
                    mape_pct=_number(mape * 100) if mape is not None else None))
    output.parent.mkdir(parents=True, exist_ok=True)
    writer = _write_csv if fmt == 'csv' else _write_xlsx
    writer(output, tables, TASK_HEADERS)
    return {'output': str(output.resolve()), 'rows': {k: len(v) for k, v in tables.items()}}
