import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {setStatusLabels,statusMatch,statusOptions} from '../src/shared.js'

// 与后端 STATUS_LABELS 一致：completed 与 audit_passed 共用「已完成」，只在自己的取值上不同。
const labels={completed:'已完成',audit_passed:'已完成',failed:'失败',metrics_available:'已有结果'}

test('状态筛选项按显示文案合并，同一文案只留一项', () => {
  setStatusLabels(labels)
  const choices=statusOptions(['completed','audit_passed','failed',null,'metrics_available'])
  assert.deepEqual([...choices].sort(),['已完成','失败','已有结果'].sort())
})

test('选中合并后的文案时组内任一状态都命中，未选择时不过滤', () => {
  setStatusLabels(labels)
  assert.ok(statusMatch('completed','已完成'))
  assert.ok(statusMatch('audit_passed','已完成'))
  assert.equal(statusMatch('failed','已完成'),false)
  assert.ok(statusMatch('completed',''))
  // 空状态不会命中任何具体文案，也不会被当成「未知」混进筛选项。
  assert.equal(statusMatch(null,'已完成'),false)
  assert.ok(statusMatch(null,''))
})

test('实验任务的状态下拉把两种「已完成」合并成一个选项', async () => {
  const plugins=[{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}'}}]
  const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try {
    // SSR 渲染与组件共用同一份 shared.js 模块实例，先写入与后端一致的文案表。
    const shared=await server.ssrLoadModule('/src/shared.js')
    shared.setStatusLabels(labels)
    const task=(id,status,updated_at)=>({task_id:id,name:id,model:'RAFT',dataset:'GLA',seed:42,status,condition:'x',runs:[],updated_at})
    const board={plans:[],tasks:[task('t-done','completed','2026-12-01T02:00:00Z'),task('t-audit','audit_passed','2026-12-02T02:00:00Z')],queue:[],servers:[]}
    const {default:Tasks}=await server.ssrLoadModule('/src/Tasks.vue')
    const html=await renderToString(createSSRApp(Tasks,{board,initialQuery:{}}))
    assert.equal([...html.matchAll(/<option value="已完成">已完成<\/option>/g)].length,1)
    assert.doesNotMatch(html,/<option value="(?:completed|audit_passed)"/)
  } finally {
    await server.close()
  }
})
