<script setup>
import {computed,reactive,ref,watch} from 'vue'
import {Search,ChevronDown,ChevronLeft,ChevronRight,ListOrdered,FileText,RotateCcw} from 'lucide-vue-next'
import Tag from './Tag.vue'
import {tip} from './tip'
import {hosts,latest,matches,statusName} from './shared'
const vTip=tip
const props=defineProps({board:Object, initialPlan:String, initialQuery:Object})
defineEmits(['openTask','enqueue'])
const fromQuery=q=>({q:q?.q||'',dataset:q?.dataset||'',model:q?.model||'',seed:q?.seed||'',host:q?.server||'',status:q?.status||'',metric:q?.metric||'',plan:q?.plan||props.initialPlan||''})
const f=reactive(fromQuery(props.initialQuery))
watch(()=>props.initialQuery,q=>Object.assign(f,fromQuery(q)))
const page=ref(1),open=ref('')
const options=key=>[...new Set(props.board.tasks.map(t=>t[key]).filter(v=>v!=null))].sort((a,b)=>String(a).localeCompare(String(b),'zh',{numeric:true}))
const rows=computed(()=>{
  const ids=props.board.plans.find(p=>p.plan_id===f.plan)?.task_ids
  return props.board.tasks.filter(t=>matches(f.q,t.name,t.task_id,t.condition,t.model,...t.runs.map(r=>r.run_id))&&(!f.dataset||t.dataset===f.dataset)&&(!f.model||f.model===t.model)&&(!f.seed||String(t.seed)===f.seed)&&(!f.status||t.status===f.status)&&(!f.host||(t.runs.length?t.runs.some(r=>r.server_id===f.host):t.server_id===f.host))&&(!f.metric||t.runs.some(r=>r.metrics) === (f.metric==='yes'))&&(!ids||ids.includes(t.task_id)))
})
watch(f,()=>page.value=1)
watch(page,()=>open.value='')
watch(()=>rows.value.length,()=>page.value=Math.min(page.value,Math.max(1,Math.ceil(rows.value.length/25))))
function reset(){for(const k in f) f[k]=''}
const serverOf=t=>{const id=latest(t).server_id||t.server_id;return hosts[id]||id||'—'}
const queued=t=>props.board.queue.includes(t.task_id)
const auditOf=r=>{const meta=r.audit_meta;return meta&&meta.passed===true?'passed':meta&&meta.passed===false?'failed':'missing'}
const auditName=s=>({passed:'证据可引用',failed:'证据不可引用',missing:'证据待核验'}[s])
const auditTone=s=>s==='passed'?'green':s==='failed'?'amber':''
function health(t){
  const usable=t.runs.filter(r=>r.metrics),audited=usable.filter(r=>auditOf(r)==='passed'),failed=usable.filter(r=>auditOf(r)==='failed')
  if(!t.runs.length)return{label:'没有运行',tone:'',usable:0,total:0,reason:'该任务还没有任何运行记录，既没有指标也没有核验记录可看'}
  if(!usable.length)return{label:'缺指标',tone:'amber',usable:0,total:t.runs.length,reason:'有 '+t.runs.length+' 条运行，但都没有登记可对比的指标'}
  if(audited.length===usable.length)return{label:'证据可引用',tone:'green',reason:usable.length+' 条有指标运行的核验记录全部通过，可以进入正式比较'}
  if(failed.length)return{label:'证据不可引用',tone:'amber',reason:'有 '+failed.length+' 条运行的核验记录为未通过，引用前需要复核'}
  return{label:'证据待核验',tone:'',reason:'有 '+(usable.length-audited.length)+' 条运行有指标但没有通过的核验记录；仍会显示在矩阵里'}
}
const healths=computed(()=>Object.fromEntries(rows.value.map(t=>[t.task_id,health(t)])))
</script>
<template><div class="filters tasks-filters"><label class="search"><Search/><input v-model="f.q" placeholder="搜索任务或编号"></label><select v-model="f.plan" aria-label="关联计划"><option value="">计划</option><option v-for="p in board.plans" :value="p.plan_id">{{p.title}}</option></select><select v-for="[key,name] in [['dataset','数据集'],['model','模型'],['seed','Seed'],['status','状态']]" :aria-label="name" v-model="f[key]"><option value="">{{name}}</option><option v-for="v in options(key)" :value="String(v)">{{key==='status'?statusName(v):v}}</option></select><select v-model="f.host" aria-label="服务器"><option value="">服务器</option><option v-for="(v,k) in hosts" :value="k">{{v}}</option></select><select v-model="f.metric" aria-label="结果"><option value="">结果</option><option value="yes">有结果</option><option value="no">无结果</option></select><button class="icon" aria-label="重置筛选" v-tip="'清空全部筛选条件'" @click="reset"><RotateCcw/></button></div>
<div class="section-title"><h2>任务列表</h2><span class="count">{{rows.length}}</span></div><div class="table-wrap"><table class="tasks"><thead><tr><th>任务 / 模型</th><th>条件</th><th>数据集</th><th>Seed</th><th v-tip="'该状态取自最近一次采样快照，不代表实时状态'">最近记录状态</th><th>轮次</th><th>结果</th><th>服务器</th><th></th></tr></thead><tbody><template v-for="t in rows.slice((page-1)*25,page*25)" :key="t.task_id"><tr><td><button class="link" v-tip="'打开任务详情弹窗'" @click="$emit('openTask',t.task_id)">{{t.name}}</button><small>{{t.model||'—'}}</small></td><td class="nowrap"><span class="ellip" v-tip="t.condition?'完整条件：'+t.condition:'未登记条件'">{{t.condition||'—'}}</span></td><td class="nowrap">{{t.dataset||'—'}}</td><td>{{t.seed??'—'}}</td><td><Tag :value="t.status"/></td><td>{{latest(t).epoch??'—'}}</td><td class="nowrap"><div class="result" :class="{on:open===t.task_id}" role="button" tabindex="0" v-tip="healths[t.task_id].reason+'；点击展开/收起每条运行的状态、指标与审计结论'" @click="open=open===t.task_id?'':t.task_id" @keydown.enter="open=open===t.task_id?'':t.task_id"><span class="tag" :class="healths[t.task_id].tone">{{healths[t.task_id].label}}</span><small v-if="healths[t.task_id].total">{{healths[t.task_id].usable}}/{{healths[t.task_id].total}} 条可用</small><ChevronDown v-if="healths[t.task_id].total" class="more"/></div></td><td class="nowrap">{{serverOf(t)}}</td><td><div class="toolbar"><button class="icon" aria-label="详情" v-tip="'打开任务详情弹窗'" @click="$emit('openTask',t.task_id)"><FileText/></button><button class="text-btn" v-tip="queued(t)?'调整队列：修改目标服务器、指定使用的卡与顺序':'加入待调度队列：选择目标服务器与显存要求'" @click="$emit('enqueue',t.task_id)"><ListOrdered/><span class="action-text">{{queued(t)?'调整队列':'加入队列'}}</span></button></div></td></tr>
<tr v-if="open===t.task_id" class="run-detail"><td colspan="9"><div class="run-list"><div class="run-line" v-for="r in t.runs" :key="r.run_id"><button class="link" v-tip="'打开该运行所在任务并定位到这条运行'" @click="$emit('openTask',t.task_id,r.run_id)">{{r.run_id}}</button><Tag :value="r.status"/><span class="tag" :class="auditTone(auditOf(r))" v-tip="'审计结论来自运行的 audit_meta.passed；与是否有指标是两件事'">{{auditName(auditOf(r))}}</span><span :class="r.metrics?'':'error'">{{r.metrics?'有指标':'缺指标'}}</span><span class="muted">轮次 {{r.epoch??'—'}} / {{r.epoch_budget??'—'}}</span><span class="muted">{{hosts[r.server_id]||r.server_id||'—'}}</span><span class="muted" v-if="r.source_phase">阶段原文 {{r.source_phase}}</span></div></div></td></tr></template></tbody></table></div><p v-if="!rows.length" class="empty-inline">没有匹配的任务</p><div class="pager"><button :disabled="page<=1" @click="page--" class="icon" aria-label="上一页" v-tip="'查看上一页'"><ChevronLeft/></button>{{page}} / {{Math.max(1,Math.ceil(rows.length/25))}}<button :disabled="page*25>=rows.length" @click="page++" class="icon" aria-label="下一页" v-tip="'查看下一页'"><ChevronRight/></button></div></template>
