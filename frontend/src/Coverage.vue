<script setup>
import {computed} from 'vue'
import {tip} from './tip'
const vTip=tip
const props=defineProps({plan:Object})
defineEmits(['compare'])
const audited=computed(()=>props.plan?.coverage?.audited??0)
const amount=computed(()=>{const c=props.plan?.coverage||{};return (c.covered??0)+' / '+(c.tasks??(props.plan?.task_ids?.length||0))})
</script>
<template><button v-if="plan.include_in_comparison!==false" class="link cover-entry" v-tip="'打开实验结果页，按这份计划查看指标矩阵；x 为有完整指标的任务数，y 为关联任务数；已审计为其中有 passed=true 且完成运行的任务数。均按 Overall 统计，不表示消融配对已完成'" @click="$emit('compare',plan.plan_id)">{{amount}} 项任务有指标 · {{audited}} 项已审计 <span class="cover-go">· 查看对比</span></button><span v-else class="muted">不统计准确率覆盖</span></template>
