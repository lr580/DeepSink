<script setup>
import {tip} from './tip'
const vTip=tip
const props=defineProps({list:Array, current:String})
defineEmits(['openTask'])
const title=p=>p.name||p.proc||p.comm||p.entry||'未知进程'
const tone=p=>props.current&&p.user?props.current===p.user?'proc-mine':'proc-other':''
// 元素被截断时才需要悬停补全文；进程名按行内换行直接显示，未截断即视为已可见。
const clipped=node=>!!node&&node.scrollWidth>node.clientWidth+1
// 悬停只补被截断的完整文本和额外证据；用户名、PID、GPU 已直接显示，不再无条件重复。
const hint=(el,p)=>{
  const parts=[]
  if(clipped(el.querySelector('.proc-user'))) parts.push('用户 '+(p.user||'未知'))
  if(clipped(el.querySelector('.proc-name'))) parts.push(title(p))
  if(p.config) parts.push('配置 '+p.config)
  if(p.log_path) parts.push('日志 '+p.log_path)
  if(!p.task_id&&p.entry) parts.push('入口 '+p.entry)
  if(p.ambiguous) parts.push('归属待核对：'+p.ambiguous)
  return parts.join(' · ')
}
// 可点击的进程名沿用同一份补充信息，后面再注明点击动作。
const nameHint=(el,p)=>[hint(el.closest('.proc-line'),p),'点击查看任务详情'].filter(Boolean).join(' · ')
</script>
<template>
<div class="proc-lines"><p v-for="p in list" :key="p.pid" class="proc-line" :class="tone(p)" v-tip="el=>hint(el,p)"><span class="proc-user">用户名：<b>{{p.user||'—'}}</b></span><span>PID：<b class="proc-pid">{{p.pid}}</b></span><span class="proc-name">进程名：<button v-if="p.task_id" class="link" v-tip="el=>nameHint(el,p)" @click="$emit('openTask',p.task_id)">{{title(p)}}</button><template v-else>{{title(p)}}</template><span v-if="p.ambiguous" class="tag amber">归属待核对</span></span></p></div>
</template>
