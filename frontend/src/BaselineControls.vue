<script setup>
import {computed,ref} from 'vue'
import {ChevronDown,Search} from 'lucide-vue-next'
import {matches} from './shared'
import {tip} from './tip'
const vTip=tip
// 文献基准集的单选与模型多选：按计划看和自选运行共用同一套控件，勾选结果只并入本次请求，不写库。
const props=defineProps({
  set:{type:String,default:''},
  models:{type:Array,default:()=>[]},
  catalog:{type:Object,default:null},
  busy:{type:Boolean,default:false},
  error:{type:String,default:''},
})
const emit=defineEmits(['update:set','update:models'])
const term=ref('')
// 候选按预设取数；搜索覆盖模型名、来源与数据集，全选只作用于当前列出的模型。
const choices=computed(()=>(props.catalog?.models||[]).filter(m=>matches(term.value,m.model,m.venue||'',...m.datasets)))
const label=m=>[m.venue,m.year].filter(Boolean).join(' ')||'来源待补'
const ordered=()=> (props.catalog?.models||[]).map(m=>m.model)
function toggle(model){const wanted=new Set(props.models);if(wanted.has(model))wanted.delete(model);else wanted.add(model);emit('update:models',ordered().filter(name=>wanted.has(name)))}
function selectAll(){const wanted=new Set(props.models);choices.value.forEach(m=>wanted.add(m.model));emit('update:models',ordered().filter(name=>wanted.has(name)))}
function clear(){emit('update:models',[])}
</script>
<template>
<div class="seg inline baseline-set" v-tip="'文献基准集：数值来自公开论文汇总，只并入对比表，不改变任务、运行、覆盖数与待补项'"><button :class="{on:!set}" @click="emit('update:set','')">无基准</button><button :class="{on:set==='largest'}" v-tip="'LargeST 预设：SD/GBA/GLA/CA 四地文献结果'" @click="emit('update:set','largest')">LargeST</button><button :class="{on:set==='pems'}" v-tip="'PEMS0x 预设：PEMS03/04/07/08，与四地不同口径，只出现在自己的数据集列'" @click="emit('update:set','pems')">PeMS</button></div>
<div class="baseline-models"><details class="export-menu baseline-menu" v-if="set"><summary v-tip="'勾选要并入表格的文献基准模型；默认不选，数值来自公开论文汇总'">基准模型{{models.length?' ('+models.length+')':''}}<ChevronDown/></summary><div class="export-body baseline-body"><p class="muted" v-if="catalog">{{catalog.title}} · {{String(catalog.filter_text||'').replace(/\s*·\s*overall$/,'')}}</p><label class="search"><Search/><input v-model="term" placeholder="搜索基准模型、来源或数据集"></label><div class="baseline-actions"><button class="text-btn" v-tip="'把当前列出的模型全部勾上；有搜索词时只作用于筛选结果'" @click="selectAll">全选</button><button class="text-btn" v-tip="'取消全部勾选的基准模型'" @click="clear">清空</button><small class="muted">已选 {{models.length}}</small></div><div class="pick-list baseline-list"><label v-for="m in choices" :key="m.model"><input type="checkbox" :checked="models.includes(m.model)" @change="toggle(m.model)"><b>{{m.model}}</b><small>{{label(m)}} · 数据集 {{m.datasets.join('、')}}</small></label><p v-if="!choices.length" class="muted">{{catalog?'没有匹配的模型':'正在读取基准集'}}</p></div><p class="muted" v-if="busy">正在读取基准集…</p><p class="error" v-else-if="error">{{error}}</p></div></details></div>
</template>
<style scoped>
.baseline-models{display:inline-flex;align-items:center;gap:6px;flex:0 0 auto}
/* 基准集三个按钮与基准模型下拉都不压缩：宽度不够时整组换行，文字保持完整。 */
.baseline-set{display:inline-flex;gap:0;border:1px solid #cfd9dc;border-radius:6px;overflow:hidden;background:#fff;flex:0 0 auto}
.baseline-menu{flex:0 0 auto}
.baseline-set button{border:0;border-right:1px solid #dfe6e7;border-radius:0;background:#fff;color:#41545c;padding:0 12px;font-size:16.5px}
.baseline-set button:last-child{border-right:0}
.baseline-set button.on{background:#e1f0e9;color:#126450;font-weight:600}
.baseline-menu summary{white-space:nowrap}
.baseline-body{width:360px;max-height:430px;overflow:auto}
.baseline-body .search{display:flex;align-items:center;gap:7px;border:1px solid #dce3e5;border-radius:5px;padding:6px 9px}
.baseline-body .search input{border:0;outline:0;flex:1;font-size:16px}
.baseline-body .pick-list{max-height:250px}
.baseline-body .pick-list label{display:grid;grid-template-columns:auto minmax(0,1fr);gap:2px 9px;align-items:start}
.baseline-body .pick-list small{grid-column:2;color:#5f7078;font-size:14.5px}
.baseline-actions{display:flex;align-items:center;gap:12px;margin:8px 0 2px}
.baseline-actions button{width:auto;padding:0;font-size:15.5px}
.baseline-actions .muted{margin-left:auto;font-size:14.5px}
</style>
