"""核对成果视图的建表、字段校验、取数引用、版本控制与看板数据附带。"""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from deepsink.models import ResultView
from deepsink.result_view_store import SCHEMA, create_result_view, edit_result_view, save_result_view, select_result_views
from deepsink.task_store import connect, insert_row
from deepsink.web.service import board_data, export_download

CUSTOM_QUERY = {'mode': 'custom', 'runs': 'run-a,run-b', 'base': 'run-a', 'horizon': 'all', 'digits': '2', 'custom_view': 'value'}


class ResultViewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'db.sqlite3'
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO servers VALUES ('new','/repo',NULL)")
            insert_row(con, 'tasks', {'task_id': 't1', 'origin_id': 't1', 'server_id': 'new', 'source_path': 'logs/t1', 'name': 't1', 'updated_at': '2026-12-08T14:00:00+00:00'})
            for run_id in ('run-a', 'run-b'):
                insert_row(con, 'runs', {'run_id': run_id, 'origin_id': run_id, 'task_id': 't1', 'server_id': 'new', 'source_path': 'logs/t1/' + run_id, 'run_tag': None, 'status': 'audit_passed', 'updated_at': '2026-12-08T14:00:00+00:00', 'metrics': json.dumps({'overall': {'MAE': 18.2, 'MAPE': 12.1, 'RMSE': 30.8}})})

    def create(self, view_id='fig3-sd', **kwargs):
        fields = dict(title='SD 消融', draft_ref='5.3 节图 3', query=dict(CUSTOM_QUERY), provenance={'script': 'latex/figures/fig3/plot_fig3.py'})
        fields.update(kwargs)
        with connect(self.db, write=True) as con:
            return create_result_view(con, ResultView(view_id=view_id, **fields))

    def test_create_list_and_board_views(self):
        self.create()
        views = select_result_views(self.db)
        self.assertEqual(len(views), 1)
        view = views[0]
        self.assertEqual((view['view_id'], view['draft_ref'], view['source_kind']), ('fig3-sd', '5.3 节图 3', 'board'))
        self.assertEqual((view['query'], view['provenance']['script']), (CUSTOM_QUERY, 'latex/figures/fig3/plot_fig3.py'))
        self.assertEqual(view['run_ids'], ['run-a', 'run-b'])
        self.assertTrue(view['created_at'] and view['updated_at'])
        board = board_data(self.db)
        self.assertEqual(len(board['result_views']), 1)
        self.assertEqual(board['result_views'][0]['missing_runs'], [])
        with connect(self.db, write=True) as con:
            con.execute("INSERT INTO result_views(view_id,title,draft_ref,source_kind,query,presentation,provenance,note,created_at,updated_at) VALUES ('stale','旧视图','','board','{\"mode\":\"custom\",\"runs\":\"run-gone\"}','{}','{}','','x','y')")
        self.assertEqual(next(v for v in board_data(self.db)['result_views'] if v['view_id'] == 'stale')['missing_runs'], ['run-gone'])

    def test_page_query_extras_are_saved_and_replayed(self):
        """自选运行页保存时带上的搜索词、差值对比开关、服务器口径与实验模型/数据集筛选原样入库，缺这些键的旧口径仍可保存。"""
        query = dict(CUSTOM_QUERY, rt='V3 SD', baseline='1', cemodels='V3', cdsets='SD,GBA', smerge='0', icond='1', std='1', server='old')
        self.create('custom-filters', query=query)
        stored = next(item for item in select_result_views(self.db) if item['view_id'] == 'custom-filters')
        self.assertEqual(stored['query'], query)
        legacy = dict(CUSTOM_QUERY)
        self.create('custom-legacy', draft_ref='', query=legacy)
        replayed = next(item for item in select_result_views(self.db) if item['view_id'] == 'custom-legacy')
        self.assertEqual(replayed['query'], legacy)

    def test_query_and_field_validation(self):
        cases = (
            ({'view_id': 'bad id'}, 'view_id 只能包含'),
            ({'title': ''}, 'title 必须为非空字符串'),
            ({'source_kind': 'paper'}, 'source_kind 必须为 board 或 script'),
            ({'query': {'mode': 'custom', 'unknown': '1'}}, 'query 不支持这些字段'),
            ({'query': {'mode': 'unknown'}}, 'query.mode 不是已知查看方式'),
            ({'query': {'digits': '3'}}, 'query.digits 仅支持 0 或 2'),
            ({'query': {'custom_view': 'both'}}, 'query.custom_view 仅支持 delta 或 value'),
            ({'query': {'baseline': '2'}}, 'query.baseline 仅支持 0 或 1'),
            ({'query': {'std': '2'}}, 'query.std 仅支持 0 或 1'),
            ({'query': {'smerge': 'yes'}}, 'query.smerge 仅支持 0 或 1'),
            ({'query': {'icond': 'all'}}, 'query.icond 仅支持 0 或 1'),
            ({'query': {'mode': 'custom'}}, '自选运行视图需要选择运行'),
            ({'query': {'mode': 'custom', 'runs': 'run-missing'}}, '视图引用的运行已不在任务库'),
            ({'query': {'mode': 'custom', 'runs': 'run-a', 'base': 'run-b'}}, '视图指定的基准不在所选运行中'),
            ({'query': {'mode': 'custom', 'runs': {'a': 1}}}, 'query.runs 必须是标量'),
            ({'presentation': {'unknown': 1}}, 'presentation 不支持这些字段'),
            ({'provenance': {'script': '../outside.py'}}, '文件路径必须位于仓库内'),
            ({'provenance': {'saved_runs': [{'run_id': 'run-a', 'extra': 1}]}}, 'provenance.saved_runs 每项只允许'),
            ({'provenance': {'script': 'latex/figures/fig3/plot_fig3.py', 'saved_runs': [{'run_id': 'run-a', 'seed': 43, 'server_id': 'new', 'status': 'audit_passed'}]}}, None),
        )
        for fields, message in cases:
            with self.subTest(fields=fields):
                options = dict(fields)
                view_id = options.pop('view_id', 'candidate')
                if message is None:
                    self.create('ok-' + str(abs(hash(str(fields)))), **options)
                    continue
                with self.assertRaisesRegex(ValueError, message):
                    self.create(view_id, **options)
        self.assertEqual(select_result_views(self.db)[0]['provenance']['saved_runs'][0]['seed'], 43)

    def test_draft_ref_unique_and_view_id_unique(self):
        self.create()
        with self.assertRaises(sqlite3.IntegrityError):
            self.create('another')
        with self.assertRaisesRegex(ValueError, '视图编号已存在'):
            self.create('fig3-sd', draft_ref='')
        self.create('no-ref', draft_ref='')
        self.create('second-no-ref', draft_ref='')
        self.assertEqual(len(select_result_views(self.db)), 3)

    def test_update_delete_and_version_lock(self):
        self.create()
        before = select_result_views(self.db)[0]
        save_result_view(self.db, 'update', {'view_id': 'fig3-sd', 'updated_at': before['updated_at'], 'title': 'SD 消融复核'})
        updated = select_result_views(self.db)[0]
        self.assertEqual(updated['title'], 'SD 消融复核')
        self.assertEqual(updated['query'], CUSTOM_QUERY)
        self.assertNotEqual(updated['updated_at'], before['updated_at'])
        with self.assertRaisesRegex(ValueError, '视图已变更或删除'):
            save_result_view(self.db, 'update', {'view_id': 'fig3-sd', 'updated_at': before['updated_at'], 'title': '旧版本'})
        with self.assertRaisesRegex(ValueError, '只可编辑'):
            with connect(self.db, write=True) as con:
                edit_result_view(con, 'fig3-sd', {'unknown_field': 1})
        with self.assertRaisesRegex(ValueError, '未知成果视图操作'):
            save_result_view(self.db, 'rename', {'view_id': 'fig3-sd', 'updated_at': updated['updated_at']})
        save_result_view(self.db, 'delete', {'view_id': 'fig3-sd', 'updated_at': updated['updated_at']})
        self.assertEqual(select_result_views(self.db), [])

    def test_reference_summary_and_drift(self):
        self.create(provenance={'saved_runs': [{'run_id': 'run-a'}]})
        entry = select_result_views(self.db)[0]['provenance']['saved_runs'][0]
        self.assertEqual((entry['server_id'], entry['saved_status'], entry['status']), ('new', 'audit_passed', 'audit_passed'))
        self.assertEqual(len(entry['metrics_sha256']), 64)
        self.assertEqual(board_data(self.db)['result_views'][0]['changed_runs'], [])
        with connect(self.db, write=True) as con:
            con.execute("UPDATE runs SET status='metrics_available',metrics=? WHERE run_id='run-a'", (json.dumps({'overall': {'MAE': 17.9, 'MAPE': 12.1, 'RMSE': 30.8}}),))
        changed = board_data(self.db)['result_views'][0]['changed_runs']
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]['run_id'], 'run-a')
        self.assertIn('状态由 audit_passed 变为 metrics_available', changed[0]['reason'])
        self.assertIn('指标已更新', changed[0]['reason'])
        with self.assertRaisesRegex(ValueError, '引用运行已不在任务库'):
            self.create('bad-reference', provenance={'saved_runs': [{'run_id': 'run-gone'}]})

    def test_export_download_tags_view(self):
        self.create()
        params = {'mode': ['custom'], 'format': ['json'], 'runs': ['run-a']}
        name, media, data = export_download(self.db, params)
        self.assertEqual((name, media), ('custom-1-runs-overall-matrix-value.json', 'application/json; charset=utf-8'))
        self.assertEqual(json.loads(data)['mode'], 'custom')
        tagged, _, _ = export_download(self.db, dict(params, view_id=['fig3-sd']))
        self.assertEqual(tagged, 'view-fig3-sd-custom-1-runs-overall-matrix-value.json')
        with self.assertRaisesRegex(ValueError, '成果视图不存在'):
            export_download(self.db, dict(params, view_id=['missing']))

    def test_schema_idempotent_and_empty_legacy_view(self):
        self.create()
        for _ in range(3):
            with connect(self.db, write=True):
                pass
        self.assertEqual(len(select_result_views(self.db)), 1)
        self.assertEqual(len([s for s in SCHEMA if s.startswith('CREATE')]), 2)
        with closing(sqlite3.connect(self.db)) as con:
            con.execute('DROP TABLE result_views')
        self.assertEqual(select_result_views(self.db), [])
        with connect(self.db, write=True):
            pass
        self.assertEqual(select_result_views(self.db), [])


if __name__ == '__main__':
    unittest.main()
