import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

test('成果视图按图表卡片展示预览和主要操作，复现路径默认收起',async()=>{
  const plugins=[{name:'test-tooltip',enforce:'pre',load(id){if(id.replaceAll('\\','/').endsWith('/src/tip.js'))return 'export const tip={getSSRProps(){return {}}}'}}]
  const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins,optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false}})
  try{
    const {default:ResultViews}=await server.ssrLoadModule('/src/ResultViews.vue')
    const views=[
      {view_id:'tab2-overall',title:'RQ1｜表 2：整体测试误差',draft_ref:'5.2 节表 2',source_kind:'board',query:{mode:'custom',runs:'run-1'},provenance:{preview:'docs/table.png',script:'docs/table.py',saved_runs:[{run_id:'run-1'}]},run_ids:['run-1'],missing_runs:[],changed_runs:[],updated_at:'2026-12-28T12:00:00Z',note:'核对过的取数口径。'},
      {view_id:'fig4-sd-validation',title:'RQ3｜图 4：验证集残差校正',draft_ref:'5.4 节图 4',source_kind:'script',query:{mode:'custom',runs:'run-2'},provenance:{preview:'docs/validation.png',evidence:'docs/validation.json'},run_ids:['run-2'],missing_runs:[],changed_runs:[],updated_at:'2026-12-28T12:00:00Z',note:''},
      {view_id:'fig1-cases',title:'图 1：查询窗口与检索到的历史窗口',draft_ref:'1 节图 1',source_kind:'script',query:{},provenance:{preview:'docs/cases.png',evidence:'docs/cases.json'},run_ids:[],missing_runs:[],changed_runs:[],updated_at:'2026-12-28T12:00:00Z',note:''}
    ]
    const app=createSSRApp(ResultViews,{views,activeId:'',missingId:''})
    app.component('Modal',{render(){return null}})
    const html=await renderToString(app)
    assert.match(html,/class="views-grid"/)
    assert.match(html,/class="view-card"/)
    assert.match(html,/src="\/files\/docs\/table\.png"/)
    assert.match(html,/RQ1｜表 2：整体测试误差/)
    assert.match(html,/RQ3｜图 4：验证集残差校正/)
    assert.match(html,/打开结果/)
    assert.match(html,/预览图表/)
    // 图件视图只要存了取数口径也给出「打开结果」；没有口径的图件视图只留「预览图表」。
    assert.equal((html.match(/打开结果/g)||[]).length,2)
    assert.equal((html.match(/预览图表/g)||[]).length,1)
    assert.match(html,/出处与复现文件/)
    assert.match(html,/<details class="view-details"/)
    assert.match(html,/核对过的取数口径/)
    assert.match(html,/title="docs\/table\.py"/)
    assert.doesNotMatch(html,/<details class="view-details" open/)
    assert.doesNotMatch(html,/results-view/)
  }finally{await server.close()}
})
