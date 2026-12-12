<script setup>
import {ref} from 'vue'
import {Check,Copy} from 'lucide-vue-next'
import {copyText} from './shared'
import {tip} from './tip'
const vTip=tip
const props=defineProps({value:String})
const state=ref('')
async function run(){try{await copyText(props.value);state.value='ok'}catch(e){state.value='fail'}setTimeout(()=>{state.value=''},1600)}
</script>
<template><span class="copy-id"><code>{{value}}</code><button type="button" class="icon" :class="state" :aria-label="'复制编号 '+value" v-tip="'复制完整编号到剪贴板'" @click="run"><Check v-if="state==='ok'"/><Copy v-else/></button></span></template>
