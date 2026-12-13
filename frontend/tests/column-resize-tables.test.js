import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

// 三张表都要有列宽拖拽：每列表头右缘一个拖拽条，数量与列数一致，缺一个就说明某个表头漏了拖拽入口。
const grips = html => (html.match(/class="col-grip"/g) || []).length

test('计划、任务与进行中任务三张表都按列数铺满拖拽条', async () => {
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..', import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true}})
  try {
    const plan = {plan_id:'plan-a',title:'计划甲',status:'active',task_ids:['task-a'],include_in_comparison:true,created_at:'2026-12-01T00:00:00Z'}
    const task = {task_id:'task-a',name:'任务甲',model:'RAFT',dataset:'GLA',seed:42,status:'active',condition:'x',runs:[]}
    const board = {plans:[plan],tasks:[task],queue:[],servers:[]}
    const {default:Plans} = await server.ssrLoadModule('/src/Plans.vue')
    const {default:Tasks} = await server.ssrLoadModule('/src/Tasks.vue')
    const {default:Queue} = await server.ssrLoadModule('/src/Queue.vue')
    assert.equal(grips(await renderToString(createSSRApp(Plans,{board}))), 6)
    assert.equal(grips(await renderToString(createSSRApp(Tasks,{board}))), 13)
    const active = [{task_id:'task-a',run_id:'run-a',name:'任务甲',key:'task-a',server_id:'old',status:'training_started',pids:[],gpus:[]}]
    const waiting = [{task_id:'task-b',name:'任务乙',key:'task-b',server_id:'old',status:'queued_after',recorded_at:'2026-12-12T05:17:20Z'}]
    const manual = [{task_id:'task-a',name:'任务甲',allowed_server_ids:['old'],gpu_ids:null,min_free_mib:16000}]
    const queue = await renderToString(createSSRApp(Queue,{active,waiting,queue:manual,live:{}}))
    // 活跃 6 列、等待 4 列、手工待调度 7 列，三张表各自按自己的列数铺拖拽条。
    assert.equal(grips(queue), 17)
  } finally {
    await server.close()
  }
})
