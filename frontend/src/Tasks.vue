<script setup>
import {computed,reactive,ref,watch} from 'vue'
import {Search,ChevronDown,ChevronLeft,ChevronRight,ListOrdered,FileText,RotateCcw} from 'lucide-vue-next'
import Tag from './Tag.vue'
import SortHead from './SortHead.vue'
import {tip} from './tip'
import {clockTime,hosts,latest,matches,statusMatch,statusName,statusOptions,timeValue} from './shared'
import {nextSort,readSort,sortParams,sortRows} from './sort'
import {useColumnResize} from './useColumnResize'
const vTip=tip
const props=defineProps({board:Object, initialPlan:String, initialQuery:Object})
const emit=defineEmits(['openTask','enqueue','navigate'])
const fromQuery=q=>({q:q?.q||'',dataset:q?.dataset||'',model:q?.model||'',seed:q?.seed||'',host:q?.server||'',status:q?.status||'',metric:q?.metric||'',plan:q?.plan||props.initialPlan||''})
const f=reactive(fromQuery(props.initialQuery))
// 表头排序列与方向随 URL 保存，刷新与分享仍保留；默认不排序，沿用任务库原有顺序。
const TASK_SORT_KEYS=['plan','model','dataset','status','result','updated','start','epoch'],sort=ref(readSort(props.initialQuery,TASK_SORT_KEYS))
watch(()=>props.initialQuery,q=>{Object.assign(f,fromQuery(q));sort.value=readSort(q,TASK_SORT_KEYS)})
const page=ref(1),open=ref('')
const options=key=>[...new Set(props.board.tasks.map(t=>t[key]).filter(v=>v!=null))].sort((a,b)=>String(a).localeCompare(String(b),'zh',{numeric:true}))
// 状态筛选项按显示文案合并，避免 completed 与 audit_passed 都显示「已完成」时出现两个同名选项。
const statusChoices=computed(()=>statusOptions(props.board.tasks.map(t=>t.status)))
const filtered=computed(()=>{
  const ids=props.board.plans.find(p=>p.plan_id===f.plan)?.task_ids
  return props.board.tasks.filter(t=>matches(f.q,t.name,t.task_id,t.condition,t.model,...t.runs.map(r=>r.run_id))&&(!f.dataset||t.dataset===f.dataset)&&(!f.model||f.model===t.model)&&(!f.seed||String(t.seed)===f.seed)&&(!f.status||statusMatch(t.status,f.status))&&(!f.host||(t.runs.length?t.runs.some(r=>r.server_id===f.host):t.server_id===f.host))&&(!f.metric||t.runs.some(r=>r.metrics) === (f.metric==='yes'))&&(!ids||ids.includes(t.task_id)))
})
watch(f,()=>page.value=1)
watch(page,()=>open.value='')
watch(()=>filtered.value.length,()=>page.value=Math.min(page.value,Math.max(1,Math.ceil(filtered.value.length/25))))
function reset(){for(const k in f) f[k]=''}
const serverOf=t=>{const id=latest(t).server_id||t.server_id;return hosts[id]||id||'—'}
const queued=t=>props.board.queue.includes(t.task_id)
// 任务健康度只看运行有没有完整指标；核验记录已停用，不再参与标签或原因说明。
function health(t){
  const usable=t.runs.filter(r=>r.metrics).length
  if(!t.runs.length)return{label:'没有运行',tone:'',usable:0,total:0,reason:'该任务还没有任何运行记录，没有可对比的指标'}
  if(!usable)return{label:'无结果',tone:'amber',usable:0,total:t.runs.length,reason:'有 '+t.runs.length+' 条运行，但都没有登记可对比的指标'}
  return{label:'有结果',tone:'green',usable,total:t.runs.length,reason:usable+' 条运行登记了完整指标，会进入结果矩阵'}
}
const healths=computed(()=>Object.fromEntries(filtered.value.map(t=>[t.task_id,health(t)])))
// 计划列展示首个关联计划，多项时标注份数，悬停列出全部；排序取全部计划名的拼接串。
const planTitles=t=>props.board.plans.filter(p=>p.task_ids.includes(t.task_id)).map(p=>p.title)
const planText=t=>{const titles=planTitles(t);return titles.length?titles[0]+(titles.length>1?' 等 '+titles.length+' 份':''):''}
const planTip=t=>{const titles=planTitles(t);return titles.length?'关联计划：'+titles.join('、'):'这项任务还没有关联计划'}
// 开始时间取最早登记开始时间的运行，接续运行不提前任务起点；没有登记就留空，不拿采样时间代替。
const taskStart=t=>t.runs.find(r=>r.started_at)?.started_at||''
const taskStartTip=t=>!taskStart(t)?'没有运行登记开始时间，不用采样时间代替':/(?:Z|[+-]\d{2}:?\d{2})$/.test(String(taskStart(t)))?'最早登记开始时间的运行，已换算为北京时间':'最早登记开始时间的运行，原值缺少时区标记，按原样显示'
// 排序在筛选之后、分页之前进行；空值恒沉底，同值按任务名与编号定序，避免翻页或刷新后行来回换位。
const sortAccessors={plan:t=>planTitles(t).join('、'),model:t=>t.model,dataset:t=>t.dataset,status:t=>statusName(t.status),result:t=>health(t).usable,updated:t=>timeValue(t.updated_at),start:t=>timeValue(taskStart(t)),epoch:t=>Number.isInteger(latest(t).epoch)?latest(t).epoch:null}
const rows=computed(()=>sortRows(filtered.value,sort.value,sortAccessors,t=>t.name+' '+t.task_id))
function paramsOf(){return {q:f.q,dataset:f.dataset,model:f.model,seed:f.seed,server:f.host,status:f.status,metric:f.metric,plan:f.plan,...sortParams(sort.value)}}
function sortBy(key){sort.value=nextSort(sort.value,key);page.value=1;open.value='';emit('navigate','tasks',paramsOf())}
// 列宽拖拽与结果表同一套交互：列数固定为 13；切换计划或任一筛选下拉（数据来源）时回到按内容自适应，搜索与排序只改行序、不影响已锁定的列宽。
const {colWidths,style:tableStyle,startResize}=useColumnResize({columns:()=>13,sources:()=>[f.plan,f.dataset,f.model,f.seed,f.status,f.host,f.metric]})
</script>
<template><div class="filters tasks-filters"><label class="search"><Search/><input v-model="f.q" placeholder="搜索任务或编号"></label><select v-model="f.plan" aria-label="关联计划"><option value="">计划</option><option v-for="p in board.plans" :value="p.plan_id">{{p.title}}</option></select><select v-for="[key,name] in [['dataset','数据集'],['model','模型'],['seed','Seed']]" :aria-label="name" v-model="f[key]"><option value="">{{name}}</option><option v-for="v in options(key)" :value="String(v)">{{v}}</option></select><select v-model="f.status" aria-label="状态"><option value="">状态</option><option v-for="v in statusChoices" :value="v">{{v}}</option></select><select v-model="f.host" aria-label="服务器"><option value="">服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select><select v-model="f.metric" aria-label="结果"><option value="">结果</option><option value="yes">有结果</option><option value="no">无结果</option></select><button class="icon" aria-label="重置筛选" v-tip="'清空全部筛选条件'" @click="reset"><RotateCcw/></button></div>
<div class="section-title"><h2>任务列表</h2><span class="count">{{rows.length}}</span></div><div class="table-wrap"><table class="tasks" :style="tableStyle" @pointerdown="startResize"><colgroup v-if="colWidths"><col v-for="(width,i) in colWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th>任务<span class="col-grip"></span></th><th><SortHead label="计划" field="plan" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="模型" field="model" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th>条件<span class="col-grip"></span></th><th><SortHead label="数据集" field="dataset" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th>Seed<span class="col-grip"></span></th><th><SortHead label="最近记录状态" field="status" hint="该状态取自最近一次采样快照，不代表实时状态" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="轮次" field="epoch" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="结果" field="result" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="开始时间" field="start" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="更新时间" field="updated" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th>服务器<span class="col-grip"></span></th><th><span class="col-grip"></span></th></tr></thead><tbody><template v-for="t in rows.slice((page-1)*25,page*25)" :key="t.task_id"><tr><td><button class="link" v-tip="'打开任务详情弹窗（'+t.task_id+'）'" @click="$emit('openTask',t.task_id)">{{t.name}}</button></td><td class="nowrap"><span class="ellip" v-tip="planTip(t)">{{planText(t)||'—'}}</span></td><td class="nowrap">{{t.model||'—'}}</td><td class="nowrap"><span class="ellip" v-tip="t.condition?'完整条件：'+t.condition:'未登记条件'">{{t.condition||'—'}}</span></td><td class="nowrap">{{t.dataset||'—'}}</td><td>{{t.seed??'—'}}</td><td><Tag :value="t.status"/></td><td>{{latest(t).epoch??'—'}}</td><td class="nowrap"><div class="result" :class="{on:open===t.task_id}" role="button" tabindex="0" v-tip="healths[t.task_id].reason+'；点击展开/收起每条运行的状态与指标'" @click="open=open===t.task_id?'':t.task_id" @keydown.enter="open=open===t.task_id?'':t.task_id"><span class="tag" :class="healths[t.task_id].tone">{{healths[t.task_id].label}}</span><small v-if="healths[t.task_id].total">{{healths[t.task_id].usable}} / {{healths[t.task_id].total}} 条可用</small><ChevronDown v-if="healths[t.task_id].total" class="more"/></div></td><td class="nowrap" v-tip="taskStartTip(t)">{{clockTime(taskStart(t))||'—'}}</td><td class="nowrap" v-tip="'任务或所属运行最近一次发生可核验变化的时间，已换算为北京时间'">{{clockTime(t.updated_at)||'—'}}</td><td class="nowrap">{{serverOf(t)}}</td><td><div class="toolbar"><button class="icon" aria-label="详情" v-tip="'打开任务详情弹窗'" @click="$emit('openTask',t.task_id)"><FileText/></button><button class="text-btn" v-tip="queued(t)?'调整队列：修改目标服务器、指定使用的卡与顺序':'加入待调度队列：选择目标服务器与显存要求'" @click="$emit('enqueue',t.task_id)"><ListOrdered/><span class="action-text">{{queued(t)?'调整队列':'加入队列'}}</span></button></div></td></tr>
<tr v-if="open===t.task_id" class="run-detail"><td colspan="13"><div class="run-list"><div class="run-line" v-for="r in t.runs" :key="r.run_id"><button class="link" v-tip="'打开该运行所在任务并定位到这条运行'" @click="$emit('openTask',t.task_id,r.run_id)">{{r.run_id}}</button><Tag :value="r.status"/><span :class="r.metrics?'':'error'">{{r.metrics?'有结果':'无结果'}}</span><span class="muted">轮次 {{r.epoch??'—'}} / {{r.epoch_budget??'—'}}</span><span class="muted">{{hosts[r.server_id]||r.server_id||'—'}}</span><span class="muted" v-if="r.source_phase">阶段原文 {{r.source_phase}}</span></div></div></td></tr></template></tbody></table></div><p v-if="!rows.length" class="empty-inline">没有匹配的任务</p><div class="pager"><button :disabled="page<=1" @click="page--" class="icon" aria-label="上一页" v-tip="'查看上一页'"><ChevronLeft/></button>{{page}} / {{Math.max(1,Math.ceil(rows.length/25))}}<button :disabled="page*25>=rows.length" @click="page++" class="icon" aria-label="下一页" v-tip="'查看下一页'"><ChevronRight/></button></div></template>
