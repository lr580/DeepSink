<script setup>
import {computed,ref} from 'vue'
import {CircleAlert} from 'lucide-vue-next'
import {clockTime,dateTime,hosts} from './shared'
const props=defineProps({failures:{type:Array,default:()=>[]},busy:Boolean})
const emit=defineEmits(['openTask','review'])
const history=ref(false),editing=ref(''),disposition=ref('investigating'),note=ref('')
const pending=computed(()=>props.failures.filter(row=>row.pending))
const rows=computed(()=>history.value?props.failures:pending.value)
function edit(row){editing.value=row.run_id;disposition.value=row.disposition;note.value=row.note}
function save(){emit('review',{run_id:editing.value,disposition:disposition.value,note:note.value})}
</script>
<template>
<div class="section-title"><h2><CircleAlert/>失败待处理 <span class="count failure-count">{{pending.length}}</span></h2><label v-if="failures.length" class="switch"><input type="checkbox" v-model="history">显示已处理和历史失败（共 {{failures.length}} 条）</label></div>
<p class="failure-help">失败后保留日志与产物，等待排查。标记“待准备重跑”仅记录处理意图，准备独立运行后才能重新派发。</p>
<div v-if="rows.length" class="table-wrap"><table class="failure-table"><thead><tr><th>任务 / 运行</th><th>服务器 / GPU</th><th>失败时间</th><th>失败说明</th><th>处理情况</th></tr></thead><tbody><template v-for="row in rows" :key="row.run_id"><tr><td><button class="link" @click="emit('openTask',row.task_id,row.run_id)">{{row.name}}</button><small>{{row.run_id}}</small></td><td>{{hosts[row.server_id]||row.server_id}}<small>GPU {{row.gpu??'未采集'}}</small></td><td class="nowrap" :title="dateTime(row.failed_at)">{{clockTime(row.failed_at)}}</td><td><b>{{row.stage}}失败 · 退出码 {{row.exit_code??'未采集'}}</b><small>{{row.error}}</small></td><td><b>{{row.superseded?'已有后续运行':row.disposition_label}}</b><details v-if="row.note" class="failure-note"><summary>查看处理说明</summary><p>{{row.note}}</p></details><small v-if="row.reviewed_at">记录于 {{clockTime(row.reviewed_at)}}</small><button class="text-btn" :disabled="busy" @click="edit(row)">记录处理</button></td></tr><tr v-if="editing===row.run_id"><td colspan="5"><form class="failure-form" @submit.prevent="save"><label>处理状态 <select v-model="disposition" aria-label="失败处理状态"><option value="pending">待排查</option><option value="investigating">排查中</option><option value="retry_planned">待准备重跑</option><option value="dismissed">不再运行</option></select></label><label>处理说明<textarea v-model="note" required maxlength="4000" rows="3" aria-label="失败处理说明" placeholder="记录已确认的原因、证据位置和下一步"/></label><div class="toolbar"><button type="submit" :disabled="busy||!note.trim()">{{busy?'保存中':'保存处理记录'}}</button><button type="button" :disabled="busy" @click="editing=''">收起</button></div></form></td></tr></template></tbody></table></div>
<p v-else class="empty-inline">{{failures.length?'当前没有待处理的失败运行，历史记录可在上方展开。':'当前没有已登记的失败运行。'}}</p>
</template>
<style scoped>
.failure-count{color:#b42318;background:#fee4e2}.failure-help{color:#667085;font-size:13px;margin:0 0 12px}.failure-table{min-width:1050px;table-layout:fixed}.failure-table th:nth-child(1){width:27%}.failure-table th:nth-child(2){width:11%}.failure-table th:nth-child(3){width:17%}.failure-table th:nth-child(4){width:22%}.failure-table th:nth-child(5){width:23%}.failure-note{margin:6px 0;font-size:13px}.failure-note summary{cursor:pointer;color:#216e67}.failure-note p{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6;margin:6px 0}.failure-table td{vertical-align:top}.failure-table td:nth-child(2){white-space:nowrap}.failure-table td:first-child{min-width:200px}.failure-table small{white-space:pre-wrap;overflow-wrap:anywhere}.failure-form{display:grid;gap:12px;padding:8px}.failure-form label{display:grid;gap:6px}.failure-form textarea{width:100%;box-sizing:border-box}.failure-form select{max-width:200px}
</style>
