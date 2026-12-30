<script setup>
import {computed,nextTick,onMounted,onUnmounted,reactive,ref,watch} from 'vue'
import {ChevronDown,Search} from 'lucide-vue-next'
import {api,clockTime,durationText,hosts,matches,num,runEnd,shortId,statusMatch,statusName,statusOptions,timeValue} from './shared'
import {nextSort,readSort,sortParams,sortRows} from './sort'
import {useColumnResize} from './useColumnResize'
import {clampPlanWidth,DEFAULT_PLAN_WIDTH,readPlanWidth,savePlanWidth} from './planWidth'
import {rowTaskLinks} from './rowTasks'
import {customNotices,noticeLine,pairTone,windowVaried} from './customPairing'
import {tip} from './tip'
import Tag from './Tag.vue'
import SortHead from './SortHead.vue'
import ComparisonRules from './ComparisonRules.vue'
import Modal from './Modal.vue'
import MetricChart from './MetricChart.vue'
import ResultViews from './ResultViews.vue'
import ComparisonMatrix from './ComparisonMatrix.vue'
import BaselineControls from './BaselineControls.vue'
import ResultFilterMenus from './ResultFilterMenus.vue'
const vTip=tip
const props=defineProps({board:Object,revision:Number,initialQuery:Object})
const emit=defineEmits(['openTask','openPlan','navigate','saved'])
const q=props.initialQuery||{}
const mode=ref(q.mode==='runs'||q.scope==='runs'?'runs':q.mode==='views'?'views':q.mode==='all'?'all':q.mode==='custom'?'custom':'plan')
const f=reactive({plan:q.plan||'',dataset:mode.value==='plan'||mode.value==='all'?'':(q.dataset||''),horizon:String(q.horizon||'-1'),server:mode.value==='custom'?'':(q.server||''),model:q.model||'',status:q.status||'',from:q.from||'',to:q.to||''})
// 全屏查看：宽表在窗口里放不下时单独占满窗口，隐藏侧栏、页头、模式切换与左侧计划栏，只留表名、来源信息与表格；由 URL 的 full=1 决定，可直接访问。
const full=ref(q.full==='1')
// 计划栏宽度：拖动左侧计划栏右缘调整，双击拖拽条恢复默认；宽度存本机浏览器，刷新后保持，窄屏侧栏收起为下拉时不受影响。
const planWidth=ref(readPlanWidth())
const planGridStyle=computed(()=>({'--plan-w':planWidth.value+'px'}))
function startPlanResize(event){
  if(event.button!==0)return
  event.preventDefault()
  const origin=event.clientX,start=event.currentTarget.closest('.plan-dir')?.getBoundingClientRect().width||planWidth.value
  document.body.classList.add('col-resizing')
  const move=moveEvent=>{planWidth.value=clampPlanWidth(start+moveEvent.clientX-origin,window.innerWidth)}
  const stop=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',stop);window.removeEventListener('pointercancel',stop);document.body.classList.remove('col-resizing');savePlanWidth(planWidth.value)}
  window.addEventListener('pointermove',move)
  window.addEventListener('pointerup',stop)
  window.addEventListener('pointercancel',stop)
}
function resetPlanWidth(){planWidth.value=DEFAULT_PLAN_WIDTH;savePlanWidth(planWidth.value)}
// 键盘微调只挂在左栏拖拽条上：左右方向键 16、按住 Shift 64、Home 复位；不改动表头列宽拖拽的键盘行为。
function keyboardPlanWidth(event){if(event.key==='Home'){event.preventDefault();resetPlanWidth();return}const direction=event.key==='ArrowLeft'?-1:event.key==='ArrowRight'?1:0;if(!direction)return;event.preventDefault();const next=clampPlanWidth(planWidth.value+direction*(event.shiftKey?64:16),window.innerWidth);planWidth.value=next;savePlanWidth(next)}
// null 表示全部参与对比的计划；数组表示显式勾选；'-' 是「清空后没有计划」的 URL 标记。
const picked=ref(q.plans==='-'?[]:q.plans?String(q.plans).split(',').filter(Boolean):null)
// 文献基准：基准集单选 + 模型多选，勾选后并入矩阵并单独成组；状态随 URL 保存，刷新与分享不丢。
const baselineSet=ref(q.bset==='largest'||q.bset==='pems'?q.bset:''),baselineModels=ref(String(q.bmodels||'').split(',').filter(Boolean)),baselineCatalog=ref(null),baselineBusy=ref(false),baselineError=ref('')
// 实验模型：只筛自有运行行，文献基准行不受影响；状态写入 URL 的 emodels，空表示不筛选。
const experimentModels=ref(String(q.emodels||'').split(',').filter(Boolean))
// 数据集：只筛矩阵里的数据集列，状态写入 URL 的 dsets，空表示不筛选；候选项按预设顺序 SD、GBA、GLA、CA 与 PEMS03..08 排列。
const datasetPicks=ref(String(((mode.value==='plan'||mode.value==='all')&&!q.dsets?q.dataset:q.dsets)||'').split(',').filter(Boolean))
// seed 多选：空表示全部；勾选后只保留这些 seed，写进 URL 的 seeds，随成果视图与导出一起生效。
const seedPicks=ref(String(q.seeds||'').split(',').filter(Boolean))
const DATASET_ORDER=['SD','GBA','GLA','CA','PEMS03','PEMS04','PEMS05','PEMS06','PEMS07','PEMS08']
const orderDatasets=names=>{const seen=[...new Set(names.filter(Boolean))],rank=name=>{const at=DATASET_ORDER.indexOf(name);return at<0?DATASET_ORDER.length:at};return seen.sort((a,b)=>rank(a)-rank(b)||String(a).localeCompare(String(b)))}
// 指标小数位：首次进入默认两位，用户取消后按 URL 的 digits=0 保持。
const digits=ref(q.digits==='0'?0:2)
const term=ref(''),planTerm=ref(''),state=ref(''),sort=ref({col:-1,dir:1}),cell=ref(null),exporting=ref(false),chartOpen=ref(false)
// 运行记录表的排序列：默认不排序，保持任务库原有顺序；排序列与方向写入 URL，刷新与分享仍保留。
const RUN_SORT_KEYS=['dataset','status','start','cost','mae','mape','rmse'],runSort=ref(readSort(q,RUN_SORT_KEYS))
const result=ref({columns:[],rows:[],skipped:[],pending:[],coverage:[],scope:'overall',baseline:null})
const busy=ref(false),error=ref('')
// 自选运行：runs 为选中集合，base 为基准，cscope 为当前预测步；差值对比模式只认 URL 明确的 baseline=1，其余一律关闭。
const customRuns=ref(String(q.runs||'').split(',').filter(Boolean)),customBase=ref(q.base||''),customView=ref('delta'),customBaseline=ref(q.baseline==='1'),runTerm=ref(String(q.rt||'')),runPickAll=ref(false),runPickComplete=ref(false),runPickSameBase=ref(false),baseNotice=ref('')
// 服务器口径：一个「合并」开关决定跨机聚成一行还是新旧分行（默认合并），一个服务器多选只保留勾选机器的结果；都写进 URL 并随成果视图保存。
const customMerge=ref(q.smerge!=='0'),customIgnoreCondition=ref(q.icond==='1'),customServerPicks=ref(String(q.server||'').split(',').filter(value=>hosts[value]).length?String(q.server||'').split(',').filter(value=>hosts[value]):Object.keys(hosts)),customStd=ref(q.std==='1')
// 左栏候选项沿用同一机器口径：只勾一台时只看该机的运行，两台都勾（或清空）时不额外过滤。
watch(()=>customServerPicks.value.join(','),()=>{f.server=customServerPicks.value.length===1?customServerPicks.value[0]:''})
// 自选运行的查看方式：默认是与按计划看同构的合并表；按运行逐条视图只在核查配对与窗口时打开。
const customLayout=ref(q.cview==='runs'?'runs':'matrix')
// 合并表一次并排一个预测步，按运行视图同样只看这一步；页头与按计划看一样用下拉切换。自选合并表默认按第一列降序，最差在最上面，与论文表 2 同序。
const customScope=ref(q.cscope||'overall'),customSort=ref({col:0,dir:-1})
// 自选页头的实验模型与数据集多选：只筛本次所选运行，状态写入 URL 的 cemodels / cdsets，随成果视图保存。
const customModelPicks=ref(String(q.cemodels||'').split(',').filter(Boolean)),customDatasetPicks=ref(String(q.cdsets||'').split(',').filter(Boolean)),customSeedPicks=ref(String(q.cseeds||'').split(',').filter(Boolean))
const baseId=computed(()=>customRuns.value.includes(customBase.value)?customBase.value:(customRuns.value[0]||''))
const custom=ref({mode:'custom',base:'',runs:[],scopes:[],missing:[],note:'',columns:[],rows:[],baseline:null,scope:'overall',view:'value'}),customBusy=ref(false),customError=ref('')
// 成果视图：activeViewId 标记当前状态来自哪条视图；改动筛选不会清除标记，保存弹窗会提示口径是否已偏离。
const activeViewId=ref(q.view_id||'')
const views=computed(()=>props.board.result_views||[])
const editingView=computed(()=>views.value.find(v=>v.view_id===activeViewId.value))
const saveOpen=ref(false),saveBusy=ref(false),saveError=ref('')
const saveForm=reactive({view_id:'',title:'',draft_ref:'',source_kind:'board',note:'',script:'',evidence:'',preview:''})
const stable=value=>JSON.stringify(Object.fromEntries(Object.entries(value||{}).filter(([,v])=>v!==''&&v!=null).sort(([a],[b])=>a.localeCompare(b))))
const saveDrift=computed(()=>{const view=editingView.value;if(!view)return false;const current={...paramsOf()};delete current.view_id;return stable(current)!==stable(view.query)})
function openView(view){emit('navigate','results',{...(view.query||{}),view_id:view.view_id})}
let viewLoaded=false
function loadInitialView(){if(viewLoaded||!q.view_id||activeViewId.value!==q.view_id)return;const view=views.value.find(v=>v.view_id===q.view_id);if(!view)return;viewLoaded=true;openView(view)}
watch(views,loadInitialView,{immediate:true})
function openSave(){
  saveError.value=''
  const view=editingView.value
  const seed=(f.dataset||baseId.value||'view').toLowerCase().replace(/[^0-9a-z._-]+/g,'').slice(0,24)||'view'
  const provenance=view?.provenance||{}
  Object.assign(saveForm,view?{view_id:view.view_id,title:view.title,draft_ref:view.draft_ref,source_kind:view.source_kind,note:view.note||'',script:provenance.script||'',evidence:provenance.evidence||'',preview:provenance.preview||''}:{view_id:seed+'-'+(views.value.length+1),title:'',draft_ref:'',source_kind:'board',note:'',script:'',evidence:'',preview:''})
  saveOpen.value=true
}
async function submitSave(){
  saveBusy.value=true;saveError.value=''
  try{
    const view=editingView.value
    const query={...paramsOf()};delete query.view_id
    const provenance=Object.fromEntries(['script','evidence','preview'].filter(key=>saveForm[key]).map(key=>[key,saveForm[key]]))
    if(view?.provenance?.snapshot_path)provenance.snapshot_path=view.provenance.snapshot_path
    provenance.saved_runs=custom.value.runs.map(row=>({run_id:row.run_id,seed:row.seed??null,server_id:row.server_id??null,status:row.status??null}))
    const payload={view_id:saveForm.view_id,title:saveForm.title||saveForm.view_id,draft_ref:saveForm.draft_ref,source_kind:saveForm.source_kind,note:saveForm.note,query,presentation:view?.presentation||{},provenance}
    if(view)payload.updated_at=view.updated_at
    await api('result-views/'+(view?'update':'create'),payload)
    saveOpen.value=false
    emit('saved')
    if(!view)emit('navigate','results',{...query,view_id:saveForm.view_id})
  }catch(e){saveError.value=e.message}finally{saveBusy.value=false}
}
const options=k=>[...new Set(props.board.tasks.map(t=>t[k]).filter(v=>v!=null))].sort((a,b)=>String(a).localeCompare(String(b),undefined,{numeric:true}))
const horizons=computed(()=>[...new Set(props.board.tasks.flatMap(t=>t.runs.flatMap(r=>Object.keys(r.metrics||{}))).filter(k=>/^horizon_\d+$/.test(k)).map(k=>Number(k.slice(8))))].sort((a,b)=>a-b))
const comparisonPlans=computed(()=>props.board.plans.filter(p=>p.include_in_comparison!==false))
const directory=computed(()=>comparisonPlans.value.filter(p=>matches(planTerm.value,p.title,p.plan_id)&&(!state.value||p.status===state.value)))
const scopePlans=computed(()=>picked.value===null?comparisonPlans.value:comparisonPlans.value.filter(p=>picked.value.includes(p.plan_id)))
const scopeTasks=computed(()=>new Set(scopePlans.value.flatMap(p=>p.task_ids)).size)
const planPicked=id=>picked.value===null||picked.value.includes(id)
function togglePlan(id){const ids=new Set(scopePlans.value.map(p=>p.plan_id));if(ids.has(id))ids.delete(id);else ids.add(id);picked.value=comparisonPlans.value.map(p=>p.plan_id).filter(v=>ids.has(v))}
const plan=computed(()=>props.board.plans.find(p=>p.plan_id===f.plan))
const planTasks=computed(()=>plan.value?props.board.tasks.filter(t=>plan.value.task_ids.includes(t.task_id)):[])
// 基准集说明与模型清单按需读取；切换预设时只保留新预设里仍存在的已选模型。
watch(baselineSet,async set=>{
  baselineCatalog.value=null;baselineError.value=''
  if(!set){baselineModels.value=[];return}
  baselineBusy.value=true
  try{
    const data=await api('baselines?set='+encodeURIComponent(set))
    baselineCatalog.value=data
    const known=new Set(data.models.map(m=>m.model))
    baselineModels.value=baselineModels.value.filter(model=>known.has(model))
  }catch(e){baselineError.value=e.message;baselineModels.value=[]}finally{baselineBusy.value=false}
},{immediate:true})
const baselineName=set=>set==='largest'?'LargeST':set==='pems'?'PeMS':set||''
// 实验模型候选项取当前对比范围内任务登记的模型（按计划看取该计划，总表取勾选的计划），去重排序；不含文献基准模型。
const experimentChoices=computed(()=>{const tasks=mode.value==='all'?props.board.tasks.filter(t=>scopePlans.value.some(p=>p.task_ids.includes(t.task_id))):planTasks.value;return [...new Set(tasks.filter(t=>!f.dataset||t.dataset===f.dataset).map(t=>t.model).filter(Boolean))].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}))})
// 换计划、数据集或模式后，已选模型不在新候选里时自动去掉，避免留下筛不出任何行的条件。
watch(experimentChoices,choices=>{if(!choices.length)return;const known=new Set(choices);experimentModels.value=experimentModels.value.filter(model=>known.has(model))},{immediate:true})
// 数据集候选项取当前对比范围内任务登记的数据集，并并入已勾选基准模型带来的数据集，去重后按预设顺序排列。
const datasetChoices=computed(()=>{const tasks=mode.value==='all'?props.board.tasks.filter(t=>scopePlans.value.some(p=>p.task_ids.includes(t.task_id))):planTasks.value;const catalog=(baselineCatalog.value?.models||[]).filter(m=>baselineModels.value.includes(m.model)).flatMap(m=>m.datasets||[]);return orderDatasets([...tasks.filter(t=>!f.dataset||t.dataset===f.dataset).map(t=>t.dataset),...catalog])})
// 换计划或模式后，已选数据集不在新候选里时自动去掉，避免留下空表；基准集还没读到时先不剔除，等候选补齐再核对。
watch(datasetChoices,choices=>{if(!choices.length||(baselineSet.value&&!baselineCatalog.value))return;const known=new Set(choices);datasetPicks.value=datasetPicks.value.filter(name=>known.has(name))},{immediate:true})
// seed 候选项取当前对比范围内任务登记的 seed；勾选后只留这些 seed，只剩一个时矩阵自动收起 Seed 列。
const seedChoices=computed(()=>{const tasks=mode.value==='all'?props.board.tasks.filter(t=>scopePlans.value.some(p=>p.task_ids.includes(t.task_id))):planTasks.value;return [...new Set(tasks.map(t=>t.seed).filter(value=>value!=null))].sort((a,b)=>a-b).map(String)})
watch(seedChoices,choices=>{if(!choices.length)return;const known=new Set(choices);seedPicks.value=seedPicks.value.filter(value=>known.has(value))},{immediate:true})
const planCoverage=computed(()=>(result.value.coverage||[]).find(c=>c.plan_id===f.plan))
const scopeName=computed(()=>result.value.scope==='overall'?'Overall':String(result.value.scope||'').replace('horizon_','Horizon '))
const hostName=id=>hosts[id]||id||'—'
const windowText=s=>'输入 '+(s.input_len??'—')+' / 输出 '+(s.output_len??'—')
function fallback(){if(mode.value==='plan'&&!f.plan&&comparisonPlans.value.length)f.plan=(comparisonPlans.value.find(p=>p.status==='active')||comparisonPlans.value[0]).plan_id}
let syncing=false
function applyQuery(next){syncing=true;const merged=next.scope?next.scope==='multi':(next.mode==='all'||next.mode==='merged');const target=next.mode==='runs'||next.scope==='runs'?'runs':merged?'all':next.mode==='custom'?'custom':next.mode==='views'?'views':'plan';mode.value=target;f.plan=next.plan||'';f.dataset=next.dataset||'';f.server=next.server||'';f.model=next.model||'';f.status=next.status||'';f.from=next.from||'';f.to=next.to||'';full.value=next.full==='1';if(target==='plan'||target==='all'){baselineSet.value=next.bset==='largest'||next.bset==='pems'?next.bset:'';baselineModels.value=String(next.bmodels||'').split(',').filter(Boolean);experimentModels.value=String(next.emodels||'').split(',').filter(Boolean);datasetPicks.value=String(next.dsets||next.dataset||'').split(',').filter(Boolean);seedPicks.value=String(next.seeds||'').split(',').filter(Boolean);f.dataset=''}if(target==='custom'){customRuns.value=String(next.runs||'').split(',').filter(Boolean);customBase.value=next.base||'';customBaseline.value=next.baseline==='1';const chosen=String(next.server||'').split(',').filter(value=>hosts[value]);customMerge.value=next.smerge!=='0';customServerPicks.value=chosen.length?chosen:Object.keys(hosts);customStd.value=next.std==='1';customIgnoreCondition.value=next.icond==='1';f.server=chosen.length===1?chosen[0]:'';runTerm.value=String(next.rt||'');customScope.value=next.cscope||'overall';customLayout.value=next.cview==='runs'?'runs':'matrix';customModelPicks.value=String(next.cemodels||'').split(',').filter(Boolean);customDatasetPicks.value=String(next.cdsets||'').split(',').filter(Boolean);customSeedPicks.value=String(next.cseeds||'').split(',').filter(Boolean);baselineSet.value=next.bset==='largest'||next.bset==='pems'?next.bset:'';baselineModels.value=String(next.bmodels||'').split(',').filter(Boolean)}else f.horizon=String(next.horizon||'-1');picked.value=next.plans==='-'?[]:next.plans?String(next.plans).split(',').filter(Boolean):null;digits.value=next.digits==='0'?0:2;runSort.value=readSort(next,RUN_SORT_KEYS);activeViewId.value=next.view_id||'';if(target==='custom')customView.value=next.custom_view==='value'?'value':'delta';syncing=false;fallback()}
watch(()=>props.initialQuery,next=>{if(next)applyQuery(next)})
watch([comparisonPlans,mode],()=>fallback(),{immediate:true})
watch([()=>f.plan,directory],async()=>{await nextTick();document.querySelector('.plan-dir .plan-item.on')?.scrollIntoView({block:'nearest'})})
// 数据集只由多选控件筛选：切到按计划看、总表或自选运行都清掉运行记录留下的单选数据集，避免旧筛选悄悄收窄表格。
watch(mode,value=>{if(value!=='runs')f.dataset=''})
// 单选看一份计划（用该计划自己的 comparison 规则），多选把所选计划合并成一张矩阵（用总表合并规则）；切换只改查看范围，不动已选计划。
const scopeSingle=computed(()=>mode.value==='plan')
function useScope(next){mode.value=next==='multi'?'all':'plan'}
function paramsOf(){const params=mode.value==='views'?{mode:'views'}:mode.value==='runs'?{mode:'runs',server:f.server,dataset:f.dataset,model:f.model,status:f.status,from:f.from,to:f.to,...sortParams(runSort.value)}:mode.value==='custom'?{mode:'custom',runs:customRuns.value.join(','),base:customBaseline.value?baseId.value:'',baseline:customBaseline.value?'1':'0',rt:runTerm.value,cscope:customScopeShown.value,cview:customLayout.value,cemodels:customModelPicks.value.join(','),cdsets:customDatasetPicks.value.join(','),smerge:customMerge.value?'1':'0',icond:customIgnoreCondition.value?'1':'0',server:customServerPicks.value.length===1?customServerPicks.value[0]:'',std:customStd.value?'1':''}:mode.value==='all'?{mode:'plan',scope:'multi',plans:picked.value===null?'':(picked.value.join(',')||'-'),horizon:f.horizon,server:f.server}:{mode:'plan',scope:'single',plan:f.plan,horizon:f.horizon};if((mode.value==='plan'||mode.value==='all'||mode.value==='custom')&&baselineSet.value){params.bset=baselineSet.value;if(baselineModels.value.length)params.bmodels=baselineModels.value.join(',')}if((mode.value==='plan'||mode.value==='all')&&experimentModels.value.length)params.emodels=experimentModels.value.join(',');if((mode.value==='plan'||mode.value==='all')&&datasetPicks.value.length)params.dsets=datasetPicks.value.join(',');if((mode.value==='plan'||mode.value==='all')&&seedPicks.value.length)params.seeds=seedPicks.value.join(',');if(mode.value==='custom'&&customSeedPicks.value.length)params.cseeds=customSeedPicks.value.join(',');if(mode.value!=='runs'&&mode.value!=='views')params.digits=String(digits.value);if(mode.value==='custom'&&customView.value==='value')params.custom_view='value';if(activeViewId.value&&mode.value!=='views')params.view_id=activeViewId.value;if(full.value)params.full='1';return params}
watch([mode,()=>f.plan,()=>f.horizon,()=>f.dataset,()=>f.server,()=>f.model,()=>f.status,()=>f.from,()=>f.to,()=>picked.value===null?'*':picked.value.join(','),()=>customRuns.value.join(','),()=>baseId.value,customBaseline,runTerm,customScope,customLayout,customMerge,()=>customServerPicks.value.join(','),customStd,customIgnoreCondition,()=>customModelPicks.value.join(','),()=>customDatasetPicks.value.join(','),()=>customSeedPicks.value.join(','),baselineSet,()=>baselineModels.value.join(','),()=>experimentModels.value.join(','),()=>datasetPicks.value.join(','),()=>seedPicks.value.join(','),digits,customView,()=>full.value,runSort],()=>{if(!syncing)emit('navigate','results',paramsOf())})
let sequence=0
const emptyResult=()=>({columns:[],rows:[],skipped:[],pending:[],coverage:[],scope:'overall',baseline:null})
watch([mode,()=>f.plan,()=>f.horizon,()=>f.dataset,()=>f.server,()=>picked.value===null?'*':picked.value.join(','),baselineSet,()=>baselineModels.value.join(','),()=>experimentModels.value.join(','),()=>datasetPicks.value.join(','),()=>seedPicks.value.join(','),()=>props.revision],async()=>{
  if(mode.value==='runs'||mode.value==='custom'||mode.value==='views')return
  const id=++sequence
  if((mode.value==='plan'&&!f.plan)||(mode.value==='all'&&!scopePlans.value.length)){result.value=emptyResult();return}
  busy.value=true;error.value=''
  try{
    const query=mode.value==='all'?new URLSearchParams({mode:'all',horizon:f.horizon}):new URLSearchParams({plan:f.plan,horizon:f.horizon})
    if(f.dataset)query.set('dataset',f.dataset)
    if(f.server)query.set('server',f.server)
    if(mode.value==='all'&&picked.value!==null)query.set('plans',picked.value.join(',')||'-')
    if(baselineSet.value&&baselineModels.value.length){query.set('baseline',baselineSet.value);query.set('baseline_models',baselineModels.value.join(','))}
    if(experimentModels.value.length)query.set('model',experimentModels.value.join(','))
    if(datasetPicks.value.length)query.set('datasets',datasetPicks.value.join(','))
    if(seedPicks.value.length)query.set('seeds',seedPicks.value.join(','))
    const next=await api('comparison?'+query)
    if(id===sequence){result.value=next;sort.value={col:-1,dir:1};cell.value=null}
  }catch(e){if(id===sequence){error.value=e.message;result.value=emptyResult()}}finally{if(id===sequence)busy.value=false}
},{immediate:true})
const scopeLabel=s=>s==='overall'?'Overall':'Horizon '+String(s).replace('horizon_','')
const customColumns=computed(()=>custom.value.scopes.length?['MAE','MAPE','RMSE'].map(metric=>[customScopeShown.value,metric]):[])
// 自选页头的实验模型与数据集候选项取所选运行已登记的取值，避免出现筛不出任何行的选项。
const customModelChoices=computed(()=>[...new Set(custom.value.runs.map(row=>row.model).filter(Boolean))].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true})))
const customDatasetChoices=computed(()=>orderDatasets(custom.value.runs.map(row=>row.dataset)))
// 自选运行的 seed 候选项取左栏所选运行登记的 seed，不随响应里的 seed 筛选收缩，避免选完就找不回来。
const customSeedChoices=computed(()=>{const ids=new Set(customRuns.value);return [...new Set(props.board.tasks.filter(task=>(task.runs||[]).some(run=>ids.has(run.run_id))).map(task=>task.seed).filter(value=>value!=null))].sort((a,b)=>a-b).map(String)})
// 勾选变化后，已选模型、数据集或 seed 不在新候选里时去掉，避免留下筛不出任何行的条件。
watch([customModelChoices,customDatasetChoices,customSeedChoices],()=>{for(const[choices,picks]of[[customModelChoices,customModelPicks],[customDatasetChoices,customDatasetPicks],[customSeedChoices,customSeedPicks]]){if(!choices.value.length)continue;const known=new Set(choices.value);picks.value=picks.value.filter(value=>known.has(value))}})
// 基准模式默认关闭：只看原值、不判配对；开启后才出现角色与配对列并计算差值。关闭时下游一律按数值视图取数。
const isBase=row=>customBaseline.value&&row.baseline
const cellView=computed(()=>customBaseline.value?customView.value:'value')
const windowVariedFlag=computed(()=>windowVaried(custom.value.runs))
const customLead=computed(()=>5+(customBaseline.value?2:0)+(windowVariedFlag.value?1:0))
const customNotice=computed(()=>customNotices({runs:custom.value.runs,missing:custom.value.missing,scopes:[customScopeShown.value],scopeLabel,showPairing:customBaseline.value}))
const customNoticeLine=computed(()=>noticeLine(customNotice.value))
// 左栏候选列表：搜索覆盖任务、模型、条件、seed、状态与服务器，筛选开关只决定能勾谁；两者都不写进对比口径，也不影响差值与导出。
const LIST_HINT=500
const runHasMetrics=run=>['MAE','MAPE','RMSE'].every(name=>typeof run.metrics?.overall?.[name]==='number'&&Number.isFinite(run.metrics.overall[name]))
const runMetaComplete=({task,run})=>task.seed!=null&&run.input_len>0&&run.output_len>0&&run.epoch_budget>0
const basePick=computed(()=>{const id=baseId.value;if(!id)return null;return props.board.tasks.flatMap(task=>task.runs.map(run=>({task,run}))).find(({run})=>run.run_id===id)||null})
const sameBasePick=({task,run})=>!!basePick.value&&basePick.value.run.server_id===run.server_id&&basePick.value.task.seed===task.seed
const runOptionsAll=computed(()=>props.board.tasks.flatMap(t=>t.runs.map(r=>({task:t,run:r}))).filter(({task,run})=>(!f.server||run.server_id===f.server)&&(!f.dataset||task.dataset===f.dataset)&&matches(runTerm.value,task.name,run.run_id,task.model,task.dataset,task.condition,task.seed,run.status,statusName(run.status),hostName(run.server_id))&&(!runPickAll.value||runHasMetrics(run))&&(!runPickComplete.value||runMetaComplete({task,run}))&&(!runPickSameBase.value||!customBaseline.value||sameBasePick({task,run}))))
const runOptionsTotal=computed(()=>runOptionsAll.value.length)
// 列表不因勾选重排，勾选后滚动位置保持不变；默认渲染全部筛选结果，不做静默截断，仅在条数很大时提示用搜索或筛选缩小。
const runOptions=computed(()=>runOptionsAll.value)
// 左栏空态分三态：任务库还没读完、任务库为空、筛选后没有匹配；最后一种给一键清除筛选。
const runListState=computed(()=>{if(!(props.board.tasks||[]).length)return props.revision?'empty':'loading';return runOptionsTotal.value?'ok':'none'})
function clearListFilters(){runTerm.value='';runPickAll.value=false;runPickComplete.value=false;runPickSameBase.value=false;f.dataset=''}
// 全选与反选只作用于当前列出的候选；一次要新勾超过 20 条时先确认，并说明全选不等于可配对。
function pickListed(invert){const ids=runOptions.value.map(({run})=>run.run_id),current=new Set(customRuns.value),additions=ids.filter(id=>!current.has(id)),removals=invert?ids.filter(id=>current.has(id)):[];if(additions.length>20&&!window.confirm('将勾选 '+additions.length+' 条运行，确认？全选不等于可配对，配对仍按基准逐条判定'))return;const wanted=new Set(current);removals.forEach(id=>wanted.delete(id));additions.forEach(id=>wanted.add(id));applyPicked([...wanted])}
// 勾选集合变化后统一收敛基准：仍在集合里就保留，被移出或集合为空时给出明确提示，不再静默回落到第一条。
function applyPicked(ids){const previous=customBase.value;customRuns.value=ids;if(!ids.length){customBase.value='';if(customBaseline.value&&previous)baseNotice.value='基准 '+previous+' 已随自选集合清空'}else if(!ids.includes(previous)){customBase.value=ids[0];if(customBaseline.value)baseNotice.value=previous?'基准 '+previous+' 已不在自选集合里，差值改按 '+ids[0]+' 计算':'差值基准暂按 '+ids[0]+' 计算，可在左栏重新指定'}else customBase.value=previous}
function toggleRun(id){const ids=new Set(customRuns.value);if(ids.has(id))ids.delete(id);else ids.add(id);applyPicked([...ids])}
function setBase(id){if(!customRuns.value.includes(id))applyPicked([...customRuns.value,id]);customBase.value=id;baseNotice.value=''}
function addRun(id){if(id&&!customRuns.value.includes(id))toggleRun(id)}
function clearRuns(){applyPicked([])}
function customCell(row,scope,metric){if(cellView.value==='value')return row.values?.[scope]?.[metric]??null;if(row.baseline)return null;const delta=row.deltas?.[scope];return delta?delta[metric]:null}
function customCellText(row,scope,metric){if(cellView.value==='delta'&&row.baseline)return '基准';const value=customCell(row,scope,metric);if(typeof value!=='number')return '—';return cellView.value==='delta'?(value>0?'+':'')+metricText(value):metricText(value)}
function customTip(row,scope){const parts=[];if(row.values?.[scope])parts.push('MAE '+num(row.values[scope].MAE)+' · MAPE '+num(row.values[scope].MAPE)+'% · RMSE '+num(row.values[scope].RMSE));if(row.reasons?.[scope])parts.push(row.reasons[scope]);if(customBaseline.value&&!row.baseline&&!row.paired)parts.push((pairTone(row)==='unknown'?'元数据不足 · ':'口径不同 · ')+row.pair_reason);return parts.join(' · ')}
function rowGaps(row){return row.values?.[customScopeShown.value]?[]:[customScopeShown.value]}
// 自选表同列标注：差值视图按差值、数值视图按原值比较，都是越小越优；按显示值排名，显示同值并列同标，基准行不参与。
const shownValue=value=>digits.value===2?Number(value.toFixed(2)):Number(value.toFixed(4))
const customRanks=computed(()=>{const marks=new Map();customColumns.value.forEach(([scope,metric])=>{const values=custom.value.runs.filter(row=>!isBase(row)).map(row=>customCell(row,scope,metric)).filter(v=>typeof v==='number'&&Number.isFinite(v)).map(shownValue);const ladder=[...new Set(values)].sort((a,b)=>a-b);custom.value.runs.forEach(row=>{if(isBase(row))return;const v=customCell(row,scope,metric);if(typeof v!=='number'||!Number.isFinite(v))return;const shown=shownValue(v);const mark=shown===ladder[0]?'best':shown===ladder[1]?'second':'';if(mark)marks.set(scope+'|'+metric+'|'+row.run_id,mark)})});return marks})
const customRank=(row,scope,metric)=>customRanks.value.get(scope+'|'+metric+'|'+row.run_id)||''
let customSequence=0
// 合并表的有效预测步：URL 里记的值不在所选运行里时退回 Overall 或第一个可用预测步，避免整张表空白。
const customScopeShown=computed(()=>{const scopes=custom.value.scopes||[];return scopes.includes(customScope.value)?customScope.value:(scopes.includes('overall')?'overall':(scopes[0]||'overall'))})
const emptyCustom=()=>({mode:'custom',base:'',runs:[],scopes:[],missing:[],note:'',columns:[],rows:[],baseline:null,scope:'overall',view:'value',skipped:[]})
// 自选运行的取数与按计划看同源：同一次请求返回逐运行明细和合并透视，基准集与预测步只影响本次响应。
watch([mode,()=>customRuns.value.join(','),()=>baseId.value,customScopeShown,cellView,baselineSet,()=>baselineModels.value.join(','),()=>customModelPicks.value.join(','),()=>customDatasetPicks.value.join(','),()=>customSeedPicks.value.join(','),customMerge,()=>customServerPicks.value.join(','),customIgnoreCondition,()=>props.revision],async()=>{
  if(mode.value!=='custom')return
  const id=++customSequence
  if(!customRuns.value.length){custom.value=emptyCustom();customError.value='';return}
  customBusy.value=true;customError.value=''
  try{
    const query=new URLSearchParams({mode:'custom',runs:customRuns.value.join(','),scope:customScopeShown.value,custom_view:cellView.value})
    if(baseId.value)query.set('base',baseId.value)
    if(baselineSet.value){query.set('bset',baselineSet.value);if(baselineModels.value.length)query.set('bmodels',baselineModels.value.join(','))}
    if(customModelPicks.value.length)query.set('models',customModelPicks.value.join(','))
    if(customDatasetPicks.value.length)query.set('datasets',customDatasetPicks.value.join(','))
    if(customSeedPicks.value.length)query.set('seeds',customSeedPicks.value.join(','))
    if(customMerge.value)query.set('smerge','1')
    query.set('icond',customIgnoreCondition.value?'1':'0')
    if(customServerPicks.value.length===1)query.set('server',customServerPicks.value[0])
    const next=await api('comparison?'+query)
    if(id===customSequence){custom.value=next;customSort.value={col:0,dir:-1};if(next.scope&&!(next.scopes||[]).includes(customScope.value))customScope.value=next.scope}
  }catch(e){if(id===customSequence){customError.value=e.message;custom.value=emptyCustom()}}finally{if(id===customSequence)customBusy.value=false}
},{immediate:true})
const labels=computed(()=>Object.keys(result.value.rows[0]?.label||{}))
// 默认顺序沿用结果库预设：选了基准集按该预设的首个数据集（LargeST 是 SD，PEMS0x 是 PEMS03）的 MAE 降序，未选基准按表内第一列数据集的 MAE 降序，最差的排最上面；缺值行排在后面。
const defaultOrder=computed(()=>{const columns=result.value.columns||[],first=(columns[0]||[])[0],wanted=baselineSet.value==='largest'?'SD':baselineSet.value==='pems'?'PEMS03':first;const mae=name=>columns.findIndex(([dataset,metric])=>dataset===name&&metric==='MAE');return mae(wanted)>=0?mae(wanted):mae(first)})
// 基准行与自有运行混排：默认按上面的 MAE 降序（与论文表格一致，最好的在下面），点表头时改为按该列排序并覆盖默认顺序；同列最优/次优覆盖全部行。
const rows=computed(()=>{
  const items=result.value.rows.filter(r=>matches(term.value,...Object.values(r.label)))
  const {col,dir}=sort.value
  if(col>=0)return items.sort((a,b)=>a.values[col]==null?1:b.values[col]==null?-1:dir*(a.values[col]-b.values[col]))
  const order=defaultOrder.value
  return order<0?items:items.sort((a,b)=>(a.values[order]==null?1:0)-(b.values[order]==null?1:0)||b.values[order]-a.values[order])
})
// 基准条件只展示划分、标签与窗口；overall 是基准唯一可比的预测步，不再重复显示。
const baselineFilterText=computed(()=>String(baselineCatalog.value?.filter_text||result.value.baseline?.filter_text||'').replace(/\s*·\s*overall$/,''))
const baselineTip=r=>{const source=Object.values(r.sources||{}).flat().find(item=>item.origin==='baseline')||{};return '基准（文献）：不是本机运行，数值来自公开论文汇总 · '+(source.baseline_key||'来源待补')+(source.venue?' · '+[source.venue,source.year].filter(Boolean).join(' '):'')+(source.baseline_filter?' · 预设 '+source.baseline_filter:'')}
// 指标显示：保留两位小数时固定 toFixed(2)，否则沿用共享的千分位与最多四位小数。
const metricText=v=>typeof v==='number'&&Number.isFinite(v)?(digits.value===2?v.toFixed(2):num(v)):'—'
// 排序状态两种视图各存一份：按计划看的默认顺序由 defaultOrder 给出，自选合并表默认按第一列降序；点表头后改为按该列排序。
function sortBy(next){if(mode.value==='custom')customSort.value=next;else sort.value=next;cell.value=null}
// 自选合并表的列、行与提示：与按计划看共用同一个矩阵组件，行列、排序与标注口径完全一致。
const customMatrixColumns=computed(()=>custom.value.columns||[])
const customMatrixRows=computed(()=>custom.value.rows||[])
const customSortedRows=computed(()=>{const {col,dir}=customSort.value;if(col<0)return customMatrixRows.value;return [...customMatrixRows.value].sort((a,b)=>a.values[col]==null?1:b.values[col]==null?-1:dir*(a.values[col]-b.values[col]))})
const customLabels=computed(()=>Object.keys(customSortedRows.value[0]?.label||{}))
// 差值视图的指标名按页面口径标注 Δ 与百分点；n 列保持原名。
const customMetricLabel=metric=>metric==='n'?'n':cellView.value==='delta'?(metric==='MAPE'?'MAPE Δ (pp)':'Δ'+metric):(metric==='MAPE'?'MAPE (%)':metric)
function customCellTip(row,index){const [dataset,metric]=customMatrixColumns.value[index]||[];const seeds=row.seeds?.[dataset]||[];const conditions=row.conditions||[];const n=(row.n||{})[dataset];const sd=(row.sd||[])[index];const parts=[];if(dataset)parts.push(dataset+' '+customMetricLabel(metric));if(conditions.length)parts.push('条件：'+conditions.join('、'));if(typeof n==='number')parts.push('seed：'+(seeds.length?seeds.join('、'):'—')+'（n='+n+'）');else if(seeds.length)parts.push('seed：'+seeds.join('、'));if(row.servers?.length)parts.push('执行机：'+row.servers.map(hostName).join('、'));if(row.mixed)parts.push('跨执行机均值：参与同列最优/次优排名');if(typeof sd==='number')parts.push('标准差：±'+num(sd));if(row.note)parts.push(row.note);return parts.join('\n')}
// 全屏总表左侧的实验计划与实验ID列只服务「跨计划总表」；自选运行不补这两列。
const leadTitles=computed(()=>full.value&&mode.value==='all'?['实验计划','实验ID']:[])
function rowLead(row){if(!leadTitles.value.length)return[];const ids=rowRunIds(row);return [{text:rowPlanNames(row).join('、'),tip:rowPlanNames(row).join('、')},{text:ids.length?ids.join('、'):'—',tip:ids.join('、'),taskId:ids.length===1?runTaskId(row,ids[0]):'',runId:ids.length===1?ids[0]:''}]}
// 交给矩阵组件的行：补上任务入口、悬停提示与左侧附加列，两种视图共用同一份渲染。
const matrixRows=computed(()=>{
  const decorate=(row,lead)=>{const links=rowTaskLinks(row);return {...row,lead,clickable:links.length>0,tip:links.length===1?'打开该任务详情':links.length>1?'这一行对应多个任务，点击选择要打开的任务':''}}
  return mode.value==='custom'?customSortedRows.value.map(row=>decorate(row,[])):rows.value.map(row=>decorate(row,rowLead(row)))
})
const matrixColumns=computed(()=>mode.value==='custom'?customMatrixColumns.value:result.value.columns)
const matrixLabels=computed(()=>mode.value==='custom'?customLabels.value:labels.value)
const matrixSort=computed(()=>mode.value==='custom'?customSort.value:sort.value)
const matrixDelta=computed(()=>mode.value==='custom'&&cellView.value==='delta')
const matrixMetricLabel=computed(()=>mode.value==='custom'?customMetricLabel:null)
const matrixCellTip=(row,index)=>mode.value==='custom'?customCellTip(row,index):(row.origin==='baseline'?baselineTip(row):'点击查看这一格对应的来源运行：seed、服务器、输入输出窗口、核验状态与原件路径')
function pickCell({row,col,rowRef}){if(rowRef.origin==='baseline')return;cell.value=cell.value&&cell.value.row===row&&cell.value.col===col?null:{row,col}}
const activeSources=computed(()=>{if(!cell.value)return null;const row=matrixRows.value[cell.value.row];const column=matrixColumns.value[cell.value.col];const dataset=column?column[0]:'';return row&&dataset?{dataset,items:row.sources?.[dataset]||[]}:null})
const pendingGroups=computed(()=>{const order=[['missing_metrics','缺指标'],['output_ambiguous','归属待核对'],['missing_metadata','缺元数据'],['no_runs','没有运行']];const items=result.value.pending||[];return order.map(([key,label])=>({key,label,items:items.filter(item=>item.category===key)})).filter(group=>group.items.length)})
const pendingTotal=computed(()=>(result.value.pending||[]).length)
// 全屏视图在最左侧补「实验计划」「实验ID」两列：自有运行行取来源运行所属计划与运行编号，基准行标注文献基准、实验ID 留破折号。
const planTitleOf=id=>props.board.plans.find(p=>p.plan_id===id)?.title||id
const rowPlanNames=row=>row.origin==='baseline'?['文献基准']:[...new Set(Object.values(row.sources||{}).flat().flatMap(s=>s.plan_ids?.length?s.plan_ids:[plan.value?.plan_id||f.plan]).filter(Boolean))].map(planTitleOf)
const rowRunIds=row=>row.origin==='baseline'?[]:[...new Set(Object.values(row.sources||{}).flat().map(s=>s.run_id).filter(Boolean))]
const runTaskId=(row,runId)=>(Object.values(row.sources||{}).flat().find(s=>s.run_id===runId)||{}).task_id
// 指标矩阵行的任务入口：来源只有一个任务时 Model 单元格直接打开任务详情，多任务时先列出候选，文献基准不跳转。
const rowPicker=ref(null)
// 切换计划、模式或刷新数据时自动收起多任务候选，避免旧弹窗残留。
watch([()=>props.revision,()=>props.initialQuery],()=>{rowPicker.value=null})
function openRowTask(row){const links=rowTaskLinks(row);if(links.length===1)emit('openTask',links[0].task_id,links[0].run_id);else if(links.length>1)rowPicker.value={model:row.label?.Model||'',links}}
// 待补项标题：正文只留一行按原因计数的摘要，取占比最高的原因（并列取固定顺序靠前者），明细仍按全部原因分组展开。
const pendingLead=computed(()=>pendingGroups.value.reduce((a,b)=>!a||b.items.length>a.items.length?b:a,null))
const pendingLine=computed(()=>pendingLead.value?pendingLead.value.items.length+' 条'+pendingLead.value.label:'')
// 口径说明收进悬停：只解释「进入矩阵」的条件与待补项的口径；核验记录已停用，不再参与统计。
const pendingTip=computed(()=>{const base='「有指标」只表示运行登记了完整的 MAE/MAPE/RMSE，会进入上面的矩阵。核验记录暂不参与判定，没有核验记录的运行同样显示。';return pendingLead.value&&pendingTotal.value>pendingLead.value.items.length?base+'摘要只列条数最多的原因，其余待补项按原因列在展开后的明细里。':base})
const runRows=computed(()=>props.board.tasks.flatMap(t=>t.runs.map(r=>({task:t,run:r}))).filter(({task,run})=>(!f.server||run.server_id===f.server)&&(!f.dataset||task.dataset===f.dataset)&&(!f.model||task.model===f.model)&&(!f.status||statusMatch(run.status,f.status))&&runInRange(run)&&matches(term.value,task.name,run.run_id,task.dataset,task.model)))
// 运行记录的行身份只留模型 · 条件 · seed；同一身份在列表里出现多次时补运行号短号，保证逐条可区分。
const runIdentity=(task,run)=>[task.model,task.condition||task.name,task.seed==null?'':'seed '+task.seed].filter(Boolean).join(' · ')||task.name||run.run_id
const runIdentityMap=computed(()=>{const text=new Map(),counts={};runRows.value.forEach(({task,run})=>{const value=runIdentity(task,run);text.set(run.run_id,value);counts[value]=(counts[value]||0)+1});runRows.value.forEach(({run})=>{const value=text.get(run.run_id);if(counts[value]>1)text.set(run.run_id,value+' · '+shortId(run.run_id))});return text})
const runIdentityText=(task,run)=>runIdentityMap.value.get(run.run_id)||runIdentity(task,run)
// 轮次、服务器与结果不再占列，收进行身份悬停；指标与时间仍按各自的列展示。
const runRowTip=(task,run)=>[task.name,'运行 '+shortId(run.run_id),'服务器 '+hostName(run.server_id),'状态 '+statusName(run.status),'轮次 '+(run.epoch??'—')+(run.epoch_budget?' / '+run.epoch_budget:''),run.metrics?'已登记 MAE/MAPE/RMSE':'没有登记指标'].join(' · ')
// 状态筛选项按显示文案合并：completed 与 audit_passed 都显示「已完成」，只出现一项，选中后两种状态都命中；候选项取全部运行的登记状态，因为同一任务的不同运行可能状态不同。
const runStatusChoices=computed(()=>statusOptions(props.board.tasks.flatMap(t=>t.runs.map(r=>r.status))))
// 运行记录表：开始时间取运行状态文件登记的值，结束时间优先取日志里的真实收尾时刻、缺失时退回看板记录时间，耗时由两者差值算出；取不到就显示破折号。
const runOverall=(run,metric)=>{const value=run.metrics?.overall?.[metric];return typeof value==='number'&&Number.isFinite(value)?value:null}
// 运行记录指标与合并表同口径：默认保留两位小数，取消后沿用原始精度；排序仍按原始值。
const runMetricText=(run,metric)=>{const value=runOverall(run,metric);if(value==null)return '—';const shown=metric==='MAPE'?value*100:value;return digits.value===2?shown.toFixed(2):num(shown)}
const runStarted=run=>clockTime(run.started_at)
const runFinished=run=>clockTime(runEnd(run))
const runCost=run=>durationText(run.started_at,runEnd(run))
const runStartTip=run=>!run.started_at?'运行记录没有登记开始时间，不用采样时间代替':/(?:Z|[+-]\d{2}:?\d{2})$/.test(String(run.started_at))?'运行状态文件登记的开始时间，已换算为北京时间':'运行状态文件登记的开始时间，原值缺少时区标记，按原样显示'
// 真实收尾时刻来自运行日志：审计完成时间或已停下阶段的状态文件更新时间；都取不到时才退回看板记录时间。
const runRealEnd=run=>run.finished_at||run.audit_meta?.finished_at||''
const runEndTip=run=>runEnd(run)?(runRealEnd(run)?'结束时间取运行日志登记的真实收尾时刻（审计完成时间或执行状态文件最后更新时间）':'日志里没有收尾时刻，退回看板最近记录时间；用于估算耗时，不是精确收尾时刻'):'运行尚未结束，没有结束时间'
const runCostTip=run=>runCost(run)?'开始到结束的时间差，结束时间优先取日志登记的真实收尾时刻；超过一天按天与小时显示':'开始或结束时间缺失，无法计算耗时'
const runCostMs=run=>{const from=timeValue(run.started_at),to=timeValue(runEnd(run));return from==null||to==null||to<from?null:to-from}
// 开始时间范围按北京时间的日期比较：带时区标记的换算成北京日期，缺标记的按原值日期；设了范围时没有开始时间的运行不显示。
const shanghaiDay=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'})
const runStartDay=run=>{const text=String(run.started_at||''),parsed=/^(\d{4})-(\d{2})-(\d{2})/.exec(text);if(!parsed)return '';if(!/(?:Z|[+-]\d{2}:?\d{2})$/.test(text))return parsed[1]+'-'+parsed[2]+'-'+parsed[3];const date=new Date(text);if(Number.isNaN(date.getTime()))return '';const parts=Object.fromEntries(shanghaiDay.formatToParts(date).map(part=>[part.type,part.value]));return parts.year+'-'+parts.month+'-'+parts.day}
const runInRange=run=>{if(!f.from&&!f.to)return true;const day=runStartDay(run);return !!day&&(!f.from||day>=f.from)&&(!f.to||day<=f.to)}
// 表头排序：空值恒沉底，同值按运行编号定序，避免刷新后同值行来回换位。
const runRowsSorted=computed(()=>sortRows(runRows.value,runSort.value,{dataset:({task})=>task.dataset,status:({run})=>statusName(run.status),start:({run})=>timeValue(run.started_at),cost:({run})=>runCostMs(run),mae:({run})=>runOverall(run,'MAE'),mape:({run})=>runOverall(run,'MAPE'),rmse:({run})=>runOverall(run,'RMSE')},({run})=>run.run_id))
const runSortBy=key=>{runSort.value=nextSort(runSort.value,key)}
// 自选导出的格式与按计划看同一套列：合并表是主产物，逐运行明细仍留在 Excel 与 JSON 里。
const customFormats=()=>[['custom','合并表 Excel','与页面合并表同构：按数据集并排 MAE/MAPE/RMSE，跟随服务器口径与合并开关；开启标准差时单元格两行，另附逐运行证据页与差值页'],['csv','合并表 CSV','按页面合并表的列序导出，缺值留空，便于再计算；开启标准差时写「值±sd」'],['latex','LaTeX 表格','论文用 LaTeX 片段，标签中的特殊字符会转义；开启标准差时写 $\\pm$'],['markdown','Markdown 表格','按页面当前列序、排序与小数位生成 GFM 表格，同列最优加粗、次优下划线；跨机均值行不参与标注'],['json','来源 JSON','完整自选快照，包含合并表、逐运行来源、seed 列表、来源机器、合并的 condition、标准差、跳过原因与基准口径']]
const exportFormats=computed(()=>mode.value==='custom'?customFormats():[['plan','逐计划 Excel','每份有结果的计划各占一个 sheet，共享基准在各表复用'],['merged','合并 Excel','所有所选计划汇成一张总表，共享运行只计一次'],['csv','逐运行 CSV','按任务并集逐运行导出，便于逐运行分析'],['json','来源 JSON','本次筛选、来源运行、跳过原因与待补项'],['latex','LaTeX 表格','论文用 LaTeX 表格，标签中的特殊字符会转义'],['markdown','Markdown 表格','按页面矩阵的列顺序、当前排序与两位小数生成 GFM 表格，同列最优加粗、次优下划线']])
const customDatasets=computed(()=>[...new Set((customMatrixColumns.value||[]).map(([dataset])=>dataset))])
const exportScope=computed(()=>{if(mode.value==='custom')return '当前范围：自选 '+customRuns.value.length+' 条运行 · '+scopeLabel(customScopeShown.value)+' · 数据集 '+(customDatasets.value.join('、')||'—')+(custom.value.baseline&&baselineModels.value.length?' · 基准（文献） '+custom.value.baseline.title+' '+baselineModels.value.length+' 个模型':'')+(customModelPicks.value.length?' · 实验模型 '+customModelPicks.value.join('、'):'')+(customDatasetPicks.value.length?' · 数据集筛选 '+customDatasetPicks.value.join('、'):'')+(customSeedPicks.value.length?' · seed '+customSeedPicks.value.join('、'):'')+(customBaseline.value?' · 基准运行 '+(baseId.value?shortId(baseId.value):'未选择')+' · '+(cellView.value==='delta'?'差值视图，MAPE 按百分点':'数值视图'):' · 只看数值，不算差值')+' · 服务器 '+(customMerge.value?'合并':'分行')+'（'+(customServerPicks.value.length===1?hostName(customServerPicks.value[0]):'全部')+'）'+(customIgnoreCondition.value?' · 忽略 condition':'')+(customStd.value?' · 显示标准差':'');const range=mode.value==='all'?(picked.value===null?'全部参与对比的计划（'+comparisonPlans.value.length+' 份）':scopePlans.value.length?scopePlans.value.map(p=>p.title).join('、'):'未选择计划'):(plan.value?plan.value.title+'（'+plan.value.plan_id+'）':'未选择计划');const baseline=baselineSet.value&&baselineModels.value.length?' · 基准（文献） '+baselineName(baselineSet.value)+' '+baselineModels.value.length+' 个模型':' · 不含文献基准';const experiment=experimentModels.value.length?' · 实验模型 '+experimentModels.value.join('、'):'';const seeds=seedPicks.value.length?' · Seed '+seedPicks.value.join('、'):'';return '当前范围：'+range+' · '+scopeName.value+' · 数据集 '+(f.dataset||'全部')+' · 服务器 '+(f.server?hostName(f.server):'全部')+baseline+experiment+seeds})
function exportQuery(format){if(mode.value==='custom'){const query=new URLSearchParams({mode:'custom',format,runs:customRuns.value.join(','),baseline:customBaseline.value?'1':'0',scope:customScopeShown.value,cview:customLayout.value,digits:String(digits.value),custom_view:cellView.value});if(customBaseline.value&&baseId.value)query.set('base',baseId.value);if(baselineSet.value){query.set('bset',baselineSet.value);if(baselineModels.value.length)query.set('bmodels',baselineModels.value.join(','))}if(customModelPicks.value.length)query.set('models',customModelPicks.value.join(','));if(customDatasetPicks.value.length)query.set('datasets',customDatasetPicks.value.join(','));if(customSeedPicks.value.length)query.set('seeds',customSeedPicks.value.join(','));if(customMerge.value)query.set('smerge','1');query.set('icond',customIgnoreCondition.value?'1':'0');if(customServerPicks.value.length===1)query.set('server',customServerPicks.value[0]);if(customStd.value)query.set('std','1');return query}const query=new URLSearchParams({mode:mode.value,format,horizon:f.horizon});if(f.dataset)query.set('dataset',f.dataset);if(f.server)query.set('server',f.server);if(mode.value==='all'){if(picked.value!==null)query.set('plans',picked.value.join(',')||'-')}else query.set('plan',f.plan);if(baselineSet.value&&baselineModels.value.length){query.set('baseline',baselineSet.value);query.set('baseline_models',baselineModels.value.join(','))}if(experimentModels.value.length)query.set('model',experimentModels.value.join(','));if(datasetPicks.value.length)query.set('datasets',datasetPicks.value.join(','));if(seedPicks.value.length)query.set('seeds',seedPicks.value.join(','));if(format==='markdown'){const column=sort.value.col>=0?sort.value.col:defaultOrder.value;if(column>=0){query.set('sort_col',String(column));query.set('sort_dir',sort.value.col>=0&&sort.value.dir>0?'asc':'desc')}query.set('digits',String(digits.value))}return query}
async function download(format){
  if(exporting.value||(mode.value==='plan'&&!f.plan)||(mode.value==='all'&&!scopePlans.value.length)||(mode.value==='custom'&&!customRuns.value.length))return
  exporting.value=true
  try{
    const query=exportQuery(format);if(activeViewId.value)query.set('view_id',activeViewId.value)
    const response=await fetch('/api/export?'+query)
    if(!response.ok){let cause='HTTP '+response.status;try{cause=JSON.parse(await response.text()).error||cause}catch(e){}throw Error(cause)}
    const blob=await response.blob()
    const match=/filename="([^"]+)"/.exec(response.headers.get('Content-Disposition')||'')
    const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=match?match[1]:'comparison';document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),10000)
  }catch(e){error.value='导出失败：'+e.message}finally{exporting.value=false}
}
// 全屏查看的可用性按表格实际溢出判定：只有放不下时才给入口，避免窄表也出现无意义的按钮。
const wrapEl=ref(null),overflow=ref(false)
// 逐运行表的列宽拖拽：合并表与按计划看共用矩阵组件，组件内部各自管理列宽。
const {colWidths:runColWidths,style:runColStyle,startResize:startRunResize}=useColumnResize({columns:()=>customLead.value+customColumns.value.length,sources:()=>[mode.value,customBaseline.value,windowVariedFlag.value]})
let resizeObserver=null
function measureOverflow(){const el=wrapEl.value;overflow.value=!!el&&el.scrollWidth>el.clientWidth+2}
onMounted(()=>{resizeObserver=new ResizeObserver(measureOverflow);if(wrapEl.value)resizeObserver.observe(wrapEl.value);measureOverflow()})
onUnmounted(()=>{resizeObserver?.disconnect();document.body.classList.remove('view-full')})
watch(wrapEl,el=>{if(!resizeObserver)return;resizeObserver.disconnect();if(el)resizeObserver.observe(el);nextTick(measureOverflow)})
watch([rows,custom,runRows,()=>f.dataset,()=>f.horizon],()=>nextTick(measureOverflow))
watch(full,value=>{document.body.classList.toggle('view-full',value);nextTick(measureOverflow)},{immediate:true})
// 查看方式或列数变化时由 useColumnResize 回到按内容自适应；搜索只筛行，不影响已锁定的列宽。全屏与普通视图共用同一份宽度。
// 默认布局说明收进表头悬停，正文不再单独占一行；计划正文声明的 comparison 规则仍由表格下方的规则块展示。
const layoutTip=computed(()=>{const rules=plan.value?.comparison_rules;return rules&&(rules.factors?.length||rules.seeds?.length)?'对比口径来自计划正文声明的 comparison 规则，与导出命令使用同一套解析结果':'未声明 comparison 规则：对比表按默认布局（模型 + 条件）并排各数据集，同方案多 seed 逐条展开'})
</script>
<template><div class="seg inline mode mode-seg" v-if="!full"><button :class="{on:mode==='plan'}" v-tip="'指标矩阵：左侧单选一份计划看该计划的对比表，或切到多选把多份计划合并成一张矩阵；同一运行只计一次，来源里标明所属计划'" @click="mode='plan'">按计划看</button><button :class="{on:mode==='runs'}" v-tip="'按运行记录查看：逐条运行列出状态、开始与结束时间、耗时与总体指标'" @click="mode='runs'">运行记录</button><button :class="{on:mode==='views'}" v-tip="'成果视图：列出已保存的取数状态，一条视图对应 draft.md 的一张图表；保存过取数口径的视图可一键回放，图件视图另登记出处与复现入口'" @click="mode='views'">成果视图</button><button :class="{on:mode==='custom'}" v-tip="'自选运行：从任务库挑运行并指定基准，核对数据集、执行机、窗口、seed 和训练预算后看候选 − 基准的差值'" @click="mode='custom'">自选运行</button></div>
<Modal v-if="saveOpen" :title="editingView?'更新成果视图':'保存为成果视图'" @close="saveOpen=false"><form @submit.prevent="submitSave"><div class="fields"><label>视图编号<input v-model.trim="saveForm.view_id" :disabled="!!editingView" required></label><label>来源类型<select v-model="saveForm.source_kind"><option value="board">看板视图</option><option value="script">脚本视图</option></select></label><label class="span">标题<input v-model.trim="saveForm.title" :placeholder="saveForm.view_id" required></label><label class="span">图表定位<input v-model.trim="saveForm.draft_ref" placeholder="如 5.3 节图 3；留空表示尚未对应图表"></label><label class="span">生成脚本<input v-model.trim="saveForm.script" placeholder="可选，工作区相对路径"></label><label class="span">证据原件<input v-model.trim="saveForm.evidence" placeholder="可选，工作区相对路径"></label><label class="span">预览图<input v-model.trim="saveForm.preview" placeholder="可选，工作区相对路径"></label><label class="span">备注<textarea v-model="saveForm.note" rows="3"></textarea></label></div><p class="muted">保存的是取数口径，不冻结当前数值；任务库重扫后按最近采样回放。图件视图另有生成脚本与证据路径，图表内容以脚本复现为准。</p><p class="warn" v-if="saveDrift">当前取数状态与这条视图已保存的口径不同，提交后会更新为该状态。</p><p class="error" v-if="saveError" role="alert">{{saveError}}</p><div class="actions"><button class="primary" :disabled="saveBusy||mode==='views'">{{editingView?'更新成果视图':'保存为成果视图'}}</button></div></form></Modal>
<template v-if="mode==='views'"><ResultViews :views="views" :active-id="activeViewId" :missing-id="q.view_id&&!views.some(v=>v.view_id===q.view_id)?q.view_id:''" @open="openView" @saved="emit('saved')"/></template>
<template v-else-if="mode==='runs'"><div class="filters" v-if="!full"><label class="search"><Search/><input v-model="term" placeholder="搜索任务、运行编号或数据集"></label><select v-model="f.server" aria-label="服务器"><option value="">服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select><select v-model="f.dataset" aria-label="数据集"><option value="">数据集</option><option v-for="v in options('dataset')" :value="String(v)">{{v}}</option></select><select v-model="f.model" aria-label="模型"><option value="">模型</option><option v-for="v in options('model')" :value="String(v)">{{v}}</option></select><select v-model="f.status" aria-label="状态"><option value="">状态</option><option v-for="v in runStatusChoices" :value="v">{{v}}</option></select><label class="date-range" v-tip="'按运行登记的开始时间筛北京时间的日期范围；设了范围时没有开始时间的运行不显示'"><input type="date" v-model="f.from" aria-label="开始时间起"><span>至</span><input type="date" v-model="f.to" aria-label="开始时间止"></label></div>
<div class="section-title"><h2>运行记录</h2><span class="count">{{runRows.length}}</span><button class="text-btn" v-if="overflow&&!full" v-tip="'运行记录表在窗口里放不下时打开占满窗口的查看页；URL 带 full=1 可直接访问'" @click="full=true">全屏查看</button><button class="text-btn" v-if="full" v-tip="'退出全屏查看，回到原视图并保留当前筛选'" @click="full=false">返回</button></div>
<div class="table-wrap" ref="wrapEl" v-if="runRows.length"><table class="runs"><thead><tr><th>任务</th><th><SortHead label="数据集" field="dataset" :sort="runSort" @sort="runSortBy"/></th><th><SortHead label="状态" field="status" :sort="runSort" @sort="runSortBy"/></th><th><SortHead label="开始时间" field="start" :sort="runSort" @sort="runSortBy"/></th><th>结束时间</th><th><SortHead label="耗时" field="cost" :sort="runSort" @sort="runSortBy"/></th><th class="num-col"><SortHead label="MAE" field="mae" :sort="runSort" @sort="runSortBy"/></th><th class="num-col"><SortHead label="MAPE" field="mape" :sort="runSort" @sort="runSortBy"/></th><th class="num-col"><SortHead label="RMSE" field="rmse" :sort="runSort" @sort="runSortBy"/></th></tr></thead><tbody><tr v-for="{task,run} in runRowsSorted" :key="run.run_id"><td><button class="link" v-tip="runRowTip(task,run)" @click="$emit('openTask',task.task_id,run.run_id)">{{runIdentityText(task,run)}}</button></td><td class="nowrap">{{task.dataset||'—'}}</td><td class="nowrap">{{statusName(run.status)}}</td><td class="nowrap" v-tip="runStartTip(run)">{{runStarted(run)||'—'}}</td><td class="nowrap" v-tip="runEndTip(run)">{{runFinished(run)||'—'}}</td><td class="nowrap" v-tip="runCostTip(run)">{{runCost(run)||'—'}}</td><td class="number" v-tip="'该运行的 overall MAE；没有登记时留空'">{{runMetricText(run,'MAE')}}</td><td class="number" v-tip="'该运行的 overall MAPE，已换算成百分数；没有登记时显示破折号'">{{runMetricText(run,'MAPE')}}</td><td class="number" v-tip="'该运行的 overall RMSE；没有登记时留空'">{{runMetricText(run,'RMSE')}}</td></tr></tbody></table></div><p v-else class="empty-inline">没有符合条件的运行</p></template>
<template v-else-if="mode==='custom'"><div class="filters" v-if="!full"><label class="digits-switch" v-tip="'只显示这个预测步的指标：Overall 是全部预测步的平均，Horizon N 只看第 N 步；合并表与按运行视图都按这一步取数'"><span>预测步</span><select :value="customScopeShown" aria-label="预测步" @change="customScope=$event.target.value"><option v-for="scope in custom.scopes" :key="scope" :value="scope">{{scopeLabel(scope)}}</option></select></label><div class="baseline-controls"><BaselineControls :set="baselineSet" :models="baselineModels" :catalog="baselineCatalog" :busy="baselineBusy" :error="baselineError" @update:set="baselineSet=$event" @update:models="baselineModels=$event"/><div class="baseline-models"><ResultFilterMenus :models="customModelChoices" :picked="customModelPicks" :datasets="customDatasetChoices" :dataset-picks="customDatasetPicks" :seeds="customSeedChoices" :seed-picks="customSeedPicks" :servers="Object.keys(hosts)" :server-picks="customServerPicks" @update:picked="customModelPicks=$event" @update:datasets="customDatasetPicks=$event" @update:seed-picks="customSeedPicks=$event" @update:server-picks="customServerPicks=$event"/></div></div><label class="digits-switch" v-tip="'勾选=跨执行机聚合成一行，服务器列收起，参与聚合的 seed 数与执行机写在指标悬停里；不勾=旧、新服务器分别成行，便于看同机结果'"><input type="checkbox" :checked="customMerge" @change="customMerge=$event.target.checked"><span>合并</span></label><label class="digits-switch" v-tip="'显示各 seed 均值的样本标准差（n−1）：单元格第二行小字 ±x.xx，不足两个样本不显示'"><input type="checkbox" :checked="customStd" @change="customStd=$event.target.checked"><span>显示标准差</span></label><label class="digits-switch" v-tip="'勾选后同一模型的不同 condition 在无冲突时合成一行；某模型在任一数据集上有多个 condition 时仍按 condition 分行，悬停说明原因'"><input type="checkbox" :checked="customIgnoreCondition" @change="customIgnoreCondition=$event.target.checked"><span>忽略 condition</span></label></div>
<div class="results" :class="{full}" :style="planGridStyle"><aside class="plan-dir" v-if="!full"><span class="col-grip plan-grip" role="separator" aria-orientation="vertical" aria-valuemin="220" aria-valuemax="520" :aria-valuenow="planWidth" tabindex="0" aria-label="调整左栏宽度，双击或按 Home 复位" v-tip="'拖动调整左栏宽度；双击或按 Home 复位，左右方向键微调 16，按住 Shift 调 64'" @pointerdown="startPlanResize" @dblclick="resetPlanWidth" @keydown="keyboardPlanWidth"></span><div class="dir-actions"><span>{{customRuns.length}} 条已选</span><button class="text-btn" v-tip="'清空自选集合'" @click="clearRuns">清空</button></div><label class="search"><Search/><input v-model="runTerm" placeholder="搜索任务、模型、条件、seed、状态或服务器" v-tip="'搜索词写进地址栏，刷新与分享仍保留'"></label><div class="list-filters"><label class="switch-line" v-tip="'只列出登记了完整 overall MAE/MAPE/RMSE 的运行；只决定能勾谁，不影响差值与导出'"><input type="checkbox" v-model="runPickAll"><span>只看有指标</span></label><label class="switch-line" v-tip="'只列出 seed、输入输出窗口与训练预算都已登记的运行；只决定能勾谁'"><input type="checkbox" v-model="runPickComplete"><span>只看元数据齐全</span></label><label class="switch-line" v-if="customBaseline&&baseId" v-tip="'只列出与当前基准同执行机、同 seed 的候选；只决定能勾谁'"><input type="checkbox" v-model="runPickSameBase"><span>只看同机同 seed</span></label></div><div class="dir-actions pick-bulk" v-if="runOptions.length"><button class="text-btn" v-tip="'勾选当前列出的全部候选；全选不等于可配对，配对仍按基准逐条判定'" @click="pickListed(false)">全选</button><button class="text-btn" v-tip="'反选当前列出的候选：已勾选的取消，未勾选的加入'" @click="pickListed(true)">反选</button><span class="muted" v-if="runOptionsTotal>LIST_HINT">共 {{runOptionsTotal}} 条，可用搜索或筛选缩小</span></div><div class="base-pick" v-if="customBaseline"><span>基准</span><select :value="baseId" aria-label="差值基准" v-tip="'基准单选且必须在已选集合内；差值按候选减基准计算'" @change="setBase($event.target.value)"><option v-if="!customRuns.length" value="">未选择运行</option><option v-for="id in customRuns" :key="id" :value="id">{{id}}</option></select></div><p class="warn base-warn" v-if="customBaseline&&baseNotice">{{baseNotice}}<button class="text-btn" @click="baseNotice=''">知道了</button></p><div class="plan-list"><label v-for="{task,run} in runOptions" :key="run.run_id" class="pick" :class="{on:customRuns.includes(run.run_id)}" v-tip="'勾选后加入对比；基准在下方或右侧表格里指定'"><input type="checkbox" :checked="customRuns.includes(run.run_id)" @change="toggleRun(run.run_id)"><b>{{task.name}}</b><small :title="run.run_id">{{shortId(run.run_id)}} · {{task.model||'—'}} · seed {{task.seed??'—'}} · {{hostName(run.server_id)}}</small></label><p class="muted" v-if="runListState==='loading'">正在读取任务库…</p><p class="muted" v-else-if="runListState==='empty'">任务库为空，先到任务页同步实验记录</p><p class="pick-empty" v-else-if="runListState==='none'"><span class="muted">没有匹配的运行</span><button class="text-btn" @click="clearListFilters">清除筛选</button></p></div></aside>
<div class="plan-main"><label class="plan-select run-add" v-if="!full">加入运行<select @change="addRun($event.target.value)"><option value="">选择运行</option><option v-for="{task,run} in runOptions" :value="run.run_id">{{shortId(run.run_id)}} · {{task.name}}</option></select></label>
<div class="plan-head"><div><h2>自选运行</h2></div><div class="head-actions"><div class="seg inline custom-layout" v-tip="'合并表与按计划看同构：行是模型 × 条件，列按数据集并排 MAE/MAPE/RMSE；按运行逐条视图只在核查配对与窗口时用'"><button :class="{on:customLayout==='matrix'}" @click="customLayout='matrix'">合并</button><button :class="{on:customLayout==='runs'}" @click="customLayout='runs'">按运行</button></div><label class="digits-switch" v-tip="'勾选「差值对比模式」后把第一条运行设为基准，判配对并显示候选减基准的差值；不勾选只并排原值'"><input type="checkbox" :checked="customBaseline" @change="customBaseline=$event.target.checked"><span>差值对比模式</span></label><div class="seg inline custom-view" v-if="customBaseline"><button :class="{on:customView==='delta'}" v-tip="'显示候选 − 基准；MAPE 差值按百分点'" @click="customView='delta'">差值</button><button :class="{on:customView==='value'}" v-tip="'显示各运行登记的原始指标；MAPE 为百分数'" @click="customView='value'">数值</button></div><label class="digits-switch" v-tip="'勾选后表内指标固定两位小数；取消则沿用原始精度'"><input type="checkbox" :checked="digits===2" @change="digits=$event.target.checked?2:0"><span>保留两位小数</span></label><button class="text-btn" v-if="overflow&&!full" v-tip="'宽表在窗口里放不下时打开占满窗口的查看页；URL 带 full=1 可直接访问'" @click="full=true">全屏查看</button><button class="text-btn" v-if="full" v-tip="'退出全屏查看，回到原视图并保留当前筛选'" @click="full=false">返回</button><button class="text-btn" v-if="customRuns.length" v-tip="'把当前取数状态、基准、预测步与差值/数值切换保存为一条成果视图；已有视图标记时为更新'" @click="openSave">{{editingView?'更新成果视图':'保存为成果视图'}}</button><details class="export-menu" v-if="customRuns.length"><summary v-tip="'按当前预测步、基准与基准集在服务端生成文件并下载，内容与页面合并表同源'">导出<ChevronDown/></summary><div class="export-body"><p class="muted">{{exportScope}}</p><button v-for="[format,label,tip] in exportFormats" :key="format" :disabled="exporting" v-tip="tip" @click="download(format)">{{label}}</button><small v-if="exporting" class="muted">正在生成…</small></div></details></div></div>
<div class="plan-meta" v-if="customLayout==='matrix'&&customMatrixRows.length"><span v-tip="'合并表与按运行视图都只取这一步'">预测步 {{scopeLabel(customScopeShown)}}</span><span>{{customDatasets.length}} 个数据集 · {{customMatrixRows.length}} 行</span><span v-if="custom.baseline" v-tip="'文献基准只并入本次响应，不写库；勾选的基准模型与自有运行参与同一列的最优/次优'">基准（文献） {{custom.baseline.title}} · {{baselineModels.length}} 个模型</span><span v-if="customModelPicks.length" v-tip="'实验模型筛选只保留勾选模型的运行行，文献基准行不受影响'">实验模型 {{customModelPicks.join('、')}}</span><span v-tip="'一个（模型 × 条件）一行：同一执行机同一 seed 的多条先取均值，seed 之间再聚成均值。合并开启时服务器列收起，参与聚合的 n、seed 列表与执行机都在指标悬停里说明；不合并时按执行机分行，跨机合并行同样参与最优/次优排名。勾选「忽略 condition」后同一模型无冲突时只保留一行，悬停列出合并的 condition'">口径：{{customMerge?'跨机合并':'新旧分行'}} · {{customServerPicks.length===1?hostName(customServerPicks[0]):'全部服务器'}}{{customIgnoreCondition?' · 忽略 condition':''}}{{customStd?' · 显示标准差':''}}</span><button class="text-btn" v-if="customLayout==='matrix'&&customMatrixRows.length" v-tip="'按当前自选范围（数据集、seed、服务器、合并与忽略 condition）与预测步画图：一张图只画一个指标，可切折线与柱状，点图例可隐藏某条'" @click="chartOpen=true">画图</button></div>
<details class="custom-notice" v-if="customNotice.length"><summary v-tip="'缺运行、缺指标与元数据不足要补登记或补运行；口径不同多为跨数据集、跨执行机或逐 seed 并排，属预期的不可差比'">{{customNoticeLine}}</summary><section v-for="group in customNotice" :key="group.key"><h3>{{group.label}} <span class="count">{{group.items.length}}</span></h3><p v-for="(item,i) in group.items" :key="i" :class="group.tone"><button class="link" v-if="item.run_id" v-tip="'打开该运行所在任务详情'" :title="item.run_id" @click="$emit('openTask',item.task_id,item.run_id)">{{shortId(item.run_id)}}</button><span>{{item.text}}</span></p></section></details>
<p class="muted" v-if="customBusy">正在读取自选运行…</p><p v-else-if="customError" class="error">{{customError}}</p>
<template v-else-if="customLayout==='matrix'"><div class="table-wrap comparison" ref="wrapEl" v-if="customMatrixColumns.length&&customMatrixRows.length"><ComparisonMatrix :columns="customMatrixColumns" :labels="customLabels" :rows="matrixRows" :digits="digits" :sort="matrixSort" :active="cell" :delta="matrixDelta" :std="customStd" :metric-label="customMetricLabel" :cell-tip="matrixCellTip" @sort="sortBy" @pick="pickCell" @model="openRowTask" @open-task="(task,run)=>$emit('openTask',task,run)"/></div><p v-else-if="!customRuns.length" class="empty-inline">在左侧勾选要对比的运行</p><p v-else class="empty-inline">没有可并排的指标</p>
<div class="source-panel" v-if="activeSources"><div class="source-head"><b>{{activeSources.dataset}} · 来源运行（{{activeSources.items.length}}）</b><button class="text-btn" v-tip="'收起来源明细'" @click="cell=null">收起</button></div><div class="source-list"><div class="source-card" v-for="s in activeSources.items" :key="s.run_id"><div class="source-top"><button class="link" v-tip="'打开该运行所在任务详情，可看原始指标'" :title="s.run_id" @click="$emit('openTask',s.task_id,s.run_id)">{{shortId(s.run_id)}}</button><Tag v-if="s.status" :value="s.status"/></div><dl class="facts source-facts"><dt>数据集</dt><dd>{{s.dataset}}</dd><dt>模型</dt><dd>{{s.model}}</dd><dt>条件</dt><dd>{{s.condition||s.name||'—'}}</dd><dt>Seed</dt><dd>{{s.seed??'—'}}</dd><dt>服务器</dt><dd>{{hostName(s.server_id)}}</dd><dt>窗口</dt><dd>{{windowText(s)}}（{{s.scope}}）</dd><dt>原件</dt><dd><code>{{s.result_path||'—'}}</code></dd><dt>核验文件</dt><dd><code>{{s.audit_path||'—'}}</code></dd></dl></div></div></div>
<details class="other pending" v-if="custom.skipped?.length"><summary>未进入合并表 {{custom.skipped.length}} 条</summary><section><p v-for="item in custom.skipped" :key="item.run_id" class="muted"><button class="link" v-if="item.task_id" v-tip="'打开该运行所在任务详情'" :title="item.run_id" @click="$emit('openTask',item.task_id,item.run_id)">{{shortId(item.run_id)}}</button><span>{{item.reason}}</span></p></section></details>
<details class="other pending" v-if="custom.note"><summary>口径说明</summary><p class="muted">{{custom.note}}</p></details></template>
<template v-else><div class="table-wrap comparison custom-table" ref="wrapEl" v-if="customColumns.length&&custom.runs.length"><table :style="runColStyle" @pointerdown="startRunResize"><colgroup v-if="runColWidths"><col v-for="(width,i) in runColWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th>运行<span class="col-grip"></span></th><th v-if="customBaseline">角色<span class="col-grip"></span></th><th>Seed<span class="col-grip"></span></th><th v-if="customBaseline">配对<span class="col-grip"></span></th><th>数据集<span class="col-grip"></span></th><th>服务器<span class="col-grip"></span></th><th>时间<span class="col-grip"></span></th><th v-if="windowVariedFlag">窗口<span class="col-grip"></span></th><th class="num-col" v-for="[scope,metric] in customColumns" :key="scope+metric"><span>{{scopeLabel(scope)}}<small>{{metric==='MAPE'?(cellView==='delta'?'MAPE Δ (pp)':'MAPE (%)'):(cellView==='delta'?'Δ'+metric:metric)}}</small></span><span class="col-grip"></span></th></tr></thead><tbody><tr v-for="row in custom.runs" :key="row.run_id" :class="{base:isBase(row)}"><td><button class="link" v-tip="'打开该运行所在任务详情'" @click="$emit('openTask',row.task_id,row.run_id)">{{shortId(row.run_id)}}</button><small>{{row.model||'—'}} · {{row.condition||row.name||'—'}}</small><small class="row-actions"><button class="text-btn" v-if="customBaseline&&!isBase(row)" v-tip="'把这条运行设为差值基准'" @click="setBase(row.run_id)">设为基准</button><button class="text-btn" v-tip="'从自选集合移除'" @click="toggleRun(row.run_id)">移除</button></small></td><td v-if="customBaseline"><span class="tag" :class="{green:isBase(row),amber:!row.baseline&&!row.paired&&pairTone(row)!=='unknown',unknown:!row.baseline&&!row.paired&&pairTone(row)==='unknown'}" v-tip="'相对本次基准的身份：基准、候选或未配对；运行状态 '+statusName(row.status)">{{isBase(row)?'基准':(row.paired?'候选':'未配对')}}</span></td><td class="nowrap">{{row.seed??'—'}}<small v-if="customBaseline&&row.duplicate_seed">同 seed 多条</small></td><td class="pair-cell" v-if="customBaseline"><span :class="pairTone(row)&&'pair-'+pairTone(row)" v-tip="row.pair_reason||'数据集、执行机、窗口、seed 和训练预算一致；训练配置及单因素差异仍须核对'">{{isBase(row)?'—':(row.paired?'基础条件一致':row.pair_reason)}}</span><small class="gap" v-if="rowGaps(row).length">缺 {{rowGaps(row).map(scopeLabel).join('、')}}</small></td><td>{{row.dataset||'—'}}</td><td :class="{cross:customBaseline&&basePick&&basePick.run.server_id!==row.server_id}" v-tip="customBaseline?'与基准不同执行机时标出：跨机结果不能直接配对':'这条运行的实际执行机；合并表按同一口径分行或聚合'">{{hostName(row.server_id)}}</td><td class="nowrap" v-tip="'运行登记的开始时间，作为证据保留；缺失时显示破折号'">{{clockTime(row.started_at)||'—'}}</td><td class="nowrap" v-if="windowVariedFlag">{{windowText(row)}}</td><td v-for="[scope,metric] in customColumns" :key="scope+metric" class="number cell" :class="{best:customRank(row,scope,metric)==='best',second:customRank(row,scope,metric)==='second'}" v-tip="customTip(row,scope)">{{customCellText(row,scope,metric)}}</td></tr></tbody></table></div><p v-else-if="!customRuns.length" class="empty-inline">在左侧勾选要对比的运行</p><p v-else class="empty-inline">没有可并排的 horizon</p>
<details class="other pending" v-if="custom.note"><summary>口径说明</summary><p class="muted">{{custom.note}}</p></details></template><Modal v-if="chartOpen" title="指标对比图" @close="chartOpen=false"><MetricChart :columns="customMatrixColumns" :rows="matrixRows" :digits="digits"/></Modal></div></div></template>
<template v-else><div class="filters" v-if="!full"><label class="search"><Search/><input v-model="term" placeholder="搜索矩阵里的模型、条件或 run" v-tip="'搜索矩阵里的模型、条件或 run'"></label><label class="digits-switch" v-tip="'只显示这个预测步的指标：Overall 是全部预测步的平均，Horizon N 只看第 N 步'"><span>预测步</span><select v-model="f.horizon" aria-label="预测步"><option value="-1">Overall</option><option v-for="h in horizons" :value="String(h)">Horizon {{h}}</option></select></label><div class="baseline-controls"><BaselineControls :set="baselineSet" :models="baselineModels" :catalog="baselineCatalog" :busy="baselineBusy" :error="baselineError" @update:set="baselineSet=$event" @update:models="baselineModels=$event"/><div class="baseline-models"><ResultFilterMenus :models="experimentChoices" :picked="experimentModels" :datasets="datasetChoices" :dataset-picks="datasetPicks" :seeds="seedChoices" :seed-picks="seedPicks" @update:picked="experimentModels=$event" @update:datasets="datasetPicks=$event" @update:seed-picks="seedPicks=$event"/></div></div><select v-model="f.server" aria-label="服务器"><option value="">全部服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select></div>
<div class="results" :class="{full}" :style="planGridStyle"><aside class="plan-dir" v-if="!full"><span class="col-grip plan-grip" role="separator" aria-orientation="vertical" aria-valuemin="220" aria-valuemax="520" :aria-valuenow="planWidth" tabindex="0" aria-label="调整左栏宽度，双击或按 Home 复位" v-tip="'拖动调整左栏宽度；双击或按 Home 复位，左右方向键微调 16，按住 Shift 调 64'" @pointerdown="startPlanResize" @dblclick="resetPlanWidth" @keydown="keyboardPlanWidth"></span><div class="chips scope-chips"><button class="chip" :class="{on:scopeSingle}" v-tip="'单选：只看一份计划，覆盖数与待补项按该计划自己算'" @click="useScope('single')">单选</button><button class="chip" :class="{on:!scopeSingle}" v-tip="'多选：勾选多份计划合并成一张矩阵，覆盖数与待补项按所选计划合并算'" @click="useScope('multi')">多选</button></div><div class="dir-actions" v-if="!scopeSingle"><span>{{scopePlans.length}} / {{comparisonPlans.length}} 份计划</span><button class="text-btn" v-tip="'把全部参与对比的计划并入总表'" @click="picked=null">全选</button><button class="text-btn" v-tip="'清空计划范围，总表为空'" @click="picked=[]">清空</button></div><label class="search"><Search/><input v-model="planTerm" placeholder="搜索计划名称或编号" v-tip="'搜索计划名称或编号'"></label><select v-model="state" aria-label="计划状态"><option value="">全部状态</option><option value="active">{{statusName('active')}}</option><option value="closed">{{statusName('closed')}}</option></select><div class="plan-list" v-if="scopeSingle"><button v-for="p in directory" :key="p.plan_id" class="plan-item" :class="{on:f.plan===p.plan_id}" v-tip="'切换到这份计划的指标矩阵；覆盖数按 Overall 指标统计'" @click="f.plan=p.plan_id"><b>{{p.title}}</b><small>{{p.plan_id}}</small><span class="cover">{{p.coverage?.covered??0}} / {{p.coverage?.tasks??p.task_ids.length}} 项任务有指标 · {{p.coverage?.audited??0}} 项已审计</span><span class="tag" :class="{green:p.status==='active'}" v-if="p.status==='closed'">{{statusName('closed')}}</span></button><p v-if="!directory.length" class="muted">没有匹配的计划</p></div><div class="plan-list" v-else><label v-for="p in directory" :key="p.plan_id" class="pick" v-tip="'勾选后并入总表；共享 baseline 只计一次并在来源里标明所属计划'"><input type="checkbox" :checked="planPicked(p.plan_id)" @change="togglePlan(p.plan_id)"><b>{{p.title}}</b><small>{{p.plan_id}} · 覆盖 {{p.coverage?.covered??0}} / {{p.coverage?.tasks??p.task_ids.length}} 项任务 · {{p.coverage?.audited??0}} 项已审计</small></label><p v-if="!directory.length" class="muted">没有匹配的计划</p></div></aside>
<div class="plan-main"><div class="chips scope-chips narrow-chips" v-if="!full"><button class="chip" :class="{on:scopeSingle}" @click="useScope('single')">单选</button><button class="chip" :class="{on:!scopeSingle}" @click="useScope('multi')">多选</button></div><details class="export-menu narrow-plans" v-if="!full&&mode==='all'"><summary>计划范围{{scopePlans.length?' ('+scopePlans.length+')':''}}<ChevronDown/></summary><div class="export-body"><div class="baseline-actions"><button class="text-btn" v-tip="'把全部参与对比的计划并入总表'" @click="picked=null">全选</button><button class="text-btn" v-tip="'清空计划范围'" @click="picked=[]">清空</button></div><div class="pick-list baseline-list"><label v-for="p in comparisonPlans" :key="p.plan_id" v-tip="'勾选后并入总表'"><input type="checkbox" :checked="planPicked(p.plan_id)" @change="togglePlan(p.plan_id)"><b>{{p.title}}</b></label></div></div></details><label class="plan-select" v-if="mode==='plan'&&!full">计划<select v-model="f.plan" aria-label="选择计划"><option v-for="p in comparisonPlans" :value="p.plan_id">{{p.status==='closed'?'['+statusName('closed')+'] ':''}}{{p.title}}</option></select></label>
<div class="plan-head"><div v-if="mode==='plan'&&plan"><h2>{{plan.title}}</h2><small>{{plan.plan_id}}<template v-if="planCoverage"> · {{scopeName}} 覆盖 {{planCoverage.covered}} / {{planCoverage.tasks}} 项任务有指标 · {{planCoverage.audited??0}} 项已审计</template></small></div><div v-else-if="mode==='all'"><h2>跨计划总表</h2><small>{{scopePlans.length}} 份计划 · 关联任务 {{scopeTasks}} 项</small></div><div class="head-actions"><label class="digits-switch" v-tip="'勾选后表内指标固定两位小数；取消则沿用原始精度'"><input type="checkbox" :checked="digits===2" @change="digits=$event.target.checked?2:0"><span>保留两位小数</span></label><button class="text-btn" v-if="overflow&&!full" v-tip="'宽表在窗口里放不下时打开占满窗口的查看页；URL 带 full=1 可直接访问'" @click="full=true">全屏查看</button><button class="text-btn" v-if="full" v-tip="'退出全屏查看，回到原视图并保留当前筛选'" @click="full=false">返回</button><button class="text-btn" v-if="rows.length" v-tip="'把当前计划范围、预测步、数据集、文献基准与实验模型保存为一条成果视图'" @click="openSave">{{editingView?'更新成果视图':'保存为成果视图'}}</button><details class="export-menu" v-if="mode==='plan'?!!plan:!!scopePlans.length"><summary v-tip="'按当前计划范围、预测步、数据集与服务器在服务端生成文件并下载，内容与页面矩阵同源'">导出<ChevronDown/></summary><div class="export-body"><p class="muted">{{exportScope}}</p><button v-for="[format,label,tip] in exportFormats" :key="format" :disabled="exporting" v-tip="tip" @click="download(format)">{{label}}</button><small v-if="exporting" class="muted">正在生成…</small></div></details><button class="text-btn" v-if="rows.length" v-tip="'按当前计划范围、数据集、实验模型、基准与预测步画图：一张图只画一个指标，可切折线与柱状，点图例可隐藏某条'" @click="chartOpen=true">画图</button><button class="text-btn" v-if="mode==='plan'&&plan" v-tip="'打开计划详情，可查看正文、初版与关联任务'" @click="$emit('openPlan',plan.plan_id)">打开计划</button></div></div>
<div class="plan-meta" v-if="mode==='plan'&&plan&&baselineCatalog&&baselineModels.length"><span v-tip="'文献基准的筛选条件；引用前请与自有运行的数据集、划分、窗口和预测步逐一核对'">基准（文献） {{baselineCatalog.title}} · {{baselineFilterText}}</span></div>
<div class="plan-meta" v-else-if="mode==='all'"><span v-tip="'计划范围由左侧勾选决定；共享运行只计一次，来源里标注所属计划'">范围 {{picked===null?'全部参与对比的计划':(scopePlans.length?scopePlans.length+' 份计划':'未选择计划')}}</span><span v-if="pendingTotal">待补项 {{pendingTotal}}</span><span v-if="baselineCatalog&&baselineModels.length" v-tip="'文献基准的筛选条件；引用前请与自有运行的数据集、划分、窗口和预测步逐一核对'">基准（文献） {{baselineCatalog.title}} · {{baselineFilterText}}</span></div>
<ComparisonRules v-if="mode==='plan'&&plan&&!full" :plan="plan"/>
<template v-if="mode==='plan'&&!plan"><p class="empty-inline">还没有参与准确率对比的计划</p></template>
<template v-else><p class="muted" v-if="busy">正在计算对比结果…</p><p v-else-if="error" class="error">{{error}}</p>
<template v-else><div class="table-wrap comparison" ref="wrapEl" v-if="rows.length"><ComparisonMatrix :columns="result.columns" :labels="labels" :rows="matrixRows" :digits="digits" :sort="matrixSort" :lead="leadTitles" :active="cell" :head-tip="layoutTip" :cell-tip="matrixCellTip" @sort="sortBy" @pick="pickCell" @model="openRowTask" @open-task="(task,run)=>$emit('openTask',task,run)"/></div><p v-else-if="mode==='all'&&!scopePlans.length" class="empty-inline">在左侧勾选要并入总表的计划</p><p v-else class="empty-inline">没有符合筛选条件的完整指标</p>
<div class="source-panel" v-if="activeSources"><div class="source-head"><b>{{activeSources.dataset}} · 来源运行（{{activeSources.items.length}}）</b><button class="text-btn" v-tip="'收起来源明细'" @click="cell=null">收起</button></div><div class="source-list"><div class="source-card" v-for="s in activeSources.items" :key="s.run_id"><div class="source-top"><button class="link" v-tip="'打开该运行所在任务详情，可看原始指标'" :title="s.run_id" @click="$emit('openTask',s.task_id,s.run_id)">{{shortId(s.run_id)}}</button><Tag v-if="s.status" :value="s.status"/></div><dl class="facts source-facts"><dt>数据集</dt><dd>{{s.dataset}}</dd><dt>模型</dt><dd>{{s.model}}</dd><dt>条件</dt><dd>{{s.condition||s.name||'—'}}</dd><dt>Seed</dt><dd>{{s.seed??'—'}}</dd><dt>服务器</dt><dd>{{hostName(s.server_id)}}</dd><dt v-if="s.plan_ids?.length">所属计划</dt><dd v-if="s.plan_ids?.length">{{s.plan_ids.join('、')}}</dd><dt>窗口</dt><dd>{{windowText(s)}}（{{s.scope}}）</dd><dt>原件</dt><dd><code>{{s.result_path||'—'}}</code></dd><dt>核验文件</dt><dd><code>{{s.audit_path||'—'}}</code></dd></dl></div></div></div>
<details class="other pending" v-if="pendingTotal"><summary v-tip="pendingTip">{{pendingLine}}</summary><section v-for="g in pendingGroups" :key="g.key"><h3>{{g.label}} <span class="count">{{g.items.length}}</span></h3><p v-for="(item,i) in g.items" :key="i"><button class="link" v-if="item.run_id" v-tip="'打开该运行所在任务详情'" :title="item.run_id" @click="$emit('openTask',item.task_id,item.run_id)">{{shortId(item.run_id)}}</button><span v-else>{{item.task_id}}</span><Tag v-if="item.status" :value="item.status"/><span>{{item.reason}}</span></p></section></details><Modal v-if="chartOpen" title="指标对比图" @close="chartOpen=false"><MetricChart :columns="result.columns" :rows="rows" :digits="digits"/></Modal><Modal v-if="rowPicker" :title="'选择任务 · '+(rowPicker.model||'')" @close="rowPicker=null"><p class="muted" v-if="rowPicker.model">{{rowPicker.model}} 对应多条任务，选择一条打开详情</p><div class="task-pick-list"><div class="task-pick-card" v-for="item in rowPicker.links" :key="item.task_id"><button class="link task-pick-title" v-tip="'打开该任务详情'" @click="$emit('openTask',item.task_id,item.run_id);rowPicker=null">{{[item.dataset,item.condition,item.seed==null?'':'seed '+item.seed].filter(Boolean).join(' · ')||item.task_id}}</button><div class="task-pick-id"><code>{{item.task_id}}</code><small v-if="item.run_id" :title="item.run_id">{{shortId(item.run_id)}}</small></div></div></div></Modal></template></template></div></div></template></template>
<style scoped>
/* 数值列表头：与数值统一右对齐；排序图标改为绝对定位，钉子留在单元格右侧留白里，不再用图标宽度把表头文字挤离数值右缘。 */
.comparison th.num-col{position:relative;text-align:right;font-variant-numeric:tabular-nums}
.comparison th.num-col .sort{justify-content:flex-end;text-align:right}
.comparison th.num-col .sort svg{position:absolute;right:0;top:50%;width:18px;height:18px;margin-top:-9px}
/* 数值单元格：右对齐 + 等宽数字，正值加号、负号、破折号与「基准」都靠右缘排版，列内右缘不跳动。 */
.comparison td.number{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
/* 同列比较标注：最优加粗、次优加下划线（不加斜体），表头不参与比较；加粗不改变右对齐，右缘仍与表头齐平。 */
.comparison td.best{font-weight:700}
.comparison td.second{text-decoration:underline}
/* 自选运行的待核对摘要：表格上方只留一行结论，明细折叠展开；元数据不足与缺指标用错误色，口径不同用中性色。 */
.custom-notice{margin:0 0 14px;padding:9px 15px;border:1px solid #dfe7e8;border-radius:6px;background:#fff}
.custom-notice summary{font-size:17px;color:#41545c}
.custom-notice section{margin-top:9px}
.custom-notice h3{margin:9px 0 3px;font-size:17px;color:#41545c}
.custom-notice p{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:5px 0;font-size:16px}
.custom-notice p.unknown{color:#a45146}
.custom-notice p.mismatch{color:#6b7a80}
/* 角色列与配对列的颜色：元数据不足按错误色，口径不同按中性色，已配对的候选沿用默认灰。 */
.tag.unknown{background:#fbeeeb;color:#a45146}
.pair-cell .pair-unknown{color:#a45146}
.pair-cell .pair-mismatch{color:#885d12}
/* 服务器列只在启用基准后出现；与基准不同机的行标出，提示跨机不可直接配对。 */
.custom-table td.cross{color:#885d12;font-weight:600}
/* 运行记录表：时间列与指标列用等宽数字，指标列右对齐；排序箭头只出现在当前排序列。 */
.runs td.number,.runs th.num-col{text-align:right;font-variant-numeric:tabular-nums}
/* 运行记录的开始时间范围：两个日期框与筛选下拉同高，中间用「至」连接。 */
.date-range{display:inline-flex;align-items:center;gap:6px;font-size:16.5px;color:#41545c}
.date-range input[type=date]{padding:8px;font-size:16.5px;max-width:150px}
/* 左栏候选列表：筛选勾选项一行一个，全选/反选与截断提示同一行，基准入口只从已选集合里单选。 */
.list-filters{display:flex;flex-wrap:wrap;gap:4px 14px;margin:8px 0 4px}
.switch-line{display:inline-flex;align-items:center;gap:6px;font-size:15.5px;color:#41545c;white-space:nowrap}
.pick-bulk{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:4px 0 8px}
.pick-bulk .muted{font-size:14px;line-height:1.5}
.base-pick{display:flex;align-items:center;gap:8px;margin:6px 0;font-size:15.5px;color:#41545c}
.base-pick select{flex:1;min-width:0;padding:5px 7px;font-size:15px}
.base-warn{display:flex;align-items:center;gap:8px;margin:6px 0;font-size:15px}
.base-warn .text-btn{width:auto;padding:0;font-size:14px}
.pick-empty{display:flex;align-items:center;gap:9px}
/* 列宽拖拽的公共样式（表头右缘拖拽条、拖动期间的整页光标）随各表共用，见 style.css。 */
/* 模式切换是无缝连体的分段控件：共用外框、按钮之间不留缝，只有当前项高亮，并与下方搜索筛选行留出竖直间距。 */
.seg.inline.mode-seg{display:inline-flex;gap:0;border:1px solid #cfd9dc;border-radius:7.5px;overflow:hidden;background:#fff;margin:0 0 24px}
.mode-seg button{border:0;border-right:1px solid #dfe6e7;border-radius:0;background:#fff;color:#41545c;padding:10px 18px;font-size:18px}
.mode-seg button:last-child{border-right:0}
.mode-seg button.on{background:#e1f0e9;color:#126450;font-weight:600}
.mode-seg button.on:hover{background:#d9ebe3}
.scope-chips{flex-wrap:wrap;margin:0 0 12px;gap:9px}
/* 窄屏左侧计划栏收起后，单选/多选切换与多选计划范围改在矩阵页头展开。 */
.narrow-chips,.narrow-plans{display:none}
@media(max-width:1279px){.narrow-chips{display:flex}.narrow-plans{display:block}}
/* 页首筛选下拉按内容撑开：完整显示「全部服务器」「Horizon N」这类选项并留出箭头空间；一行放不下时整行换行，不再用省略号截断。 */
.filters{flex-wrap:wrap}
.filters select{max-width:100%;flex:0 0 auto;text-overflow:clip}
/* 基准集单选与两个模型下拉合成一组，始终紧挨着显示；两个多选在同一条内联行里，窄屏时一起换行而不被拆散。 */
.baseline-controls{display:inline-flex;align-items:center;gap:6px;flex:0 1 auto;flex-wrap:wrap}
.baseline-models{display:inline-flex;align-items:center;gap:6px;flex:0 1 auto;flex-wrap:wrap}
.baseline-set{display:inline-flex;gap:0;border:1px solid #cfd9dc;border-radius:6px;overflow:hidden;background:#fff}
.baseline-set button{border:0;border-right:1px solid #dfe6e7;border-radius:0;background:#fff;color:#41545c;padding:0 12px;font-size:16.5px}
.baseline-set button:last-child{border-right:0}
.baseline-set button.on{background:#e1f0e9;color:#126450;font-weight:600}
.baseline-menu summary{white-space:nowrap}
.baseline-body{width:360px;max-height:430px;overflow:auto}
.baseline-body .search{display:flex;align-items:center;gap:7px;border:1px solid #dce3e5;border-radius:5px;padding:6px 9px}
.baseline-body .search input{border:0;outline:0;flex:1;font-size:16px}
.baseline-body .pick-list{max-height:250px}
.baseline-body .pick-list label{display:grid;grid-template-columns:auto minmax(0,1fr);gap:2px 9px;align-items:start}
.baseline-body .pick-list small{grid-column:2;color:#5f7078;font-size:14.5px}
/* 文献基准混排：不另起分组，基准行用浅底、斜体模型名和「文献」细标区分，最优/次优标注仍然生效。 */
.comparison tr.baseline td{background:#f7f9f9;color:#4c6068}
.comparison tr.baseline td:first-child{font-style:italic}
.comparison .tag.lit{margin-left:6px;padding:1px 5px;font-size:12px;font-weight:500;background:#e7ecec;color:#4c6068;font-style:normal}
/* 基准模型下拉里的快捷操作：全选当前筛选结果、清空全部勾选，右侧显示已选数量。 */
.baseline-actions{display:flex;align-items:center;gap:12px;margin:8px 0 2px}
.baseline-actions button{width:auto;padding:0;font-size:15.5px}
.baseline-actions .muted{margin-left:auto;font-size:14.5px}
/* 小数位开关：放在表格头操作区最左侧，标签与勾选框同一行。 */
.digits-switch{display:inline-flex;align-items:center;gap:6px;font-size:16px;color:#41545c;cursor:pointer;white-space:nowrap}
.digits-switch input{margin:0}
/* 全屏查看：去掉左侧计划栏后表格单列铺满，整页的侧栏与页头也让出宽度。 */
.results.full{grid-template-columns:minmax(0,1fr)}
/* 计划栏拖宽后正文变窄：标题块保留最小可读宽度，放不下时操作按钮整排换行，标题不会被挤成一字一行。 */
.plan-head{flex-wrap:wrap}
.plan-head>div:first-child{flex:1 1 0;min-width:240px}
/* 计划栏拖拽条：复用表头列宽拖拽条的视觉与光标，贴在侧栏右缘外侧的间距里，不遮住计划列表自己的滚动条。
   宽度交给网格列（--plan-w）决定，避免全站 aside 的窄屏宽度规则把计划栏压窄，拖动起点才和渲染宽度一致。 */
.plan-dir{overflow:visible;width:100%}
.plan-grip{right:-9px}
:global(body.view-full aside){display:none}
:global(body.view-full .workspace){margin-left:0}
:global(body.view-full .top){display:none}
:global(body.view-full main){padding:15px 15px 30px}
</style>
