<script setup>
import {computed,reactive,ref} from 'vue'
import {Pencil,Save,Trash2} from 'lucide-vue-next'
import {api,dateTime} from './shared'
import {tip} from './tip'
const vTip=tip
const props=defineProps({views:Array,activeId:String,missingId:String})
const emit=defineEmits(['open','saved'])
const mode=ref('list'),busy=ref(false),error=ref(''),term=ref(''),editing=ref(null),copying=ref(null),preview=ref(null)
const IMAGE=/\.(png|jpe?g|webp)$/i
const form=reactive({view_id:'',title:'',draft_ref:'',source_kind:'board',note:'',script:'',evidence:'',preview:''})
const PATH_KEYS=[['script','生成脚本'],['evidence','证据原件'],['preview','预览图'],['snapshot_path','冻结快照']]
const PATH_FIELDS=['script','evidence','preview']
const MODES={plan:'按计划看',all:'跨计划总表',runs:'运行记录',custom:'自选运行',views:'成果视图'}
const shown=computed(()=>props.views.filter(v=>!term.value||[v.title,v.view_id,v.draft_ref,v.note].some(value=>String(value||'').toLowerCase().includes(term.value.toLowerCase()))))
const pathItems=view=>PATH_KEYS.filter(([key])=>view.provenance?.[key]).map(([key,label])=>({label,path:view.provenance[key]}))
const canOpen=view=>view.source_kind==='board'&&Object.keys(view.query||{}).length>0
function reset(){editing.value=null;copying.value=null;mode.value='list';error.value=''}
function fill(view,copy=false){const provenance=view?.provenance||{};Object.assign(form,{view_id:copy?(view.view_id+'-copy'):(view?.view_id||''),title:copy?(view.title+'（副本）'):(view?.title||''),draft_ref:copy?'':(view?.draft_ref||''),source_kind:view?.source_kind||'board',note:view?.note||'',script:provenance.script||'',evidence:provenance.evidence||'',preview:provenance.preview||''});editing.value=copy?null:view;copying.value=copy?view:null;mode.value='edit';error.value=''}
function startDelete(view){editing.value=view;mode.value='delete';error.value=''}
async function submit(remove=false){
  busy.value=true;error.value=''
  try{
    const view=editing.value
    if(remove){await api('result-views/delete',{view_id:view.view_id,updated_at:view.updated_at})}
    else{
      const provenance=Object.fromEntries(PATH_FIELDS.filter(key=>form[key]).map(key=>[key,form[key]]))
      const source=view||copying.value
      if(source?.provenance?.snapshot_path)provenance.snapshot_path=source.provenance.snapshot_path
      if(Array.isArray(source?.provenance?.saved_runs))provenance.saved_runs=source.provenance.saved_runs
      const payload={view_id:form.view_id,title:form.title||form.view_id,draft_ref:form.draft_ref,source_kind:form.source_kind,note:form.note}
      if(view){payload.updated_at=view.updated_at;payload.query=view.query||{};payload.presentation=view.presentation||{};payload.provenance=provenance}
      else{payload.query=copying.value?.query||{};payload.presentation=copying.value?.presentation||{};payload.provenance=provenance}
      await api('result-views/'+(view?'update':'create'),payload)
    }
    reset();emit('saved')
  }catch(e){error.value=e.message}finally{busy.value=false}
}
</script>
<template><div class="section-title"><h2>成果视图</h2><span class="count">{{props.views.length}}</span></div>
<p class="muted">一条视图记录结果页的一组取数状态，并可对应 draft.md 的一张图表；图表编号非空时全库唯一。看板视图可按保存时的口径回放，脚本视图只登记出处与复现入口，不在结果页出数。</p>
<p class="warn" v-if="props.missingId">地址栏指定的视图 {{props.missingId}} 已不在任务库，可能已删除。</p>
<p class="error" v-if="error" role="alert">{{error}}</p>
<div class="filters"><label class="search"><input v-model="term" placeholder="搜索名称、编号或图表定位"></label><button class="primary" @click="fill(null)" v-tip="'手工新建一条脚本型视图，登记图表编号与出处；取数状态在结果页用「保存为成果视图」补齐'">新建视图</button></div>
<div class="table-wrap" v-if="shown.length"><table class="results-view"><thead><tr><th>图表定位</th><th>视图</th><th>取数状态</th><th>出处与引用</th><th>更新时间</th><th>操作</th></tr></thead><tbody>
<tr v-for="view in shown" :key="view.view_id" :class="{on:view.view_id===props.activeId}"><td><b>{{view.draft_ref||'未对应图表'}}</b></td><td><b>{{view.title}}</b><small>{{view.view_id}}</small><span class="tag" :class="view.source_kind==='board'?'green':''">{{view.source_kind==='board'?'看板视图':'脚本视图'}}</span></td><td><span class="muted">{{view.query?.scope==='multi'?'跨计划总表':(MODES[view.query?.mode]||view.query?.mode||'未登记取数状态')}}</span><small v-if="view.run_ids.length">{{view.run_ids.length}} 条运行</small></td><td><p class="muted" v-if="!pathItems(view).length&&!view.run_ids.length">尚未登记出处</p><span class="view-path" v-for="item in pathItems(view)" :key="item.path"><a class="link" :href="'/files/'+item.path" target="_blank" rel="noopener" v-tip="'打开工作区内的'+item.label">{{item.label}} {{item.path}}</a><button class="text-btn" v-if="IMAGE.test(item.path)" v-tip="'在页内查看这张图件'" @click="preview=item">预览</button></span><p class="error" v-if="view.missing_runs?.length">{{view.missing_runs.length}} 条引用运行已不在任务库：{{view.missing_runs.slice(0,3).join('、')}}</p><p class="warn" v-if="view.changed_runs?.length">{{view.changed_runs.length}} 条引用运行已变化：{{view.changed_runs.slice(0,2).map(item=>item.run_id+' '+item.reason).join('；')}}</p><p class="muted" v-if="view.note">{{view.note}}</p></td><td class="nowrap">{{dateTime(view.updated_at)}}</td><td class="nowrap"><button class="text-btn" v-if="canOpen(view)" v-tip="'按保存时的取数状态回到结果页'" @click="emit('open',view)">打开</button><button class="text-btn" v-tip="'修改标题、图表定位、备注与出处路径'" @click="fill(view)"><Pencil/>编辑</button><button class="text-btn" v-tip="'复制标题与出处，另存一条新视图'" @click="fill(view,true)">存为副本</button><button class="text-btn" v-tip="'删除这条视图；任务、运行和导出产物不受影响'" @click="startDelete(view)"><Trash2/></button></td></tr>
</tbody></table></div><p v-else class="empty-inline">{{props.views.length?'没有匹配的视图':'还没有成果视图。在自选运行等页签调好取数状态后点「保存为成果视图」。'}}</p>
<Modal v-if="mode==='edit'" :title="editing?'编辑成果视图':'新建成果视图'" @close="reset"><form @submit.prevent="submit()"><div class="fields"><label>视图编号<input v-model.trim="form.view_id" :disabled="!!editing" required></label><label>来源类型<select v-model="form.source_kind"><option value="board">看板视图</option><option value="script">脚本视图</option></select></label><label class="span">标题<input v-model.trim="form.title" required></label><label class="span">图表定位<input v-model.trim="form.draft_ref" placeholder="如 5.3 节图 3；留空表示尚未对应图表"></label><label class="span">生成脚本<input v-model.trim="form.script" placeholder="工作区相对路径，如 latex/figures/fig3/plot_fig3.py"></label><label class="span">证据原件<input v-model.trim="form.evidence" placeholder="工作区相对路径，如 docs/experiments/evidence/.../analysis.json"></label><label class="span">预览图<input v-model.trim="form.preview" placeholder="工作区相对路径，如 latex/figures/fig3/fig3_sd_ablation.png"></label><label class="span">备注<textarea v-model="form.note" rows="3"></textarea></label></div><p class="muted">取数状态只在结果页保存：调好筛选后点「保存为成果视图」；已有视图在那里点同一按钮即为更新。</p><div class="actions"><button class="primary" :disabled="busy"><Save/>{{editing?'保存修改':'新建视图'}}</button></div></form></Modal>
<Modal v-if="mode==='delete'" title="删除成果视图" @close="reset"><h3>删除「{{editing?.title}}」？</h3><p>只删除这条视图定义，任务、运行、导出产物与论文图件都保留。</p><div class="actions"><button @click="reset">取消</button><button class="delete" :disabled="busy" @click="submit(true)"><Trash2/>确认删除</button></div></Modal>
<Modal v-if="preview" :title="preview.label+' · '+preview.path" @close="preview=null"><img class="view-preview" :src="'/files/'+preview.path" :alt="preview.label"><p class="muted"><a :href="'/files/'+preview.path" target="_blank" rel="noopener">在新窗口打开</a></p></Modal></template>
<style scoped>.view-path{display:block}.view-preview{display:block;max-width:100%;max-height:75vh;margin:0 auto}</style>
