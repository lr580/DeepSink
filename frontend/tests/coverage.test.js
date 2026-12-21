import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

test('覆盖区分指标与审计，不参与准确率的计划不显示虚假缺口',async()=>{
  const plugins=[{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js'))return 'export const tip={getSSRProps(){return {}}}'}}]
  const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try{
    const {default:Coverage}=await server.ssrLoadModule('/src/Coverage.vue')
    const plan={plan_id:'p',task_ids:['a','b'],coverage:{covered:2,tasks:2,audited:1}}
    const html=await renderToString(createSSRApp(Coverage,{plan}))
    assert.match(html,/2 \/ 2 项任务有指标 · 1 项已审计/)
    const engineering=await renderToString(createSSRApp(Coverage,{plan:{...plan,include_in_comparison:false}}))
    assert.match(engineering,/不统计准确率覆盖/)
    assert.doesNotMatch(engineering,/2 \/ 2|查看对比/)
  }finally{await server.close()}
})
