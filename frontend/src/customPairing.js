// 自选运行的提示口径：值列表默认不判配对；启用基准后把配对结论分成「缺数据」与「口径不同」两类，供一行摘要与折叠明细共用。
export function pairTone(row){
  if(!row||row.baseline||row.paired)return ''
  return row.pair_kind==='unknown'?'unknown':'mismatch'
}

// 窗口列只在本次对比里取值不唯一时出现；未知窗口（null）按破折号参与比较，避免把混机或漏登记掩盖掉。
export function windowVaried(runs){
  return new Set((runs||[]).map(row=>(row.input_len??'—')+'/'+(row.output_len??'—'))).size>1
}

// 待核对分组：缺运行与缺指标属缺数据，元数据不足与口径不同属配对判定；关闭基准时只保留缺数据两类。
export function customNotices({runs=[],missing=[],scopes=[],scopeLabel=scope=>scope,showPairing=true}={}){
  const groups=[]
  if(missing.length)groups.push({key:'missing',label:'运行不在任务库',short:'缺少运行',tone:'unknown',items:missing.map(item=>({run_id:item.run_id,text:item.reason||'运行不在任务库'}))})
  const gaps=[]
  runs.forEach(row=>(scopes||[]).forEach(scope=>{const reason=row.reasons?.[scope];if(reason)gaps.push({run_id:row.run_id,task_id:row.task_id,text:(row.baseline?'基准缺 ':'')+scopeLabel(scope)+'：'+reason})}))
  if(gaps.length)groups.push({key:'gaps',label:'缺指标',short:'缺指标',tone:'unknown',items:gaps})
  if(showPairing){
    const unknown=[],mismatch=[],fields={}
    runs.forEach(row=>{const tone=pairTone(row);if(!tone)return;const item={run_id:row.run_id,task_id:row.task_id,text:row.pair_reason};if(tone==='unknown')unknown.push(item);else{mismatch.push(item);const label=row.pair_label||'其它';fields[label]=(fields[label]||0)+1}})
    if(unknown.length)groups.push({key:'unknown',label:'元数据不足，无法确认配对',short:'元数据不足',tone:'unknown',items:unknown})
    if(mismatch.length)groups.push({key:'mismatch',label:'口径不同，不能直接作差',short:'口径不同',tone:'mismatch',detail:Object.entries(fields).map(([label,count])=>label+' '+count).join('、'),items:mismatch})
  }
  return groups
}

// 摘要行：先说各组的条数，口径不同再带上判据分布，明细折叠后逐条列出。
export function noticeLine(groups){
  return (groups||[]).map(group=>group.short+' '+group.items.length+(group.detail?'（'+group.detail+'）':'')).join('；')
}
