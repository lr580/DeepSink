import {computed,onUnmounted,ref,watch} from 'vue'
import {resizeColumn} from './columnResize'

// 表格列宽拖拽的共用实现：默认仍由内容决定列宽，第一次拖表头右缘的拖拽条时把当时的渲染宽度锁成固定布局，此后只改被拖的那一列。
// columns 返回表格列数，sources 返回决定数据来源的取值；两者任一变化都放弃锁定回到按内容自适应，避免旧宽度套到结构或内容不同的表上。
export function useColumnResize({columns,sources}={}){
  const colWidths=ref(null),resizing=ref(-1)
  // 锁定后表头与数值单元格共用同一份列宽，右对齐边线随拖动一起移动；总宽取各列之和，表格不再随容器拉伸。
  const style=computed(()=>colWidths.value?{width:colWidths.value.reduce((sum,width)=>sum+width,0)+'px',tableLayout:'fixed'}:null)
  function startResize(event){
    if(event.button!==0||resizing.value>=0)return
    const grip=event.target.closest?.('.col-grip'),cell=grip?.closest('th'),table=cell?.closest('table')
    if(!table?.rows.length)return
    event.preventDefault()
    const widths=[...table.rows[0].cells].map(th=>Math.round(th.getBoundingClientRect().width))
    const index=cell.cellIndex,start=widths[index],origin=event.clientX
    colWidths.value=widths
    resizing.value=index
    document.body.classList.add('col-resizing')
    const move=moveEvent=>{colWidths.value=resizeColumn(widths,index,start+moveEvent.clientX-origin)}
    const stop=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',stop);window.removeEventListener('pointercancel',stop);document.body.classList.remove('col-resizing');resizing.value=-1}
    window.addEventListener('pointermove',move)
    window.addEventListener('pointerup',stop)
    window.addEventListener('pointercancel',stop)
  }
  // 拖动中先按住这次锁定的宽度，松手后再由下一次结构或数据来源变化决定是否重排。
  watch(()=>[columns?columns():0,...(sources?sources():[])],()=>{if(resizing.value<0)colWidths.value=null})
  onUnmounted(()=>document.body.classList.remove('col-resizing'))
  return {colWidths,resizing,style,startResize}
}
