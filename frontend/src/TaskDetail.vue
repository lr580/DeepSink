<script setup>
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {ListOrdered} from 'lucide-vue-next'
import CopyId from './CopyId.vue'
import Tag from './Tag.vue'
import {tip} from './tip'
import {cacheProgressText,dateTime,hosts,num,statusName} from './shared'
const vTip=tip
defineEmits(['enqueue','openPlan','compare'])
const props=defineProps({task:Object,plans:Array,runId:String,live:Object,servers:Array})
const linked=computed(()=>props.plans.filter(p=>p.task_ids.includes(props.task.task_id)))
const selected=ref(props.runId||props.task.runs.at(-1)?.run_id)
const run=computed(()=>{const saved=props.task.runs.find(r=>r.run_id===selected.value),current=proc.value;return saved&&current?{...saved,status:current.phase||saved.status,source_phase:current.phase||saved.source_phase,epoch:current.epoch??saved.epoch,epoch_budget:current.epoch_budget??saved.epoch_budget}:saved})
const server=computed(()=>{const id=(run.value?.server_id)||props.task.server_id;return hosts[id]||id||'—'})
const audit=computed(()=>run.value?.audit_meta||{})
const auditLabel=computed(()=>audit.value.passed===true?'核验通过':audit.value.passed===false?'核验未通过':'没有核验记录')
const auditTone=computed(()=>audit.value.passed===true?'green':audit.value.passed===false?'amber':'')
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
  if(r.resumed_from)return{text:'不可估算',reason:'这是接续运行，轮次计数包含前序运行，与本次进程启动时间不可比'}
  if(!proc.value?.started_at)return{text:'不可估算',reason:'没有在现场进程里匹配到这次训练，无法取得启动时间'}
  if(!Number.isInteger(r.epoch)||r.epoch<3)return{text:'不可估算',reason:'已完成轮次不足 3 轮，速度还不稳定'}
  if(!Number.isInteger(r.epoch_budget)||r.epoch_budget<=r.epoch)return{text:'不可估算',reason:'缺少可信的总训练轮次'}
  const started=Date.parse(proc.value.started_at),elapsed=(now.value-started)/1000
  if(!Number.isFinite(started)||elapsed<=0)return{text:'不可估算',reason:'进程刚启动，暂时没有可用的平均轮次耗时'}
  const per=elapsed/r.epoch,remain=Math.round(per*(r.epoch_budget-r.epoch))
  return{text:'约 '+dur(remain),reason:'按进程启动至今 '+dur(elapsed)+' 完成 '+String(r.epoch)+' 轮估算，平均每轮 '+dur(Math.round(per))+'；轮次取自最近一次采样'}
})
const sampled=computed(()=>{const id=run.value?.server_id||props.task.server_id;const found=(props.servers||[]).find(s=>s.server_id===id);if(!found?.last_scan_finished_at)return{text:'—',reason:'该服务器还没有完成过现场采样'};const at=found.last_scan_finished_at;return{text:dateTime(at)+'（'+dur((now.value-Date.parse(at))/1000)+'前）',reason:'该服务器最近一次现场采样完成时间'}})
const auditFacts=computed(()=>{const a=audit.value;return[['完成轮次',a.epochs],['验证轮次',a.val_epochs??a.val_epoch_count],['训练轮次',a.train_epochs??a.train_epoch_count],['测试调用',a.test_calls??a.test_count],['完成时间',a.finished_at?dateTime(a.finished_at):null],['训练耗时',a.wall_seconds?dur(a.wall_seconds):null],['缓存未变',a.cache_unchanged===true?'是':a.cache_unchanged===false?'否':null],['接续起点',a.resume_epoch],['源提交',a.source_commit?a.source_commit.slice(0,12):null],['设备',a.device]].filter(([,v])=>v!=null&&v!=='')})
const taskFacts=computed(()=>[['数据集',props.task.dataset],['模型',props.task.model],['Seed',props.task.seed],['条件',props.task.condition],['服务器',server.value],['任务定义',props.task.source_path],['计划配置',props.task.config_path],['更新时间',props.task.updated_at?dateTime(props.task.updated_at):null]])
const runFacts=computed(()=>run.value?[['服务器',hosts[run.value.server_id]||run.value.server_id],['进程 PID',proc.value?.pid],['GPU',proc.value?.gpus?.length?proc.value.gpus.join(', '):proc.value?.phase==='cache_preparing'?'CPU':null],...(proc.value?.cache_progress?[['建库进度',cacheProgressText(proc.value.cache_progress)],['本阶段剩余',proc.value.cache_progress.remaining]]:[]),['更新时间',run.value.updated_at?dateTime(run.value.updated_at):null],['日志',run.value.log_path],['指标文件',run.value.result_path],['输出目录',run.value.output_dir],['审计文件',run.value.audit_path]]:[])
</script>
<template><div class="detail-title"><div><small>任务名称</small><h3>{{task.name}}</h3></div><div class="toolbar"><button v-for="p in linked" :key="p.plan_id" v-tip="'打开实验结果页，按计划「'+p.title+'」查看覆盖数与指标矩阵'" @click="$emit('compare',p.plan_id)">查看对比 · {{p.title}}</button><button @click="$emit('enqueue',task.task_id)" v-tip="'打开队列设置：选择目标服务器、指定使用的卡与最低显存'"><ListOrdered/>队列设置</button></div></div>
<dl class="facts"><dt>任务编号</dt><dd><CopyId :value="task.task_id"/></dd><dt>最近状态</dt><dd><Tag :value="task.status"/></dd><template v-for="[k,v] in taskFacts"><dt>{{k}}</dt><dd>{{v??'—'}}</dd></template><dt>关联计划</dt><dd><template v-if="linked.length"><button v-for="p in linked" class="link chip-link" v-tip="'打开计划详情'" @click="$emit('openPlan',p.plan_id)">{{p.title}}</button></template><template v-else>—</template></dd></dl>
<h3>运行历史 <span class="count">{{task.runs.length}}</span></h3><select class="wide" v-if="task.runs.length" v-model="selected" aria-label="运行记录" v-tip="'切换下方展示的运行记录'"><option v-for="r in task.runs" :value="r.run_id">{{hosts[r.server_id]}} · {{r.run_tag||r.run_id}} · {{r.run_id}}</option></select><p v-else class="empty-inline">尚无运行记录</p>
<template v-if="run"><div class="detail-title"><div><small>当前运行</small><h3>{{run.run_tag||run.run_id}}</h3></div><Tag :value="run.status"/></div><div class="table-wrap" v-if="run.metrics"><table><thead><tr><th>预测步</th><th>MAE</th><th>RMSE</th><th>MAPE (%)</th></tr></thead><tbody><tr v-for="(m,scope) in run.metrics"><td>{{scope}}</td><td>{{num(m?.MAE)}}</td><td>{{num(m?.RMSE)}}</td><td>{{num(typeof m?.MAPE==='number'?m.MAPE*100:null)}}</td></tr></tbody></table></div><p class="empty-inline" v-else>尚无指标</p>
<dl class="facts"><dt>运行编号</dt><dd><CopyId :value="run.run_id"/></dd><dt>当前轮次</dt><dd v-tip="'最近一次采样看到的训练轮次 / 配置声明的总轮次'">{{run.epoch??audit.epochs??'—'}} / {{run.epoch_budget??'—'}}</dd><dt>已验证轮次</dt><dd v-tip="'审计记录中的验证轮次（val_epochs），表示有多少轮经过了验证'">{{audit.val_epochs??audit.val_epoch_count??'—'}}</dd><dt>可恢复轮次</dt><dd v-tip="'可接续的轮次：优先取审计记录的 resume_epoch，否则取最近采样轮次；权重是否保留需在执行机确认'">{{audit.resume_epoch??run.epoch??'—'}}</dd><dt>预计剩余</dt><dd v-tip="eta.reason">{{eta.text}}</dd><dt>阶段原文</dt><dd><code>{{run.source_phase||'—'}}</code></dd><dt>最近采样</dt><dd v-tip="sampled.reason">{{sampled.text}}</dd><template v-for="[k,v] in runFacts"><dt>{{k}}</dt><dd>{{v??'—'}}</dd></template></dl>
<details class="other audit" v-if="run.audit_meta"><summary>核验记录 <span class="tag" :class="auditTone">{{auditLabel}}</span></summary><div class="audit-facts"><span v-for="[k,v] in auditFacts" :key="k"><b>{{k}}</b>{{v}}</span></div><details class="raw"><summary>原始 JSON</summary><pre>{{JSON.stringify(run.audit_meta,null,2)}}</pre></details></details><p class="muted" v-else>没有核验记录</p></template></template>
