<script setup>
import {ArrowDown,ArrowUp} from 'lucide-vue-next'
import {tip} from './tip'
const vTip=tip
defineProps({label:{type:String,required:true},field:{type:String,required:true},hint:{type:String,default:''},sort:{type:Object,default:()=>({key:'',dir:1})}})
defineEmits(['sort'])
</script>
<template><button class="sort" :class="{on:sort.key===field}" v-tip="'点击按「'+label+'」排序，再次点击切换升序与降序；空值始终排在最后'+(hint?'；'+hint:'')" @click="$emit('sort',field)">{{label}}<ArrowUp v-if="sort.key===field&&sort.dir>0"/><ArrowDown v-else-if="sort.key===field"/></button></template>
<style scoped>
/* 表头里的排序按钮沿用表头字号，箭头只在当前排序列出现，未排序列与普通表头外观一致。 */
.sort{font-size:inherit;white-space:nowrap}
.sort.on{color:#126450;font-weight:650}
</style>
