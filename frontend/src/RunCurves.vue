<script setup>
import {computed,ref} from 'vue'
import {LineChart,RefreshCw} from 'lucide-vue-next'
import {api,dateTime,hosts} from './shared'
import {tip} from './tip'
const vTip=tip
const props=defineProps({run:Object})
// 阶段 0 只读 tensorboard：指标白名单固定，显示顺序固定，颜色与调度一致。
const order=['val/MAE','val/RMSE','train/loss','train/lr']
const colors={'val/MAE':'#227152','val/RMSE':'#3f7395','train/loss':'#a8621a','train/lr':'#6b5b95'}
const label={'val/MAE':'验证 MAE','val/RMSE':'验证 RMSE','train/loss':'训练 loss','train/lr':'学习率'}
const chosen=ref(['val/MAE','train/loss'])
const state=ref({phase:'idle',data:null,error:''})
const host=computed(()=>hosts[props.run?.server_id]||props.run?.server_id||'服务器')
async function load(){state.value={phase:'loading',data:null,error:''};try{const data=await api('run-curves?run_id='+encodeURIComponent(props.run.run_id));state.value={phase:'done',data,error:''}}catch(e){state.value={phase:'error',data:null,error:/接口不存在/.test(e.message)?'看板后端仍是旧版本，执行 python scripts/restart_web.py 后重试（'+e.message+'）':e.message}}}
function toggle(tag){if(chosen.value.includes(tag)){if(chosen.value.length>1)chosen.value=chosen.value.filter(t=>t!==tag)}else chosen.value=[...chosen.value,tag]}
const W=760,H=300,L=68,R=18,T=18,B=36
const plot=computed(()=>{
  const data=state.value.data
  if(!data?.series)return null
  const picked=order.filter(t=>chosen.value.includes(t)&&data.series[t]?.step?.length)
  if(!picked.length)return null
  const values=picked.flatMap(t=>data.series[t].value)
  if(!values.length)return null
  let lo=Math.min(...values),hi=Math.max(...values)
  if(!Number.isFinite(lo)||!Number.isFinite(hi))return null
  const pad=(hi-lo)*0.06||Math.abs(hi||1)*0.06||1
  lo-=pad;hi+=pad
  const steps=picked.flatMap(t=>data.series[t].step)
  const x0=Math.min(...steps),x1=Math.max(...steps)
  const sx=v=>x1===x0?L+(W-L-R)/2:L+(v-x0)/(x1-x0)*(W-L-R)
  const sy=v=>T+(hi-v)/(hi-lo)*(H-T-B)
  const series=picked.map(t=>({tag:t,name:label[t],color:colors[t],last:data.series[t].value.at(-1),points:data.series[t].step.map((s,i)=>[sx(s),sy(data.series[t].value[i])])}))
  const yTicks=Array.from({length:5},(_,i)=>lo+(hi-lo)*i/4)
  const xTicks=Array.from({length:5},(_,i)=>x0+(x1-x0)*i/4)
  return {series,lo,hi,x0,x1,yTicks,xTicks,sx,sy,W,H,L,R,T,B}
})
const fmt=v=>!Number.isFinite(v)?'—':Math.abs(v)<0.01?v.toPrecision(2):v.toFixed(2)
const lastStep=computed(()=>{const data=state.value.data;const steps=order.flatMap(t=>data?.series?.[t]?.step||[]);return steps.length?Math.max(...steps):null})
const missing=computed(()=>state.value.data?.missing||[])
</script>
<template>
<section class="curves">
<div class="curves-head"><h3><LineChart/>训练曲线</h3><span class="curves-note" v-if="state.data?.source==='tensorboard'">{{host}} · 第 1–{{lastStep}} 轮 · 采样于 {{dateTime(state.data.sampled_at)}}{{state.data.cached?' · 缓存':''}}</span><button :disabled="state.phase==='loading'" @click="load"><RefreshCw :class="{spin:state.phase==='loading'}"/>{{state.phase==='idle'?'加载曲线（从'+host+'读取）':'重新读取'}}</button></div>
<p class="curves-hint" v-if="state.phase==='idle'">点击按钮后按该运行的执行目录读取 tensorboard 标量；只读一次，不写入任务库。</p>
<p class="curves-loading" v-else-if="state.phase==='loading'">正在从{{host}}读取 tensorboard，通常需要 1–2 秒…</p>
<div class="curves-fail fail" v-else-if="state.phase==='error'"><div><b>曲线读取失败</b><small>{{state.error}}</small></div><button @click="load">重试</button></div>
<p class="curves-empty empty-inline" v-else-if="!state.data?.series">该运行无逐轮记录：{{state.data?.reason||'没有可读取的曲线数据'}}。最终指标仍可在上方查看。</p>
<template v-else>
<div class="curves-tags"><button v-for="t in order" :key="t" class="pill" :class="{on:chosen.includes(t),off:!state.data.series[t]}" :disabled="!state.data.series[t]" @click="toggle(t)" v-tip="'切换'+label[t]+'曲线'"><i :style="{background:colors[t]}"></i>{{label[t]}}</button><span class="curves-latest"><b v-for="s in plot?plot.series:[]" :key="s.tag" :style="{color:s.color}">{{s.name}} {{fmt(s.last)}}</b></span></div>
<svg class="curves-chart" v-if="plot" :viewBox="'0 0 '+W+' '+H" role="img" :aria-label="'训练曲线，共 '+lastStep+' 轮'">
<g class="grid"><line v-for="(v,i) in plot?plot.yTicks:[]" :key="'y'+i" :x1="plot.L" :x2="plot.W-plot.R" :y1="plot.sy(v)" :y2="plot.sy(v)"/><line v-for="(v,i) in plot?plot.xTicks:[]" :key="'x'+i" :x1="plot.sx(v)" :x2="plot.sx(v)" :y1="plot.T" :y2="plot.H-plot.B"/></g>
<g class="axis"><text v-for="(v,i) in plot?plot.yTicks:[]" :key="'yt'+i" :x="plot.L-8" :y="plot.sy(v)+4" text-anchor="end">{{fmt(v)}}</text><text v-for="(v,i) in plot?plot.xTicks:[]" :key="'xt'+i" :x="plot.sx(v)" :y="plot.H-plot.B+18" text-anchor="middle">{{Math.round(v)}}</text><text :x="plot.W-plot.R" :y="plot.H-6" text-anchor="end" class="axis-name">epoch</text></g>
<polyline v-for="s in plot?plot.series:[]" :key="s.tag" fill="none" :stroke="s.color" stroke-width="2" stroke-linejoin="round" :points="s.points.map(p=>p[0].toFixed(1)+','+p[1].toFixed(1)).join(' ')"/>
</svg>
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
.curves-hint,.curves-foot{margin:10.5px 0 0;font-size:16.5px;color:#68777e}
.curves-loading{display:flex;align-items:center;gap:10.5px;margin:12px 0 0;font-size:18px;color:#3f7395}
.curves-fail{margin-top:12px}
.curves-fail button{margin-left:auto}
.curves-empty{margin-top:12px;padding:18px;background:#f6f8f8}
.curves-tags{display:flex;align-items:center;gap:9px;flex-wrap:wrap;margin-top:13.5px}
.pill{display:flex;align-items:center;gap:7.5px;border:1px solid #d7dfe1;border-radius:15px;padding:3px 12px;background:#fff;color:#33454d;font-size:16.5px}
.pill i{width:9px;height:9px;border-radius:50%}
.pill.on{border-color:#9fc4b5;background:#eef7f2;color:#176352}
.pill.off{opacity:.45}
.pill:disabled{cursor:not-allowed}
.curves-latest{display:flex;gap:15px;margin-left:auto;font-size:16.5px;color:#52656e}
.curves-chart{display:block;width:100%;height:auto;margin-top:7.5px}
.curves-chart .grid line{stroke:#eceff0;stroke-width:1}
.curves-chart .axis text{fill:#68777e;font-size:12px}
.curves-chart .axis .axis-name{fill:#8a979d}
</style>
