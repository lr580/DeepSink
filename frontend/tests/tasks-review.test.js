import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

// 任务页的待核对来源视图和页码都从地址栏回放：刷新、分享链接与返回上一页得到同一视图。
test('任务页按地址栏显示待核对来源与指定页码', async () => {
  const plugins=[{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    const {default:Tasks}=await server.ssrLoadModule('/src/Tasks.vue')
    const review={review_id:'review-1',server_id:'old',source_path:'checkpoints/gwnet/seed43/run/hash',reason:'输出归属存在多个候选，等待核对',name:'gwnet',files:{audit:['logs/run/audit.json']},disputed_output:'checkpoints/gwnet/seed43/run/hash',first_seen_at:'2026-12-20T02:00:30.000000+00:00',last_seen_at:'2026-12-21T02:00:30.000000+00:00',status:'pending',resolved_at:null,note:''}
    const done={...review,review_id:'review-2',source_path:'checkpoints/other',reason:'暂未关联到可辨认的独立任务',files:{},disputed_output:null,status:'resolved',resolved_at:'2026-12-22T02:00:30.000000+00:00',note:'按日志确认'}
    const empty={plans:[],tasks:[],queue:[],servers:[]}
    const reviewHtml=await renderToString(createSSRApp(Tasks,{board:{...empty,reviews:[review,done]},initialQuery:{view:'review'}}))
    assert.match(reviewHtml, /待核对来源/)
    assert.match(reviewHtml, /旧服务器/)
    assert.match(reviewHtml, /checkpoints\/gwnet\/seed43\/run\/hash/)
    assert.match(reviewHtml, /输出归属存在多个候选，等待核对/)
    assert.match(reviewHtml, /待处理/)
    // 默认只看待处理来源，已处理的来源要切到「已处理」或「全部状态」才出现。
    assert.doesNotMatch(reviewHtml, /checkpoints\/other/)
    assert.doesNotMatch(reviewHtml, /logs\/run\/audit\.json/)
    const openHtml=await renderToString(createSSRApp(Tasks,{board:{...empty,reviews:[review,done]},initialQuery:{view:'review',open:'review-1'}}))
    assert.match(openHtml, /logs\/run\/audit\.json/)
    const resolvedHtml=await renderToString(createSSRApp(Tasks,{board:{...empty,reviews:[review,done]},initialQuery:{view:'review',rstatus:'all'}}))
    assert.match(resolvedHtml, /已处理/)
    assert.match(resolvedHtml, /按日志确认/)
    const task=(index)=>({task_id:'task-'+index,name:'t-'+String(index).padStart(2,'0'),dataset:'GLA',model:'RAFT',seed:42,status:'completed',condition:'x',runs:[],updated_at:'2026-12-01T02:00:00Z'})
    const tasks=Array.from({length:30},(_,index)=>task(index+1))
    const pageHtml=await renderToString(createSSRApp(Tasks,{board:{...empty,tasks},initialQuery:{page:'2'}}))
    assert.doesNotMatch(pageHtml, /\[RAFT\] t-01/)
    assert.match(pageHtml, /\[RAFT\] t-26/)
    assert.match(pageHtml, /2 \/ 2/)
  } finally {
    await server.close()
  }
})
