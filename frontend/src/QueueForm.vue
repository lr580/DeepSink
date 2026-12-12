<script setup>
import {computed,ref} from 'vue'
import {Save} from 'lucide-vue-next'
import {api,matches} from './shared'
const props=defineProps({tasks:Array,id:String})
const emit=defineEmits(['saved'])
const task=ref(props.id||''),q=ref(''),busy=ref(false),error=ref('')
const host=ref(''),memory=ref('')
function read(){const t=props.tasks.find(t=>t.task_id===task.value); host.value=t?.allowed_server_ids===null||!t?'all':t.allowed_server_ids.length===2?'both':t.allowed_server_ids[0]||'none';memory.value=t?.min_free_mib??''}
read()
const choices=computed(()=>props.tasks.filter(t=>matches(q.value,t.name,t.task_id,t.dataset)||t.task_id===task.value))
async function save(){busy.value=true;error.value='';try{await api('queue',{action:'add',task_ids:[task.value],allowed_server_ids:host.value==='all'?null:host.value==='both'?['new','old']:host.value==='none'?[]:[host.value],min_free_mib:memory.value===''?null:Number(memory.value)});emit('saved')}catch(e){error.value=e.message}finally{busy.value=false}}
</script>
<template><form @submit.prevent="save"><div class="fields"><label class="span" v-if="!id">搜索任务<input v-model="q" placeholder="输入名称、数据集或编号"></label><label class="span">任务<select v-model="task" required @change="read" :disabled="!!id"><option value="">选择任务</option><option v-for="t in choices" :value="t.task_id">{{t.name}} · {{t.task_id.slice(-8)}}</option></select></label><label>允许服务器<select v-model="host"><option value="all">按全局配置</option><option value="both">新服和旧服</option><option value="new">仅新服务器</option><option value="old">仅旧服务器</option><option value="none">暂无允许服务器</option></select></label><label>最低空闲显存 (MiB)<input type="number" min="0" step="1" v-model="memory" placeholder="沿用任务清单"></label></div><p class="error" v-if="error">{{error}}</p><div class="actions"><button class="primary" :disabled="busy"><Save/>保存到队列</button></div></form></template>
