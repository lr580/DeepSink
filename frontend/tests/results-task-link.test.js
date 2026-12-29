import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {rowTaskLinks} from '../src/rowTasks.js'

// 矩阵行的任务入口按来源去重；文献基准和缺任务编号的行都不跳转。
test('实验结果行来源去重出对应任务', () => {
  assert.deepEqual(rowTaskLinks({origin:'own',sources:{GLA:[{task_id:'t1',run_id:'r1',dataset:'GLA',seed:43},{task_id:'t1',run_id:'r2'}]}}),[{task_id:'t1',run_id:'r1',dataset:'GLA',condition:'',seed:43}])
  assert.deepEqual(rowTaskLinks({origin:'own',sources:{GLA:[{task_id:'t1',run_id:'r1'}],CA:[{task_id:'t2',run_id:'r2'}]}}),[{task_id:'t1',run_id:'r1',dataset:'',condition:'',seed:null},{task_id:'t2',run_id:'r2',dataset:'',condition:'',seed:null}])
  assert.deepEqual(rowTaskLinks({origin:'own',sources:{GLA:[{run_id:'r1'}]}}),[])
  assert.deepEqual(rowTaskLinks({origin:'baseline',sources:{GLA:[{task_id:'t1',run_id:'r1',origin:'baseline'}]}}),[])
  assert.deepEqual(rowTaskLinks(null),[])
})

test('结果矩阵 Model 单元格接上任务跳转与宽卡片候选弹窗', async () => {
  const source = await readFile(new URL('../src/Results.vue',import.meta.url),'utf8')
  // Model 单元格的跳转由共用矩阵组件渲染，任务候选弹窗仍留在结果页。
  const matrix = await readFile(new URL('../src/ComparisonMatrix.vue',import.meta.url),'utf8')
  assert.match(matrix,/l==='Model'&&row\.clickable/)
  assert.match(matrix,/\$emit\('model',row\)/)
  assert.match(source,/<Modal v-if="rowPicker"/)
  assert.match(source,/class="task-pick-list"/)
  assert.match(source,/watch\(\[\(\)=>props\.revision,\(\)=>props\.initialQuery\]/)
})

test('任务详情对比入口只显示前 3 项并给省略号，展开后可折叠', async () => {
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js'))return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const {default:TaskDetail} = await server.ssrLoadModule('/src/TaskDetail.vue')
    const task = {task_id:'t1',name:'sd_no_smoother_seed_42',runs:[],dataset:'SD',model:'STMetaRAFTFusionReliabilityV3',seed:42}
    const plans = ['计划一','计划二','计划三','计划四'].map((title,i)=>({plan_id:'p'+(i+1),title,task_ids:['t1'],include_in_comparison:true})).concat([{plan_id:'p5',title:'不统计计划',task_ids:['t1'],include_in_comparison:false}])
    const html = await renderToString(createSSRApp(TaskDetail,{task,plans,servers:[],live:{}}))
    assert.match(html,/detail-title detail-head/)
    assert.match(html,/查看对比 · 计划一/)
    assert.match(html,/查看对比 · 计划二/)
    assert.match(html,/查看对比 · 计划三/)
    assert.doesNotMatch(html,/查看对比 · 计划四/)
    assert.doesNotMatch(html,/查看对比 · 不统计计划/)
    assert.match(html,/>…<\/button>/)
    // 关联计划清单仍保留全部计划，只是不给出会报 400 的对比入口。
    assert.match(html,/不统计计划/)
    const source = await readFile(new URL('../src/TaskDetail.vue',import.meta.url),'utf8')
    assert.match(source,/comparable\.value\.slice\(0,3\)/)
    assert.match(source,/@click="expanded=true"/)
    assert.match(source,/@click="expanded=false"/)
  } finally {
    await server.close()
  }
})

test('成果视图页签的地址栏状态不会被回放成按计划看', async () => {
  const source = await readFile(new URL('../src/Results.vue',import.meta.url),'utf8')
  assert.match(source,/next\.mode==='views'\?'views':'plan'/)
  assert.match(source,/mode\.value==='views'\?\{mode:'views'\}/)
  assert.match(source,/<template v-if="mode==='views'"><ResultViews/)
  assert.match(source,/@click="mode='views'">成果视图<\/button>/)
})
