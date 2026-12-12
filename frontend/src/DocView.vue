<script setup>
import {computed,ref,watch} from 'vue'
import {Check,Copy,ExternalLink,FileText} from 'lucide-vue-next'
import {renderMarkdown} from './markdown'
import {mermaidDiagrams as vMermaid} from './diagrams'
import {tip} from './tip'
import Toc from './Toc.vue'
import {headingClick,splitSections} from './outline'
const vTip=tip
const props=defineProps({path:String})
const MAX_CHARS=400000, MAX_LINES=3000, entities={'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}
const raw=ref(''),error=ref(''),loading=ref(false),source=ref(false),numbered=ref(true),copied=ref(''),truncated=ref(false),totalLines=ref(0)
const name=computed(()=>props.path.split('/').pop()||props.path)
const suffix=computed(()=>(name.value.match(/\.([^.]+)$/)||[])[1]?.toLowerCase()||'')
const kind=computed(()=>props.path&&/\.(md|markdown)$/i.test(props.path)?'markdown':['json','jsonl','txt','log'].includes(suffix.value)?'code':['csv','py','sh','yaml','yml'].includes(suffix.value)?'text':['png','jpg','jpeg','gif','webp','svg'].includes(suffix.value)?'image':'other')
const base=computed(()=>props.path.includes('/')?props.path.slice(0,props.path.lastIndexOf('/')):'.')
const sections=computed(()=>kind.value==='markdown'?splitSections(raw.value,base.value):[])
const tocCount=computed(()=>sections.value.filter(s=>s.level>=2).length)
const file=computed(()=>'/files/'+props.path)
const escapeHtml=value=>String(value??'').replace(/[&<>"']/g,char=>entities[char])
// JSON 逐行着色：键、字符串、数字、布尔与 null 分别着色，标点弱化；字符串内的转义不会跨行，逐行处理足够安全。
function highlightJson(line){
  const token=/("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false)\b|\b(null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|([{}\[\],:])/g
  let out='',last=0,hit
  while((hit=token.exec(line))!==null){
    out+=escapeHtml(line.slice(last,hit.index))
    if(hit[1]&&hit[2]) out+='<span class="tok-key">'+escapeHtml(hit[1])+'</span><span class="tok-punc">'+escapeHtml(hit[2])+'</span>'
    else if(hit[1]) out+='<span class="tok-str">'+escapeHtml(hit[1])+'</span>'
    else if(hit[3]) out+='<span class="tok-bool">'+hit[3]+'</span>'
    else if(hit[4]) out+='<span class="tok-null">'+hit[4]+'</span>'
    else if(hit[5]) out+='<span class="tok-num">'+hit[5]+'</span>'
    else out+='<span class="tok-punc">'+escapeHtml(hit[6])+'</span>'
    last=token.lastIndex
  }
  return out+escapeHtml(line.slice(last))
}
const lines=computed(()=>raw.value.split(/\r?\n/))
const shown=computed(()=>lines.value.map(line=>kind.value==='code'&&suffix.value.startsWith('json')?highlightJson(line):escapeHtml(line)))
const canCopy=computed(()=>kind.value==='code'||kind.value==='text')
function fallbackCopy(text){const area=document.createElement('textarea');area.value=text;area.style.position='fixed';area.style.top='-1000px';document.body.appendChild(area);area.select();const ok=document.execCommand('copy');area.remove();if(!ok)throw Error('复制失败')}
async function copy(){try{if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(raw.value);else fallbackCopy(raw.value);copied.value='ok'}catch(e){try{fallbackCopy(raw.value);copied.value='ok'}catch(err){copied.value='fail'}}setTimeout(()=>{copied.value=''},1600)}
watch(()=>props.path,async path=>{
  raw.value=''; error.value=''; source.value=false; copied.value=''; truncated.value=false; totalLines.value=0
  if(!path) return
  loading.value=true
  try{
    const resp=await fetch(file.value)
    if(!resp.ok) throw new Error('读取失败（HTTP '+resp.status+'）')
    let text=await resp.text(), all=text.split(/\r?\n/).length, cut=false
    if(text.length>MAX_CHARS){text=text.slice(0,MAX_CHARS);cut=true}
    const kept=text.split(/\r?\n/)
    if(kept.length>MAX_LINES){text=kept.slice(0,MAX_LINES).join('\n');cut=true}
    totalLines.value=all
    truncated.value=cut
    raw.value=text
  }catch(e){error.value=e.message}finally{loading.value=false}
},{immediate:true})
</script>
<template>
<div class="doc-head"><div><h2>{{name}}</h2><small>{{path}}</small></div><div class="toolbar"><div v-if="kind==='markdown'" class="seg inline"><button :class="{on:!source}" v-tip="'按 Markdown 渲染表格、代码块与相对链接'" @click="source=false">渲染</button><button :class="{on:source}" v-tip="'显示未经渲染的原始文本'" @click="source=true">原文</button></div><template v-else-if="canCopy"><label class="switch" v-tip="'显示行号，长文件滚动时保持对齐'"><input type="checkbox" v-model="numbered"><span></span>行号</label><div class="seg inline"><button :class="{on:!source}" v-tip="'按语法着色显示，JSON 区分键、字符串、数字、布尔与 null'" @click="source=false">高亮</button><button :class="{on:source}" v-tip="'显示未经着色的原始文本'" @click="source=true">原文</button></div><button :class="copied==='ok'?'ok':copied==='fail'?'ko':''" v-tip="'把当前已加载的全文复制到剪贴板'" @click="copy"><component :is="copied==='ok'?Check:Copy"/>{{copied==='ok'?'已复制':copied==='fail'?'复制失败':'复制全文'}}</button></template><a class="btn" :href="file" target="_blank" rel="noopener noreferrer" v-tip="'在新标签直接打开原始文件'"><ExternalLink/>原文件</a></div></div>
<p v-if="error" class="error" role="alert">{{error}}</p>
<p v-else-if="loading" class="muted">正在读取文件…</p>
<template v-else-if="kind==='markdown'"><pre v-if="source" class="file-text">{{raw}}</pre><div v-else :class="tocCount>=3?'help':'doc-single'"><Toc :sections="sections"/><article class="help-body" @click="headingClick"><section v-for="s in sections" :key="s.id" :id="s.id"><h2 v-if="s.level===2">{{s.text}}</h2><h3 v-if="s.level===3">{{s.text}}</h3><div class="body-text markdown" v-mermaid v-html="s.html"></div></section></article></div></template>
<template v-else-if="canCopy"><p v-if="truncated" class="warn">文件较大，仅显示前 {{shown.length}} 行（共 {{totalLines}} 行）。</p><pre v-if="source" class="file-text">{{raw}}</pre><div v-else class="code-block"><div v-for="(line,index) in shown" :key="index" class="code-line"><span v-if="numbered" class="ln">{{index+1}}</span><code v-html="line"></code></div></div></template>
<div v-else class="doc-fallback"><FileText/><p>该文件不是可渲染的文本，{{kind==='image'?'下方为原图预览。':'请打开原文件查看或下载。'}}</p><a class="btn" :href="file" target="_blank" rel="noopener noreferrer"><ExternalLink/>{{kind==='image'?'查看图片':'打开或下载原文件'}}</a><img v-if="kind==='image'" :src="file" :alt="name"></div>
</template>
