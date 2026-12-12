import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

test('真实队列组件能显示无手工位置的等待任务和采样时间', async () => {
  // 服务端渲染只替换依赖浏览器的悬浮提示，队列组件与时间格式化仍使用真实实现。
  const plugins = [{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server = await createServer({root:fileURLToPath(new URL('..', import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true}})
  try {
    const {default:Queue} = await server.ssrLoadModule('/src/Queue.vue')
    const waiting = ['gba_v3_seed_44','gba_gwnet_seed_43','gba_gwnet_seed_44'].map(name=>({task_id:name, name, key:name, server_id:'old', status:'queued_after', recorded_at:'2026-12-12T05:17:20Z'}))
    const html = await renderToString(createSSRApp(Queue,{active:[], waiting, queue:[], live:{}}))
    for (const row of waiting) assert.ok(html.includes(row.name))
    assert.match(html, /等待执行/)
    assert.match(html, /服务器 worker/)
    assert.match(html, /12\/12/)
    assert.match(html, /执行记录采样/)
    assert.match(html, /手工待调度/)
    const dual = {task_id:'dual',name:'双服可用任务',allowed_server_ids:['new','old'],gpu_ids:null,min_free_mib:16000,execution_ready:true,prepared_server_ids:['new','old']}
    const managed = await renderToString(createSSRApp(Queue,{active:[],waiting:[],queue:[dual],live:{},controller:{running:true},dispatches:[]}))
    assert.match(managed, /本机 controller/)
    assert.match(managed, /待分配服务器/)
    assert.match(managed, /停止新增派发/)
    assert.match(managed, /已准备：新服、旧服/)
    // controller 面板只汇总数量，可派发状态与阻塞原因贴在队列行上，同一批任务不重复列两遍。
    const preview = {tasks:[{task_id:'ready',name:'可跑任务',candidates:{old:[3]},explanations:['old 候选 GPU 3'],required_mib:16000},{task_id:'wait',name:'gba_v3_seed_44',candidates:{},explanations:['old 没有空闲 GPU'],required_mib:16384}],first_candidate:'ready',sampled_at:{old:'2026-12-12T21:20:21+08:00'},errors:{}}
    const queued = [{task_id:'ready',name:'可跑任务',allowed_server_ids:['old'],gpu_ids:null,min_free_mib:16000,execution_ready:true,prepared_server_ids:['old']},{task_id:'wait',name:'gba_v3_seed_44',allowed_server_ids:['old'],gpu_ids:null,min_free_mib:16384,execution_ready:true,prepared_server_ids:['old']}]
    const panel = await renderToString(createSSRApp(Queue,{active:[],waiting:[],queue:queued,live:{},controller:{running:true},dispatches:[],preview}))
    assert.match(panel, /可派发 1、阻塞 1/)
    assert.match(panel, /可立即派发/)
    assert.match(panel, /暂不可派发/)
    assert.match(panel, /旧服务器 GPU 3/)
    assert.equal((panel.match(/没有空闲 GPU/g)||[]).length, 1)
    assert.match(panel, /12\/12/)
    assert.doesNotMatch(panel, /候选 GPU/)
    assert.doesNotMatch(panel, /本机管理唯一队列/)
    const row={task_id:'train',name:'训练',key:'train',server_id:'old',status:'training_started',pids:[],gpus:[]}
    const renderActive=active=>renderToString(createSSRApp(Queue,{active,waiting:[],queue:[],live:{}}))
    const stale=await renderActive([{...row,stale:true,confirmed:false}])
    assert.doesNotMatch(stale,/tag-link blue/)
    assert.match(stale,/现场采样失败/)
    const live=await renderActive([{...row,confirmed:true}])
    assert.match(live,/tag-link blue/)
    assert.match(live,/训练中/)
    assert.ok(live.includes('#help?anchor='+encodeURIComponent('执行主线')))
    const progress={mode:'train',percent:37.4,completed:246,total:657,remaining:'1:01:43'}
    const cache=await renderActive([{...row,status:'cache_preparing',confirmed:true,pids:[41],cache_progress:progress}])
    assert.match(cache,/246\/657/)
    assert.match(cache,/训练集还剩 1 时 1 分/)
    assert.doesNotMatch(cache,/37\.4%/)
    assert.doesNotMatch(cache,/批/)
    const {default:TaskDetail}=await server.ssrLoadModule('/src/TaskDetail.vue')
    const detail=await renderToString(createSSRApp(TaskDetail,{task:{task_id:'cache',name:'检索侧消融',runs:[{run_id:'run-cache',server_id:'old',status:'training_started'}]},plans:[],servers:[],live:{old:{processes:[{training:true,task_id:'cache',run_id:'run-cache',phase:'cache_preparing',pid:41,gpus:[],cache_progress:progress}]}}}))
    assert.match(detail,/246\/657/)
    assert.match(detail,/本阶段剩余/)
    assert.match(detail,/1:01:43/)
  } finally {
    await server.close()
  }
})
