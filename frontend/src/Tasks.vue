<script setup>
import {computed,reactive,ref,watch} from 'vue'
import {ArrowLeftRight,Search,ChevronLeft,ChevronRight,ListOrdered,FileText,RotateCcw} from 'lucide-vue-next'
import Tag from './Tag.vue'
import SortHead from './SortHead.vue'
import {tip} from './tip'
import {clockTime,hosts,latest,matches,statusMatch,statusName,statusOptions,timeValue} from './shared'
import {nextSort,readSort,sortParams,sortRows} from './sort'
import {useColumnResize} from './useColumnResize'
const vTip=tip
const props=defineProps({board:Object, initialPlan:String, initialQuery:Object})
const emit=defineEmits(['openTask','openPlan','enqueue','navigate'])
const fromQuery=q=>({q:q?.q||'',dataset:q?.dataset||'',model:q?.model||'',seed:q?.seed||'',host:q?.server||'',status:q?.status||'',metric:q?.metric||'',plan:q?.plan||props.initialPlan||''})
const f=reactive(fromQuery(props.initialQuery))
// 表头排序列与方向随 URL 保存，刷新与分享仍保留；默认不排序，沿用任务库原有顺序。
const TASK_SORT_KEYS=['plan','model','dataset','status','updated','start','epoch'],sort=ref(readSort(props.initialQuery,TASK_SORT_KEYS))
watch(()=>props.initialQuery,q=>{Object.assign(f,fromQuery(q));sort.value=readSort(q,TASK_SORT_KEYS)})
// 合并列的标题只写列名，排序口径藏在右侧小按钮里：点列名按当前口径排序，点按钮换口径；当前口径由地址栏的 sort 推导，刷新与分享一致。
const COL_SORT_KEYS={task:['plan','model'],time:['updated','start']}
const COL_SORT_NAMES={plan:'计划',model:'模型',updated:'更新',start:'开始'}
const colKey=col=>COL_SORT_KEYS[col].includes(sort.value.key)?sort.value.key:COL_SORT_KEYS[col][0]
const altKey=col=>COL_SORT_KEYS[col].find(key=>key!==colKey(col))
const colHint=col=>'这一列当前按「'+COL_SORT_NAMES[colKey(col)]+'」排序，再次点击切换升序与降序；右侧按钮可改用「'+COL_SORT_NAMES[altKey(col)]+'」'
const colSwitchTip=col=>'当前按'+COL_SORT_NAMES[colKey(col)]+'排序，点击改用'+COL_SORT_NAMES[altKey(col)]+'排序'
const page=ref(1)
const options=key=>[...new Set(props.board.tasks.map(t=>t[key]).filter(v=>v!=null))].sort((a,b)=>String(a).localeCompare(String(b),'zh',{numeric:true}))
// 状态筛选项按显示文案合并，避免 completed 与 audit_passed 都显示「已完成」时出现两个同名选项。
const statusChoices=computed(()=>statusOptions(props.board.tasks.flatMap(t=>latest(t).failure?[t.status,'failed']:[t.status])))
const filtered=computed(()=>{
  const ids=props.board.plans.find(p=>p.plan_id===f.plan)?.task_ids
  return props.board.tasks.filter(t=>matches(f.q,t.name,t.task_id,t.condition,t.model,...t.runs.map(r=>r.run_id))&&(!f.dataset||t.dataset===f.dataset)&&(!f.model||f.model===t.model)&&(!f.seed||String(t.seed)===f.seed)&&(!f.status||statusMatch(t.status,f.status)||(latest(t).failure&&statusMatch('failed',f.status)))&&(!f.host||(t.runs.length?t.runs.some(r=>r.server_id===f.host):t.server_id===f.host))&&(!f.metric||t.runs.some(r=>r.metrics) === (f.metric==='yes'))&&(!ids||ids.includes(t.task_id)))
})
watch(f,()=>page.value=1)
watch(()=>filtered.value.length,()=>page.value=Math.min(page.value,Math.max(1,Math.ceil(filtered.value.length/25))))
function reset(){for(const k in f) f[k]=''}
const serverOf=t=>{const id=latest(t).server_id||t.server_id;return hosts[id]||id||'—'}
const queued=t=>props.board.queue.includes(t.task_id)
// 合并列：首行是「[模型]任务」，次行是首个关联计划；两处都可点开对应详情，计划多份时在提示里列出全部。
const planTitles=t=>props.board.plans.filter(p=>p.task_ids.includes(t.task_id)).map(p=>p.title)
const planOf=t=>props.board.plans.find(p=>p.task_ids.includes(t.task_id))||null
const planText=t=>{const titles=planTitles(t);return titles.length?titles[0]+(titles.length>1?' 等 '+titles.length+' 份':''):''}
const planTip=t=>{const titles=planTitles(t);return titles.length?'关联计划：'+titles.join('、'):'这项任务还没有关联计划'}
// 开始时间取最早登记开始时间的运行，接续运行不提前任务起点；没有登记就留空，不拿采样时间代替。
const taskStart=t=>t.runs.find(r=>r.started_at)?.started_at||''
const taskStartTip=t=>!taskStart(t)?'没有运行登记开始时间，这一行留空，不用采样时间代替':/(?:Z|[+-]\d{2}:?\d{2})$/.test(String(taskStart(t)))?'最早登记开始时间的运行，已换算为北京时间':'最早登记开始时间的运行，原值缺少时区标记，按原样显示'
const taskTimeTip=t=>taskStartTip(t)+'；更新于取任务或所属运行最近一次发生可核验变化的时间，已换算为北京时间'
// 排序在筛选之后、分页之前进行；空值恒沉底，同值按任务名与编号定序，避免翻页或刷新后行来回换位。
const sortAccessors={plan:t=>planTitles(t).join('、'),model:t=>t.model,dataset:t=>t.dataset,status:t=>statusName(t.status),updated:t=>timeValue(t.updated_at),start:t=>timeValue(taskStart(t)),epoch:t=>Number.isInteger(latest(t).epoch)?latest(t).epoch:null}
const rows=computed(()=>sortRows(filtered.value,sort.value,sortAccessors,t=>t.name+' '+t.task_id))
function paramsOf(){return {q:f.q,dataset:f.dataset,model:f.model,seed:f.seed,server:f.host,status:f.status,metric:f.metric,plan:f.plan,...sortParams(sort.value)}}
function sortBy(key){sort.value=nextSort(sort.value,key);page.value=1;emit('navigate','tasks',paramsOf())}
// 列宽拖拽与结果表同一套交互：列数固定为 9；切换计划或任一筛选下拉（数据来源）时回到按内容自适应，搜索与排序只改行序、不影响已锁定的列宽。
const {colWidths,style:tableStyle,startResize}=useColumnResize({columns:()=>9,sources:()=>[f.plan,f.dataset,f.model,f.seed,f.status,f.host,f.metric]})
// 首列两行都按当前列宽截断：还没拖过列宽时由样式里的上限收尾，拖动后跟随锁定宽度，避免省略号在固定宽度处提前出现。
const CELL_PADDING=27
const cellCap=computed(()=>colWidths.value?{maxWidth:(colWidths.value[0]-CELL_PADDING)+'px'}:null)
</script>
<template><div class="filters tasks-filters"><label class="search"><Search/><input v-model="f.q" placeholder="搜索任务或编号"></label><select v-model="f.plan" aria-label="关联计划"><option value="">计划</option><option v-for="p in board.plans" :value="p.plan_id">{{p.title}}</option></select><select v-for="[key,name] in [['dataset','数据集'],['model','模型'],['seed','Seed']]" :aria-label="name" v-model="f[key]"><option value="">{{name}}</option><option v-for="v in options(key)" :value="String(v)">{{v}}</option></select><select v-model="f.status" aria-label="状态"><option value="">状态</option><option v-for="v in statusChoices" :value="v">{{v}}</option></select><select v-model="f.host" aria-label="服务器"><option value="">服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select><select v-model="f.metric" aria-label="结果"><option value="">结果</option><option value="yes">有结果</option><option value="no">无结果</option></select><button class="icon" aria-label="重置筛选" v-tip="'清空全部筛选条件'" @click="reset"><RotateCcw/></button></div>
<div class="section-title"><h2>任务列表</h2><span class="count">{{rows.length}}</span></div><div class="table-wrap"><table class="tasks" :style="tableStyle" @pointerdown="startResize"><colgroup v-if="colWidths"><col v-for="(width,i) in colWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th><SortHead label="任务" :field="colKey('task')" :hint="colHint('task')" :sort="sort" @sort="sortBy"/><button class="col-switch" aria-label="切换任务列排序口径" v-tip="colSwitchTip('task')" @click="sortBy(altKey('task'))"><ArrowLeftRight/></button><span class="col-grip"></span></th><th>条件<span class="col-grip"></span></th><th><SortHead label="数据集" field="dataset" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th>Seed<span class="col-grip"></span></th><th><SortHead label="状态" field="status" hint="该状态取自最近一次采样快照，不代表实时状态" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="轮次" field="epoch" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="时间" :field="colKey('time')" :hint="colHint('time')" :sort="sort" @sort="sortBy"/><button class="col-switch" aria-label="切换时间列排序口径" v-tip="colSwitchTip('time')" @click="sortBy(altKey('time'))"><ArrowLeftRight/></button><span class="col-grip"></span></th><th>服务器<span class="col-grip"></span></th><th><span class="col-grip"></span></th></tr></thead><tbody><tr v-for="t in rows.slice((page-1)*25,page*25)" :key="t.task_id"><td><button class="link cell-line" :style="cellCap" v-tip="'打开任务详情弹窗（'+t.task_id+'）'" @click="$emit('openTask',t.task_id)">{{t.model?'['+t.model+'] ':''}}{{t.name}}</button><small><button class="link cell-line" :style="cellCap" v-if="planOf(t)" v-tip="planTip(t)" @click="$emit('openPlan',planOf(t).plan_id)">{{planText(t)}}</button><span v-else class="muted">—</span></small></td><td class="nowrap"><span class="ellip" v-tip="t.condition?'完整条件：'+t.condition:'未登记条件'">{{t.condition||'—'}}</span></td><td class="nowrap">{{t.dataset||'—'}}</td><td>{{t.seed??'—'}}</td><td><Tag :value="t.status"/><Tag v-if="latest(t).failure&&t.status!=='failed'" value="failed"/><small v-if="latest(t).failure">{{latest(t).failure.disposition_label}} · 退出码 {{latest(t).failure.exit_code??'未采集'}}</small></td><td>{{latest(t).epoch??'—'}}</td><td class="nowrap" v-tip="taskTimeTip(t)"><span v-if="taskStart(t)">开始于 {{clockTime(taskStart(t))}}</span><small v-if="t.updated_at">更新于 {{clockTime(t.updated_at)}}</small></td><td class="nowrap">{{serverOf(t)}}</td><td><div class="toolbar"><button class="icon" aria-label="详情" v-tip="'打开任务详情弹窗'" @click="$emit('openTask',t.task_id)"><FileText/></button><button class="text-btn" v-tip="queued(t)?'调整队列：修改目标服务器、指定使用的卡与顺序':'加入待调度队列：选择目标服务器与显存要求'" @click="$emit('enqueue',t.task_id)"><ListOrdered/><span class="action-text">{{queued(t)?'调整队列':'加入队列'}}</span></button></div></td></tr></tbody></table></div><p v-if="!rows.length" class="empty-inline">没有匹配的任务</p><div class="pager"><button :disabled="page<=1" @click="page--" class="icon" aria-label="上一页" v-tip="'查看上一页'"><ChevronLeft/></button>{{page}} / {{Math.max(1,Math.ceil(rows.length/25))}}<button :disabled="page*25>=rows.length" @click="page++" class="icon" aria-label="下一页" v-tip="'查看下一页'"><ChevronRight/></button></div></template>
