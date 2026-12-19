import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

test('失败运行在队列为空时仍可见，已处理失败默认归入历史',async()=>{
  const plugins=[{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js'))return 'export const tip={getSSRProps(){return {}}}'}}]
  const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try{
    const {default:Failures}=await server.ssrLoadModule('/src/Failures.vue')
    const failure={task_id:'t',run_id:'run-t',name:'失败的检索消融',server_id:'old',gpu:6,failed_at:'2026-12-18T05:10:52Z',stage:'执行',exit_code:-15,error:'执行命令退出失败',pending:true,disposition:'investigating',disposition_label:'排查中',note:'收到 SIGTERM，信号来源待核对'}
    const html=await renderToString(createSSRApp(Failures,{failures:[failure,{...failure,run_id:'run-old',name:'已处理历史任务',pending:false}]}))
    assert.match(html,/失败待处理/)
    assert.match(html,/失败的检索消融/)
    assert.match(html,/退出码 -15/)
    assert.match(html,/收到 SIGTERM/)
    assert.match(html,/记录处理/)
    assert.match(html,/共 2 条/)
    assert.doesNotMatch(html,/已处理历史任务/)
    assert.match(html,/准备独立运行后才能重新派发/)
    const {default:Tasks}=await server.ssrLoadModule('/src/Tasks.vue')
    const {setStatusLabels}=await server.ssrLoadModule('/src/shared.js')
    setStatusLabels({failed:'失败',output_ambiguous:'归属待核对'})
    const task={task_id:'t',name:failure.name,status:'output_ambiguous',runs:[{run_id:'run-t',server_id:'old',status:'output_ambiguous',failure}],server_id:'old'}
    const tasks=await renderToString(createSSRApp(Tasks,{board:{tasks:[task],plans:[],queue:[]},initialQuery:{status:'失败'}}))
    assert.match(tasks,/失败的检索消融/)
    assert.match(tasks,/归属待核对/)
    assert.match(tasks,/排查中 · 退出码 -15/)
    const {default:TaskDetail}=await server.ssrLoadModule('/src/TaskDetail.vue')
    const detail=await renderToString(createSSRApp(TaskDetail,{task,plans:[],servers:[],live:{}}))
    assert.match(detail,/失败与处理记录/)
    assert.match(detail,/收到 SIGTERM/)
  }finally{await server.close()}
})
