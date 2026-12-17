<script setup>
import {computed,reactive} from 'vue'
import {Server,Cpu,Activity,Radio,MemoryStick,HardDrive,AlertCircle} from 'lucide-vue-next'
import ProcessList from './ProcessList.vue'
import {tip} from './tip'
import {hosts,dateTime} from './shared'
const vTip=tip
const props=defineProps({live:Object, full:Boolean, logins:Object, rules:Object, servers:Array})
defineEmits(['openTask'])
const copied=reactive({})
const login=id=>props.logins?.[id]
const loginCmd=id=>{const item=login(id);return item?'ssh -p '+item.port+' '+item.user+'@'+item.host:''}
function fallbackCopy(text){const area=document.createElement('textarea');area.value=text;area.style.position='fixed';area.style.top='-1000px';document.body.appendChild(area);area.focus();area.select();const done=document.execCommand('copy');area.remove();if(!done)throw Error('复制失败')}
async function copy(id){const text=loginCmd(id);if(!text)return;try{if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(text);else fallbackCopy(text);copied[id]='ok'}catch(e){try{fallbackCopy(text);copied[id]='ok'}catch(err){copied[id]='fail'}}setTimeout(()=>{copied[id]=''},1600)}
const gib=mib=>typeof mib==='number'?(mib/1024).toFixed(1)+' GiB':'—'
const gb=b=>typeof b==='number'?(b/1e9).toFixed(1)+' GB':'—'
const minutesAgo=v=>{const m=Math.max(0,Math.round((Date.now()-Date.parse(v))/60000));return m<1?'刚刚统计':m+' 分钟前统计'}
// 最近入库时间来自本地库的服务器行，服务重启后仍可查。
const scanAt=id=>props.servers?.find(s=>s.server_id===id)?.last_scan_finished_at||''
// 预留卡数按本机连接配置取值，悬停说明也随配置变化，不写死台数。
const reserveTip=n=>n?'启动单卡任务后仍保留 '+n+' 张空闲卡，只空 '+n+' 张时继续等待':'不保留空闲卡，有空卡且达到显存门槛即可派发'
const repoText=r=>typeof r.bytes==='number'?'仓库占用 '+gb(r.bytes):(r.error?'仓库占用 不可用':'仓库占用 统计中')
const repoNote=r=>repoText(r)+(r.measured_at?' · '+minutesAgo(r.measured_at):(r.error?'':' · 统计中'))
const modelLabel=name=>{const hit=name?name.match(/\b(\d{3,5})\b/):null;return hit?hit[1]:(name||'GPU 节点')}
const ratio=(used,total)=>total>0?Math.min(1,Math.max(0,used/total)):0
const fill=value=>'hsl('+(value<0.5?140-180*value:50-100*(value-0.5))+' 62% 40%)'
const firstGpu=p=>p.gpus?.length?p.gpus[0]:99
const sorted=list=>[...list].sort((a,b)=>(b.training?1:0)-(a.training?1:0)||firstGpu(a)-firstGpu(b)||a.pid-b.pid)
// 其他进程按服务器展示顺序分组：新服在前、老服在后，同服按 GPU 编号升序，无 GPU 排后，再按 PID。
const hostRank=id=>{const keys=Object.keys(props.live);const index=keys.indexOf(id);return index<0?keys.length:index}
const gpuKey=p=>p.gpus?.length?Math.min(...p.gpus):99
const procName=p=>p.name||p.proc||p.comm||p.entry||'未知进程'
const rows=computed(()=>Object.entries(props.live).flatMap(([host,s])=>(s.processes||[]).map(p=>({...p,host,stale:!!s.error}))))
const training=computed(()=>sorted(rows.value.filter(p=>p.training)))
const other=computed(()=>[...rows.value.filter(p=>!p.training)].sort((a,b)=>hostRank(a.host)-hostRank(b.host)||gpuKey(a)-gpuKey(b)||a.pid-b.pid))
// 采样列只在取值不止一种时保留；全部来自同一次采样时该列没有信息量。
const sampleKinds=computed(()=>[...new Set(training.value.map(p=>p.stale?'上次成功采样':'本次采样'))])
const byHost=computed(()=>Object.fromEntries(Object.entries(props.live).map(([host,s])=>[host,{list:sorted(s.processes||[]),stale:!!s.error}])))
const gpuProcs=(id,g)=>byHost.value[id].list.filter(p=>p.gpus?.includes(g))
const gpuUsers=(id,g)=>[...new Set(gpuProcs(id,g).map(p=>p.user||'未知'))]
// 用户名已经在卡头直接列出，只有被省略号截断时才补全文。
const usersHint=(el,id,g)=>el.scrollWidth>el.clientWidth+1?gpuUsers(id,g).join('、'):''
const looseProcs=id=>byHost.value[id].list.filter(p=>!p.gpus?.length)
const incomplete=computed(()=>Object.values(props.live).some(s=>s.error||!s.sampled_at))
const freeGpu=s=>(s.gpus||[]).filter(g=>!g.busy&&!g.locked)
const freeCount=s=>freeGpu(s).length
</script>
<template>
<div class="section-title"><h2><Server/>服务器</h2></div>
<div class="servers"><article v-for="(s,id) in live" :key="id" class="server-item">
<div class="server-head"><span class="device"><Cpu/></span><div class="server-title"><strong>{{hosts[id]}}</strong><span class="server-model" v-tip="s.gpus?.[0]?.name || ''">· {{modelLabel(s.gpus?.[0]?.name)}}</span></div><div v-if="full&&login(id)" class="login-cmd"><code v-tip="loginCmd(id)">{{loginCmd(id)}}</code><button :class="copied[id]" aria-label="复制 SSH 登录命令" v-tip="'复制完整登录命令：ssh -p 端口 用户名@主机'" @click="copy(id)">{{copied[id]==='ok'?'已复制':copied[id]==='fail'?'复制失败':'复制'}}</button></div><span class="tag" :class="s.error?'amber':s.sampled_at?'green':''" v-tip="s.sampled_at&&!s.error&&s.gpus?.length?'本次现场采样成功；括号内为没有进程占用、未被持锁的卡数，与卡内标为空闲的行一致':''"><i></i>{{s.loading?'采样中':s.error?'采样失败':s.sampled_at?(s.gpus?.length?'已采样（'+freeCount(s)+' 空闲）':'已采样'):'待采样'}}</span></div>
<div v-if="full&&rules?.[id]" class="server-rules"><span v-tip="reserveTip(rules[id].reserved_idle_gpus)">预留空闲卡：{{rules[id].reserved_idle_gpus?rules[id].reserved_idle_gpus+' 张':'不预留'}}</span><span v-tip="'执行机扫描、手动实验和训练使用的 Python 解释器'">解释器 <code>{{rules[id].python_bin}}</code></span><span v-tip="'执行机 BasicTS 训练仓库的根目录'">仓库 <code>{{rules[id].repo_root}}</code></span><span>最近入库 {{scanAt(id)?dateTime(scanAt(id)):'尚未入库'}}</span></div>
<div v-if="s.error" class="fail"><AlertCircle/><div><b>服务器连接失败</b><small>{{s.sampled_at?'本次未取得现场数据，下方为 '+dateTime(s.sampled_at)+' 的上次成功采样结果':'本次未取得任何现场数据，展开错误详情查看原因'}}</small></div></div>
<div v-if="s.memory" class="mem" :title="'可用 '+gib(s.memory.available_mib)"><MemoryStick/><span>内存</span><meter :value="s.memory.used_mib" :max="s.memory.total_mib" :style="{'--fill':fill(ratio(s.memory.used_mib,s.memory.total_mib))}"></meter><b>{{gib(s.memory.used_mib)}}</b><small>/ {{gib(s.memory.total_mib)}}</small></div>
<div v-if="full&&s.disk" class="mem" :title="'可用 '+gb(s.disk.free_bytes)"><HardDrive/><span>磁盘</span><meter :value="s.disk.total_bytes-s.disk.free_bytes" :max="s.disk.total_bytes" :style="{'--fill':fill(ratio(s.disk.total_bytes-s.disk.free_bytes,s.disk.total_bytes))}"></meter><b>{{gb(s.disk.total_bytes-s.disk.free_bytes)}}</b><small>/ {{gb(s.disk.total_bytes)}}</small><small v-if="s.repo_size" class="repo-note" v-tip="'用 du 统计仓库占用，结果缓存 10 分钟，不是实时值；统计超时会沿用上次数值'">{{repoNote(s.repo_size)}}</small></div>
<div v-if="s.gpus?.length" class="gpu-list"><div v-for="g in s.gpus" :key="g.gpu" class="gpu-row"><div class="gpu-head"><b>GPU {{g.gpu}}</b><span :class="g.busy||g.locked?'warm':'cool'">{{g.busy?'占用':g.locked?'持锁':'空闲'}}</span><span class="gpu-users" v-tip="el=>usersHint(el,id,g.gpu)">{{gpuUsers(id,g.gpu).join(', ')||'—'}}</span><b class="number">{{g.total_mib-g.free_mib}} / {{g.total_mib}} MB</b></div><meter :value="g.total_mib-g.free_mib" :max="g.total_mib" :style="{'--fill':fill(ratio(g.total_mib-g.free_mib,g.total_mib))}"></meter><small v-if="full">利用率 {{g.utilization ?? '—'}}% · {{g.pids.length}} 个进程</small><ProcessList v-if="full&&gpuProcs(id,g.gpu).length" :list="gpuProcs(id,g.gpu)" :current="login(id)?.user" class="gpu-proc" @open-task="$emit('openTask',$event)"/></div></div>
<section v-if="full&&looseProcs(id).length" class="proc"><div class="proc-head"><h3>未关联 GPU 的进程</h3><span class="count">{{looseProcs(id).length}}</span><small v-if="byHost[id].stale">上次成功采样</small></div><ProcessList :list="looseProcs(id)" :current="login(id)?.user" @open-task="$emit('openTask',$event)"/></section>
<p v-if="full&&(s.sampled_at||s.gpus?.length)&&!byHost[id].list.length" class="proc-empty">当前无运行中的进程</p>
<details v-if="s.error" class="warn"><summary>错误详情</summary><pre>{{s.error}}</pre></details>
<footer v-if="!s.sampled_at"><Radio :size="13"/>{{s.loading?'正在连接服务器':'暂无现场数据'}}</footer></article></div>
<slot/>
<div class="section-title"><h2><Activity/>运行中的训练任务</h2><span class="count">{{training.length}}</span></div>
<div v-if="training.length" class="table-wrap"><table><thead><tr><th>任务 / 配置</th><th>服务器</th><th>GPU</th><th>PID</th><th v-if="sampleKinds.length>1">采样</th></tr></thead><tbody><tr v-for="p in training" :key="p.host+p.pid"><td><button v-if="p.task_id" class="link" v-tip="'点击查看任务详情'" @click="$emit('openTask',p.task_id)">{{p.name}}</button><b v-else>{{p.config||p.entry}}</b><small>{{p.log_path||p.entry}}</small></td><td class="nowrap">{{hosts[p.host]}}</td><td class="nowrap">{{p.gpus.join(', ')||'—'}}</td><td class="nowrap">{{p.pid}}</td><td v-if="sampleKinds.length>1" class="nowrap">{{p.stale?'上次成功采样':'本次采样'}}</td></tr></tbody></table></div>
<p v-else class="empty-inline"><Activity/>{{incomplete?'当前采样尚未覆盖全部服务器':'两台服务器均未检测到 BasicTS 训练进程'}}</p>
<details v-if="other.length&&!full" class="other"><summary>其他 GPU 计算进程（{{other.length}}）</summary><p v-for="p in other" :key="p.host+p.pid">{{hosts[p.host]}} · GPU {{p.gpus.join(', ')||'—'}} · PID {{p.pid}} · 用户名 {{p.user||'—'}} · 进程名 {{procName(p)}}{{p.stale?' · 上次采样':''}}</p></details>
</template>
