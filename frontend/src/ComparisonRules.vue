<script setup>
import {computed} from 'vue'
const props=defineProps({plan:Object})
const rules=computed(()=>props.plan?.comparison_rules||{factors:[],seeds:[],error:null})
</script>
<template><div class="comparison-rules"><p v-if="rules.error" class="error" role="alert">{{rules.error}}</p><template v-else-if="!rules.factors.length&&!rules.seeds.length"><p class="muted">未声明 comparison 规则：对比表按默认布局（模型 + 条件）并排各数据集，同方案多 seed 逐条展开。</p></template><template v-else><p class="muted">来自计划正文的 comparison 代码块，与导出命令使用同一套解析结果。</p><dl class="facts rule-facts"><template v-for="item in rules.factors" :key="item.title"><dt>{{item.title}}</dt><dd v-if="item.field">取运行字段 <code>{{item.field}}</code></dd><dd v-else><ul class="rule-values"><li v-for="v in item.values" :key="v.task_id"><code>{{v.task_id}}</code> = {{v.value}}</li><li v-if="!item.values.length" class="muted">没有任务取值</li></ul></dd></template><dt>重复组种子</dt><dd>{{rules.seeds.length?rules.seeds.join('、')+'（同组汇总均值、SD 与 n）':'未声明，同方案多 seed 逐条展开'}}</dd></dl></template></div></template>
