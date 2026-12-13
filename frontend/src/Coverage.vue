<script setup>
import {computed} from 'vue'
import {tip} from './tip'
const vTip=tip
const props=defineProps({plan:Object})
defineEmits(['compare'])
const amount=computed(()=>{const c=props.plan?.coverage||{};return (c.covered??0)+' / '+(c.tasks??(props.plan?.task_ids?.length||0))})
</script>
<template><button v-if="plan.include_in_comparison!==false" class="link cover-entry" v-tip="'打开实验结果页，按这份计划查看指标矩阵；x 为至少有一条运行通过对比准入的任务数，y 为参与对比的任务数（Overall 口径，与对比导出同源）'" @click="$emit('compare',plan.plan_id)">{{amount}} 项任务有可展示指标 <span class="cover-go">· 查看对比</span></button><span v-else class="muted">未参与对比</span></template>
