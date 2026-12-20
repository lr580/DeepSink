<script setup>
import {computed} from 'vue'
import {Activity,ArrowUp,ArrowDown,ListOrdered,Trash2} from 'lucide-vue-next'
import Tag from './Tag.vue'
import ControllerReady from './ControllerReady.vue'
import Failures from './Failures.vue'
import {tip} from './tip'
import {cacheProgressText,cacheStageText,dateTime,hosts,statusName} from './shared'
import {useColumnResize} from './useColumnResize'
const vTip=tip
const props=defineProps({active:Array,waiting:Array,queue:Array,tasks:Array,live:Object,busy:Boolean,syncing:Boolean,sync:Object,servers:Array,controller:Object,preview:Object,dispatches:Array,failures:Array})
const emit=defineEmits(['openTask','move','remove','sync','change','control','navigate','reviewFailure'])
const known=Object.keys(hosts)
// 日志时间戳是服务器本地时间，直接取时分秒展示，不做时区换算。
const logClock=value=>String(value||'').split(' ').pop()||'—'
const pad=n=>String(n).padStart(2,'0')
const stamp=value=>{const d=value?new Date(value):null;return d&&!isNaN(d)?pad(d.getMonth()+1)+'/'+pad(d.getDate())+' '+pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds()):'—'}
const ago=value=>{if(!value)return '';const ms=Date.now()-Date.parse(value);if(!isFinite(ms)||ms<0)return '';const min=Math.max(1,Math.round(ms/60000));if(min<60)return '已运行 '+min+' 分钟';const hours=Math.floor(min/60);if(hours<24)return '已运行 '+hours+' 小时 '+(min%60)+' 分';return '已运行 '+Math.floor(hours/24)+' 天 '+(hours%24)+' 小时'}
const shortServer=id=>id==='new'?'新服':id==='old'?'老服':(hosts[id]||id||'')
const gpuText=t=>t.gpus?.length?shortServer(t.server_id)+' GPU '+t.gpus.join(', '):t.confirmed&&t.status==='cache_preparing'?shortServer(t.server_id)+' CPU':'—'
const gpuTip=t=>t.gpus?.length?(hosts[t.server_id]||'未知服务器')+' · GPU '+t.gpus.join(', ')+(t.pids?.length?' · PID '+t.pids.join(', '):''):''
// 任务入口的悬停首行保留打开说明，次行补日志路径；路径过长由气泡按可用宽度换行。
const openHint=t=>t.log_path?'打开任务详情\n'+t.log_path:'打开任务详情'
// 单轮耗时单位的展示形式：不到 1 分钟按秒，1 小时内按分，更久按「时 分」。
const perLabel=s=>s<60?Math.round(s)+' 秒':s<3600?Math.round(s/60)+' 分':Math.floor(s/3600)+' 时 '+Math.round(s%3600/60)+' 分'
// 单轮耗时取训练日志里最近 3 轮开始时间的平均间隔（不足 3 轮时用已有间隔）；没有连续两轮时间或轮次缺失时不估算，耗时与完成时间共用这次计算。
const epochSeconds=t=>Number.isFinite(t.epoch_seconds)&&t.epoch_seconds>0?t.epoch_seconds:null
const epochSpeed=t=>{const per=epochSeconds(t);return per?'约 '+perLabel(per)+'一轮':''}
// 剩余时间按剩余轮次乘单轮耗时向上取整小时；轮次、总轮次或单轮耗时缺任一项时不显示，不用猜测值。
const etaText=t=>{const per=epochSeconds(t);if(!per||!Number.isInteger(t.epoch)||!Number.isInteger(t.epoch_budget))return '';const left=t.epoch_budget-t.epoch;if(left<=0)return '';const hours=Math.ceil(left*per/3600);const days=Math.floor(hours/24);return '预计 '+(days?days+' 天'+(hours%24?' '+hours%24+' 时':''):hours+' 时')+'后完成'}
const stateTip=t=>t.stale?'本次现场采样失败，当前显示的是已有记录，请在服务器页核对采样时间。':t.ambiguous?'现场进程无法唯一归属运行：'+t.ambiguous+'。已标为归属待核对，不沿用该任务旧运行的轮次与指标，请人工核对后再引用。':t.confirmed?(t.status==='cache_preparing'?'现场采样看到缓存准备进程：正在生成或复用检索缓存，训练尚未开始。':'现场采样看到训练进程仍在运行；轮次优先取当前进程日志，其次取最近一次实验记录同步。'):(t.status==='cache_preparing'?'执行记录显示处于准备缓存阶段，但本次现场采样没有看到对应进程，可能尚未启动、已结束或运行在其他机器上。':'执行记录显示训练已开始（因此标为训练中），本次现场采样未确认到进程，可能刚启动、已结束或运行在其他机器上。')
const groups=(items,of)=>{const list=known.map(id=>({id,label:hosts[id],items:items.filter(t=>of(t)===id)}));const rest=items.filter(t=>!known.includes(of(t)));if(rest.length) list.push({id:'unspecified',label:'未指定',items:rest});return list}
const activeGroups=computed(()=>groups(props.active,t=>t.server_id))
// 同一任务只保留一行；已在准备缓存或训练的任务不再出现在待开始列表。
const pendingRows=computed(()=>{const activeIds=new Set(props.active.map(t=>t.task_id));const waiting=new Map((props.waiting||[]).filter(t=>!activeIds.has(t.task_id)).map(t=>[t.task_id||t.key,{...t,manual:false}]));const rows=props.queue.filter(t=>!activeIds.has(t.task_id)).map(t=>{const observed=waiting.get(t.task_id);waiting.delete(t.task_id);return {...observed,...t,run_id:observed?.run_id,waitingStatus:observed?.status,manual:true}});return [...rows,...waiting.values()]})
const editable=t=>t.manual&&!t.waitingStatus&&!dispatchFor(t)
const waitingLabel=t=>dispatchFor(t)?(dispatchFor(t).state==='uncertain'?'启动情况待核对':'正在启动'):(t.waitingStatus||t.status)==='queued_after'?'等待前序完成':(t.waitingStatus||t.status)==='cache_ready'?'缓存已就绪':(t.waitingStatus||t.status)==='waiting_for_gpu'?'等待空闲 GPU':'等待执行条件'
const waitingHelp=t=>dispatchFor(t)?'本机已派发，正在核对服务器回执；无需再次加入队列。':'由服务器上的等待程序继续推进；条件满足后开始训练，无需重复派发。'
const serverText=t=>hosts[t.server_id]||'待分配服务器'

// 同步回执在页面底部逐服展示：最近入库来自本地库，导入数与失败原因来自本次会话的回执。
const receipts=computed(()=>Object.keys(hosts).map(id=>({id,label:hosts[id],at:props.servers?.find(s=>s.server_id===id)?.last_scan_finished_at||'',receipt:props.sync?.servers?.[id]})))
const receiptRows=computed(()=>props.syncing?receipts.value:receipts.value.filter(row=>row.receipt))
const dispatchFor=t=>(props.dispatches||[]).find(d=>d.task_id===t.task_id&&['claimed','running','uncertain'].includes(d.state))
const report=computed(()=>props.preview||props.controller?.latest?.preview)
// controller 状态标签沿用现有状态色：运行中为绿色，正在停止为琥珀色，未运行为默认灰。
const controllerRunning=computed(()=>!!props.controller?.running)
const controllerText=computed(()=>controllerRunning.value?(props.controller.stopping?'正在停止新增派发':'运行中'):'已停止新增派发')
const controllerTone=computed(()=>controllerRunning.value?(props.controller?.stopping?'amber':'green'):'')
const controllerTip=computed(()=>controllerRunning.value?(props.controller?.stopping?'停止信号已发出，本轮核对结束后不再新增派发；已启动的训练继续执行。':'本机调度器按队列顺序核对并派发，每轮重新采样资源，最多派发一项。'):'本机调度器未运行，不会新增派发；已启动的 worker 继续执行，队列保留位置。')
// 预览结果按是否已有候选卡分成两组，只有第一组会在下一轮被认领。
const hasCandidates=t=>Object.keys(t.candidates||{}).length>0
const readyTasks=computed(()=>(report.value?.tasks||[]).filter(hasCandidates))
const blockedTasks=computed(()=>(report.value?.tasks||[]).filter(t=>!hasCandidates(t)))
// 预览说明以服务器编号开头时拆成服务器名和原因，便于逐条阅读；其余整句保留。
const splitNote=note=>{const cut=note.indexOf(' ');const head=cut>0?note.slice(0,cut):'';return hosts[head]?{server:hosts[head],text:note.slice(cut+1)}:{server:'',text:note}}
const readyNotes=t=>(t.explanations||[]).filter(note=>!note.includes('候选 GPU ')).map(splitNote)
const blockedNotes=t=>(t.explanations||[]).map(splitNote)
const blockedLabel=t=>(previewOf(t)?.explanations||[]).some(note=>note.includes('没有空闲 GPU'))?'等待空闲 GPU':'等待条件满足'
const reportSource=computed(()=>props.preview?'本次点击预览':'本机调度器最近一轮')
// 派发预览按任务贴合到队列行上，面板只保留汇总数量，避免同一批任务列两遍。
const previewOf=t=>(report.value?.tasks||[]).find(row=>row.task_id===t.task_id)
const previewReady=t=>{const row=previewOf(t);return !!row&&hasCandidates(row)}
// 采样时间逐服展示；距今时长取各服里最早的一次，controller 每轮都会重新采样，较早的结果不代表当前资源。
const sampleRows=computed(()=>Object.entries(report.value?.sampled_at||{}).filter(([,at])=>at).map(([id,at])=>({id,label:hosts[id]||id,at})))
const sampleText=computed(()=>sampleRows.value.map(row=>row.label+' '+stamp(row.at)).join(' · '))
const sampleMinutes=computed(()=>{const times=sampleRows.value.map(row=>Date.parse(row.at)).filter(Number.isFinite);return times.length?Math.max(0,Math.round((Date.now()-Math.min(...times))/60000)):null})
const sampleAgo=computed(()=>sampleMinutes.value===null?'':sampleMinutes.value<1?'刚刚':sampleMinutes.value<60?sampleMinutes.value+' 分钟前':Math.floor(sampleMinutes.value/60)+' 小时 '+(sampleMinutes.value%60)+' 分钟前')
const sampleTone=computed(()=>sampleMinutes.value!==null&&sampleMinutes.value>=2?'amber':'')
const index=t=>props.queue.findIndex(row=>row.task_id===t.task_id)
const serverChoice=t=>{const ids=t.allowed_server_ids;if(ids===null)return'all';if(!ids.length)return'none';if(ids.length===2&&known.every(id=>ids.includes(id)))return'both';return ids[0]}
const serverIds=value=>value==='all'?null:value==='both'?[...known]:value==='none'?[]:[value]
const cardValue=t=>t.gpu_ids?.length===1?String(t.gpu_ids[0]):t.gpu_ids?.length?'multiple':''
const cardLabel=t=>{const ids=[...(t.gpu_ids||[])].sort((a,b)=>a-b);return ids.length&&ids.every((id,i)=>id===ids[0]+i)?'GPU '+ids[0]+'–'+ids.at(-1):'GPU '+ids.join(', ')}
const cardsFor=t=>{const ids=[...new Set((t.allowed_server_ids===null?known:t.allowed_server_ids).flatMap(id=>(props.live?.[id]?.gpus||[]).map(g=>g.gpu)))].sort((a,b)=>a-b);return ids.length?ids:[0,1]}
function setCards(t,value){if(value==='multiple'||value===cardValue(t))return;emit('change',{action:'add',task_ids:[t.task_id],gpu_ids:value===''?null:[Number(value)]})}
// 活跃和待开始各自保留列宽，采样刷新不重置已拖好的宽度。
const {colWidths:activeWidths,style:activeStyle,startResize:startActiveResize}=useColumnResize({columns:()=>6})
const {colWidths:queueWidths,style:queueStyle,startResize:startQueueResize}=useColumnResize({columns:()=>5})
</script>
<template>
<div class="section-title"><h2><Activity/>活跃实验 <span class="count">{{active.length}}</span></h2><button :disabled="syncing" v-tip="'扫描服务器上的 logs/checkpoints 并写入本地库，耗时较长'" @click="$emit('sync')">{{syncing?'正在同步':'同步实验记录'}}</button></div>
<div v-if="active.length" class="groups"><section v-for="g in activeGroups" :key="g.id" class="group"><div class="group-head"><b>{{g.label}}</b><span class="count">{{g.items.length}}</span></div><div v-if="g.items.length" class="table-wrap"><table :style="activeStyle" @pointerdown="startActiveResize"><colgroup v-if="activeWidths"><col v-for="(width,i) in activeWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th>任务<span class="col-grip"></span></th><th>状态<span class="col-grip"></span></th><th>轮次<span class="col-grip"></span></th><th>开始时间<span class="col-grip"></span></th><th>更新时间<span class="col-grip"></span></th><th>GPU / PID<span class="col-grip"></span></th></tr></thead><tbody><tr v-for="t in g.items" :key="t.key"><td><button v-if="t.task_id" class="link" v-tip="openHint(t)" @click="$emit('openTask',t.task_id,t.run_id)">{{t.name}}</button><b v-else v-tip="t.log_path||''">{{t.name}}</b><small v-if="etaText(t)" v-tip="'按最近 3 轮平均耗时 × 剩余轮次估算，不足 3 轮时用已有轮次'">{{etaText(t)}}</small></td><td><Tag :value="t.status" :confirmed="t.confirmed" :hint="stateTip(t)+' 点击查看状态说明。'"/><small v-if="t.stale">现场采样失败</small></td><td class="nowrap"><template v-if="t.cache_progress">{{cacheProgressText(t.cache_progress)}}<small v-if="cacheStageText(t.cache_progress)" v-tip="'剩余时间取自当前进程日志的进度显示，仅涵盖当前数据划分'">{{cacheStageText(t.cache_progress)}}</small></template><template v-else>{{t.epoch??'—'}} / {{t.epoch_budget??'—'}}</template><small v-if="epochSpeed(t)" v-tip="'取训练日志最近 3 轮的平均耗时，不足 3 轮时用已有轮次'">{{epochSpeed(t)}}</small></td><td class="nowrap">{{stamp(t.started_at)}}<small v-if="ago(t.started_at)">{{ago(t.started_at)}}</small></td><td class="nowrap">{{stamp(t.sampled_at)}}<small v-if="t.confirmed&&t.epoch_finished_at" v-tip="'取训练日志最近一条训练结果行的时间，即上一轮训练结束（服务器本地时间）'">上轮完成于 {{logClock(t.epoch_finished_at)}}</small></td><td class="nowrap gpu-cell" v-tip="gpuTip(t)">{{gpuText(t)}}<small v-if="t.pids.length">PID {{t.pids.join(', ')}}</small></td></tr></tbody></table></div><p v-else class="empty-inline">该服务器暂无活跃实验</p></section></div>
<p v-else class="empty-inline"><Activity/>当前采样暂无活跃实验</p>
<Failures :failures="failures||[]" :tasks="tasks||[]" :busy="busy" @open-task="(id,run)=>emit('openTask',id,run)" @review="data=>emit('reviewFailure',data)"/>
<section class="group controller-card"><div class="group-head"><b v-tip="'本机管理唯一队列；新旧服务器仅执行 worker。允许双服的任务在派发时确定服务器与 GPU，同机配对按执行定义约束。'">本机调度器</b><span class="tag" :class="controllerTone" v-tip="controllerTip"><i></i>{{controllerText}}</span><div class="toolbar controller-actions"><button :disabled="busy||controller?.stopping" v-tip="'暂停后续新增派发，本轮核对结束后释放本机锁；已启动的训练继续执行'" @click="$emit('control',controller?.running?'stop':'start')">{{controller?.running?'停止新增派发':'启动自动派发'}}</button><button :disabled="busy" v-tip="'只读检查每项任务的执行入口、前置依赖、同机配对和双服当前空闲卡；每次点击都重新现场采样，不认领也不派发'" @click="$emit('control','preview')">预览可执行任务</button></div></div>
<p v-if="controller?.error" class="error">{{controller.error}}</p>
<div v-if="report" class="report-head"><b>预览结果</b><small v-tip="'优先显示本次点击的预览；没有点击结果时用本机调度器最近一轮的检查结果'">{{reportSource}}</small><span class="tag" :class="sampleTone" v-tip="'资源判断取自这次现场采样：逐服 SSH 读取 nvidia-smi 与卡锁。点「预览可执行任务」或本机调度器每轮都会重新采样；显示较早说明这份结果不是最新现场'"><i></i>采样 {{sampleText||'时间未知'}}<template v-if="sampleAgo"> · {{sampleAgo}}</template></span><span class="report-sum" v-tip="'队列每一行都标注了可立即派发或阻塞原因，这里只汇总数量，不再重复列出任务'">可派发 {{readyTasks.length}}、阻塞 {{blockedTasks.length}}</span></div>
<p v-else class="report-empty">尚未检查：点「预览可执行任务」现场采样两服资源，或等本机调度器下一轮自动生成。</p>
<p v-for="(error,id) in report?.errors||{}" :key="id" class="error">{{hosts[id]||id}}：{{error}}</p>
<p v-for="d in (dispatches||[]).filter(d=>d.state==='uncertain')" :key="d.task_id" class="error">派发待核对：{{d.task_id}} · {{hosts[d.server_id]}} · {{d.error||'尚未确认原 worker 状态'}}，保留认领并禁止重派。</p>
</section>
<div class="section-title"><h2 v-tip="'所有尚未开始的任务都在这里。等待原因说明目前缺少的条件；已交给服务器的运行会自动推进，本机队列中的任务由调度器按顺序派发。'"><ListOrdered/>待开始 <span class="count">{{pendingRows.length}}</span></h2></div>
<div v-if="pendingRows.length" class="table-wrap pending-wrap"><table class="pending-table" :style="queueStyle" @pointerdown="startQueueResize"><colgroup v-if="queueWidths"><col v-for="(width,i) in queueWidths" :key="i" :style="{width:width+'px'}"></colgroup><thead><tr><th>顺序<span class="col-grip"></span></th><th>任务<span class="col-grip"></span></th><th>等待原因<span class="col-grip"></span></th><th>资源安排<span class="col-grip"></span></th><th>操作<span class="col-grip"></span></th></tr></thead><tbody><tr v-for="t in pendingRows" :key="t.task_id||t.key"><td class="nowrap">{{t.manual?t.queue_position:'—'}}</td><td class="queue-task"><button class="link" v-tip="'打开任务详情'" @click="$emit('openTask',t.task_id,t.run_id)">{{t.name}}</button><ControllerReady v-if="t.manual" :task="t"/><small v-else class="pending-owner">服务器已登记<template v-if="t.recorded_at"> · {{stamp(t.recorded_at)}}</template></small></td><td class="preview-cell"><template v-if="!editable(t)"><span class="tag" :class="dispatchFor(t)?.state==='uncertain'?'amber':''" v-tip="waitingHelp(t)"><i></i>{{waitingLabel(t)}}</span><small>{{dispatchFor(t)?'已交给服务器执行':'由服务器等待程序推进'}}</small></template><template v-else-if="!report"><span class="tag"><i></i>{{controllerRunning?'等待资源检查':'等待开启自动派发'}}</span></template><template v-else-if="!previewOf(t)"><span class="tag"><i></i>等待资源检查</span><small>下一轮调度时检查</small></template><template v-else-if="previewReady(t)"><span class="tag green" v-tip="'执行入口、依赖和同机配对都满足，且目标服务器当前有空闲卡达到显存门槛'"><i></i>可开始</span><span v-if="report.first_candidate===t.task_id" class="tag green" v-tip="'按队列顺序排在最前，下一轮优先尝试派发这一项'"><i></i>下一轮</span><span v-for="(gpus,id) in previewOf(t).candidates" :key="id" class="tag" v-tip="'这次采样中满足显存门槛的空闲卡；认领后会复核'"><i></i>{{hosts[id]||id}} GPU {{gpus.join(', ')}}</span><div v-for="(note,i) in readyNotes(previewOf(t))" :key="i" class="reason"><b v-if="note.server">{{note.server}}</b><span>{{note.text}}</span></div></template><template v-else><span class="tag amber" v-tip="'任务保留队列位置；原因来自这次现场采样'"><i></i>{{blockedLabel(t)}}</span><div v-for="(note,i) in blockedNotes(previewOf(t))" :key="i" class="reason"><b v-if="note.server">{{note.server}}</b><span>{{note.text}}</span></div></template></td><td class="pending-resources"><div class="resource-field"><span class="resource-label">服务器</span><span v-if="!editable(t)" class="pending-server">{{serverText(t)}}</span><select v-else class="inline" :value="serverChoice(t)" :aria-label="'允许服务器 '+t.name" v-tip="'等待时只限制允许范围，派发时选择具体服务器'" @change="$emit('change',{action:'add',task_ids:[t.task_id],allowed_server_ids:serverIds($event.target.value)})"><option value="all">按全局配置</option><option value="both">新服和旧服</option><option value="new">仅新服务器</option><option value="old">仅旧服务器</option><option value="none">暂无允许服务器</option></select></div><div class="resource-field"><span class="resource-label">GPU</span><span v-if="!editable(t)">{{dispatchFor(t)?.gpu!==undefined?'GPU '+dispatchFor(t).gpu:'等待分配'}}</span><select v-else class="inline" :value="cardValue(t)" :aria-label="'指定 GPU '+t.name" v-tip="t.gpu_ids?.length?'允许 GPU：'+t.gpu_ids.join(', '):'自动选择符合空闲条件的 GPU'" @change="setCards(t,$event.target.value)"><option value="">自动选择</option><option v-if="cardValue(t)==='multiple'" value="multiple" disabled>{{cardLabel(t)}}</option><option v-for="card in cardsFor(t)" :value="String(card)">GPU {{card}}</option></select></div><small v-if="t.manual" v-tip="'启动需要的最低空闲显存；未单独设置时沿用执行清单'">{{t.min_free_mib==null?'最低空闲显存按清单':'空闲显存 ≥ '+t.min_free_mib+' MiB'}}</small></td><td><div v-if="editable(t)" class="toolbar pending-actions"><button class="icon" :aria-label="'上移 '+t.name" v-tip="'与上一条交换顺序'" :disabled="!index(t)||busy" @click="$emit('move',index(t),-1)"><ArrowUp/></button><button class="icon" :aria-label="'下移 '+t.name" v-tip="'与下一条交换顺序'" :disabled="index(t)===queue.length-1||busy" @click="$emit('move',index(t),1)"><ArrowDown/></button><button class="icon" :aria-label="'移出队列 '+t.name" v-tip="'从待调度队列移出，任务本身保留'" :disabled="busy" @click="$emit('remove',t.task_id)"><Trash2/></button></div><span v-else class="pending-managed" v-tip="waitingHelp(t)">{{dispatchFor(t)?'已派发':'自动等待'}}</span></td></tr></tbody></table></div>
<p v-else class="empty-inline"><ListOrdered/>暂无待开始的任务</p>
<div v-if="receiptRows.length" class="sync-receipts"><p v-for="row in receiptRows" :key="row.id"><b>{{row.label}}</b><span>最近入库 {{row.at?dateTime(row.at):'尚未入库'}}</span><span v-if="row.receipt?.error" class="error">同步失败：{{row.receipt.error}}</span><span v-else-if="row.receipt?.skipped">未导入：{{row.receipt.skipped}}</span><span v-else-if="row.receipt">已导入 <button class="link" v-tip="'打开实验任务页，查看'+row.label+'的累计任务；回执数字仅统计本次扫描'" @click="$emit('navigate','tasks',{server:row.id})">{{row.receipt.tasks??'—'}} 个任务</button> · <button class="link" v-tip="'打开实验结果页的运行记录，只看'+row.label+'上的运行'" @click="$emit('navigate','results',{server:row.id,scope:'runs'})">{{row.receipt.runs??'—'}} 条运行</button> · <button class="link" v-tip="'打开实验任务页，筛出状态为归属待核对的记录；同步回执统计的是本次扫描中需要人工核对的来源条数，两者口径不同'" @click="$emit('navigate','tasks',{status:statusName('output_ambiguous')})">{{row.receipt.review??0}} 条待核对</button></span><span v-else>同步中，完成后回执在这里显示</span></p></div>
</template>

<style scoped>
.pending-table{table-layout:fixed;min-width:900px;width:100%}.pending-table th:nth-child(1){width:6%}.pending-table th:nth-child(2){width:27%}.pending-table th:nth-child(3){width:27%}.pending-table th:nth-child(4){width:25%}.pending-table th:nth-child(5){width:15%}.pending-table td{vertical-align:top}.pending-table .queue-task>.link{display:block;max-width:100%;text-align:left;white-space:normal;overflow-wrap:anywhere;line-height:1.55}.pending-table select{width:100%;max-width:100%;min-width:0}.pending-table .reason{align-items:flex-start;overflow-wrap:anywhere}.pending-table .preview-cell .tag{white-space:normal;height:auto;line-height:1.6}.pending-table small,.pending-managed{color:#71818a;font-size:15px;line-height:1.6}.pending-actions{flex-wrap:nowrap;gap:6px}.pending-actions .icon{width:36px;height:36px;padding:7px}.pending-owner{margin-top:6px}.pending-server{white-space:nowrap}.resource-field{display:grid;grid-template-columns:48px minmax(0,1fr);align-items:center;gap:6px;margin-bottom:8px}.resource-label{font-size:14px;color:#71818a}.pending-resources>small{margin-top:4px;white-space:normal}
</style>
