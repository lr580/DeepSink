<script setup>
import {computed,ref} from 'vue'
import {ChevronDown,Search} from 'lucide-vue-next'
import {matches,hosts} from './shared'

// 实验模型、数据集、seed 与服务器四个多选下拉：按计划看与自选运行共用同一套标记与交互，父级只换候选项和选中状态。
const props=defineProps({
  models:{type:Array,default:()=>[]},
  picked:{type:Array,default:()=>[]},
  datasets:{type:Array,default:()=>[]},
  datasetPicks:{type:Array,default:()=>[]},
  seeds:{type:Array,default:()=>[]},
  seedPicks:{type:Array,default:()=>[]},
  servers:{type:Array,default:()=>[]},
  serverPicks:{type:Array,default:()=>[]},
})
const emit=defineEmits(['update:picked','update:datasets','update:seedPicks','update:serverPicks'])
const modelTerm=ref(''),datasetTerm=ref('')
const shownModels=computed(()=>props.models.filter(model=>matches(modelTerm.value,model)))
const shownDatasets=computed(()=>props.datasets.filter(name=>matches(datasetTerm.value,name)))
// 勾选结果按候选项顺序回写，URL 与导出里的顺序稳定。
const commitModels=models=>emit('update:picked',props.models.filter(model=>models.has(model)))
function toggleModel(model){const models=new Set(props.picked);if(models.has(model))models.delete(model);else models.add(model);commitModels(models)}
// 全选只作用于下拉当前列出的模型（有搜索词时即筛选结果），清空表示回到不筛选。
function selectAllModels(){const models=new Set(props.picked);shownModels.value.forEach(model=>models.add(model));commitModels(models)}
function clearModels(){emit('update:picked',[])}
const commitDatasets=names=>emit('update:datasets',props.datasets.filter(name=>names.has(name)))
function toggleDataset(name){const names=new Set(props.datasetPicks);if(names.has(name))names.delete(name);else names.add(name);commitDatasets(names)}
function selectAllDatasets(){const names=new Set(props.datasetPicks);shownDatasets.value.forEach(name=>names.add(name));commitDatasets(names)}
function clearDatasets(){emit('update:datasets',[])}
// seed 默认全选表示不筛；勾一个或多个后只留这些 seed，只留一个 seed 时表里自动收起 Seed 列。
const toggleSeed=seed=>{const picks=new Set(props.seedPicks);if(picks.has(seed))picks.delete(seed);else picks.add(seed);emit('update:seedPicks',props.seeds.filter(value=>picks.has(value)))}
const selectAllSeeds=()=>emit('update:seedPicks',[])
// 服务器与 seed 同一套约定：不选表示新旧服务器都算，只勾一台时只保留该机的运行。
const commitServers=ids=>emit('update:serverPicks',props.servers.filter(id=>ids.has(id)))
const toggleServer=id=>{const ids=new Set(props.serverPicks);if(ids.has(id))ids.delete(id);else ids.add(id);commitServers(ids)}
const selectAllServers=()=>emit('update:serverPicks',[...props.servers])
const clearServers=()=>emit('update:serverPicks',[])
</script>

<template>
<details class="export-menu baseline-menu" v-if="models.length"><summary v-tip="'勾选要保留的自有运行模型；不选表示全部显示，文献基准行不受影响'">实验模型{{picked.length?' ('+picked.length+')':''}}<ChevronDown/></summary><div class="export-body baseline-body"><label class="search"><Search/><input v-model="modelTerm" placeholder="搜索模型"></label><div class="baseline-actions"><button class="text-btn" v-tip="'把当前列出的模型全部勾上；有搜索词时只作用于筛选结果'" @click="selectAllModels">全选</button><button class="text-btn" v-tip="'取消全部勾选的实验模型，表格显示全部自有运行'" @click="clearModels">清空</button><small class="muted">已选 {{picked.length}}</small></div><div class="pick-list baseline-list"><label v-for="model in shownModels" :key="model" v-tip="'勾选后只保留这个模型的自有运行行参加对比'"><input type="checkbox" :checked="picked.includes(model)" @change="toggleModel(model)"><b>{{model}}</b></label><p v-if="!shownModels.length" class="muted">没有匹配的模型</p></div></div></details>
<details class="export-menu baseline-menu" v-if="datasets.length"><summary v-tip="'勾选要保留的数据集列；不选表示全部显示，最优次优与导出都只按选中的列计算'">数据集{{datasetPicks.length?' ('+datasetPicks.length+')':''}}<ChevronDown/></summary><div class="export-body baseline-body"><label class="search"><Search/><input v-model="datasetTerm" placeholder="搜索数据集"></label><div class="baseline-actions"><button class="text-btn" v-tip="'把当前列出的数据集全部勾上；有搜索词时只作用于筛选结果'" @click="selectAllDatasets">全选</button><button class="text-btn" v-tip="'取消全部勾选的数据集，表格显示全部数据集列'" @click="clearDatasets">清空</button><small class="muted">已选 {{datasetPicks.length}}</small></div><div class="pick-list baseline-list"><label v-for="name in shownDatasets" :key="name" v-tip="'勾选后只保留这个数据集的列参加对比'"><input type="checkbox" :checked="datasetPicks.includes(name)" @change="toggleDataset(name)"><b>{{name}}</b></label><p v-if="!shownDatasets.length" class="muted">没有匹配的数据集</p></div></div></details>
<details class="export-menu baseline-menu" v-if="seeds.length"><summary v-tip="'勾选要保留的 seed，默认全部；只留一个 seed 时表里不再显示 Seed 列'">Seed{{seedPicks.length?' ('+seedPicks.length+')':'（全部）'}}<ChevronDown/></summary><div class="export-body baseline-body"><div class="baseline-actions"><button class="text-btn" v-tip="'回到不筛 seed，按全部 seed 并排'" @click="selectAllSeeds">全部</button><small class="muted">已选 {{seedPicks.length||'全部'}}</small></div><div class="pick-list baseline-list"><label v-for="seed in seeds" :key="seed" v-tip="'勾选后只保留这个 seed 的运行；同机同 seed 的均值随筛选变化'"><input type="checkbox" :checked="seedPicks.includes(seed)" @change="toggleSeed(seed)"><b>{{seed}}</b></label></div></div></details>
<details class="export-menu baseline-menu" v-if="servers.length" v-tip="'勾选要保留的执行机；不选表示新旧服务器都算，只勾一台等同只看该机'"><summary>服务器{{serverPicks.length?' ('+serverPicks.length+')':'（全部）'}}<ChevronDown/></summary><div class="export-body baseline-body"><div class="baseline-actions"><button class="text-btn" v-tip="'勾上新旧两台服务器；两台都勾时不额外过滤'" @click="selectAllServers">全选</button><button class="text-btn" v-tip="'清空勾选，等同不筛执行机，新旧服务器结果都参加对比'" @click="clearServers">清空</button><small class="muted">已选 {{serverPicks.length||'全部'}}</small></div><div class="pick-list baseline-list"><label v-for="id in servers" :key="id" v-tip="'勾选后只保留这台服务器的运行；合并开启时来源机器改在指标悬停里说明'"><input type="checkbox" :checked="serverPicks.includes(id)" @change="toggleServer(id)"><b>{{hosts[id]||id}}</b></label></div></div></details>
</template>

<style scoped>
.baseline-menu{flex:0 0 auto}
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
