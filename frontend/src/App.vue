<script setup>
import {computed,onMounted,onUnmounted,reactive,ref} from 'vue'
import {Activity,ArrowRight,ArrowUp,ArrowDown,ChartNoAxesCombined,Check,ChevronRight,CircleDot,CircleHelp,FolderOpen,GitBranch,Info,LayoutDashboard,Layers3,ListOrdered,Menu,Network,PanelLeft,RefreshCw,Server,Settings2,Trash2,Workflow,X} from 'lucide-vue-next'
import Tasks from './Tasks.vue'
import Plans from './Plans.vue'
import Results from './Results.vue'
import Monitor from './Monitor.vue'
import Modal from './Modal.vue'
import TaskDetail from './TaskDetail.vue'
import PlanDetail from './PlanDetail.vue'
import QueueForm from './QueueForm.vue'
import Queue from './Queue.vue'
import DocView from './DocView.vue'
import Help from './Help.vue'
import Tag from './Tag.vue'
import Coverage from './Coverage.vue'
import PlanStart from './PlanStart.vue'
import {activeTasks,api,dateTime,isWaiting,latest,queueSummary,setStatusLabels} from './shared'
import {tip} from './tip'
const vTip=tip
const nav=[['overview','工作台',LayoutDashboard],['servers','服务器',Server],['queue','进行中任务',ListOrdered],['plans','实验计划',FolderOpen],['tasks','实验任务',Layers3],['results','实验结果',ChartNoAxesCombined],['help','帮助',CircleHelp]]
const board=ref({tasks:[],plans:[],queue:[],servers:[]})
const view=ref('overview'),menu=ref(false),loading=ref(false),revision=ref(0),error=ref(''),toast=ref(''),initialPlan=ref(''),updated=ref(''),auto=ref(false),queueBusy=ref(false),docPath=ref(''),query=ref({})
// 宽屏导航可收起：默认展开，折叠状态记在浏览器本机，刷新和切换页面后保持；读写失败（如隐私模式）时按展开处理。
const navKey='deepsink.nav.collapsed',navCollapsed=ref(storedNav())
function storedNav(){try{return localStorage.getItem(navKey)==='1'}catch{return false}}
function toggleNav(){navCollapsed.value=!navCollapsed.value;try{localStorage.setItem(navKey,navCollapsed.value?'1':'0')}catch{}}
const live=reactive({new:{},old:{}}),sync=ref({running:false,servers:{}}),dialog=ref(null)
const boardReady=ref(false)
const sampling=computed(()=>Object.values(live).some(s=>s.loading))
const controller=ref({running:false}),controllerPreview=ref(null)
const activePlans=computed(()=>board.value.plans.filter(p=>p.status==='active'))
const byId=computed(()=>Object.fromEntries(board.value.tasks.map(t=>[t.task_id,t])))
const queue=computed(()=>board.value.queue.map(id=>byId.value[id]))
const stages=computed(()=>activeTasks(board.value,live))
const active=computed(()=>stages.value.filter(t=>!isWaiting(t)))
const waiting=computed(()=>stages.value.filter(isWaiting))
const counts=computed(()=>queueSummary(stages.value,board.value.queue))
const queueCount=computed(()=>counts.value.total)
const failureCount=computed(()=>(board.value.failures||[]).filter(row=>row.pending).length)
const runs=computed(()=>board.value.tasks.flatMap(t=>t.runs))
const metricsRuns=computed(()=>runs.value.filter(r=>r.metrics).length)
const badge=computed(()=>({servers:board.value.servers.length,tasks:board.value.tasks.length,plans:board.value.plans.length,results:metricsRuns.value,queue:queueCount.value+failureCount.value}))
const pageTitle=computed(()=>view.value==='doc'?'资料文档':nav.find(n=>n[0]===view.value)[1])
const stats=computed(()=>[{label:'实验任务',value:board.value.tasks.length,foot:'共 '+runs.value.length+' 条运行记录',icon:Layers3,view:'tasks',color:'teal'},{label:'实验计划',value:board.value.plans.length,foot:'其中 '+activePlans.value.length+' 份进行中',icon:FolderOpen,view:'plans',color:'blue'},{label:'实验结果',value:metricsRuns.value,foot:runs.value.length?metricsRuns.value+' / '+runs.value.length+' 条运行 · 覆盖 '+Math.round(metricsRuns.value/runs.value.length*100)+'%':'暂无运行记录',pct:runs.value.length?Math.round(metricsRuns.value/runs.value.length*100):0,total:runs.value.length,icon:ChartNoAxesCombined,view:'results',color:'violet'},{label:'进行中任务',value:queueCount.value+failureCount.value,foot:counts.value.running+' 项执行中 · '+counts.value.waiting+' 项排队 · '+failureCount.value+' 项失败待处理',icon:ListOrdered,view:'queue',color:'amber'}])
function route(){const hash=location.hash.slice(1);const [path,search]=hash.split('?');const doc=path.startsWith('doc/')?decodeURI(path.slice(4)):'';docPath.value=doc;query.value=Object.fromEntries(new URLSearchParams(search||''));view.value=doc?'doc':nav.some(n=>n[0]===path)?path:'overview';menu.value=false;dialog.value=null}
function go(to,params){const search=new URLSearchParams(Object.entries(params||{}).filter(([,v])=>v!==''&&v!=null)).toString();view.value=to;location.hash=to+(search?'?'+search:'');menu.value=false;dialog.value=null}
function task(id,runId){dialog.value={type:'task',id,runId}}
function plan(id){dialog.value={type:'plan',id}}
function enqueue(id=''){dialog.value={type:'queue',id}}
function filterTasks(id){go('tasks',{plan:id})}
async function readBoard(){const [data,state]=await Promise.all([api('board'),api('controller')]);setStatusLabels(data.status_labels);board.value=data;controller.value=state;revision.value++;updated.value=new Date().toISOString();boardReady.value=true}
async function sample(id){live[id].loading=true;try{const data=await api('live/'+id);live[id]={...data,loading:false}}catch(e){live[id]={...live[id],loading:false,error:e.message}}}
async function refresh(){if(loading.value)return;loading.value=true;error.value='';try{await Promise.all([readBoard(),sample('new'),sample('old')])}catch(e){error.value=e.message}finally{loading.value=false}}
let toastTimer
function info(text){toast.value=text;clearTimeout(toastTimer);toastTimer=setTimeout(()=>{toast.value=''},3000)}
async function saved(){dialog.value=null;try{await readBoard();info('已保存')}catch(e){error.value=e.message}}
async function reviewFailure(data){if(queueBusy.value)return;queueBusy.value=true;try{await api('failures/review',data);await readBoard();info('已保存失败处理记录')}catch(e){error.value=e.message}finally{queueBusy.value=false}}
// 待核对来源的人工处理写在本机库，回执计数和任务页清单一起刷新。
async function review(data){if(queueBusy.value)return;queueBusy.value=true;try{await api('reviews',data);await readBoard();info(data.action==='resolve'?'已标记来源已处理':'已恢复为待核对')}catch(e){error.value=e.message}finally{queueBusy.value=false}}
async function change(data){if(queueBusy.value)return;queueBusy.value=true;try{await api('queue',data);await readBoard()}catch(e){error.value=e.message}finally{queueBusy.value=false}}
function move(i,dir){const a=queue.value[dir<0?i:i+1].task_id,b=queue.value[dir<0?i-1:i].task_id;change({action:'move',task_ids:[a],before:b})}
async function poll(){const previous=sync.value.running;sync.value=await api('sync');if(previous&&!sync.value.running){await readBoard();info('实验记录同步结束，回执见「进行中任务」页面底部')}}
async function startSync(){try{await api('sync',{});await poll()}catch(e){error.value=e.message}}
async function control(action){if(queueBusy.value)return;queueBusy.value=true;try{const result=await api('controller',{action});if(action==='preview')controllerPreview.value=result;await readBoard()}catch(e){error.value=e.message}finally{queueBusy.value=false}}
let timer,monitor
onMounted(()=>{route();window.addEventListener('hashchange',route);refresh();poll().catch(e=>error.value=e.message);timer=setInterval(()=>{if(auto.value&&!document.hidden)refresh()},30000);monitor=setInterval(()=>{if(sync.value.running)poll().catch(e=>error.value=e.message)},2000)})
onUnmounted(()=>{clearInterval(timer);clearInterval(monitor);clearTimeout(toastTimer);window.removeEventListener('hashchange',route)})
</script>
<template><div class="shell" :class="{'nav-collapsed':navCollapsed}"><aside :class="{open:menu}"><div class="brand"><span class="brand-mark"><Workflow/></span><strong>BasicTS<small>实验看板</small></strong></div><div class="nav-label">工作空间</div><nav><a v-for="[id,label,icon] in nav" :href="'#'+id" :class="{selected:view===id}" @click="menu=false;initialPlan=''"><component :is="icon"/>{{label}}<span v-if="badge[id]">{{badge[id]}}</span></a></nav></aside>
<div v-if="menu" class="backdrop" @click="menu=false"></div><div class="workspace"><header class="top"><button class="icon hamburger" title="导航" @click="menu=!menu"><Menu/></button><button class="icon nav-toggle" v-tip="navCollapsed?'展开导航，恢复左侧入口':'收起导航，让内容区铺满横向空间'" @click="toggleNav"><PanelLeft/></button><Network/><span>BasicTS</span><ChevronRight/><b>{{pageTitle}}</b><span class="top-db"><small v-if="updated">最近刷新 {{dateTime(updated)}}</small><label class="switch" v-tip="'每 30 秒刷新一次；页面切到后台时跳过；勾选后不会立刻刷新'"><input type="checkbox" v-model="auto"><span></span>自动刷新</label><button class="primary" :disabled="loading" v-tip="'重读本地任务库，并给两台服务器各做一次 SSH 现场采样；不会扫描日志与权重，新任务入库请用「同步实验记录」'" @click="refresh"><RefreshCw :class="{spin:loading}"/>{{loading?'刷新中':'刷新'}}</button></span></header>
<main>
<div class="notice" v-if="error" role="status">{{error}}<button class="icon" title="关闭提示" @click="error=''"><X/></button></div>
<div class="toast" v-if="toast" role="status"><Info/>{{toast}}</div>
<div class="load-state" v-if="!boardReady&&!error" role="status"><RefreshCw class="spin"/><div><b>正在读取本机看板数据</b><small>读取计划、任务与运行记录；读完后再连接服务器采样</small></div></div>
<div class="load-state" v-else-if="sampling&&!error" role="status"><RefreshCw class="spin"/><div><b>正在采样服务器</b><small>GPU、内存和训练进程来自现场 SSH 采样，比本地任务库慢几秒</small></div></div>
<template v-if="view==='overview'"><div class="stats" v-if="boardReady"><button v-for="s in stats" class="stat" v-tip="'打开'+s.label+'页面'" @click="go(s.view)"><div><span>{{s.label}}</span><component :is="s.icon" :class="s.color"/></div><strong>{{s.value}}</strong><small>{{s.foot}}</small><span v-if="s.total" class="bar"><i :style="{width:s.pct+'%'}"></i></span></button></div>
<Monitor :live="live" :logins="board.logins" @open-task="task"><div class="section-title"><h2><FolderOpen/>实验计划</h2><button class="text-btn" v-tip="'查看全部计划并可筛选状态'" @click="go('plans')">全部计划 <ArrowRight/></button></div>
<div class="table-wrap"><table><thead><tr><th>计划名称</th><th>状态</th><th>对比覆盖</th><th>开始日期</th></tr></thead><tbody><tr v-for="p in board.plans.slice(0,5)" :key="p.plan_id"><td><button class="link" v-tip="'打开计划详情'" @click="plan(p.plan_id)">{{p.title}}</button><small>{{p.plan_id}}</small></td><td><Tag :value="p.status"/></td><td><Coverage :plan="p" @compare="id=>go('results',{mode:'plan',plan:id,horizon:'-1'})"/></td><td class="nowrap"><PlanStart :plan="p" :tasks="board.tasks"/></td></tr></tbody></table></div><p class="empty-inline" v-if="boardReady&&!board.plans.length">暂无计划</p></Monitor>
</template><Tasks v-else-if="view==='tasks'" :board="board" :initial-plan="initialPlan" :initial-query="query" @open-task="task" @open-plan="plan" @enqueue="enqueue" @navigate="go" @review="review"/>
<Plans v-else-if="view==='plans'" :board="board" :initial-query="query" @open="plan" @create="plan('')" @filter-tasks="filterTasks" @navigate="go"/>
<Results v-else-if="view==='results'" :board="board" :revision="revision" :initial-query="query" @open-task="task" @open-plan="plan" @navigate="go" @saved="saved"/>
<Queue v-else-if="view==='queue'" :active="active" :waiting="waiting" :queue="queue" :tasks="board.tasks||[]" :live="live" :busy="queueBusy" :syncing="sync.running" :sync="sync" :servers="board.servers||[]" :controller="controller" :preview="controllerPreview" :dispatches="board.dispatches||[]" :failures="board.failures||[]" @review-failure="reviewFailure" @open-task="task" @change="change" @move="move" @remove="id=>change({action:'remove',task_ids:[id]})" @sync="startSync" @control="control" @navigate="go"/>
<Help v-else-if="view==='help'" :anchor="query.anchor"/>
<DocView v-else-if="view==='doc'" :path="docPath"/>
<template v-else><Monitor :live="live" :logins="board.logins" :rules="board.server_rules||{}" :servers="board.servers||[]" full @open-task="task"/></template>
</main></div></div>
<Modal v-if="dialog" :key="dialog.type+dialog.id" :title="{task:'任务详情',plan:dialog.id?'计划详情':'新建计划',queue:'队列设置'}[dialog.type]" @close="dialog=null"><TaskDetail v-if="dialog.type==='task'&&byId[dialog.id]" :task="byId[dialog.id]" :plans="board.plans" :run-id="dialog.runId" :live="live" :servers="board.servers" @open-task="task" @open-plan="plan" @enqueue="enqueue" @compare="id=>go('results',{mode:'plan',plan:id,horizon:'-1'})"/><PlanDetail v-if="dialog.type==='plan'" :plan="board.plans.find(p=>p.plan_id===dialog.id)" :tasks="board.tasks" :servers="board.servers" :live="live" @saved="saved" @filter-tasks="filterTasks" @open-task="task" @compare="id=>go('results',{mode:'plan',plan:id,horizon:'-1'})"/><QueueForm v-if="dialog.type==='queue'" :tasks="board.tasks" :id="dialog.id" @saved="saved"/></Modal></template>
