import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {planStartDate} from '../src/shared.js'

// 开始时间排序与列表显示共用 planStart 的口径：能确认日期的返回日期串，无法确认的返回空串交给沉底逻辑。
test('开始时间排序复用 planStart 的推导口径', () => {
  assert.equal(planStartDate({started_at:'2026-12-12T20:47:23+08:00',status:'active',task_ids:[]},[]),'2026-12-12')
  assert.equal(planStartDate({started_at:'2026/12/12 20:47:23',status:'active',task_ids:[]},[]),'2026-12-12')
  assert.equal(planStartDate({started_at:'2026/12/4 14:14:25',status:'active',task_ids:[]},[]),'2026-12-04')
  assert.equal(planStartDate({started_at:null,status:'active',task_ids:['hist']},[{task_id:'hist',runs:[{status:'audit_passed'}]}]),'')
  assert.equal(planStartDate({started_at:null,status:'active',task_ids:['new']},[{task_id:'new',queue_position:0,runs:[]}]),'')
})

const plan = (plan_id, title, extra = {}) => ({plan_id, title, status:'active', started_at:null, task_ids:[], body:'', original_body:'', include_in_comparison:true, ...extra})
const orderOf = (html, titles) => titles.map(title => html.indexOf(title))

test('开始时间按时序排列，时间未知的计划始终沉底且只有当前排序列带指示', async () => {
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const plans = [plan('c','C 计划',{task_ids:['hist']}),plan('a','A 计划',{started_at:'2026-12-01T08:00:00+08:00'}),plan('d','D 计划',{task_ids:['new']}),plan('b','B 计划',{started_at:'2026-12-02T08:00:00+08:00'})]
    const tasks = [{task_id:'hist',runs:[{status:'audit_passed'}]},{task_id:'new',queue_position:0,runs:[]}]
    const {default:Plans} = await server.ssrLoadModule('/src/Plans.vue')
    const render = query => renderToString(createSSRApp(Plans,{board:{plans,tasks,queue:[],servers:[]},initialQuery:{state:'all',...query}}))
    const titles = ['A 计划','B 计划','C 计划','D 计划']
    const asc = await render({sort:'start',dir:'asc'})
    assert.deepEqual(orderOf(asc, titles), [...orderOf(asc, titles)].sort((a,b)=>a-b))
    assert.equal((asc.match(/aria-sort="ascending"/g) || []).length, 1)
    assert.equal((asc.match(/aria-sort=/g) || []).length, 1)
    // 降序只翻有日期的两行，时间未知的 C、D 仍排在最后且按计划名稳定排列。
    const desc = await render({sort:'start',dir:'desc'})
    assert.ok(desc.indexOf('B 计划') < desc.indexOf('A 计划'))
    assert.ok(desc.indexOf('A 计划') < desc.indexOf('C 计划'))
    assert.ok(desc.indexOf('C 计划') < desc.indexOf('D 计划'))
    assert.equal((desc.match(/aria-sort="descending"/g) || []).length, 1)
    const none = await render({})
    assert.equal((none.match(/aria-sort=/g) || []).length, 0)
  } finally {
    await server.close()
  }
})

test('关联任务按条数排序，条数相同时按计划名稳定排列', async () => {
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const plans = [plan('b','B 计划',{task_ids:['x','y']}),plan('a','A 计划',{task_ids:['x','y']}),plan('c','C 计划',{task_ids:['x']})]
    const {default:Plans} = await server.ssrLoadModule('/src/Plans.vue')
    const render = query => renderToString(createSSRApp(Plans,{board:{plans,tasks:[],queue:[],servers:[]},initialQuery:{state:'all',...query}}))
    const desc = await render({sort:'tasks',dir:'desc'})
    assert.ok(desc.indexOf('A 计划') < desc.indexOf('B 计划'))
    assert.ok(desc.indexOf('B 计划') < desc.indexOf('C 计划'))
    const asc = await render({sort:'tasks',dir:'asc'})
    assert.ok(asc.indexOf('C 计划') < asc.indexOf('A 计划'))
    assert.ok(asc.indexOf('A 计划') < asc.indexOf('B 计划'))
  } finally {
    await server.close()
  }
})
