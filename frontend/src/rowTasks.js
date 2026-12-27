// 从指标矩阵行的来源运行里去重出可打开的任务；文献基准行没有本机任务。
export function rowTaskLinks(row) {
  if (!row || row.origin === 'baseline') return []
  const found = new Map()
  Object.values(row.sources || {}).flat().forEach(s => {
    if (!s.task_id || found.has(s.task_id)) return
    found.set(s.task_id, {task_id:s.task_id, run_id:s.run_id||'', dataset:s.dataset||'', condition:s.condition||s.name||'', seed:s.seed??null})
  })
  return [...found.values()]
}
