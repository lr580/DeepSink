<script setup>
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {Plus,Search,ArrowUpRight,ArrowUp,ArrowDown} from 'lucide-vue-next'
import {matches,planStartDate,statusName} from './shared'
import {useColumnResize} from './useColumnResize'
import {tip} from './tip'
import Tag from './Tag.vue'
import Coverage from './Coverage.vue'
import PlanStart from './PlanStart.vue'
const vTip=tip
const props=defineProps({board:Object,initialQuery:Object})
const emit=defineEmits(['open','create','filterTasks','navigate'])
const states=['active','closed','all']
const sortColumns=['title','status','tasks','start']
const sort=ref({col:sortColumns.includes(props.initialQuery?.sort)?props.initialQuery.sort:'',dir:props.initialQuery?.dir==='desc'?'desc':'asc'})
const q=ref(props.initialQuery?.q||''),state=ref(states.includes(props.initialQuery?.state)?props.initialQuery.state:'active'),compare=ref(''),task=ref('')
let syncing=false
watch(()=>props.initialQuery,next=>{if(!next)return;syncing=true;q.value=next.q||'';state.value=states.includes(next.state)?next.state:'active';sort.value={col:sortColumns.includes(next.sort)?next.sort:'',dir:next.dir==='desc'?'desc':'asc'};syncing=false})
const rows=computed(()=>props.board.plans.filter(p=>matches(q.value,p.title,p.plan_id,p.body)&&(state.value==='all'||p.status===state.value)&&(!compare.value||p.include_in_comparison===(compare.value==='yes'))&&(!task.value||p.task_ids.some(id=>matches(task.value,id,props.board.tasks.find(t=>t.task_id===id)?.name)))))
// 可排序的四列各自取一个比较值：开始时间复用 planStart 的推导结果，无法确认日期的计划统一沉底。
const planValue=(p,col)=>col==='title'?String(p.title||''):col==='status'?String(p.status||''):col==='tasks'?p.task_ids.length:planStartDate(p,props.board.tasks)
const byName=(a,b)=>String(a.title||'').localeCompare(String(b.title||''),'zh')||String(a.plan_id||'').localeCompare(String(b.plan_id||''))
// 空值无论升序降序都排最后，不随方向翻到顶部；数值列按方向比较，同值时按计划名稳定排列，避免每次渲染顺序抖动。
const sortedRows=computed(()=>{
  const {col,dir}=sort.value
  if(!col)return rows.value
  return [...rows.value].sort((a,b)=>{
    const av=planValue(a,col),bv=planValue(b,col)
    const aEmpty=av===''||av==null,bEmpty=bv===''||bv==null
    if(aEmpty||bEmpty)return aEmpty&&bEmpty?byName(a,b):aEmpty?1:-1
    const compared=typeof av==='number'?av-bv:String(av).localeCompare(String(bv),'zh')
    return compared?(dir==='desc'?-compared:compared):byName(a,b)
  })
})
// 首次点击按升序，再次点击同一列切换方向；状态与方向随 navigate 写回 URL，筛选和搜索变化时沿用当前排序。
const toggle=col=>{sort.value={col,dir:sort.value.col===col&&sort.value.dir==='asc'?'desc':'asc'}}
const ariaSort=col=>sort.value.col===col?(sort.value.dir==='asc'?'ascending':'descending'):undefined
function sync(){if(!syncing)emit('navigate','plans',{state:state.value,q:q.value,sort:sort.value.col,dir:sort.value.col?sort.value.dir:''})}
let timer
watch(state,sync)
watch(()=>sort.value.col+'|'+sort.value.dir,sync)
watch(q,()=>{clearTimeout(timer);timer=setTimeout(sync,400)})
onMounted(()=>{if(!props.initialQuery?.state)sync()})
onUnmounted(()=>clearTimeout(timer))
// 列宽拖拽与结果表同一套交互：列数固定为 6，切换状态或对比范围这类数据来源时回到按内容自适应；搜索只筛行，不影响已锁定的列宽。
const {colWidths,style:tableStyle,startResize}=useColumnResize({columns:()=>6,sources:()=>[state.value,compare.value]})
</script>
<template><div class="filters"><label class="search"><Search/><input v-model="q" placeholder="搜索计划名称、编号或正文" v-tip="'搜索计划名称、编号或正文'"></label><select v-model="state" aria-label="计划状态"><option value="active">{{statusName('active')}}</option><option value="closed">{{statusName('closed')}}</option><option value="all">全部状态</option></select><select v-model="compare" class="compare-range" aria-label="对比范围"><option value="">全部对比范围</option><option value="yes">参与准确率对比</option><option value="no">未参与对比</option></select><input v-model="task" placeholder="反查关联任务"><button class="primary" v-tip="'新建计划：填写标题与正文并关联实验任务'" @click="$emit('create')"><Plus/>新建计划</button></div>
<div class="section-title"><h2>计划列表</h2><span class="count">{{rows.length}}</span></div><div class="table-wrap"><table :style="tableStyle" @pointerdown="startResize"><colgroup v-if="colWidths"><col v-for="(width,i) in colWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th :aria-sort="ariaSort('title')"><button class="sort" v-tip="'按计划名称排序，再次点击切换升序与降序'" @click="toggle('title')">计划<ArrowUp v-if="sort.col==='title'&&sort.dir==='asc'"/><ArrowDown v-else-if="sort.col==='title'"/></button><span class="col-grip"></span></th><th :aria-sort="ariaSort('status')"><button class="sort" v-tip="'按计划状态排序，再次点击切换升序与降序'" @click="toggle('status')">状态<ArrowUp v-if="sort.col==='status'&&sort.dir==='asc'"/><ArrowDown v-else-if="sort.col==='status'"/></button><span class="col-grip"></span></th><th :aria-sort="ariaSort('tasks')"><button class="sort" v-tip="'按关联任务条数排序，条数相同时按计划名称排列；再次点击切换升序与降序'" @click="toggle('tasks')">关联任务<ArrowUp v-if="sort.col==='tasks'&&sort.dir==='asc'"/><ArrowDown v-else-if="sort.col==='tasks'"/></button><span class="col-grip"></span></th><th :aria-sort="ariaSort('start')"><button class="sort" v-tip="'按开始时间排序，时间未知的计划始终排在最后；再次点击切换升序与降序'" @click="toggle('start')">开始时间<ArrowUp v-if="sort.col==='start'&&sort.dir==='asc'"/><ArrowDown v-else-if="sort.col==='start'"/></button><span class="col-grip"></span></th><th>对比覆盖<span class="col-grip"></span></th><th><span class="col-grip"></span></th></tr></thead><tbody><tr v-for="p in sortedRows" :key="p.plan_id"><td><button class="link" v-tip="'打开计划详情'" @click="$emit('open',p.plan_id)">{{p.title}}</button><small>{{p.plan_id}}</small></td><td><Tag :value="p.status"/></td><td><button class="link" v-tip="'打开实验任务页，只显示参加这份计划的任务（关联关系来自 plan_tasks）'" @click="$emit('filterTasks',p.plan_id)">{{p.task_ids.length}} 项</button></td><td class="nowrap"><PlanStart :plan="p" :tasks="board.tasks"/></td><td><Coverage :plan="p" @compare="id=>emit('navigate','results',{mode:'plan',plan:id,horizon:'-1'})"/></td><td><button class="icon" aria-label="查看计划" v-tip="'打开计划详情'" @click="$emit('open',p.plan_id)"><ArrowUpRight/></button></td></tr></tbody></table></div><p v-if="!rows.length" class="empty-inline">没有匹配的计划</p></template>
