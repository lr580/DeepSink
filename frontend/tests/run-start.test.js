import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {runStart} from '../src/shared.js'

const run = (overrides = {}) => ({run_id:'run-1',status:'completed',audit_meta:{passed:true,finished_at:'2026-12-11T16:43:00+08:00'},epoch:200,epoch_budget:200,...overrides})
const plan = {plan_id:'p',title:'计划',status:'active',started_at:'2026-12-10',task_ids:['t'],body:'',original_body:'',include_in_comparison:true}
const task = {task_id:'t',name:'任务',dataset:'SD',model:'Example',seed:42,status:'completed',runs:[run({started_at:'2026-12-11T05:57:28.610586+00:00'})]}

test('运行开始时间按北京时间展示，无时区标记时原样标注时区未知', () => {
  assert.equal(runStart('2026-12-11T05:57:28.610586+00:00'), '2026/12/11 13:57:28')
  assert.equal(runStart('2026-12-11T13:57:28+0800'), '2026/12/11 13:57:28')
  assert.equal(runStart('2026-12-11 13:57:28'), '2026-12-11 13:57:28（时区未知）')
  assert.equal(runStart(null), '')
})

test('计划详情优先显示库内开始时间，缺失时显示缺失', async () => {
  // 仅替换依赖浏览器的悬浮提示，使用真实组件验证页面显示。
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const {default:PlanDetail} = await server.ssrLoadModule('/src/PlanDetail.vue')
    const page = await renderToString(createSSRApp(PlanDetail,{plan,tasks:[task],servers:[]}))
    assert.match(page,/开始 2026\/12\/11 13:57:28/)
    const missing = {...task,runs:[run({started_at:null})]}
    const blank = await renderToString(createSSRApp(PlanDetail,{plan,tasks:[missing],servers:[]}))
    assert.match(blank,/开始时间缺失/)
  } finally {
    await server.close()
  }
})
