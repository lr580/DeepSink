<script setup>
import {computed,reactive,ref} from 'vue'
import {Pencil,Trash2,Save,Layers} from 'lucide-vue-next'
import {api,dateTime,hosts,matches,num,runStart,statusName} from './shared'
import {renderMarkdown} from './markdown'
import {mermaidDiagrams as vMermaid} from './diagrams'
import {tip} from './tip'
import CopyId from './CopyId.vue'
import Tag from './Tag.vue'
import Coverage from './Coverage.vue'
import PlanStart from './PlanStart.vue'
import ComparisonRules from './ComparisonRules.vue'
const vTip=tip
const props=defineProps({plan:Object,tasks:Array,servers:Array,live:Object})
const emit=defineEmits(['saved','openTask','filterTasks','compare'])
const mode=ref(props.plan?'view':'edit'),original=ref(false),busy=ref(false),error=ref(''),q=ref('')
const source=computed(()=>props.plan?(original.value?props.plan.original_body:props.plan.body)||'':'')
const rendered=computed(()=>renderMarkdown(source.value,(props.plan?(original.value?props.plan.original_link_base:props.plan.link_base):'.')||'.'))
const form=reactive(props.plan?{...props.plan,task_ids:[...props.plan.task_ids]}:{plan_id:'',title:'',body:'',task_ids:[],started_at:'',status:'active',include_in_comparison:true})
const choices=computed(()=>props.tasks.filter(t=>matches(q.value,t.name,t.task_id,t.dataset)))
const linkedTasks=computed(()=>props.plan?props.plan.task_ids.map(id=>props.tasks.find(t=>t.task_id===id)||{task_id:id,missing:true,runs:[]}):[])
const runCount=computed(()=>linkedTasks.value.reduce((count,task)=>count+(task.runs?.length||0),0))
const auditState=run=>run.audit_meta&&run.audit_meta.passed===true?'passed':run.audit_meta&&run.audit_meta.passed===false?'failed':'missing'
const auditName=value=>({passed:'证据可引用',failed:'证据不可引用',missing:'证据待核验'}[value])
const auditTone=value=>value==='passed'?'green':value==='failed'?'amber':''
const metricState=(task,run)=>{if(!task.dataset||!task.model)return'meta';const overall=run.metrics?.overall;return overall&&['MAE','MAPE','RMSE'].every(key=>typeof overall[key]==='number'&&Number.isFinite(overall[key]))?'ok':'metrics'}
const metricText=(task,run,key)=>{const value=metricState(task,run)==='ok'?run.metrics.overall[key]:null;return typeof value==='number'&&Number.isFinite(value)?num(key==='MAPE'?value*100:value)+(key==='MAPE'?'%':''):'—'}
const metricNote=(task,run)=>metricState(task,run)==='meta'?'缺元数据（数据集或模型未登记）':metricState(task,run)==='metrics'?'缺指标':''
const liveStart=run=>{const proc=Object.values(props.live||{}).filter(sample=>!sample.error).flatMap(sample=>sample.processes||[]).find(proc=>proc.training&&!proc.ambiguous&&proc.run_id===run.run_id);return proc?.started_at||''}
const startText=run=>{const stored=runStart(run.started_at);if(stored)return '开始 '+stored;const at=liveStart(run);return at?'开始 '+dateTime(at):'开始时间缺失'}
const unfinished=run=>['queued','queued_after','cache_preparing','cache_ready','waiting_for_gpu','training_started','paused'].includes(run.status)
const endText=run=>{const at=run.audit_meta?.finished_at;return at?'结束 '+dateTime(at):unfinished(run)?'未结束':'结束时间缺失'}
async function submit(remove=false){
  busy.value=true; error.value=''
  try{
    await api('plans/'+(remove?'delete':props.plan?'update':'create'),{...form,started_at:form.started_at||null})
    emit('saved')
  }catch(e){error.value=e.message}finally{busy.value=false}
}
</script>
<template><p v-if="error" class="error" role="alert">{{error}}</p>
<template v-if="mode==='view'"><div class="detail-title"><div><small>计划名称</small><h3>{{plan.title}}</h3></div></div><dl class="facts"><dt>计划编号</dt><dd><CopyId :value="plan.plan_id"/></dd><dt>状态</dt><dd><Tag :value="plan.status"/></dd><dt>实际开始</dt><dd><PlanStart :plan="plan" :tasks="tasks" full/></dd><dt>关联任务</dt><dd>{{plan.task_ids.length}} 项</dd><dt>对比覆盖</dt><dd><Coverage :plan="plan" @compare="id=>emit('compare',id)"/></dd><dt>更新时间</dt><dd>{{plan.updated_at?dateTime(plan.updated_at):'—'}}</dd><dt>来源文档</dt><dd>{{plan.source_path||'—'}}</dd></dl><div class="toolbar"><div class="seg inline"><button :class="{on:!original}" v-tip="'查看当前可编辑正文'" @click="original=false">当前正文</button><button :class="{on:original}" v-tip="'查看首次录入的原文，创建后不会变化'" @click="original=true">首次原文</button></div><button @click="mode='edit'" v-tip="'切换为编辑表单，可改标题、状态、正文与关联任务'"><Pencil/>编辑</button><button @click="$emit('filterTasks',plan.plan_id)" v-tip="'打开实验任务页，只显示参加这份计划的任务（来源是计划与任务库的关联），地址带 plan 参数，刷新后仍保持'"><Layers/>查看关联任务 ({{plan.task_ids.length}})</button><button @click="mode='delete'" class="icon danger" aria-label="删除计划" v-tip="'删除计划及其任务关联，实验任务本身保留'"><Trash2/></button></div>
<div v-if="source" class="body-text markdown" v-mermaid v-html="rendered"></div><p v-else class="muted">暂无正文</p>
<h3>对比规则预览</h3><ComparisonRules :plan="plan"/>
<details class="other linked"><summary>关联任务与运行（{{linkedTasks.length}} 项任务 · {{runCount}} 条运行）</summary><p class="muted">逐条来自计划与任务的关联（plan_tasks）和任务库里的运行记录；每条运行第一行是标识与时间，第二行是准确率、轮次和服务器。缺指标的运行单独标注，不影响同块其它行。开始时间优先取运行状态文件记载的开始时间，其次取现场刷新看到的进程启动时间，结束时间取核验记录的完成时间，未结束的显示未结束。没有核验记录的统一标「证据待核验」。</p>
<div class="linked-task" v-for="t in linkedTasks" :key="t.task_id"><div class="linked-head" v-if="t.missing"><b>{{t.task_id}}</b><span class="muted">任务已不在当前任务库，关联仍保留</span></div><div class="linked-head" v-else><button class="link" v-tip="'打开任务详情'" @click="emit('openTask',t.task_id)">{{t.name}}</button><Tag :value="t.status"/><span class="muted">{{t.dataset||'—'}} · Seed {{t.seed??'—'}}</span></div>
<p class="muted" v-if="!t.runs?.length">没有运行记录</p>
<div class="run-pair" v-for="r in t.runs" :key="r.run_id"><div class="run-line"><button class="link" v-tip="'打开该运行所在任务详情'" @click="emit('openTask',t.task_id,r.run_id)">{{r.run_id}}</button><Tag :value="r.status"/><span class="tag" :class="auditTone(auditState(r))" v-tip="'核验状态来自运行附带的核验记录，和有没有指标是两件事'">{{auditName(auditState(r))}}</span><span class="muted" v-tip="'训练开始时间优先取运行状态文件记载的开始时间（换算为北京时间），其次取现场刷新看到的进程启动时间；都没有时显示缺失'">{{startText(r)}}</span><span class="muted" v-tip="'训练结束时间取核验记录的完成时间；还在排队或执行的运行显示未结束'">{{endText(r)}}</span><span class="muted">日志 <code>{{r.log_path||'—'}}</code></span><span class="muted">原件 <code>{{r.result_path||'—'}}</code></span><span class="muted" v-if="r.audit_path">核验文件 <code>{{r.audit_path}}</code></span></div>
<div class="run-line"><span :class="metricState(t,r)==='ok'?'':'error'">MAE {{metricText(t,r,'MAE')}}</span><span :class="metricState(t,r)==='ok'?'':'error'">MAPE {{metricText(t,r,'MAPE')}}</span><span :class="metricState(t,r)==='ok'?'':'error'">RMSE {{metricText(t,r,'RMSE')}}</span><span class="muted">轮次 {{r.epoch??'—'}} / {{r.epoch_budget??'—'}}</span><span class="muted">{{hosts[r.server_id]||r.server_id||'—'}}</span><span class="error" v-if="metricNote(t,r)">{{metricNote(t,r)}}</span></div></div></div>
<p v-if="!linkedTasks.length" class="muted">尚未关联任务</p></details></template>
<form v-if="mode==='edit'" @submit.prevent="submit()"><div class="fields"><label>计划编号<input v-model.trim="form.plan_id" :disabled="!!plan" required></label><label>状态<select v-model="form.status"><option v-for="v in ['active','closed']" :value="v">{{statusName(v)}}</option></select></label><label class="span">标题<input v-model.trim="form.title" required></label><label>实际开始时间<input v-model="form.started_at" placeholder="YYYY-MM-DD 或带时区的时间"></label><label class="check"><input type="checkbox" v-model="form.include_in_comparison">参与准确率对比</label><label class="span">计划正文<textarea v-model="form.body" rows="8"></textarea></label></div>
<h3>关联任务 <span class="count">{{form.task_ids.length}}</span></h3><input class="wide" v-model="q" placeholder="搜索可关联的任务"><div class="pick-list"><label v-for="t in choices" :key="t.task_id"><input type="checkbox" v-model="form.task_ids" :value="t.task_id">{{t.name}} <small>{{t.dataset}}</small></label></div><div class="actions"><button class="primary" :disabled="busy"><Save/>保存计划</button></div></form>
<template v-if="mode==='delete'"><h3>删除「{{plan.title}}」？</h3><p>将删除计划原文、当前正文和 {{plan.task_ids.length}} 条任务关联。实验任务与运行记录仍可独立查询。</p><div class="actions"><button @click="mode='view'">取消</button><button class="delete" :disabled="busy" @click="submit(true)"><Trash2/>确认删除计划</button></div></template></template>
