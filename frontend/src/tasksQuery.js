// 任务页地址栏状态：筛选、页码、视图与展开项共用一套读写，刷新、分享链接和返回上一页都还原同一视图。
export const FILTER_KEYS=['q','dataset','model','seed','host','status','metric','plan']
export const TASK_VIEWS=['tasks','review']
export const REVIEW_STATUSES=['pending','resolved','all']
// 页面字段与地址栏参数名不同：服务器筛选在地址栏仍叫 server，与结果页和同步回执的链接一致。
const PARAMS={q:'q',dataset:'dataset',model:'model',seed:'seed',host:'server',status:'status',metric:'metric',plan:'plan'}

// 读地址栏：非法页码、未知视图和未知处理状态回落默认值，避免分享链接带回无效条件。
export function readTasksQuery(query,initialPlan=''){
  const source=query||{},state={page:1,view:'tasks',rstatus:'pending',open:''}
  for(const key of FILTER_KEYS)state[key]=source[PARAMS[key]]||''
  if(!state.plan)state.plan=initialPlan||''
  const page=Number(source.page)
  if(Number.isInteger(page)&&page>1)state.page=page
  if(TASK_VIEWS.includes(source.view))state.view=source.view
  if(REVIEW_STATUSES.includes(source.rstatus))state.rstatus=source.rstatus
  if(typeof source.open==='string')state.open=source.open
  return state
}

// 筛选字段与页面状态分开取用：reactive 筛选对象不夹带页码和展开项。
export function filtersOf(state){
  return Object.fromEntries(FILTER_KEYS.map(key=>[key,state[key]||'']))
}

// 写地址栏：默认值不写参数，页面停在第一页、任务视图和待处理来源时保持与进入前同样的链接。
export function tasksParams(state){
  const params=Object.fromEntries(FILTER_KEYS.map(key=>[PARAMS[key],state[key]||'']))
  if(state.page>1)params.page=String(state.page)
  if(state.view==='review'){
    params.view='review'
    if(state.rstatus!=='pending')params.rstatus=state.rstatus
    if(state.open)params.open=state.open
  }
  return params
}
