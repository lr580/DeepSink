<script setup>
import {computed,onUnmounted,reactive,ref,watch} from 'vue'
import {ArrowLeftRight,Check,ChevronDown,ChevronLeft,ChevronRight,ChevronUp,FileText,ListOrdered,RotateCcw,Search} from 'lucide-vue-next'
import Tag from './Tag.vue'
import SortHead from './SortHead.vue'
import {tip} from './tip'
import {clockTime,hosts,latest,matches,statusMatch,statusName,statusOptions,timeValue} from './shared'
import {nextSort,readSort,sortParams,sortRows} from './sort'
import {filtersOf,readTasksQuery,tasksParams} from './tasksQuery'
import {useColumnResize} from './useColumnResize'
const vTip=tip
const props=defineProps({board:Object,initialPlan:String,initialQuery:Object})
const emit=defineEmits(['openTask','openPlan','enqueue','navigate','review'])
const initial=readTasksQuery(props.initialQuery,props.initialPlan)
// 筛选、页码、视图与展开项都从地址栏回放：刷新、分享链接和返回上一页得到同一视图。
const f=reactive(filtersOf(initial)),page=ref(initial.page),view=ref(initial.view),rstatus=ref(initial.rstatus),open=ref(initial.open)
// 表头排序列与方向随 URL 保存，刷新与分享仍保留；默认不排序，沿用任务库原有顺序。
const TASK_SORT_KEYS=['plan','model','dataset','status','updated','start','epoch'],sort=ref(readSort(props.initialQuery,TASK_SORT_KEYS))
function applyQuery(query){const next=readTasksQuery(query,props.initialPlan);Object.assign(f,filtersOf(next));sort.value=readSort(query,TASK_SORT_KEYS);page.value=next.page;view.value=next.view;rstatus.value=next.rstatus;open.value=next.open}
watch(()=>props.initialQuery,applyQuery)
// 用户改动合并成一次写地址栏：翻页、切换视图和展开立即生效，搜索停顿后再写，避免每敲一个字就多一条历史记录。
let timer
function params(){return {...tasksParams({...f,page:page.value,view:view.value,rstatus:rstatus.value,open:open.value}),...sortParams(sort.value)}}
function sync(){clearTimeout(timer);timer=setTimeout(()=>emit('navigate','tasks',params()),120)}
onUnmounted(()=>clearTimeout(timer))
watch(f,()=>{page.value=1;open.value='';sync()},{deep:true})
watch([page,view,rstatus,open],sync)
watch(sort,sync,{deep:true})
// 合并列的标题只写列名，排序口径藏在右侧小按钮里：点列名按当前口径排序，点按钮换口径；当前口径由地址栏的 sort 推导，刷新与分享一致。
const COL_SORT_KEYS={task:['plan','model'],time:['updated','start']}
const COL_SORT_NAMES={plan:'计划',model:'模型',updated:'更新',start:'开始'}
const colKey=col=>COL_SORT_KEYS[col].includes(sort.value.key)?sort.value.key:COL_SORT_KEYS[col][0]
const altKey=col=>COL_SORT_KEYS[col].find(key=>key!==colKey(col))
const colHint=col=>'这一列当前按「'+COL_SORT_NAMES[colKey(col)]+'」排序，再次点击切换升序与降序；右侧按钮可改用「'+COL_SORT_NAMES[altKey(col)]+'」'
const colSwitchTip=col=>'当前按'+COL_SORT_NAMES[colKey(col)]+'排序，点击改用'+COL_SORT_NAMES[altKey(col)]+'排序'
const options=key=>[...new Set(props.board.tasks.map(t=>t[key]).filter(v=>v!=null))].sort((a,b)=>String(a).localeCompare(String(b),'zh',{numeric:true}))
// 状态筛选项按显示文案合并，避免 completed 与 audit_passed 都显示「已完成」时出现两个同名选项。
const statusChoices=computed(()=>statusOptions(props.board.tasks.flatMap(t=>latest(t).failure?[t.status,'failed']:[t.status])))
const filtered=computed(()=>{
  const ids=props.board.plans.find(p=>p.plan_id===f.plan)?.task_ids
  return props.board.tasks.filter(t=>matches(f.q,t.name,t.task_id,t.condition,t.model,...t.runs.map(r=>r.run_id))&&(!f.dataset||t.dataset===f.dataset)&&(!f.model||f.model===t.model)&&(!f.seed||String(t.seed)===f.seed)&&(!f.status||statusMatch(t.status,f.status)||(latest(t).failure&&statusMatch('failed',f.status)))&&(!f.host||(t.runs.length?t.runs.some(r=>r.server_id===f.host):t.server_id===f.host))&&(!f.metric||t.runs.some(r=>r.metrics) === (f.metric==='yes'))&&(!ids||ids.includes(t.task_id)))
})
// 筛选变化回到第一页；数据刷新后行数变少时收回超出范围的页码，避免停在空页。任务库还没读到时先不收回，保留地址栏里的页码。
watch(()=>filtered.value.length,()=>{if(!props.board.tasks.length)return;const last=Math.max(1,Math.ceil(filtered.value.length/25));if(page.value>last)page.value=last},{immediate:true})
function reset(){for(const k in f) f[k]=''}
function setView(next){if(view.value===next)return;view.value=next;page.value=1;open.value=''}
// 待核对来源：同步时落库，页面与 `deepsink review` 读同一份记录；标题里的计数与同步回执同源。
const reviews=computed(()=>props.board.reviews||[])
const pendingReviews=computed(()=>reviews.value.filter(row=>row.status==='pending'))
const reviewRows=computed(()=>reviews.value.filter(row=>(rstatus.value==='all'||row.status===rstatus.value)&&(!f.host||row.server_id===f.host)&&matches(f.q,row.source_path,row.reason,row.name,row.disputed_output)))
const reviewFiles=row=>Object.entries(row.files||{}).flatMap(([kind,paths])=>(paths||[]).map(path=>({kind,path})))
function toggleReview(id){open.value=open.value===id?'':id}
function review(action,row){emit('review',{review_id:row.review_id,action})}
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
function sortBy(key){sort.value=nextSort(sort.value,key);page.value=1;open.value=''}
// 列宽拖拽与结果表同一套交互：列数固定为 9；切换计划或任一筛选下拉（数据来源）时回到按内容自适应，搜索与排序只改行序、不影响已锁定的列宽。
const {colWidths,style:tableStyle,startResize}=useColumnResize({columns:()=>9,sources:()=>[f.plan,f.dataset,f.model,f.seed,f.status,f.host,f.metric]})
// 首列两行都按当前列宽截断：还没拖过列宽时由样式里的上限收尾，拖动后跟随锁定宽度，避免省略号在固定宽度处提前出现。
const CELL_PADDING=27
const cellCap=computed(()=>colWidths.value?{maxWidth:(colWidths.value[0]-CELL_PADDING)+'px'}:null)
</script>
<template><div class="filters tasks-filters" v-if="view==='tasks'"><label class="search"><Search/><input v-model="f.q" placeholder="搜索任务或编号"></label><select v-model="f.plan" aria-label="关联计划"><option value="">计划</option><option v-for="p in board.plans" :value="p.plan_id">{{p.title}}</option></select><select v-for="[key,name] in [['dataset','数据集'],['model','模型'],['seed','Seed']]" :aria-label="name" v-model="f[key]"><option value="">{{name}}</option><option v-for="v in options(key)" :value="String(v)">{{v}}</option></select><select v-model="f.status" aria-label="状态"><option value="">状态</option><option v-for="v in statusChoices" :value="v">{{v}}</option></select><select v-model="f.host" aria-label="服务器"><option value="">服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select><select v-model="f.metric" aria-label="结果"><option value="">结果</option><option value="yes">有结果</option><option value="no">无结果</option></select><button class="icon" aria-label="重置筛选" v-tip="'清空全部筛选条件'" @click="reset"><RotateCcw/></button></div>
<div class="filters tasks-filters" v-else><label class="search"><Search/><input v-model="f.q" placeholder="搜索来源路径或原因"></label><select v-model="f.host" aria-label="服务器"><option value="">服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select><select v-model="rstatus" aria-label="处理状态"><option value="pending">待处理</option><option value="resolved">已处理</option><option value="all">全部状态</option></select><button class="icon" aria-label="重置筛选" v-tip="'清空检索词与服务器筛选'" @click="reset"><RotateCcw/></button></div>
<div class="section-title"><h2>{{view==='review'?'待核对来源':'任务列表'}}</h2><span class="count">{{view==='review'?reviewRows.length:rows.length}}</span><div class="seg inline"><button :class="{on:view==='tasks'}" v-tip="'按任务查看筛选结果；每条运行的明细在任务详情弹窗里'" @click="setView('tasks')">任务</button><button :class="{on:view==='review'}" v-tip="'同步时落库的待核对来源清单，与回执数字同源'" @click="setView('review')">待核对 <span class="count">{{pendingReviews.length}}</span></button></div></div>
<template v-if="view==='tasks'"><div class="table-wrap"><table class="tasks" :style="tableStyle" @pointerdown="startResize"><colgroup v-if="colWidths"><col v-for="(width,i) in colWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th><SortHead label="任务" :field="colKey('task')" :hint="colHint('task')" :sort="sort" @sort="sortBy"/><button class="col-switch" aria-label="切换任务列排序口径" v-tip="colSwitchTip('task')" @click="sortBy(altKey('task'))"><ArrowLeftRight/></button><span class="col-grip"></span></th><th>条件<span class="col-grip"></span></th><th><SortHead label="数据集" field="dataset" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th>Seed<span class="col-grip"></span></th><th><SortHead label="状态" field="status" hint="该状态取自最近一次采样快照，不代表实时状态" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="轮次" field="epoch" :sort="sort" @sort="sortBy"/><span class="col-grip"></span></th><th><SortHead label="时间" :field="colKey('time')" :hint="colHint('time')" :sort="sort" @sort="sortBy"/><button class="col-switch" aria-label="切换时间列排序口径" v-tip="colSwitchTip('time')" @click="sortBy(altKey('time'))"><ArrowLeftRight/></button><span class="col-grip"></span></th><th>服务器<span class="col-grip"></span></th><th><span class="col-grip"></span></th></tr></thead><tbody><tr v-for="t in rows.slice((page-1)*25,page*25)" :key="t.task_id"><td><button class="link cell-line" :style="cellCap" v-tip="'打开任务详情弹窗（'+t.task_id+'）'" @click="$emit('openTask',t.task_id)">{{t.model?'['+t.model+'] ':''}}{{t.name}}</button><small><button class="link cell-line" :style="cellCap" v-if="planOf(t)" v-tip="planTip(t)" @click="$emit('openPlan',planOf(t).plan_id)">{{planText(t)}}</button><span v-else class="muted">—</span></small></td><td class="nowrap"><span class="ellip" v-tip="t.condition?'完整条件：'+t.condition:'未登记条件'">{{t.condition||'—'}}</span></td><td class="nowrap">{{t.dataset||'—'}}</td><td>{{t.seed??'—'}}</td><td><Tag :value="t.status"/><Tag v-if="latest(t).failure&&t.status!=='failed'" value="failed"/><small v-if="latest(t).failure">{{latest(t).failure.disposition_label}} · 退出码 {{latest(t).failure.exit_code??'未采集'}}</small></td><td>{{latest(t).epoch??'—'}}</td><td class="nowrap" v-tip="taskTimeTip(t)"><span v-if="taskStart(t)">开始于 {{clockTime(taskStart(t))}}</span><small v-if="t.updated_at">更新于 {{clockTime(t.updated_at)}}</small></td><td class="nowrap">{{serverOf(t)}}</td><td><div class="toolbar"><button class="icon" aria-label="详情" v-tip="'打开任务详情弹窗'" @click="$emit('openTask',t.task_id)"><FileText/></button><button class="text-btn" v-tip="queued(t)?'调整队列：修改目标服务器、指定使用的卡与顺序':'加入待调度队列：选择目标服务器与显存要求'" @click="$emit('enqueue',t.task_id)"><ListOrdered/><span class="action-text">{{queued(t)?'调整队列':'加入队列'}}</span></button></div></td></tr></tbody></table></div>
<p v-if="!rows.length" class="empty-inline">没有匹配的任务</p>
<div class="pager"><button :disabled="page<=1" @click="page--" class="icon" aria-label="上一页" v-tip="'查看上一页'"><ChevronLeft/></button>{{page}} / {{Math.max(1,Math.ceil(rows.length/25))}}<button :disabled="page*25>=rows.length" @click="page++" class="icon" aria-label="下一页" v-tip="'查看下一页'"><ChevronRight/></button></div></template>
<template v-else><div class="table-wrap"><table class="reviews"><thead><tr><th>服务器</th><th>来源</th><th>原因</th><th>首次发现</th><th>最近发现</th><th>处理</th><th></th></tr></thead><tbody><template v-for="row in reviewRows" :key="row.review_id"><tr><td class="nowrap">{{hosts[row.server_id]||row.server_id}}</td><td><code>{{row.source_path||'—'}}</code><small v-if="row.name">{{row.name}}</small></td><td>{{row.reason}}</td><td class="nowrap">{{clockTime(row.first_seen_at)||'—'}}</td><td class="nowrap">{{clockTime(row.last_seen_at)||'—'}}</td><td><span class="tag" :class="row.status==='pending'?'amber':''"><i></i>{{row.status==='pending'?'待处理':'已处理'}}</span><small v-if="row.resolved_at">处理于 {{clockTime(row.resolved_at)}}</small><small v-if="row.note">{{row.note}}</small></td><td><div class="toolbar"><button v-if="row.status==='pending'" class="icon" aria-label="标记已处理" v-tip="'确认这条来源已核对；之后重扫仍保留已处理状态，回执计数随之减少'" @click="review('resolve',row)"><Check/></button><button v-else class="icon" aria-label="恢复待核对" v-tip="'把这条来源改回待核对，回执计数随之增加'" @click="review('reopen',row)"><RotateCcw/></button><button class="icon" :aria-label="open===row.review_id?'收起来源文件':'展开来源文件'" v-tip="'展开查看这次采样登记的配置、指标、审计或计划文件'" @click="toggleReview(row.review_id)"><ChevronUp v-if="open===row.review_id"/><ChevronDown v-else/></button></div></td></tr><tr v-if="open===row.review_id"><td colspan="7"><p v-if="row.disputed_output" class="muted">冲突输出目录：<code>{{row.disputed_output}}</code></p><p v-if="!reviewFiles(row).length" class="muted">这次采样没有登记来源文件</p><div v-for="file in reviewFiles(row)" :key="file.kind+' '+file.path" class="run-line"><span class="tag"><i></i>{{file.kind}}</span><code>{{file.path}}</code></div></td></tr></template></tbody></table></div>
<p v-if="!reviewRows.length" class="empty-inline">{{pendingReviews.length?'没有匹配的待核对来源':'当前没有待核对来源'}}</p></template>
</template>
