<script setup>
defineProps({task:Object})
</script>
<template><small v-if="task.execution_ready">已准备：{{task.prepared_server_ids.map(id=>id==='new'?'新服':'旧服').join('、')}}</small><small v-else>尚未登记执行入口</small></template>
