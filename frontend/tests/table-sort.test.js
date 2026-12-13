import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {clockTime,durationText,runEnd} from '../src/shared.js'
import {nextSort,noSort,readSort,sortParams,sortRows} from '../src/sort.js'

const rows = [{id:'run-3',mae:2},{id:'run-1',mae:null},{id:'run-2',mae:1}]
const accessors = {mae:row => row.mae}

test('排序空值恒沉底，升降序都不把它翻到最前', () => {
  // 空值在两个方向上都在末尾，只有有值的行随方向换序。
  assert.deepEqual(sortRows(rows,{key:'mae',dir:1},accessors,row => row.id).map(row => row.id),['run-2','run-3','run-1'])
  assert.deepEqual(sortRows(rows,{key:'mae',dir:-1},accessors,row => row.id).map(row => row.id),['run-3','run-2','run-1'])
})

test('未排序列保持原有顺序，同值按次关键字定序', () => {
  assert.deepEqual(sortRows(rows,noSort,accessors,row => row.id).map(row => row.id),['run-3','run-1','run-2'])
  const tied = [{id:'run-3',mae:1},{id:'run-1',mae:1},{id:'run-2',mae:1}]
  assert.deepEqual(sortRows(tied,{key:'mae',dir:-1},accessors,row => row.id).map(row => row.id),['run-1','run-2','run-3'])
})

test('排序列与方向在 URL 参数之间往返，无效列回落默认顺序', () => {
  assert.deepEqual(readSort({sort:'mae',dir:'desc'},['mae']),{key:'mae',dir:-1})
  assert.deepEqual(readSort({sort:'mae'},['mae']),{key:'mae',dir:1})
  assert.deepEqual(readSort({sort:'missing',dir:'desc'},['mae']),{key:'',dir:1})
  assert.deepEqual(readSort(undefined,['mae']),{key:'',dir:1})
  assert.deepEqual(sortParams({key:'start',dir:1}),{sort:'start',dir:'asc'})
  assert.deepEqual(sortParams(noSort),{})
  // 点同一列在升降序间切换，点其他列从升序开始。
  assert.deepEqual(nextSort(noSort,'mae'),{key:'mae',dir:1})
  assert.deepEqual(nextSort({key:'mae',dir:1},'mae'),{key:'mae',dir:-1})
  assert.deepEqual(nextSort({key:'mae',dir:-1},'start'),{key:'start',dir:1})
})

test('时间列按 mm/dd hh:mm:ss 显示，耗时按天或时分秒紧凑写法', () => {
  assert.equal(clockTime('2026-12-11T05:57:28.610586+00:00'),'12/11 13:57:28')
  assert.equal(clockTime('2026-12-11T13:57:28+0800'),'12/11 13:57:28')
  // 缺时区标记的原样截断，不做平移。
  assert.equal(clockTime('2026-12-11 13:57:28'),'12/11 13:57:28')
  assert.equal(clockTime(null),'')
  assert.equal(durationText('2026-12-11T05:57:28+00:00','2026-12-11T08:10:00+00:00'),'2 时 12 分')
  assert.equal(durationText('2026-12-10T05:00:00+00:00','2026-12-12T07:00:00+00:00'),'2 天 2 时')
  assert.equal(durationText('2026-12-11T05:57:28+00:00',null),'')
  // 只有已停下的运行才有结束时间，训练中的运行不拿最近变化时间凑结束。
  assert.equal(runEnd({status:'training_started',updated_at:'2026-12-11T08:00:00Z'}),'')
  assert.equal(runEnd({status:'completed',updated_at:'2026-12-11T08:00:00Z'}),'2026-12-11T08:00:00Z')
})

test('实验任务表读出 URL 排序，并在当前列表头显示方向', async () => {
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const early = {task_id:'task-early',name:'较早任务',model:'RAFT',dataset:'GLA',seed:42,status:'active',condition:'x',runs:[],updated_at:'2026-12-01T02:00:00Z'}
    const late = {task_id:'task-late',name:'较晚任务',model:'RAFT',dataset:'GLA',seed:42,status:'active',condition:'x',runs:[],updated_at:'2026-12-02T02:00:00Z'}
    const board = {plans:[{plan_id:'plan-a',title:'计划甲',status:'active',task_ids:['task-late'],include_in_comparison:true}],tasks:[early,late],queue:[],servers:[]}
    const {default:Tasks} = await server.ssrLoadModule('/src/Tasks.vue')
    const html = await renderToString(createSSRApp(Tasks,{board,initialQuery:{sort:'updated',dir:'desc'}}))
    // 降序时较晚的任务在前，当前排序列带方向箭头，其余表头不显示箭头。
    assert.ok(html.indexOf('较晚任务') < html.indexOf('较早任务'))
    assert.match(html,/class="sort on"[^>]*>更新时间/)
    assert.equal((html.match(/class="sort"/g) || []).length, 7)
  } finally {
    await server.close()
  }
})
