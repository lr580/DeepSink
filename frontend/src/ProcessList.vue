<script setup>
import {tip} from './tip'
const vTip=tip
const props=defineProps({list:Array, current:String})
defineEmits(['openTask'])
const title=p=>p.name||p.proc||p.comm||p.entry||'未知进程'
const tone=p=>props.current&&p.user?props.current===p.user?'proc-mine':'proc-other':''
// 悬停给出这一行自己的完整信息，避免继承上层 GPU 行的说明。
const hint=p=>{
  const parts=['用户 '+(p.user||'未知'),'PID '+p.pid,title(p)]
  if(p.gpus?.length) parts.push('GPU '+p.gpus.join(', '))
  if(p.config) parts.push('配置 '+p.config)
  if(p.log_path) parts.push('日志 '+p.log_path)
  if(!p.task_id&&p.entry) parts.push('入口 '+p.entry)
  if(p.ambiguous) parts.push('归属待核对：'+p.ambiguous)
  return parts.join(' · ')
}
</script>
<template>
<div class="proc-lines"><p v-for="p in list" :key="p.pid" class="proc-line" :class="tone(p)" v-tip="hint(p)"><span class="proc-user">用户名：<b>{{p.user||'—'}}</b></span><span>PID：<b class="proc-pid">{{p.pid}}</b></span><span class="proc-name">进程名：<button v-if="p.task_id" class="link" v-tip="'点击查看任务详情'" @click="$emit('openTask',p.task_id)">{{title(p)}}</button><template v-else>{{title(p)}}</template><span v-if="p.ambiguous" class="tag amber">归属待核对</span></span></p></div>
</template>
