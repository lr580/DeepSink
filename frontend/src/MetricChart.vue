<script setup>
import {computed,ref} from 'vue'
import {tip} from './tip'
import {METRICS,barRect,buildSeries,chartFrame,metricValue} from './metricChart'
const vTip=tip
const props=defineProps({columns:{type:Array,default:()=>[]},rows:{type:Array,default:()=>[]},digits:{type:Number,default:2}})
const metric=ref('MAE'),kind=ref('line'),hidden=ref([])
const built=computed(()=>buildSeries(props.columns,props.rows,metric.value))
// 隐藏只按系列名记录：切换指标或图型时仍在图例里保留勾选状态，不会自己冒出来。
const visible=computed(()=>built.value.series.filter(item=>!hidden.value.includes(item.key)))
const frame=computed(()=>chartFrame({datasets:built.value.datasets,series:visible.value}))
const percent=computed(()=>metric.value==='MAPE')
const fmt=value=>metricValue(value,props.digits)
const unit=value=>fmt(value)+(percent.value?'%':'')
const rangeText=computed(()=>frame.value?fmt(frame.value.lo)+'–'+fmt(frame.value.hi)+(percent.value?'%':''):'')
// y 轴截断只在悬停里说明：图表标题、轴旁标记与数据点提示都带这句，正文不再占行。
const axisTip=computed(()=>`y 轴 ${rangeText.value}：按数据范围收紧、未从 0 开始，${kind.value==='bar'?'柱高只表示范围差':'落差被放大'}，读比例请看数值。`)
const emptyText=computed(()=>built.value.series.length?(visible.value.length?'':'全部系列已隐藏，点图例恢复'):'当前筛选下没有可作图的数值')
const rotateX=computed(()=>built.value.datasets.length>5)
function toggle(key){hidden.value=hidden.value.includes(key)?hidden.value.filter(item=>item!==key):[...hidden.value,key]}
function patternAngle(hatch){return hatch==='slash'?'rotate(45)':hatch==='backslash'?'rotate(-45)':null}
// 折线按连续有值的点分段，缺值处断开；点形状同时画出，单点也能看见。
const lines=computed(()=>{const f=frame.value;if(!f||kind.value!=='line')return [];return visible.value.map(item=>{const segments=[];let current=[];item.values.forEach((value,index)=>{if(value==null){if(current.length>1)segments.push(current);current=[];return}current.push([f.x(index),f.y(value)])});if(current.length>1)segments.push(current);const points=item.values.map((value,index)=>value==null?null:{x:f.x(index),y:f.y(value),value,dataset:built.value.datasets[index]}).filter(Boolean);return {...item,segments,points}})})
// 柱状按数据集分组、组内按图例顺序排列，位置与折线点位共用同一条横轴。
const bars=computed(()=>{const f=frame.value;if(!f||kind.value!=='bar')return [];return visible.value.flatMap((item,index)=>item.values.map((value,datasetIndex)=>value==null?null:{...barRect(f,datasetIndex,index,value),key:item.key+'|'+datasetIndex,item,value,dataset:built.value.datasets[datasetIndex]})).filter(Boolean)})
</script>
<template>
<div class="chart">
<div class="chart-controls"><div class="seg chart-seg" v-tip="'一张图只画一个指标；MAPE 按百分数显示'"><button v-for="name in METRICS" :key="name" :class="{on:metric===name}" @click="metric=name">{{name==='MAPE'?'MAPE (%)':name}}</button></div><div class="seg chart-seg"><button :class="{on:kind==='line'}" @click="kind='line'">折线</button><button :class="{on:kind==='bar'}" @click="kind='bar'">柱状</button></div></div>
<p class="chart-note muted" v-if="!frame">{{emptyText}}</p>
<svg class="chart-defs" width="0" height="0" aria-hidden="true" focusable="false"><defs><pattern v-for="item in built.series" :key="'hatch-'+item.index" :id="'hatch-'+item.index" width="8" height="8" patternUnits="userSpaceOnUse" :patternTransform="patternAngle(item.hatch)"><rect width="8" height="8" :fill="item.color" fill-opacity="0.18"/><template v-if="item.hatch==='slash'||item.hatch==='backslash'"><line x1="0" y1="0" x2="0" y2="8" :stroke="item.color" stroke-width="2.4"/></template><template v-else-if="item.hatch==='grid'"><line x1="0" y1="0" x2="0" y2="8" :stroke="item.color" stroke-width="1.6"/><line x1="0" y1="0" x2="8" y2="0" :stroke="item.color" stroke-width="1.6"/></template><circle v-else-if="item.hatch==='dots'" cx="2.5" cy="2.5" r="1.7" :fill="item.color"/><line v-else-if="item.hatch==='horizontal'" x1="0" y1="4" x2="8" y2="4" :stroke="item.color" stroke-width="2"/><line v-else-if="item.hatch==='vertical'" x1="4" y1="0" x2="4" y2="8" :stroke="item.color" stroke-width="2"/><template v-else-if="item.hatch==='cross'"><line x1="0" y1="0" x2="8" y2="8" :stroke="item.color" stroke-width="1.6"/><line x1="8" y1="0" x2="0" y2="8" :stroke="item.color" stroke-width="1.6"/></template></pattern><symbol id="mk-circle" viewBox="-1 -1 2 2"><circle r="0.94" stroke-width="0.16"/></symbol><symbol id="mk-square" viewBox="-1 -1 2 2"><rect x="-0.86" y="-0.86" width="1.72" height="1.72" stroke-width="0.16"/></symbol><symbol id="mk-triangle" viewBox="-1 -1 2 2"><polygon points="0,-1 0.98,0.75 -0.98,0.75" stroke-width="0.16" stroke-linejoin="round"/></symbol><symbol id="mk-triangle-down" viewBox="-1 -1 2 2"><polygon points="0,1 0.98,-0.75 -0.98,-0.75" stroke-width="0.16" stroke-linejoin="round"/></symbol><symbol id="mk-diamond" viewBox="-1 -1 2 2"><polygon points="0,-1 1,0 0,1 -1,0" stroke-width="0.16" stroke-linejoin="round"/></symbol><symbol id="mk-cross" viewBox="-1 -1 2 2"><path d="M-0.85,-0.85 L0.85,0.85 M0.85,-0.85 L-0.85,0.85" fill="none" stroke-width="0.36" stroke-linecap="round"/></symbol><symbol id="mk-plus" viewBox="-1 -1 2 2"><path d="M-0.95,0 L0.95,0 M0,-0.95 L0,0.95" fill="none" stroke-width="0.36" stroke-linecap="round"/></symbol><symbol id="mk-star" viewBox="-1 -1 2 2"><polygon points="0,-1 0.29,-0.31 1,-0.31 0.43,0.13 0.64,0.82 0,0.38 -0.64,0.82 -0.43,0.13 -1,-0.31 -0.29,-0.31" stroke-width="0.14" stroke-linejoin="round"/></symbol></defs></svg>
<svg class="metric-chart" v-if="frame" :viewBox="'0 0 '+frame.width+' '+frame.height" role="img" :aria-label="metric+' 对比图，共 '+visible.length+' 条方案'">
<title>{{metric}}{{percent?' (%)':''}} 对比：{{visible.length}} 条方案、{{built.datasets.length}} 个数据集；{{axisTip}}</title><g class="axis-badge"><rect :x="frame.width-frame.right-104" y="1" width="104" height="22" rx="5"/><text :x="frame.width-frame.right-52" y="17" text-anchor="middle">y 轴 ≠ 0</text><title>{{axisTip}}</title></g>
<g class="grid"><line v-for="(tick,i) in frame.ticks" :key="'g'+i" :x1="frame.left" :x2="frame.width-frame.right" :y1="frame.y(tick)" :y2="frame.y(tick)"/></g>
<g class="axis"><text v-for="(tick,i) in frame.ticks" :key="'y'+i" :x="frame.left-12" :y="frame.y(tick)+5" text-anchor="end">{{fmt(tick)}}{{percent?'%':''}}</text><text v-for="(name,i) in built.datasets" :key="'x'+i" :x="frame.x(i)" :y="frame.height-frame.bottom+24" :text-anchor="rotateX?'end':'middle'" :transform="rotateX?('rotate(-28 '+frame.x(i)+' '+(frame.height-frame.bottom+24)+')'):null">{{name}}</text></g>
<template v-if="kind==='line'"><template v-for="item in lines" :key="item.key"><polyline v-for="(segment,si) in item.segments" :key="'s'+si" fill="none" :stroke="item.color" stroke-width="3" stroke-linejoin="round" :stroke-dasharray="item.dash||null" :points="segment.map(point=>point[0].toFixed(1)+','+point[1].toFixed(1)).join(' ')"/><use v-for="(point,pi) in item.points" :key="'m'+pi" :href="'#mk-'+item.marker" :x="point.x-6.5" :y="point.y-6.5" width="13" height="13" :fill="item.color" :stroke="item.color"/><circle v-for="(point,hi) in item.points" :key="'h'+hi" :cx="point.x" :cy="point.y" r="10" fill="transparent"><title>{{point.dataset}} · {{item.name}} · {{metric}} {{unit(point.value)}}</title></circle></template></template>
<template v-else><rect v-for="bar in bars" :key="bar.key" :x="bar.x" :y="bar.y" :width="bar.width" :height="bar.height" :fill="bar.item.hatch==='solid'?bar.item.color:('url(#hatch-'+bar.item.index+')')" :fill-opacity="bar.item.hatch==='solid'?0.82:1" :stroke="bar.item.color" stroke-width="1.2"><title>{{bar.dataset}} · {{bar.item.name}} · {{metric}} {{unit(bar.value)}}</title></rect></template>
</svg>
<div class="legend" v-if="built.series.length"><button v-for="item in built.series" :key="item.key" class="legend-item" :class="{off:hidden.includes(item.key),base:item.baseline}" v-tip="(hidden.includes(item.key)?'点一下重新显示：':'点一下隐藏这条：')+item.name" @click="toggle(item.key)"><svg class="swatch" viewBox="0 0 30 16" aria-hidden="true"><template v-if="kind==='line'"><line x1="3" y1="8" x2="27" y2="8" :stroke="item.color" stroke-width="2.4" :stroke-dasharray="item.dash||null"/><use :href="'#mk-'+item.marker" x="10.5" y="3.5" width="9" height="9" :fill="item.color" :stroke="item.color"/></template><rect v-else x="7" y="2" width="16" height="12" rx="1" :fill="item.hatch==='solid'?item.color:('url(#hatch-'+item.index+')')" :stroke="item.color" stroke-width="1"/></svg><span class="legend-name">{{item.name}}</span><span class="tag lit" v-if="item.baseline">文献</span></button></div>
</div>
</template>
<style scoped>
.chart{display:grid;gap:10px}
.chart-controls{display:flex;flex-wrap:wrap;align-items:center;gap:12px 18px}
.chart-seg{display:inline-flex;gap:0;border:1px solid #cfd9dc;border-radius:6.2px;overflow:hidden;background:#fff}
.chart-seg button{border:0;border-right:1px solid #dfe6e7;border-radius:0;background:#fff;color:#41545c;padding:8px 15px;font-size:17px}
.chart-seg button:last-child{border-right:0}
.chart-seg button.on{background:#e1f0e9;color:#126450;font-weight:600}
.chart-note{margin:0;font-size:16.5px;color:#52656e;line-height:1.5}
/* 图案与点形状的定义不需要占位，绝对定位后不参与排版。 */
.chart-defs{position:absolute;width:0;height:0;overflow:hidden}
.metric-chart{display:block;width:100%;height:auto;margin-top:3px}
.metric-chart .grid line{stroke:#eceff0;stroke-width:1}
.metric-chart .axis text{fill:#68777e;font-size:16px}
.metric-chart .axis-badge rect{fill:#f4f7f6;stroke:#cfdad6;stroke-dasharray:3 3}
.metric-chart .axis-badge text{fill:#5a6f6a;font-size:14.5px}
.legend{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:7px}
.legend-item{display:inline-flex;align-items:center;gap:7.5px;padding:1px 9px;border:1px solid #dce4e5;border-radius:5px;background:#fff;color:#33454d;font-size:15.5px;min-width:0;justify-content:flex-start}
.legend-item:hover{background:#f3f6f6}
.legend-item.off{opacity:.4}
.legend-item.base{border-style:dashed;background:#f7f9f9;color:#4c6068}
.legend-item .swatch{width:26px;height:15px;flex:none}
.legend-name{overflow-wrap:anywhere;text-align:left}
.legend-item .tag.lit{margin-left:0;padding:1px 5px;font-size:12px;font-weight:500;background:#e7ecec;color:#4c6068}
</style>
