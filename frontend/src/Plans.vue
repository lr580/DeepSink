<script setup>
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {Plus,Search,ArrowUpRight} from 'lucide-vue-next'
import {matches,statusName} from './shared'
import {useColumnResize} from './useColumnResize'
import {tip} from './tip'
import Tag from './Tag.vue'
import Coverage from './Coverage.vue'
import PlanStart from './PlanStart.vue'
const vTip=tip
const props=defineProps({board:Object,initialQuery:Object})
const emit=defineEmits(['open','create','filterTasks','navigate'])
const states=['active','closed','all']
const q=ref(props.initialQuery?.q||''),state=ref(states.includes(props.initialQuery?.state)?props.initialQuery.state:'active'),compare=ref(''),task=ref('')
let syncing=false
watch(()=>props.initialQuery,next=>{if(!next)return;syncing=true;q.value=next.q||'';state.value=states.includes(next.state)?next.state:'active';syncing=false})
const rows=computed(()=>props.board.plans.filter(p=>matches(q.value,p.title,p.plan_id,p.body)&&(state.value==='all'||p.status===state.value)&&(!compare.value||p.include_in_comparison===(compare.value==='yes'))&&(!task.value||p.task_ids.some(id=>matches(task.value,id,props.board.tasks.find(t=>t.task_id===id)?.name)))))
function sync(){if(!syncing)emit('navigate','plans',{state:state.value,q:q.value})}
let timer
watch(state,sync)
watch(q,()=>{clearTimeout(timer);timer=setTimeout(sync,400)})
onMounted(()=>{if(!props.initialQuery?.state)sync()})
onUnmounted(()=>clearTimeout(timer))
// 列宽拖拽与结果表同一套交互：列数固定为 6，切换状态或对比范围这类数据来源时回到按内容自适应；搜索只筛行，不影响已锁定的列宽。
const {colWidths,style:tableStyle,startResize}=useColumnResize({columns:()=>6,sources:()=>[state.value,compare.value]})
</script>
<template><div class="filters"><label class="search"><Search/><input v-model="q" placeholder="搜索计划名称、编号或正文"></label><select v-model="state" aria-label="计划状态"><option value="active">{{statusName('active')}}</option><option value="closed">{{statusName('closed')}}</option><option value="all">全部状态</option></select><select v-model="compare" class="compare-range" aria-label="对比范围"><option value="">全部对比范围</option><option value="yes">参与准确率对比</option><option value="no">未参与对比</option></select><input v-model="task" placeholder="反查关联任务"><button class="primary" v-tip="'新建计划：填写标题与正文并关联实验任务'" @click="$emit('create')"><Plus/>新建计划</button></div>
<div class="section-title"><h2>计划列表</h2><span class="count">{{rows.length}}</span></div><div class="table-wrap"><table :style="tableStyle" @pointerdown="startResize"><colgroup v-if="colWidths"><col v-for="(width,i) in colWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th>计划<span class="col-grip"></span></th><th>状态<span class="col-grip"></span></th><th>关联任务<span class="col-grip"></span></th><th>开始时间<span class="col-grip"></span></th><th>对比覆盖<span class="col-grip"></span></th><th><span class="col-grip"></span></th></tr></thead><tbody><tr v-for="p in rows" :key="p.plan_id"><td><button class="link" v-tip="'打开计划详情'" @click="$emit('open',p.plan_id)">{{p.title}}</button><small>{{p.plan_id}}</small></td><td><Tag :value="p.status"/></td><td><button class="link" v-tip="'打开实验任务页，只显示参加这份计划的任务（关联关系来自 plan_tasks）'" @click="$emit('filterTasks',p.plan_id)">{{p.task_ids.length}} 项</button></td><td class="nowrap"><PlanStart :plan="p" :tasks="board.tasks"/></td><td><Coverage :plan="p" @compare="id=>emit('navigate','results',{mode:'plan',plan:id,horizon:'-1'})"/></td><td><button class="icon" aria-label="查看计划" v-tip="'打开计划详情'" @click="$emit('open',p.plan_id)"><ArrowUpRight/></button></td></tr></tbody></table></div><p v-if="!rows.length" class="empty-inline">没有匹配的计划</p></template>
