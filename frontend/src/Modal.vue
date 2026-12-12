<script setup>
import {onMounted,onUnmounted,ref} from 'vue'
import {X} from 'lucide-vue-next'
defineProps({title:String})
const emit=defineEmits(['close'])
const el=ref(null)
onMounted(()=>el.value.showModal())
onUnmounted(()=>el.value?.close())
</script>
<template><dialog ref="el" @cancel.prevent="emit('close')"><header class="modal-head"><h2>{{title}}</h2><button class="icon" title="关闭" @click="emit('close')"><X/></button></header><div class="modal-inner"><slot/></div></dialog></template>
