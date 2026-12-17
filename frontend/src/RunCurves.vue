<script setup>
import {computed,ref} from 'vue'
import {LineChart,RefreshCw} from 'lucide-vue-next'
import {api,dateTime,hosts} from './shared'
import {tip} from './tip'
const vTip=tip
const props=defineProps({run:Object})
// 阶段 0 只读 tensorboard：13 个标量按 train/val/test 分组显示；loss 与 MAE 不做去重假设。
const groups=[{name:'训练',tags:['train/loss','train/MAE','train/MAPE','train/RMSE','train/lr']},{name:'验证',tags:['val/loss','val/MAE','val/MAPE','val/RMSE']},{name:'测试',tags:['test/loss','test/MAE','test/MAPE','test/RMSE']}]
const order=groups.flatMap(g=>g.tags)
const colors={'train/loss':'#a8621a','train/MAE':'#c98a3c','train/MAPE':'#8a5a10','train/RMSE':'#d4a860','train/lr':'#6b5b95','val/loss':'#227152','val/MAE':'#2f8f6f','val/MAPE':'#63b191','val/RMSE':'#17513a','test/loss':'#3f7395','test/MAE':'#6b9ec1','test/MAPE':'#a3c2d8','test/RMSE':'#24506b'}
const label={'train/loss':'训练 loss','train/MAE':'训练 MAE','train/MAPE':'训练 MAPE (%)','train/RMSE':'训练 RMSE','train/lr':'学习率','val/loss':'验证 loss','val/MAE':'验证 MAE','val/MAPE':'验证 MAPE (%)','val/RMSE':'验证 RMSE','test/loss':'测试 loss','test/MAE':'测试 MAE','test/MAPE':'测试 MAPE (%)','test/RMSE':'测试 RMSE'}
const percent=tag=>tag.endsWith('/MAPE')
const scale=(tag,value)=>percent(tag)?value*100:value
const chosen=ref(['val/MAE','train/loss'])
const state=ref({phase:'idle',data:null,error:''})
const host=computed(()=>hosts[props.run?.server_id]||props.run?.server_id||'服务器')
async function load(){state.value={phase:'loading',data:null,error:''};try{const data=await api('run-curves?run_id='+encodeURIComponent(props.run.run_id));state.value={phase:'done',data,error:''}}catch(e){state.value={phase:'error',data:null,error:/接口不存在/.test(e.message)?'看板后端仍是旧版本，执行 python scripts/restart_web.py 后重试（'+e.message+'）':e.message}}}
function toggle(tag){if(chosen.value.includes(tag)){if(chosen.value.length>1)chosen.value=chosen.value.filter(t=>t!==tag)}else chosen.value=[...chosen.value,tag]}
function hint(tag){if(tag.startsWith('test/'))return bestStep.value!==null?'测试指标只在最优权重上评估一次，单点画在第 '+best.value.epoch+' 轮；TEST.INTERVAL=1 时训练中还会逐轮记录。':'测试指标只在最优权重上评估一次；TEST.INTERVAL=1 时训练中还会有逐轮记录。'
  if(percent(tag))return '事件文件里 MAPE 是比例（0.2295 即 22.95%），图中按百分数显示。'
  if(tag==='train/lr')return '学习率通常比损失小几个数量级，与其它指标同图时 y 轴会被压平。'
  return '切换'+label[tag]+'曲线'}
// 最优轮次由服务端现算：按最优权重文件名定目标指标，在抽稀前的完整序列上取最小值；这里只做展示，不写库。
const best=computed(()=>state.value.data?.best||null)
const bestStep=computed(()=>Number.isInteger(best.value?.step)?best.value.step:null)
const W=760,H=300,L=68,R=18,T=18,B=36
const plot=computed(()=>{
  const data=state.value.data
  if(!data?.series)return null
  const picked=order.filter(t=>chosen.value.includes(t)&&data.series[t]?.step?.length)
  if(!picked.length)return null
  // 测试只有最优轮那一次评估时，横坐标按最优轮次对齐；判定不了最优轮次就沿用事件文件里的 step。
  const stepsOf=t=>data.series[t].step.length===1&&t.startsWith('test/')&&bestStep.value!==null?[bestStep.value]:data.series[t].step
  const values=picked.flatMap(t=>data.series[t].value.map(v=>scale(t,v)))
  if(!values.length)return null
  let lo=Math.min(...values),hi=Math.max(...values)
  if(!Number.isFinite(lo)||!Number.isFinite(hi))return null
  const pad=(hi-lo)*0.06||Math.abs(hi||1)*0.06||1
  lo-=pad;hi+=pad
  const steps=picked.flatMap(t=>stepsOf(t))
  const x0=Math.min(...steps),x1=Math.max(...steps)
  const sx=v=>x1===x0?L+(W-L-R)/2:L+(v-x0)/(x1-x0)*(W-L-R)
  const sy=v=>T+(hi-v)/(hi-lo)*(H-T-B)
  const series=picked.map(t=>{const xs=stepsOf(t);const points=data.series[t].step.map((s,i)=>[sx(xs[i]),sy(scale(t,data.series[t].value[i]))]);return {tag:t,name:label[t],color:colors[t],points,single:points.length===1,dashed:t.startsWith('test/'),percent:percent(t),last:scale(t,data.series[t].value.at(-1))}})
  const yTicks=Array.from({length:5},(_,i)=>lo+(hi-lo)*i/4)
  const xTicks=Array.from({length:5},(_,i)=>x0+(x1-x0)*i/4)
  return {series,lo,hi,x0,x1,yTicks,xTicks,sx,sy,W,H,L,R,T,B}
})
const fmt=v=>!Number.isFinite(v)?'—':Math.abs(v)<0.01?v.toPrecision(2):v.toFixed(2)
// 表头文案区分三种情况：能算且跑完、仍在训练（只是当前最优）、判定不了（只报原因，不给轮次）。
const bestText=computed(()=>{const b=best.value;if(!b)return '';if(b.reason||!Number.isInteger(b.epoch))return '最优轮次未知'+(b.reason?'：'+b.reason:'');if(props.run?.status==='training_started')return '当前最优：第 '+b.epoch+' 轮（截至第 '+(b.last_step??b.epoch)+' 轮）';return '最优轮次：第 '+b.epoch+' 轮（'+(label[b.metric]||b.metric)+' '+fmt(scale(b.metric,b.value))+(percent(b.metric)?'%':'')+'）'})
const bestTip=computed(()=>{const b=best.value;if(!b)return '';if(b.reason||!Number.isInteger(b.epoch))return '不猜轮次：'+b.reason;const rule='按运行目录里的最优权重文件确定目标指标 '+b.metric+'，取该曲线最小的一轮'+(b.interval>1?'；验证每 '+b.interval+' 轮一次，已换算回训练轮次':'')
  return props.run?.status==='training_started'?rule+'；运行仍在训练，这只是截至第 '+(b.last_step??b.epoch)+' 轮的当前最优，不是终局结果':rule+'；测试指标就是这一轮权重的评估结果'})
const lastStep=computed(()=>{const data=state.value.data;const steps=order.flatMap(t=>data?.series?.[t]?.step||[]);return steps.length?Math.max(...steps):null})
// 竖线旁的「第 N 轮」标签：靠右时改成右对齐并向左让位，避免压到右侧曲线端点与轴标签。
const bestLabel=computed(()=>bestStep.value===null?'':(props.run?.status==='training_started'?'当前最优 第 '+best.value.epoch+' 轮':'第 '+best.value.epoch+' 轮'))
const markerRight=computed(()=>{const p=plot.value;return !!p&&p.sx(bestStep.value)>p.L+(p.W-p.L-p.R)/2})
const missing=computed(()=>state.value.data?.missing||[])
const single=computed(()=>(plot.value?.series||[]).filter(s=>s.single))
</script>
<template>
<section class="curves">
<div class="curves-head"><h3><LineChart/>训练曲线</h3><span class="curves-best" :class="{unknown:!bestStep}" v-if="state.data?.source==='tensorboard'&&bestText" v-tip="bestTip">{{bestText}}</span><span class="curves-note" v-if="state.data?.source==='tensorboard'">{{host}} · 第 1–{{lastStep}} 轮 · 采样于 {{dateTime(state.data.sampled_at)}}{{state.data.cached?' · 缓存':''}}</span><button :disabled="state.phase==='loading'" @click="load" v-tip="'按该运行的执行目录读取 tensorboard 标量；只读一次，不写入任务库'"><RefreshCw :class="{spin:state.phase==='loading'}"/>{{state.phase==='idle'?'加载曲线（从'+host+'读取）':'重新读取'}}</button></div>
<p class="curves-loading" v-if="state.phase==='loading'">正在从{{host}}读取 tensorboard，通常需要 1–2 秒…</p>
<div class="curves-fail fail" v-else-if="state.phase==='error'"><div><b>曲线读取失败</b><small>{{state.error}}</small></div><button @click="load">重试</button></div>
<p class="curves-empty empty-inline" v-else-if="state.data&&!state.data.series">该运行无逐轮记录：{{state.data?.reason||'没有可读取的曲线数据'}}。最终指标仍可在上方查看。</p>
<template v-else-if="state.data?.series">
<div class="curves-tags"><div class="curves-group" v-for="g in groups" :key="g.name"><span class="group-name">{{g.name}}</span><button v-for="t in g.tags" :key="t" class="pill" :class="{on:chosen.includes(t),off:!state.data.series[t]}" :disabled="!state.data.series[t]" @click="toggle(t)" v-tip="hint(t)"><i :style="{background:colors[t]}"></i>{{label[t]}}</button></div><span class="curves-latest"><b v-for="s in plot?plot.series:[]" :key="s.tag" :style="{color:s.color}">{{s.name}} {{fmt(s.last)}}{{s.percent?'%':''}}</b></span></div>
<svg class="curves-chart" v-if="plot" :viewBox="'0 0 '+W+' '+H" role="img" :aria-label="'训练曲线，共 '+lastStep+' 轮'">
<g class="grid"><line v-for="(v,i) in plot?plot.yTicks:[]" :key="'y'+i" :x1="plot.L" :x2="plot.W-plot.R" :y1="plot.sy(v)" :y2="plot.sy(v)"/><line v-for="(v,i) in plot?plot.xTicks:[]" :key="'x'+i" :x1="plot.sx(v)" :x2="plot.sx(v)" :y1="plot.T" :y2="plot.H-plot.B"/></g>
<g class="axis"><text v-for="(v,i) in plot?plot.yTicks:[]" :key="'yt'+i" :x="plot.L-8" :y="plot.sy(v)+4" text-anchor="end">{{fmt(v)}}</text><text v-for="(v,i) in plot?plot.xTicks:[]" :key="'xt'+i" :x="plot.sx(v)" :y="plot.H-plot.B+18" text-anchor="middle">{{Math.round(v)}}</text><text :x="plot.W-plot.R" :y="plot.H-6" text-anchor="end" class="axis-name">epoch</text></g>
<polyline v-for="s in plot?plot.series.filter(s=>!s.single):[]" :key="s.tag" fill="none" :stroke="s.color" stroke-width="2" stroke-linejoin="round" :stroke-dasharray="s.dashed?'5 3':null" :points="s.points.map(p=>p[0].toFixed(1)+','+p[1].toFixed(1)).join(' ')"/>
<line v-if="plot&&bestStep!==null" class="best-line" :x1="plot.sx(bestStep)" :x2="plot.sx(bestStep)" :y1="plot.T" :y2="plot.H-plot.B"><title>{{bestTip}}</title></line>
<text v-if="plot&&bestLabel" class="best-label" :x="plot.sx(bestStep)+(markerRight?-7:7)" :y="plot.T+12" :text-anchor="markerRight?'end':'start'">{{bestLabel}}<title>{{bestTip}}</title></text>
<circle v-for="s in plot?plot.series.filter(s=>s.single):[]" :key="'dot-'+s.tag" :cx="s.points[0][0]" :cy="s.points[0][1]" r="3.5" :fill="s.color"/>
</svg>
<p class="curves-single" v-if="single.length">测试只在最优轮评估一次（TEST.INTERVAL 大于训练轮数）{{bestStep!==null?'，点画在第 '+best.value.epoch+' 轮':''}}：{{single.map(s=>s.name+' '+fmt(s.last)+(s.percent?'%':'')).join('、')}}</p>
<p class="curves-foot">{{missing.length?'当前事件文件没有：'+missing.map(t=>label[t]||t).join('、'):''}}{{state.data.source==='tensorboard'?'（来源 '+state.data.files+' 个事件文件，合计 '+Math.round(state.data.bytes/1024)+' KB）':''}}</p>
</template>
</section>
</template>
<style scoped>
.curves{margin-top:24px;border:1px solid #dce4e5;border-radius:6.2px;background:#fff;padding:16.5px 21px 18px}
.curves-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.curves-head h3{display:flex;align-items:center;gap:9px;margin:0;font-size:19.5px;font-weight:600;color:#202d35}
.curves-head h3 svg{width:21px;height:21px;color:#227152}
.curves-head button{display:flex;align-items:center;gap:7.5px;margin-left:auto;font-size:18px}
.curves-head button svg{width:18px;height:18px}
.curves-note{margin-left:auto;font-size:16.5px;color:#68777e}
.curves-best{font-size:16.5px;color:#176352}
.curves-best.unknown{color:#8a6a3a}
.curves-foot{margin:10.5px 0 0;font-size:16.5px;color:#68777e}
.curves-single{margin:7.5px 0 0;font-size:16.5px;color:#8a6a3a}
.curves-loading{display:flex;align-items:center;gap:10.5px;margin:12px 0 0;font-size:18px;color:#3f7395}
.curves-fail{margin-top:12px}
.curves-fail button{margin-left:auto}
.curves-empty{margin-top:12px;padding:18px;background:#f6f8f8}
.curves-tags{display:flex;flex-direction:column;gap:7.5px;margin-top:13.5px}
.curves-group{display:flex;align-items:center;gap:7.5px;flex-wrap:wrap}
.group-name{width:34.5px;font-size:15px;color:#8a979d}
.pill{display:flex;align-items:center;gap:7.5px;border:1px solid #d7dfe1;border-radius:15px;padding:3px 12px;background:#fff;color:#33454d;font-size:16.5px}
.pill i{width:9px;height:9px;border-radius:50%}
.pill.on{border-color:#9fc4b5;background:#eef7f2;color:#176352}
.pill.on i{border:1.5px solid #fff}
.pill.off{opacity:.45}
.pill:disabled{cursor:not-allowed}
.curves-latest{display:flex;flex-wrap:wrap;gap:15px;margin-top:3px;font-size:16.5px;color:#52656e}
.curves-chart{display:block;width:100%;height:auto;margin-top:7.5px}
.curves-chart .grid line{stroke:#eceff0;stroke-width:1}
.curves-chart .best-line{stroke:#7b8f86;stroke-width:1.2;stroke-dasharray:4 3}
.curves-chart .best-label{fill:#526b62;font-size:11.5px;paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round}
.curves-chart .axis text{fill:#68777e;font-size:12px}
.curves-chart .axis .axis-name{fill:#8a979d}
</style>
