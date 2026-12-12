<script setup>
import {statusName,statusTone} from './shared'
import {helpHref,statusSection} from './outline'
import {tip} from './tip'
const vTip=tip
defineProps({value:String,confirmed:Boolean,hint:String})
</script>
<template><a class="tag tag-link" :class="confirmed?'blue':statusTone(value)" :href="helpHref(statusSection(value))" v-tip="hint||'查看帮助 · '+statusSection(value)"><i></i>{{confirmed&&value==='training_started'?'训练中':statusName(value)}}</a></template>
<style scoped>
.tag-link{text-decoration:none}
</style>
