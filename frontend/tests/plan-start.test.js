import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {planStart} from '../src/shared.js'

const baseline = {task_id:'base',runs:[{status:'audit_passed'}]}
const queued = {task_id:'new',queue_position:0,runs:[]}
const pending = {plan_id:'pending',title:'等待新实验',status:'active',started_at:null,task_ids:['base','new'],body:'',original_body:'',include_in_comparison:true}
const history = {plan_id:'history',title:'历史结果汇总',status:'active',started_at:null,task_ids:['base'],body:'',original_body:'',include_in_comparison:true}

test('复用已完成基准的待派发计划显示等待启动，开始后切换为时间待补', () => {
  assert.equal(planStart(pending,[baseline,queued]).text,'等待任务启动')
  const started = {...queued,queue_position:null,runs:[{status:'cache_preparing'}]}
  assert.equal(planStart(pending,[baseline,started]).text,'已启动，时间待补')
  assert.equal(planStart({...pending,started_at:'2026-12-12T20:47:23+08:00'},[baseline,started]).text,'2026-12-12')
  assert.equal(planStart({...pending,started_at:'2026-12-12T20:47:23+08:00'},[baseline,started],true).text,'2026-12-12T20:47:23+08:00')
})

test('历史汇总按实际关联显示，不受其它计划排队任务影响', () => {
  assert.equal(planStart(history,[baseline,queued]).text,'历史时间不详')
  assert.equal(planStart({...history,status:'closed'},[baseline,queued]).text,'历史时间不详')
  assert.equal(planStart({...pending,task_ids:[]},[baseline,queued]).text,'尚未启动')
  assert.equal(planStart(history,[]).text,'开始时间待补')
})

test('计划列表与详情使用相同的开始时间说明', async () => {
  // 仅替换依赖浏览器的悬浮提示，使用真实组件验证页面显示。
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const {default:Plans} = await server.ssrLoadModule('/src/Plans.vue')
    const {default:PlanDetail} = await server.ssrLoadModule('/src/PlanDetail.vue')
    const tasks = [baseline,queued]
    const list = await renderToString(createSSRApp(Plans,{board:{plans:[pending,history],tasks},initialQuery:{state:'all'}}))
    assert.match(list,/等待任务启动/)
    assert.match(list,/历史时间不详/)
    const waitingDetail = await renderToString(createSSRApp(PlanDetail,{plan:pending,tasks,servers:[]}))
    assert.match(waitingDetail,/等待任务启动/)
    const historicalDetail = await renderToString(createSSRApp(PlanDetail,{plan:history,tasks,servers:[]}))
    assert.match(historicalDetail,/历史时间不详/)
  } finally {
    await server.close()
  }
})
