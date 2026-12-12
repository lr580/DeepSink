"""旧扫描库的读写、迁移输入及兼容导出。"""

import copy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from ..db import LEGACY_SCAN_APPLICATION_ID, connect as connect_database
from .report import PRIMARY_KINDS, RECORD_KINDS, _json, _timestamp, load_report, record_notes, summarize_report, validate_report

APPLICATION_ID = LEGACY_SCAN_APPLICATION_ID
SCHEMA = (
    '''CREATE TABLE servers (
        server_id TEXT PRIMARY KEY, repo_root TEXT NOT NULL
    )''',
    '''CREATE TABLE reports (
        report_id TEXT PRIMARY KEY, server_id TEXT NOT NULL REFERENCES servers(server_id),
        started_at TEXT NOT NULL, finished_at TEXT NOT NULL, finished_us INTEGER NOT NULL,
        error_count INTEGER NOT NULL, imported_at TEXT NOT NULL, metadata_json TEXT NOT NULL
    )''',
    '''CREATE TABLE latest_reports (
        server_id TEXT PRIMARY KEY REFERENCES servers(server_id),
        report_id TEXT NOT NULL REFERENCES reports(report_id),
        UNIQUE (report_id)
    )''',
    '''CREATE TABLE sources (
        report_id TEXT NOT NULL REFERENCES reports(report_id), path TEXT NOT NULL,
        kind TEXT NOT NULL, payload_json TEXT NOT NULL, PRIMARY KEY (report_id, path)
    )''',
    '''CREATE TABLE records (
        report_id TEXT NOT NULL REFERENCES reports(report_id), record_id TEXT NOT NULL,
        kind TEXT NOT NULL, name TEXT, dataset TEXT, seed INTEGER, model TEXT,
        config TEXT, payload_json TEXT NOT NULL, PRIMARY KEY (report_id, record_id)
    )''',
    '''CREATE INDEX records_filter ON records (report_id, kind, dataset, seed)''',
    '''CREATE TABLE issues (
        report_id TEXT NOT NULL REFERENCES reports(report_id), position INTEGER NOT NULL,
        code TEXT NOT NULL, payload_json TEXT NOT NULL, PRIMARY KEY (report_id, position)
    )''',
)


def _connection(path: Path, write: bool = False):
    """用扫描库自己的类型标识和表定义打开连接。"""
    return connect_database(path, application_id=APPLICATION_ID, schema=SCHEMA, write=write)


def import_reports(path: Path, reports: Iterable[dict]) -> list[dict]:
    """一次事务导入整批报告；保留历史，只有较新的完整报告更新查询入口。"""
    prepared = []
    for original in reports:
        validate_report(original)
        report = copy.deepcopy(original)
        for row in report['records']:
            # 配置全文仍在原 cfg.txt，数据库只留位置和常用筛选值。
            row['values'].pop('config_values', None)
            row['field_sources'].pop('config_values', None)
        prepared.append((report, *validate_report(report)))
    if not prepared:
        raise ValueError('至少指定一份扫描报告')
    results = []
    with _connection(path, write=True) as connection:
        for report, digest, finished_us, errors in prepared:
            server = connection.execute('SELECT repo_root FROM servers WHERE server_id=?', (report['server_id'],)).fetchone()
            if server is not None and server[0] != report['repo_root']:
                raise ValueError('server_id 已登记到其他仓库：' + report['server_id'])
            connection.execute('INSERT OR IGNORE INTO servers VALUES (?,?)', (report['server_id'], report['repo_root']))
            exists = connection.execute('SELECT 1 FROM reports WHERE report_id=?', (digest,)).fetchone()
            if not exists:
                metadata = {key: value for key, value in report.items() if key not in ('sources', 'records', 'issues', 'repo_root')}
                connection.execute('INSERT INTO reports VALUES (?,?,?,?,?,?,?,?)', (
                    digest, report['server_id'], report['started_at'], report['finished_at'],
                    finished_us, errors, datetime.now(timezone.utc).isoformat(), _json(metadata)))
                connection.executemany('INSERT INTO sources VALUES (?,?,?,?)', (
                    (digest, row['location']['path'], row['kind'], _json(row))
                    for row in report['sources']))
                connection.executemany('INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?)', (
                    (digest, row['record_id'], row['kind'], _text(row['values'].get('name')), _text(row['values'].get('dataset')), _integer(row['values'].get('seed')), _text(row['values'].get('model')), _text(row['values'].get('config')), _json(row))
                    for row in report['records']))
                connection.executemany('INSERT INTO issues VALUES (?,?,?,?)', (
                    (digest, i, row['code'], _json(row))
                    for i, row in enumerate(report['issues'])))
            current = connection.execute('''SELECT r.report_id,r.finished_us FROM latest_reports h
                JOIN reports r ON r.report_id=h.report_id WHERE h.server_id=?''', (report['server_id'],)).fetchone()
            promoted = not errors and (current is None or finished_us > current['finished_us'])
            if promoted:
                connection.execute('INSERT OR REPLACE INTO latest_reports VALUES (?,?)', (report['server_id'], digest))
            active = promoted or (current is not None and current['report_id'] == digest)
            results.append({'report_id': digest, 'server_id': report['server_id'], 'records': len(report['records']), 'already_imported': bool(exists), 'active': active, 'errors': errors})
    return results


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _integer(value: Any) -> Optional[int]:
    # bool 是 int 的子类，但不是合法随机种子。
    return value if type(value) is int and -(2**63) <= value < 2**63 else None


def _reports_table(connection) -> str:
    """按服务器编号关联根目录，不在报告中重复存储。"""
    if any(r[1] == 'repo_root' for r in connection.execute('PRAGMA table_info(reports)')):
        return 'reports r'
    return '''(SELECT p.*,s.repo_root FROM reports p
               JOIN servers s ON s.server_id=p.server_id) r'''


def list_reports(path: Path) -> list[dict]:
    """列出历史扫描，active 标记该服务器仓库目前用于查询的完整报告。"""
    with _connection(path) as connection:
        rows = connection.execute('''SELECT r.*, h.report_id IS NOT NULL AS active FROM ''' +
            _reports_table(connection) + '''
            LEFT JOIN latest_reports h ON h.report_id=r.report_id ORDER BY r.server_id,r.repo_root,r.finished_us DESC''')
        return [{'report_id': row['report_id'], 'server_id': row['server_id'], 'repo_root': row['repo_root'],
                 'finished_at': row['finished_at'], 'errors': row['error_count'], 'active': bool(row['active']),
                 'summary': _report_summary(_read_report(connection, row))} for row in rows]


def _read_report(connection, row) -> dict:
    """在当前事务内读取完整报告，关联服务器根目录，不把展示结果写回数据库。"""
    report = json.loads(row['metadata_json'])
    report['repo_root'] = row['repo_root']
    for key, order in (('sources', 'rowid'), ('records', 'rowid'), ('issues', 'position')):
        report[key] = [json.loads(item[0]) for item in connection.execute(
            'SELECT payload_json FROM ' + key + ' WHERE report_id=? ORDER BY ' + order, (row['report_id'],))]
    return report


def _report_summary(report: dict) -> dict:
    """从未筛选的完整报告计算摘要。"""
    return summarize_report(report)


def export_report(path: Path, report_id: str) -> dict:
    """还原库内扫描摘录；不含导入时已剔除的 config_values。"""
    with _connection(path) as connection:
        row = connection.execute('SELECT r.* FROM ' + _reports_table(connection) + ' WHERE r.report_id=?', (report_id,)).fetchone()
        if row is None:
            raise ValueError('扫描报告不存在：' + report_id)
        return _read_report(connection, row)


def export_snapshot(path: Path, servers=(), datasets=(), seeds=(), kinds=(), report_ids=()) -> list[dict]:
    """在同一个只读事务中读取导出所需摘录；默认取各服最近完整报告的所有类别。

    report_ids 显式选择历史报告，可包含读取失败的报告；服务器筛选作用于报告，
    其余筛选只作用于记录。来源与问题保留所选报告全文，不根据记录猜测归属。
    """
    with _connection(path) as connection:
        connection.execute('BEGIN')
        sql = '''SELECT r.*, h.report_id IS NOT NULL AS active FROM ''' + _reports_table(connection) + '''
            LEFT JOIN latest_reports h ON h.report_id=r.report_id WHERE 1=1'''
        parameters = []
        if report_ids:
            known = {row[0] for row in connection.execute('SELECT report_id FROM reports')}
            missing = set(report_ids) - known
            if missing:
                raise ValueError('扫描报告不存在：' + ', '.join(sorted(missing)))
            sql += ' AND r.report_id IN (' + ','.join('?' for _ in report_ids) + ')'
            parameters.extend(report_ids)
        else:
            sql += ' AND h.report_id IS NOT NULL'
        if servers:
            sql += ' AND r.server_id IN (' + ','.join('?' for _ in servers) + ')'
            parameters.extend(servers)
        sql += ' ORDER BY r.server_id,r.repo_root,r.finished_us,r.report_id'
        result = []
        for row in connection.execute(sql, parameters).fetchall():
            report = _read_report(connection, row)
            report['summary'] = _report_summary(report)
            report.update(report_id=row['report_id'], active=bool(row['active']), imported_at=row['imported_at'])
            report['records'] = [record for record in report['records'] if (not datasets or _text(record['values'].get('dataset')) in datasets) and (not seeds or _integer(record['values'].get('seed')) in seeds) and (not kinds or record['kind'] in kinds)]
            report['records'].sort(key=lambda record: (_text(record['values'].get('name')) or '', record['record_id']))
            result.append(report)
        return result


def list_records(path: Path, servers=(), datasets=(), seeds=(), kinds=()) -> list[dict]:
    """从最近完整报告筛选记录；同字段多值为或，不同字段为且；缺项不匹配条件。"""
    sql = '''SELECT r.payload_json,p.report_id,p.finished_at FROM records r
        JOIN latest_reports h ON h.report_id=r.report_id JOIN reports p ON p.report_id=r.report_id WHERE 1=1'''
    parameters = []
    for column, values in (('p.server_id', servers), ('r.dataset', datasets), ('r.seed', seeds), ('r.kind', kinds or PRIMARY_KINDS)):
        if values:
            sql += ' AND ' + column + ' IN (' + ','.join('?' for _ in values) + ')'
            parameters.extend(values)
    sql += ' ORDER BY p.server_id,r.name,r.record_id'
    with _connection(path) as connection:
        result = []
        for row in connection.execute(sql, parameters):
            record = json.loads(row['payload_json'])
            record['notes'] = record_notes(record)
            result.append({'report_id': row['report_id'], 'sampled_at': row['finished_at'], 'record': record})
        return result


def show_records(path: Path, identities: Iterable[str]) -> list[dict]:
    """逐项查询完整扫描记录；缺失和不唯一均返回明确错误，不阻断其他编号。"""
    all_records = list_records(path, kinds=tuple(RECORD_KINDS))
    by_id = {}
    for row in all_records:
        by_id.setdefault(row['record']['record_id'], []).append(row)
    result = []
    for identity in identities:
        rows = by_id.get(identity, [])
        if len(rows) == 1:
            result.append(rows[0])
        else:
            result.append({'record_id': identity, 'error': '记录不存在于最近完整报告' if not rows else '编号不唯一，请检查来源'})
    return result


def migration_inputs(db):
    """只读提取旧库当前快照，归一化五表旧库中重复保存的根目录与展示字段。"""
    reports = []
    for row in list_reports(db):
        if not row['active']:
            continue
        report = export_report(db, row['report_id'])
        for key in ('summary', 'scanner_version', 'code_sha256'):
            report.pop(key, None)
        for item in report['sources'] + report['records'] + report['issues']:
            item.pop('notes', None)
            locations = [item['location'], *item.get('field_sources', {}).values()]
            for group in item.get('artifacts', {}).values():
                locations.extend(group)
            for loc in locations:
                if loc.pop('repo_root', report['repo_root']) != report['repo_root']:
                    raise ValueError('历史来源与报告根目录不一致')
        reports.append(report)
    return reports


IDENTITY_COLUMNS = ('report_id', 'record_id', 'server', 'sampled_at',
                    'kind', 'name', 'dataset', 'seed', 'model', 'path', 'entry_key')
HEADERS = {
    'records': IDENTITY_COLUMNS + ('epochs', 'config', 'phase', 'state', 'passed_reported', 'values_json', 'field_sources_json', 'artifacts_json', 'related_records_json', 'notes_json'),
    'metrics': IDENTITY_COLUMNS + ('scope', 'horizon', 'mae', 'rmse', 'mape_ratio', 'mape_pct', 'metrics_json'),
    'reports': ('report_id', 'server', 'started_at', 'sampled_at', 'active',
                'imported_at', 'errors', 'selected_records',
                'summary_json', 'exported_at', 'filters_json'),
    'issues': ('report_id', 'server', 'sampled_at', 'position', 'path',
               'entry_key', 'severity', 'code', 'message'),
    'sources': ('report_id', 'server', 'sampled_at', 'path', 'entry_key',
                'kind', 'size_bytes', 'mtime_ns', 'sha256'),
    'servers': ('server_id', 'repo_root'),
}


def build_tables(snapshot: list[dict], filters: dict) -> dict[str, list[dict]]:
    """展开已选记录；仅 output 的指标对象进入指标表，其他字段原样留在 JSON 列。"""
    from ..export import _number
    tables = {name: [] for name in HEADERS}
    exported_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    servers = {}
    for report in snapshot:
        server_id, repo_root = report['server_id'], report['repo_root']
        if server_id in servers and servers[server_id] != repo_root:
            raise ValueError('同一 server_id 对应多个仓库，不能导出为两列服务器表：' + server_id)
        servers[server_id] = repo_root
        common = {'report_id': report['report_id'], 'server': report['server_id'],
                  'sampled_at': report['finished_at']}
        tables['reports'].append(dict(
            common, started_at=report['started_at'], active=report['active'],
            imported_at=report['imported_at'], errors=report['summary']['errors'],
            selected_records=len(report['records']), summary_json=_json(report['summary']),
            exported_at=exported_at, filters_json=_json(filters)))
        for record in report['records']:
            values, location = record['values'], record['location']
            identity = dict(common, record_id=record['record_id'], kind=record['kind'], path=location['path'], entry_key=location.get('entry_key'))
            identity.update({key: values.get(key) for key in ('name', 'dataset', 'seed', 'model')})
            row = dict(identity, passed_reported=values.get('passed'))
            row.update({key: values.get(key) for key in ('epochs', 'config', 'phase', 'state')})
            row.update({key + '_json': _json(record[key]) for key in (
                'values', 'field_sources', 'artifacts', 'related_records')})
            row['notes_json'] = _json(record_notes(record))
            tables['records'].append(row)
            metrics = values.get('metrics')
            if record['kind'] != 'output' or not isinstance(metrics, dict):
                continue
            for scope, metric in sorted(metrics.items()):
                if not isinstance(metric, dict):
                    continue
                match = re.fullmatch(r'horizon_(\d+)', scope)
                mape = _number(metric.get('MAPE'))
                tables['metrics'].append(dict(
                    identity, scope=scope, horizon=int(match[1]) if match else None,
                    mae=_number(metric.get('MAE')), rmse=_number(metric.get('RMSE')),
                    mape_ratio=mape, mape_pct=_number(mape * 100) if mape is not None else None,
                    metrics_json=_json(metric)))
        for position, issue in enumerate(report['issues']):
            tables['issues'].append(dict(
                common, position=position, path=issue['location']['path'],
                entry_key=issue['location'].get('entry_key'), severity=issue['severity'],
                code=issue['code'], message=issue['message']))
        for source in report['sources']:
            tables['sources'].append(dict(
                common, path=source['location']['path'], entry_key=source['location'].get('entry_key'),
                kind=source['kind'], size_bytes=source['size_bytes'], mtime_ns=source['mtime_ns'],
                sha256=source.get('sha256')))
    tables['servers'] = [{'server_id': server, 'repo_root': root} for server, root in sorted(servers.items())]
    return tables


def export_database(db: Path, output: Path, format=None, *, servers=(), datasets=(),
                    seeds=(), kinds=(), report_ids=()) -> dict:
    """导出到新的 xlsx 文件或 CSV 目录；默认由 .xlsx / .csv 后缀推断格式。"""
    from ..export import _write_csv, _write_xlsx
    db, output = Path(db).expanduser(), Path(output).expanduser()
    if format is None:
        suffix = output.suffix.lower()
        if suffix not in ('.xlsx', '.csv'):
            raise ValueError('请使用 .xlsx 或 .csv 输出路径，或显式指定 --format csv 和输出目录')
        format = 'xlsx' if suffix == '.xlsx' else 'csv'
    if format not in ('xlsx', 'csv'):
        raise ValueError('仅支持 xlsx 或 csv 格式')
    if output.exists() or output.is_symlink():
        raise ValueError('导出路径已存在，拒绝覆盖：' + str(output))
    filters = dict(servers=list(servers), datasets=list(datasets), seeds=list(seeds),
                   kinds=list(kinds), report_ids=list(report_ids))
    snapshot = export_snapshot(db, **filters)
    tables = build_tables(snapshot, filters)
    output.parent.mkdir(parents=True, exist_ok=True)
    if format == 'csv':
        _write_csv(output, tables, HEADERS)
    else:
        _write_xlsx(output, tables, HEADERS)
    return {'output': str(output.resolve()), 'format': format,
            'rows': {name: len(rows) for name, rows in tables.items()}}
