<script setup>
import {nextTick,onUnmounted,ref,watch} from 'vue'
import Toc from './Toc.vue'
import {diagramsReady,mermaidDiagrams as vMermaid} from './diagrams'
import {helpHref,scrollToId,splitSections} from './outline'
const props=defineProps({anchor:String})
const sections=ref([]),error=ref('')
async function load(){
  try{
    const resp=await fetch('/docs/board_help.md')
    if(!resp.ok) throw new Error('读取帮助文档失败（HTTP '+resp.status+'）')
    sections.value=splitSections(await resp.text(),'docs',helpHref)
  }catch(e){error.value=e.message}
}
watch([sections,()=>props.anchor],async ([items,anchor],previous,onCleanup)=>{
  if(!items.length) return
  if(!anchor){window.scrollTo(0,0);return}
  let cancelled=false
  onCleanup(()=>{cancelled=true})
  await nextTick()
  await diagramsReady()
  if(!cancelled && !scrollToId(anchor,'instant')) window.scrollTo(0,0)
},{flush:'post'})
// 重复点地址栏中的当前章节时，浏览器不会再次触发 hashchange。
function repeatJump(event){
  if(!props.anchor||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey) return
  if(event.target.closest('a')?.hash===location.hash){
    event.preventDefault()
    scrollToId(props.anchor,'instant')
  }
}
// 从长文中的示例跳到看板时，让目标页从筛选栏开始显示。
onUnmounted(()=>window.scrollTo(0,0))
load()
</script>
<template>
<div class="help" @click="repeatJump">
  <Toc :sections="sections"/>
  <article class="help-body">
    <p v-if="error" class="error" role="alert">{{error}}</p>
    <p v-else-if="!sections.length" class="muted">正在读取帮助文档…</p>
    <section v-else v-for="s in sections" :key="s.id" :id="s.id">
      <component v-if="s.level" :is="'h'+s.level">{{s.text}}</component>
      <div class="body-text markdown" v-mermaid v-html="s.html"></div>
    </section>
  </article>
</div>
</template>
<style scoped>
.help-body{max-width:1050px}
.help-body h2{margin:36px 0 15px;padding-top:24px;border-top:1px solid #dce4e5}
.help-body h3{margin:26px 0 10px;color:#20584c}
.help-body h4{margin:22px 0 10px;font-size:19px}
.help-body .markdown{font-size:18px;line-height:1.75}
.help-body :deep(p:last-child){margin-bottom:0}
.help-body :deep(code){font-size:.93em}
.help-body :deep(blockquote){background:#eaf4f0;border-color:#48836f;color:#304f47;padding:14px 18px}
.help-body :deep(blockquote p){margin-bottom:6px}
.help-body :deep(blockquote p:last-child){margin-bottom:0}
.help-body :deep(.mermaid-canvas svg){max-width:100%;max-height:none}
.help-body :deep(.mermaid-diagram){padding:12px 15px}
.help-body :deep(.mermaid-diagram details){margin-top:8px;font-size:14px}
#快速上手 h2{padding:0;border:0;margin:16px 0 10px}
#快速上手 :deep(ul){list-style:none;padding:0;margin:0}
#快速上手 :deep(li){margin:0;padding:8px 0}
#快速上手 :deep(li strong){display:inline-block;min-width:9em;font-weight:650;color:#20584c}
#快速上手 :deep(a){white-space:nowrap}
@media(max-width:1279px){
  .help-body section{scroll-margin-top:70px}
}
@media(max-width:700px){
  .help-body .markdown{font-size:16px}
  .help-body :deep(.mermaid-diagram){padding:10px}
  .help-body :deep(.mermaid-canvas svg){max-width:max(100%,520px)}
  #执行主线 :deep(.mermaid-canvas svg){max-width:100%}
  #快速上手 :deep(li strong){display:block}
}
</style>
