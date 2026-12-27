<script setup>
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {ListOrdered} from 'lucide-vue-next'
import CopyId from './CopyId.vue'
import RunCurves from './RunCurves.vue'
import Tag from './Tag.vue'
import {tip} from './tip'
import {cacheProgressText,dateTime,hosts,num,statusName} from './shared'
const vTip=tip
defineEmits(['enqueue','openPlan','openTask','compare'])
const props=defineProps({task:Object,plans:Array,runId:String,live:Object,servers:Array})
const linked=computed(()=>props.plans.filter(p=>p.task_ids.includes(props.task.task_id)))
const comparable=computed(()=>linked.value.filter(p=>p.include_in_comparison!==false))
// 查看对比按钮超过 3 项时先收起，点省略号展开，展开后提供折叠入口。
const expanded=ref(false)
const visibleComparable=computed(()=>expanded.value?comparable.value:comparable.value.slice(0,3))
const selected=ref(props.runId||props.task.runs.at(-1)?.run_id)
const run=computed(()=>{const saved=props.task.runs.find(r=>r.run_id===selected.value),current=proc.value;return saved&&current?{...saved,status:current.phase||saved.status,source_phase:current.phase||saved.source_phase,epoch:current.epoch??saved.epoch,epoch_budget:current.epoch_budget??saved.epoch_budget}:saved})
const server=computed(()=>{const id=(run.value?.server_id)||props.task.server_id;return hosts[id]||id||'—'})
const dur=s=>!Number.isFinite(s)||s<0?'—':s<60?'不到 1 分钟':s<3600?Math.round(s/60)+' 分钟':s<86400?Math.floor(s/3600)+' 小时 '+Math.round(s%3600/60)+' 分':Math.floor(s/86400)+' 天 '+Math.round(s%86400/3600)+' 小时'
const now=ref(Date.now())
let timer
onMounted(()=>{timer=setInterval(()=>now.value=Date.now(),30000)})
onUnmounted(()=>clearInterval(timer))
const proc=computed(()=>Object.values(props.live||{}).filter(sample=>!sample.error).flatMap(sample=>sample.processes||[]).find(p=>p.training&&!p.ambiguous&&p.task_id===props.task.task_id&&(!selected.value||p.run_id===selected.value)))
const eta=computed(()=>{
  const r=run.value
  if(!r)return{text:'不可估算',reason:'还没有运行记录'}
  if(r.status!=='training_started')return{text:'不可估算',reason:'最近记录状态为「'+statusName(r.status)+'」，只有训练中的运行才估算剩余时间'}
  const per=proc.value?.epoch_seconds
  if(!Number.isFinite(per)||per<=0)return{text:'不可估算',reason:'训练日志里没有连续两轮的记录时间，无法取得单轮耗时'}
  if(!Number.isInteger(r.epoch)||!Number.isInteger(r.epoch_budget)||r.epoch_budget<=r.epoch)return{text:'不可估算',reason:'缺少可信的总训练轮次'}
  const remain=Math.round(per*(r.epoch_budget-r.epoch))
  return{text:'约 '+dur(remain),reason:'按训练日志最近 3 轮的平均耗时 '+dur(Math.round(per))+' × 剩余 '+String(r.epoch_budget-r.epoch)+' 轮估算；轮次取自最近一次采样'}
})
const sampled=computed(()=>{const id=run.value?.server_id||props.task.server_id;const found=(props.servers||[]).find(s=>s.server_id===id);if(!found?.last_scan_finished_at)return{text:'—',reason:'该服务器还没有完成过现场采样'};const at=found.last_scan_finished_at;return{text:dateTime(at)+'（'+dur((now.value-Date.parse(at))/1000)+'前）',reason:'该服务器最近一次现场采样完成时间'}})
const taskFacts=computed(()=>[['数据集',props.task.dataset],['模型',props.task.model],['Seed',props.task.seed],['条件',props.task.condition],['备注',props.task.note],['服务器',server.value],['任务定义',props.task.source_path],['计划配置',props.task.config_path],['更新时间',props.task.updated_at?dateTime(props.task.updated_at):null]])
const runFacts=computed(()=>run.value?[['服务器',hosts[run.value.server_id]||run.value.server_id],['进程 PID',proc.value?.pid],['GPU',proc.value?.gpus?.length?proc.value.gpus.join(', '):proc.value?.phase==='cache_preparing'?'CPU':null],...(proc.value?.cache_progress?[['建库进度',cacheProgressText(proc.value.cache_progress)],['本阶段剩余',proc.value.cache_progress.remaining]]:[]),['更新时间',run.value.updated_at?dateTime(run.value.updated_at):null],['日志',run.value.log_path],['指标文件',run.value.result_path],['输出目录',run.value.output_dir],['审计文件',run.value.audit_path]]:[])
</script>
<template><div class="detail-title detail-head"><div><small>任务名称</small><h3>{{task.name}}</h3></div><div class="toolbar"><button v-for="p in visibleComparable" :key="p.plan_id" v-tip="'打开实验结果页，按计划「'+p.title+'」查看覆盖数与指标矩阵'" @click="$emit('compare',p.plan_id)">查看对比 · {{p.title}}</button><button v-if="comparable.length>3&&!expanded" v-tip="'还有 '+(comparable.length-3)+' 份计划，点击展开全部查看对比按钮'" @click="expanded=true">…</button><button v-else-if="comparable.length>3" v-tip="'收起多余的查看对比按钮，只显示前 3 项'" @click="expanded=false">折叠</button><button @click="$emit('enqueue',task.task_id)" v-tip="'打开队列设置：选择目标服务器、指定使用的卡与最低显存'"><ListOrdered/>队列设置</button></div></div>
<dl class="facts"><dt>任务编号</dt><dd><CopyId :value="task.task_id"/></dd><dt>最近状态</dt><dd><Tag :value="task.status"/></dd><template v-for="[k,v] in taskFacts"><dt>{{k}}</dt><dd>{{v??'—'}}</dd></template><dt>关联计划</dt><dd><template v-if="linked.length"><button v-for="p in linked" class="link chip-link" v-tip="'打开计划详情'" @click="$emit('openPlan',p.plan_id)">{{p.title}}</button></template><template v-else>—</template></dd></dl>
<h3>运行历史 <span class="count">{{task.runs.length}}</span></h3><select class="wide" v-if="task.runs.length" v-model="selected" aria-label="运行记录" v-tip="'切换下方展示的运行记录'"><option v-for="r in task.runs" :value="r.run_id">{{hosts[r.server_id]}} · {{r.run_tag||r.run_id}} · {{r.run_id}}</option></select><p v-else class="empty-inline">尚无运行记录</p><RunCurves v-if="run" :run="run"/>
<template v-if="run"><div class="detail-title"><div><small>当前运行</small><h3 v-tip="'运行名称取自启动时登记的 run_tag，通常是「实验批次_seed种子_主机或服务器标记_登记日期」；具体组合由启动脚本决定，来源是 logs/<实验组>/<run_tag>/ 目录名（扫描）或调度派发标签，看板原样显示'"><span class="run-name-tag">运行名称</span>{{run.run_tag||run.run_id}}</h3></div><Tag :value="run.status"/></div><div class="table-wrap" v-if="run.metrics"><table><thead><tr><th>预测步</th><th>MAE</th><th>RMSE</th><th>MAPE (%)</th></tr></thead><tbody><tr v-for="(m,scope) in run.metrics"><td>{{scope}}</td><td>{{num(m?.MAE)}}</td><td>{{num(m?.RMSE)}}</td><td>{{num(typeof m?.MAPE==='number'?m.MAPE*100:null)}}</td></tr></tbody></table></div><p class="empty-inline" v-else>尚无指标</p>
<section v-if="run.failure" class="failure-detail"><h3>失败与处理记录</h3><dl class="facts"><dt>失败阶段</dt><dd>{{run.failure.stage}}</dd><dt>失败时间</dt><dd>{{dateTime(run.failure.failed_at)}}</dd><dt>失败 GPU</dt><dd>{{run.failure.gpu??'未采集'}}</dd><dt>退出码</dt><dd>{{run.failure.exit_code??'未采集'}}</dd><dt>错误说明</dt><dd>{{run.failure.error}}</dd><dt v-if="run.failure.audit_log_path">审计日志</dt><dd v-if="run.failure.audit_log_path">{{run.failure.audit_log_path}}</dd><dt>处理状态</dt><dd>{{run.failure.retry_task_id?run.failure.disposition_label:run.failure.superseded?'已有后续运行':run.failure.disposition_label}}</dd><template v-if="run.failure.retry_task_id"><dt>关联重跑</dt><dd><button class="link" @click="$emit('openTask',run.failure.retry_task_id,run.failure.retry_run_id)">{{run.failure.retry_task_name||run.failure.retry_task_id}}</button></dd></template><dt>处理说明</dt><dd>{{run.failure.note||'尚未记录，可到进行中任务页填写'}}</dd></dl></section>
<dl class="facts"><dt>运行编号</dt><dd><CopyId :value="run.run_id"/></dd><dt>当前轮次</dt><dd v-tip="'最近一次采样看到的训练轮次 / 配置声明的总轮次'">{{run.epoch??'—'}} / {{run.epoch_budget??'—'}}</dd><dt>可恢复轮次</dt><dd v-tip="'可接续的轮次取最近采样轮次；权重是否保留需在执行机确认'">{{run.epoch??'—'}}</dd><dt>预计剩余</dt><dd v-tip="eta.reason">{{eta.text}}</dd><dt>阶段原文</dt><dd><code>{{run.source_phase||'—'}}</code></dd><dt>最近采样</dt><dd v-tip="sampled.reason">{{sampled.text}}</dd><template v-for="[k,v] in runFacts"><dt>{{k}}</dt><dd>{{v??'—'}}</dd></template></dl></template></template>
<style scoped>
.run-name-tag{display:inline-block;margin-right:9px;padding:1.5px 7.5px;border:1px solid #d7dfe1;border-radius:4px;background:#f4f7f7;color:#52656e;font-size:13.5px;font-weight:500;vertical-align:middle}
</style>
