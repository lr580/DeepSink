<script setup>
import {computed,reactive,ref} from 'vue'
import {ArrowLeft,ArrowLeftToLine,ArrowRight,ArrowRightToLine,ArrowUpRight,CopyPlus,FileImage,MoreHorizontal,Pencil,Play,Save,Trash2} from 'lucide-vue-next'
import {api,dateTime} from './shared'
import Modal from './Modal.vue'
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
// 能否回放只看保存的取数口径是否还指向具体运行：自选运行要有运行编号，按计划看要有计划或合并范围，运行记录与总表本身可整页回放；来源类型只决定登记的出处，不再拦下已有口径的图件视图。
const canOpen=view=>{const query=view.query||{};if(query.mode==='custom')return Boolean(String(query.runs||'').trim());if(query.mode==='plan')return Boolean(query.scope==='multi'||query.plan);return query.mode==='runs'||query.mode==='all'||query.mode==='merged'}
function reset(){editing.value=null;copying.value=null;mode.value='list';error.value=''}
function fill(view,copy=false){const provenance=view?.provenance||{};Object.assign(form,{view_id:copy?(view.view_id+'-copy'):(view?.view_id||''),title:copy?(view.title+'（副本）'):(view?.title||''),draft_ref:copy?'':(view?.draft_ref||''),source_kind:view?.source_kind||'board',note:view?.note||'',script:provenance.script||'',evidence:provenance.evidence||'',preview:provenance.preview||''});editing.value=copy?null:view;copying.value=copy?view:null;mode.value='edit';error.value=''}
function startDelete(view){editing.value=view;mode.value='delete';error.value=''}
// 排序按钮按全库顺序判断边界：搜索只筛卡片，不改变后端实际移动的位置。
const pos=view=>props.views.findIndex(v=>v.view_id===view.view_id)
async function move(view,action){busy.value=true;error.value='';try{await api('result-views/move',{view_id:view.view_id,move:action,updated_at:view.updated_at});emit('saved')}catch(e){error.value=e.message}finally{busy.value=false}}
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
<template>
<section class="views-page">
  <div class="views-toolbar"><label class="search views-search"><input v-model="term" placeholder="搜索图表、标题或编号"></label><span>{{shown.length}} 张图表</span><button class="primary views-create" @click="fill(null)" v-tip="'登记论文图表及其复现出处；结果页的取数口径可另行保存'">新建视图</button></div>
  <p class="warn" v-if="props.missingId">地址栏指定的视图 {{props.missingId}} 已不在任务库，可能已删除。</p>
  <p class="error" v-if="error" role="alert">{{error}}</p>
  <div class="views-grid" v-if="shown.length">
    <article v-for="view in shown" :key="view.view_id" class="view-card" :class="{active:view.view_id===props.activeId}">
      <button v-if="view.provenance?.preview&&IMAGE.test(view.provenance.preview)" class="view-cover" :aria-label="'预览 '+view.title" @click="preview={label:'预览图',path:view.provenance.preview}"><img :src="'/files/'+view.provenance.preview" :alt="view.title" loading="lazy"><span class="view-cover-action"><FileImage/>查看图表</span></button>
      <div v-else class="view-cover view-cover-empty"><FileImage/><span>尚无图表预览</span></div>
      <div class="view-card-body">
        <div class="view-card-top"><span class="view-ref">{{view.draft_ref||'未对应图表'}}</span><span class="view-type" :class="view.source_kind==='board'?'board':''">{{view.source_kind==='board'?'结果视图':'图件视图'}}</span></div>
        <h3 class="view-name">{{view.title}}</h3>
        <div class="view-subtitle"><code>{{view.view_id}}</code><span v-if="view.run_ids.length">{{view.run_ids.length}} 条运行</span><span v-else>未登记运行</span><time>{{dateTime(view.updated_at)}}</time></div>
        <p v-if="view.note" class="view-note">{{view.note}}</p>
        <p v-if="view.missing_runs?.length" class="view-alert error">{{view.missing_runs.length}} 条引用运行已不在任务库</p>
        <p v-if="view.changed_runs?.length" class="view-alert warn">{{view.changed_runs.length}} 条运行数据已变化，请核对</p>
        <details class="view-details" v-if="pathItems(view).length"><summary><MoreHorizontal/>出处与复现文件</summary><div class="view-links"><a v-for="item in pathItems(view)" :key="item.path" :href="'/files/'+item.path" target="_blank" rel="noopener" :title="item.path">{{item.label}}<span>{{item.path}}</span><ArrowUpRight/></a></div></details>
        <footer class="view-card-actions"><button v-if="canOpen(view)" class="primary" @click="emit('open',view)"><Play/>打开结果</button><button v-if="!canOpen(view)&&view.provenance?.preview&&IMAGE.test(view.provenance.preview)" class="primary" @click="preview={label:'预览图',path:view.provenance.preview}"><FileImage/>预览图表</button><span class="view-action-spacer"></span><button class="icon order-btn" :aria-label="'移到最前 '+view.title" v-tip="'移到最前'" :disabled="busy||pos(view)<=0" @click="move(view,'first')"><ArrowLeftToLine/></button><button class="icon order-btn" :aria-label="'往前移一位 '+view.title" v-tip="'往前移一位'" :disabled="busy||pos(view)<=0" @click="move(view,'up')"><ArrowLeft/></button><button class="icon order-btn" :aria-label="'往后移一位 '+view.title" v-tip="'往后移一位'" :disabled="busy||pos(view)>=props.views.length-1" @click="move(view,'down')"><ArrowRight/></button><button class="icon order-btn" :aria-label="'移到最后 '+view.title" v-tip="'移到最后'" :disabled="busy||pos(view)>=props.views.length-1" @click="move(view,'last')"><ArrowRightToLine/></button><button class="icon" :aria-label="'编辑 '+view.title" v-tip="'编辑图表标题、定位与复现出处'" @click="fill(view)"><Pencil/></button><button class="icon" :aria-label="'复制 '+view.title" v-tip="'复制并另存为一条新视图'" @click="fill(view,true)"><CopyPlus/></button><button class="icon danger-icon" :aria-label="'删除 '+view.title" v-tip="'删除这条视图定义，不会删除运行或论文图件'" @click="startDelete(view)"><Trash2/></button></footer>
      </div>
    </article>
  </div>
  <div v-else class="views-empty"><FileImage/><h3>{{props.views.length?'没有找到匹配的图表':'还没有成果视图'}}</h3><p>{{props.views.length?'试试图表编号、标题或视图 ID。':'在结果页调整取数状态后保存，或新建一条图件视图。'}}</p><button v-if="!props.views.length" class="primary" @click="fill(null)">新建视图</button></div>
</section>
<Modal v-if="mode==='edit'" :title="editing?'编辑成果视图':'新建成果视图'" @close="reset"><form @submit.prevent="submit()"><div class="fields"><label>视图编号<input v-model.trim="form.view_id" :disabled="!!editing" required></label><label>来源类型<select v-model="form.source_kind"><option value="board">结果视图</option><option value="script">图件视图</option></select></label><label class="span">标题<input v-model.trim="form.title" required></label><label class="span">图表定位<input v-model.trim="form.draft_ref" placeholder="如 5.3 节图 3；留空表示尚未对应图表"></label><label class="span">生成脚本<input v-model.trim="form.script" placeholder="工作区相对路径，如 latex/figures/fig3/plot_fig3.py"></label><label class="span">证据原件<input v-model.trim="form.evidence" placeholder="工作区相对路径，如 docs/experiments/evidence/.../analysis.json"></label><label class="span">预览图<input v-model.trim="form.preview" placeholder="工作区相对路径，如 latex/figures/fig3/fig3_sd_ablation.png"></label><label class="span">备注<textarea v-model="form.note" rows="3"></textarea></label></div><p class="muted">结果页保存的是取数口径，图件视图登记生成脚本、证据与预览图。</p><div class="actions"><button class="primary" :disabled="busy"><Save/>{{editing?'保存修改':'新建视图'}}</button></div></form></Modal>
<Modal v-if="mode==='delete'" title="删除成果视图" @close="reset"><h3>删除「{{editing?.title}}」？</h3><p>只删除这条视图定义，任务、运行、导出产物与论文图件都保留。</p><div class="actions"><button @click="reset">取消</button><button class="delete" :disabled="busy" @click="submit(true)"><Trash2/>确认删除</button></div></Modal>
<Modal v-if="preview" :title="preview.label+' · '+preview.path" @close="preview=null"><img class="view-preview" :src="'/files/'+preview.path" :alt="preview.label"><p class="muted"><a :href="'/files/'+preview.path" target="_blank" rel="noopener">在新窗口打开</a></p></Modal>
</template>
<style scoped>
.views-page{max-width:1560px;margin:0 auto}
.views-toolbar{display:flex;align-items:center;gap:14px;margin-bottom:16px}
.views-toolbar>span{color:#7a8882;font-size:16px;white-space:nowrap}
.views-search{height:44px;max-width:420px;border-color:#e0e8e3}
.views-search input:not([type=checkbox]){height:100%;font-size:17px}
.views-create{flex:none;height:44px;padding:0 18px;font-size:17px}
.views-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;align-items:start}
.view-card{min-width:0;overflow:hidden;background:#fff;border:1px solid #e1e8e4;border-radius:11px;box-shadow:0 2px 8px #203d3510;transition:border-color .16s,box-shadow .16s,transform .16s}
.view-card:hover{transform:translateY(-2px);border-color:#c1d8cb;box-shadow:0 7px 20px #203d3514}
.view-card.active{border-color:#479072;box-shadow:0 0 0 2px #47907226}
.view-cover{position:relative;display:grid;width:100%;height:200px;padding:13px 20px;place-items:center;overflow:hidden;background:#f4f7f5;border:0;border-radius:0;border-bottom:1px solid #edf1ee}
.view-cover:hover{background:#edf3ef}
.view-cover img{width:100%;height:100%;object-fit:contain;mix-blend-mode:multiply}
.view-cover-action{position:absolute;right:12px;bottom:12px;display:flex;align-items:center;gap:6px;padding:8px 12px;border:1px solid #dae5de;border-radius:7px;background:#fffffff0;color:#355f4c;font-size:15px;opacity:0;transform:translateY(3px);transition:opacity .15s,transform .15s}
.view-cover-action svg{width:17px;height:17px}
.view-cover:hover .view-cover-action,.view-cover:focus-visible .view-cover-action{opacity:1;transform:translateY(0)}
.view-cover-empty{display:flex;flex-direction:column;gap:8px;color:#87958e;font-size:16px}
.view-cover-empty>svg{width:27px;height:27px}
.view-card-body{padding:16px 18px 13px}
.view-card-top{display:flex;align-items:center;justify-content:space-between;gap:10px}
.view-ref{color:#426b55;font-size:15px;font-weight:650}
.view-type{flex:none;padding:3px 9px;border-radius:999px;background:#f2f3f3;color:#78827d;font-size:14px}
.view-type.board{background:#eaf4ed;color:#347052}
.view-name{margin:9px 0 6px;font-size:21px;line-height:1.42;font-weight:650;color:#283b34}
.view-subtitle{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;color:#7b8780;font-size:15px}
.view-subtitle code{min-width:0;overflow-wrap:anywhere;color:#829087;font-size:14px}
.view-subtitle time{margin-left:auto;white-space:nowrap}
.view-note{display:-webkit-box;overflow:hidden;margin:12px 0 0;color:#65736b;font-size:15px;line-height:1.65;-webkit-box-orient:vertical;-webkit-line-clamp:2}
.view-alert{margin-top:9px;font-size:15px}
.view-details{margin-top:12px;border-top:1px solid #eef1ee}
.view-details summary{display:flex;align-items:center;gap:6px;padding:10px 0 2px;list-style:none;color:#748179;font-size:15px;cursor:pointer}
.view-details summary::-webkit-details-marker{display:none}
.view-details summary>svg{width:17px;height:17px}
.view-links{display:grid;gap:5px;padding:6px 0 9px}
.view-links>a{display:flex;align-items:center;gap:9px;min-width:0;padding:6px 8px;border-radius:5px;color:#426b55;text-decoration:none;font-size:15px}
.view-links>a:hover{background:#f2f7f3}
.view-links>a>span{min-width:0;overflow:hidden;color:#77847c;text-overflow:ellipsis;white-space:nowrap}
.view-links>a>svg{width:16px;height:16px;flex:none;margin-left:auto}
.view-card-actions{display:flex;flex-wrap:wrap;align-items:center;gap:5px;margin-top:11px;padding-top:11px;border-top:1px solid #eef1ee}
.view-card-actions>button{min-height:38px;padding:7px 11px;border-radius:6px;font-size:15px}
.view-card-actions>button.primary{gap:7px}
.view-card-actions>button>svg{width:16px;height:16px}
.view-card-actions>button.icon{width:36px;height:38px;padding:7px;color:#708078}
.view-card-actions>button.icon.order-btn{width:30px;padding:5px;color:#7b8b83}
.view-card-actions>button.danger-icon:hover{border-color:#edceca;background:#fdf2f0;color:#a45146}
.view-action-spacer{flex:1}
.views-empty{display:grid;justify-items:center;gap:10px;padding:55px 20px;background:#fff;border:1px dashed #dbe5de;border-radius:11px;text-align:center}
.views-empty>svg{width:32px;height:32px;color:#6e9a80}
.views-empty h3{margin:0;color:#34463b;font-size:20px}
.views-empty p{color:#79867d;font-size:16px}
.views-empty button{margin-top:8px;padding:9px 14px;font-size:16px}
.view-preview{display:block;max-width:100%;max-height:75vh;margin:0 auto}
@media(max-width:1000px){.views-grid{grid-template-columns:minmax(0,1fr)}.views-page{max-width:760px}.view-cover{height:230px}}
@media(max-width:600px){.views-toolbar{flex-wrap:wrap;gap:8px 12px}.views-search{flex:1 1 100%;min-width:0}.views-create{height:40px;padding:0 14px;font-size:16px}.view-cover{height:170px}.view-card-body{padding:14px}.view-subtitle{gap:6px 8px}.view-card-actions>button{min-height:36px;padding:6px 9px}.view-card-actions>button.icon{width:33px;height:36px;padding:6px}}
</style>
