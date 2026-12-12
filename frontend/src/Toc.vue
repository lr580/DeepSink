<script setup>
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {scrollToId} from './outline'
const props=defineProps({sections:Array})
const items=computed(()=>(props.sections||[]).filter(s=>s.level>=2))
const active=ref(''),panel=ref(null)
const routed=computed(()=>!!items.value[0]?.href)
function jump(event,section){
  if(section.href) return
  event.preventDefault()
  active.value=section.id
  scrollToId(section.id)
}
function choose(event){
  const href=event.target.value
  if(href===location.hash) scrollToId(items.value.find(section=>section.href===href).id,'instant')
  else location.hash=href
}
function spy(){
  const line=routed.value ? (panel.value?.offsetHeight===0 ? 82 : 36) : 96
  let current=items.value[0]?.id||''
  for(const section of items.value){const el=document.getElementById(section.id);if(el&&el.getBoundingClientRect().top<=line) current=section.id}
  // 页尾的几个标题可能共用同一个滚动位置，优先标出刚跳到的可见章节。
  if(routed.value && window.innerHeight+window.scrollY>=document.documentElement.scrollHeight-2){
    const target=items.value.find(section=>section.href===location.hash)
    const top=target && document.getElementById(target.id)?.getBoundingClientRect().top
    current=top>=0 && top<window.innerHeight ? target.id : items.value.at(-1).id
  }
  active.value=current
}
watch(items,spy,{flush:'post'})
watch(active,()=>{
  const nav=panel.value,link=nav?.querySelector('a.on')
  if(!link||!routed.value||!nav.clientHeight) return
  const top=link.offsetTop-nav.querySelector('b').offsetHeight-12
  const bottom=link.offsetTop+link.offsetHeight+12
  if(top<nav.scrollTop) nav.scrollTop=top
  else if(bottom>nav.scrollTop+nav.clientHeight) nav.scrollTop=bottom-nav.clientHeight
},{flush:'post'})
onMounted(()=>{spy();window.addEventListener('scroll',spy,{passive:true});window.addEventListener('resize',spy);window.addEventListener('hashchange',spy)})
onUnmounted(()=>{window.removeEventListener('scroll',spy);window.removeEventListener('resize',spy);window.removeEventListener('hashchange',spy)})
</script>
<template>
<label v-if="routed" class="section-picker">目录<select aria-label="跳到帮助章节" @change="choose"><option v-for="s in items" :key="s.id" :value="s.href" :selected="active===s.id">{{'　'.repeat(s.level-2)+s.text}}</option></select></label>
<nav v-if="items.length>=3" ref="panel" class="help-toc" :class="{routed}" aria-label="目录"><b>目录</b><a v-for="s in items" :key="s.id" :href="s.href||'#'+s.id" :class="{on:active===s.id,sub:s.level>=3,nested:s.level===4}" :aria-current="active===s.id?'location':undefined" @click="jump($event,s)">{{s.text}}</a></nav>
</template>
<style scoped>
.section-picker{display:none}
.help-toc.routed b{top:-15px;padding:12px 6px 10px;margin-top:-12px}
.help-toc a.nested{padding-left:36px}
@media(max-width:1279px){
  .help-toc.routed{display:none}
  .section-picker{display:flex;align-items:center;gap:12px;position:sticky;top:0;z-index:1;background:#f6f8f9;padding:8px 0;font-size:16px}
  .section-picker select{min-width:0;flex:1;font-size:16px;max-width:100%;padding:8px 12px}
}
</style>
