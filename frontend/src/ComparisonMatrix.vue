<script setup>
import {computed} from 'vue'
import {ArrowDownUp} from 'lucide-vue-next'
import {num} from './shared'
import {useColumnResize} from './useColumnResize'
import {tip} from './tip'
const vTip=tip
// 对比矩阵的共用表格：按计划看与自选运行共用同一套列、排序、同列标注、来源交互与列宽拖拽，差异只由数据与提示函数传入。
const props=defineProps({
  columns:{type:Array,default:()=>[]},
  labels:{type:Array,default:()=>[]},
  rows:{type:Array,default:()=>[]},
  digits:{type:Number,default:2},
  sort:{type:Object,default:null},
  lead:{type:Array,default:()=>[]},
  active:{type:Object,default:null},
  delta:{type:Boolean,default:false},
  std:{type:Boolean,default:false},
  metricLabel:{type:Function,default:null},
  cellTip:{type:Function,default:null},
  headTip:{type:String,default:''},
})
const emit=defineEmits(['sort','pick','model','openTask'])
const notes=computed(()=>props.rows.some(row=>row.note))
// 列宽拖拽：列数为标签列 + 左侧附加列 + 指标列（有备注时空格一列），结构或行数变化时回到按内容自适应。
const {colWidths,style:colStyle,startResize}=useColumnResize({columns:()=>props.lead.length+props.labels.length+props.columns.length+(notes.value?1:0),sources:()=>[props.lead.join(','),props.columns.map(pair=>pair.join('/')).join(','),props.rows.length]})
// 表头指标名：默认与按计划看一致，自选运行的差值视图由父级传入改标 Δ 与百分点。
const metricText=metric=>props.metricLabel?props.metricLabel(metric):metric==='MAPE'?'MAPE (%)':metric==='MAPE SD'?'MAPE SD (%)':metric
const numberText=value=>typeof value==='number'&&Number.isFinite(value)?(props.digits===2?value.toFixed(2):num(value)):'—'
function cellText(row,index){
  const value=row.values?.[index]
  const metric=props.columns[index]?.[1]
  if(metric==='n')return typeof value==='number'&&Number.isFinite(value)?String(Math.round(value)):'—'
  const text=numberText(value)
  return props.delta&&typeof value==='number'&&value>0?'+'+text:text
}
// 标准差行：开关打开且这一格有参与聚合的至少两个样本时，在数值下面小字补 ±sd；n 列不补。
const spreadText=(row,index)=>{if(!props.std)return '';const metric=props.columns[index]?.[1];if(metric==='n')return '';const value=row.sd?.[index];return typeof value==='number'&&Number.isFinite(value)?numberText(value):''}
// 同列最优/次优：误差指标越小越优；按显示值排名，显示同值并列同标；n 是样本数不参与，混机行既不标注也不参与比较。
const displayValue=(value,digits)=>digits===2?Number(value.toFixed(2)):Number(value.toFixed(4))
const marks=computed(()=>props.columns.map(([,metric],index)=>{
  const map=new Map()
  if(metric==='n')return map
  const values=props.rows.filter(row=>!row.mixed&&typeof row.values?.[index]==='number'&&Number.isFinite(row.values[index])).map(row=>displayValue(row.values[index],props.digits))
  const ladder=[...new Set(values)].sort((a,b)=>a-b)
  props.rows.forEach((row,ri)=>{
    const value=row.values?.[index]
    if(row.mixed||typeof value!=='number'||!Number.isFinite(value))return
    const shown=displayValue(value,props.digits)
    if(ladder.length&&shown===ladder[0])map.set(ri,'best')
    else if(ladder.length>1&&shown===ladder[1])map.set(ri,'second')
  })
  return map
}))
const rank=(ri,index)=>marks.value[index]?.get(ri)||''
// 排序状态由父级保存，导出沿用同一份列序与方向；这里只发出新的排序请求。
function order(index){if(props.sort)emit('sort',{col:index,dir:props.sort.col===index?-props.sort.dir:1})}
function pick(ri,index,row){emit('pick',{row:ri,col:index,dataset:props.columns[index]?.[0]||'',rowRef:row})}
</script>
<template>
<table :style="colStyle" @pointerdown="startResize">
<colgroup v-if="colWidths"><col v-for="(width,i) in colWidths" :key="i" :style="{width:width+'px'}"></colgroup>
<thead v-tip="headTip"><tr>
<th v-for="title in lead" :key="'lead-'+title">{{title}}<span class="col-grip"></span></th>
<th v-for="l in labels" :key="'label-'+l">{{l}}<span class="col-grip"></span></th>
<th class="num-col" v-for="([dataset,metric],i) in columns" :key="'col-'+i">
  <button class="sort" v-if="sort" v-tip="'按这一列排序，再次点击切换升序与降序'" @click="order(i)"><span>{{dataset}}<small>{{metricText(metric)}}</small></span><ArrowDownUp/></button>
  <span v-else><span>{{dataset}}<small>{{metricText(metric)}}</small></span></span>
  <span class="col-grip"></span>
</th>
<th v-if="notes">备注<span class="col-grip"></span></th>
</tr></thead>
<tbody><tr v-for="(row,ri) in rows" :key="ri" :class="{baseline:row.origin==='baseline'}">
<td v-for="(cell,ci) in (row.lead||[])" :key="'lead-'+ci" class="nowrap"><button v-if="cell.runId" class="link ellip" v-tip="cell.tip" @click="$emit('openTask',cell.taskId,cell.runId)">{{cell.text}}</button><span v-else class="ellip" v-tip="cell.tip">{{cell.text}}</span></td>
<td v-for="l in labels" :key="'value-'+l"><template v-if="l==='Model'&&row.origin==='baseline'">{{row.label[l]??'—'}}<span class="tag lit">文献</span></template><template v-else-if="l==='Model'&&row.clickable"><button class="link" v-tip="row.tip" @click="$emit('model',row)">{{row.label[l]??'—'}}</button></template><template v-else>{{row.label[l]??'—'}}</template></td>
<td v-for="([dataset,metric],i) in columns" :key="'cell-'+i" class="number cell" :class="{on:active&&active.row===ri&&active.col===i,best:rank(ri,i)==='best',second:rank(ri,i)==='second'}" role="button" tabindex="0" v-tip="cellTip?cellTip(row,i):'点击查看这一格对应的来源运行'" @click="pick(ri,i,row)" @keydown.enter="pick(ri,i,row)">{{cellText(row,i)}}<small class="sd" v-if="spreadText(row,i)">±{{spreadText(row,i)}}</small></td>
<td v-if="notes">{{row.note||''}}</td>
</tr></tbody>
</table>
</template>
<style scoped>
/* 数值列表头：与数值统一右对齐；排序图标改为绝对定位，钉子留在单元格右侧留白里，不再用图标宽度把表头文字挤离数值右缘。 */
th.num-col{position:relative;text-align:right;font-variant-numeric:tabular-nums}
th.num-col .sort{justify-content:flex-end;text-align:right}
th.num-col .sort svg{position:absolute;right:0;top:50%;width:18px;height:18px;margin-top:-9px}
/* 数值单元格：右对齐 + 等宽数字，正值加号、负号、破折号都靠右缘排版，列内右缘不跳动。 */
td.number{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
/* 同列比较标注：最优加粗、次优加下划线（不加斜体），表头不参与比较；加粗不改变右对齐，右缘仍与表头齐平。 */
td.best{font-weight:700}
td.second{text-decoration:underline}
/* 标准差小字：接在数值下面独占一行，不参与加粗与下划线，避免改变主数值的标注观感。 */
td.number small.sd{display:block;font-size:12px;line-height:1.2;font-weight:400;text-decoration:none;color:#6b7a80}
/* 文献基准混排：基准行用浅底、斜体模型名和「文献」细标区分，最优/次优标注仍然生效。 */
tr.baseline td{background:#f7f9f9;color:#4c6068}
tr.baseline td:first-child{font-style:italic}
.tag.lit{margin-left:6px;padding:1px 5px;font-size:12px;font-weight:500;background:#e7ecec;color:#4c6068;font-style:normal}
</style>
