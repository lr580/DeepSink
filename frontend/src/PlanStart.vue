<script setup>
import {computed} from 'vue'
import {planStart} from './shared'
import {tip} from './tip'
const vTip=tip
const props=defineProps({plan:{type:Object,required:true},tasks:{type:Array,default:()=>[]},full:Boolean})
const start=computed(()=>planStart(props.plan,props.tasks,props.full))
</script>
<template><span v-tip="start.hint">{{start.text}}</span></template>
