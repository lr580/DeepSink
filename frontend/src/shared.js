const hint = '请确认本机看板后端仍在运行：python -m scripts.board.frontend'
export async function api(path, data) {
  const options = data === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)}
  let response
  try { response = await fetch('/api/' + path, options) } catch (e) { throw Error('接口 /api/' + path + ' 无法连接：' + hint) }
  const raw = await response.text().catch(() => '')
  let result = null
  if (raw.trim()) { try { result = JSON.parse(raw) } catch (e) { result = null } }
  if (!response.ok) { const cause = result?.error || (raw.trim() ? raw.trim().slice(0, 200) : '响应为空，可能是本地服务未启动或代理转发失败'); throw Error('接口 /api/' + path + ' 请求失败（HTTP ' + response.status + '）：' + cause) }
  if (result === null) throw Error('接口 /api/' + path + ' 返回了空响应或非 JSON 内容（HTTP ' + response.status + '）：' + hint)
  return result
}

export const hosts = {new:'新服务器', old:'旧服务器'}
let statusLabels = {}
export const setStatusLabels = value => { statusLabels = value || {} }
export const statusName = s => s ? (statusLabels[s] || s) : '未知'
// 状态下拉按显示文案合并：completed 与 audit_passed 都显示「已完成」，同一文案只留一个选项，选中后组内任一状态都算命中。
export const statusOptions = values => [...new Set(values.filter(Boolean).map(statusName))].sort((a,b)=>a.localeCompare(b,'zh',{numeric:true}))
export const statusMatch = (value,label) => !label || (!!value && statusName(value) === label)
// 蓝色仅由现场确认的进程使用，入库状态本身不能证明进程仍在运行。
export const statusTone = s => ['active','completed','audit_passed','metrics_available'].includes(s) ? 'green' : ['failed','output_ambiguous','paused'].includes(s) ? 'amber' : ''
export const dateTime = s => s ? new Date(s).toLocaleString('zh-CN', {hour12:false}) : '—'
// 运行开始时间统一按北京时间展示；没有时区标记的原样显示并标注时区未知，不做平移。
export function runStart(s) {
  if (!s) return ''
  if (!/(?:Z|[+-]\d{2}:?\d{2})$/.test(s)) return s + '（时区未知）'
  return new Date(s).toLocaleString('zh-CN', {hour12:false,timeZone:'Asia/Shanghai'})
}
// 表格时间列统一 mm/dd hh:mm:ss：带时区的时间换算成北京时间，缺时区标记的按原值截断（悬停里另行标注），避免把 UTC 当本地时间。
const clockFormat = new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'})
export function clockTime(s) {
  if (!s) return ''
  const text = String(s), parsed = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/.exec(text)
  if (!parsed) return ''
  if (!/(?:Z|[+-]\d{2}:?\d{2})$/.test(text)) return parsed[2] + '/' + parsed[3] + ' ' + parsed[4] + ':' + parsed[5] + ':' + (parsed[6] || '00')
  const date = new Date(text)
  if (Number.isNaN(date.getTime())) return ''
  const parts = Object.fromEntries(clockFormat.formatToParts(date).map(part => [part.type,part.value]))
  return parts.month + '/' + parts.day + ' ' + parts.hour + ':' + parts.minute + ':' + parts.second
}
// 排序与耗时都按时间戳比较；无法解析时返回 null，让该行沉底。
export const timeValue = s => { const stamp = Date.parse(s || ''); return Number.isFinite(stamp) ? stamp : null }
// 结束时间优先取运行日志登记的真实收尾时刻（审计完成时间或已停下阶段的状态更新时间），日志里没有时退回看板最近记录时间；仅限已经停下的状态。
const stoppedStatuses = ['completed','failed','paused','metrics_available','audit_passed','blocked_cache','blocked_stage']
export const runEnd = run => stoppedStatuses.includes(run?.status) ? run.finished_at || run.audit_meta?.finished_at || run.updated_at || '' : ''
// 耗时按开始到结束的差值展示：超过一天写「x 天 x 时」，不足一天写「x 时 x 分」，更短时保留分秒；任一端缺失就不写。
export function durationText(start, end) {
  const from = timeValue(start), to = timeValue(end)
  if (from == null || to == null || to < from) return ''
  const total = Math.round((to - from) / 1000), days = Math.floor(total / 86400), hours = Math.floor(total % 86400 / 3600), minutes = Math.floor(total % 3600 / 60)
  if (days) return days + ' 天 ' + hours + ' 时'
  if (hours) return hours + ' 时 ' + minutes + ' 分'
  if (minutes) return minutes + ' 分 ' + total % 60 + ' 秒'
  return total % 60 + ' 秒'
}
// 开始日期优先采用人工核实记录；缺失时区分排队任务、已有执行记录和历史记录。
export function planStart(plan, tasks = [], full = false) {
  if (plan.started_at) return {text:full ? plan.started_at : plan.started_at.slice(0,10),hint:'计划实际开始时间 '+plan.started_at}
  const historical = {text:'历史时间不详',hint:'已有关联运行或收尾记录，现有材料缺少可确认的计划首次执行时间'}
  if (plan.status === 'closed') return historical
  const identities = new Set(plan.task_ids || [])
  const linked = tasks.filter(task => identities.has(task.task_id))
  const executing = linked.some(task => ['cache_preparing','cache_ready','waiting_for_gpu','training_started'].includes((task.runs || []).at(-1)?.status))
  if (executing) return {text:'已启动，时间待补',hint:'关联任务已有执行记录，计划实际开始时间尚待核实补录'}
  if (linked.some(task => task.queue_position != null || task.queue_order != null || ['queued','queued_after'].includes((task.runs || []).at(-1)?.status))) return {text:'等待任务启动',hint:'有新任务正在等待执行，复用的历史基准不能确定本计划的开始时间'}
  if (linked.some(task => task.runs?.length)) return historical
  if (linked.length === identities.size) return {text:'尚未启动',hint:'计划尚无关联运行记录'}
  return {text:'开始时间待补',hint:'当前任务资料不完整，计划开始时间尚待核实补录'}
}
// 计划列表按开始时间排序时复用 planStart 的口径：日期统一成 YYYY-MM-DD 再比较，无法确认日期的返回空串，由调用方统一沉底。
export function planStartDate(plan, tasks = []) {
  const matched = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/.exec(planStart(plan, tasks).text.trim())
  return matched ? matched[1] + '-' + matched[2].padStart(2, '0') + '-' + matched[3].padStart(2, '0') : ''
}
export const num = n => typeof n === 'number' ? n.toLocaleString('en-US',{maximumFractionDigits:4}) : '—'
// 运行编号统一显示短号：去掉 run- 前缀后取前 8 位，完整编号放进 title 或跳转入口，避免一处全号一处短号。
export const shortId = value => value ? String(value).replace(/^run-/, '').slice(0, 8) : ''
export const latest = t => t.runs.at(-1) || {}
export const cacheProgressText = p => p ? p.completed + ' / ' + p.total : ''
// 轮次列第二行：当前建库划分与剩余时间，按日志原有的 mm:ss / 时:分:秒 换算成「x 时 x 分」；缺剩余时间时留空。
export const cacheStageText = p => {
  const modes = {train:'训练集',valid:'验证集',test:'测试集'}
  if (!p || !p.remaining) return ''
  const parts = String(p.remaining).split(':').map(Number)
  if (parts.some(n => !Number.isFinite(n))) return ''
  const hours = parts.length === 3 ? parts[0] : 0
  const minutes = parts.length === 3 ? parts[1] : parts[0]
  return (modes[p.mode] || '') + '还剩 ' + (hours > 0 ? hours + ' 时 ' + minutes + ' 分' : minutes + ' 分')
}
export const matches = (term, ...values) => values.some(v => String(v ?? '').toLowerCase().includes(term.trim().toLowerCase()))
export const isWaiting = run => ['queued','queued_after','cache_ready','waiting_for_gpu'].includes(run.status)

// 同一任务同时留有执行记录和手工位置时只计一次；已执行的任务优先计入执行中。
export function queueSummary(active, manualIds) {
  const key = row => row.task_id || row.key
  const running = new Set(active.filter(row => !isWaiting(row)).map(key))
  const waiting = new Set([...active.filter(isWaiting).map(key), ...manualIds].filter(id => !running.has(id)))
  return {running:running.size, waiting:waiting.size, total:new Set([...running, ...waiting]).size}
}

function fallbackCopy(text) {
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.top = '-1000px'
  document.body.appendChild(area)
  area.focus()
  area.select()
  const done = document.execCommand('copy')
  area.remove()
  if (!done) throw Error('复制失败')
}

export async function copyText(text) {
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else fallbackCopy(text)
  } catch (e) {
    fallbackCopy(text)
  }
}

export function activeTasks(board, live) {
  const phases = new Set(['queued','queued_after','cache_preparing','cache_ready','waiting_for_gpu','training_started'])
  const running = new Set(['training_started','cache_preparing'])
  const tasks = new Map(board.tasks.map(t => [t.task_id, t]))
  const rows = new Map()
  for (const task of board.tasks) {
    const run = latest(task)
    if (!phases.has(run.status)) continue
    const sampled_at = board.servers.find(s => s.server_id === run.server_id)?.last_scan_finished_at
    const key = run.server_id + ':' + task.task_id
    rows.set(key, {...run, key, task_id:task.task_id, name:task.name, sampled_at, recorded_at:sampled_at, pids:[], gpus:[], confirmed:false, stale:false})
  }
  for (const [host, sample] of Object.entries(live)) {
    const scanned = board.servers.find(s => s.server_id === host)?.last_scan_finished_at
    const linked = new Set()
    for (const proc of sample.processes || []) {
      if (!proc.training) continue
      const task = tasks.get(proc.task_id)
      const run = task?.runs.find(r => r.run_id === proc.run_id) || {}
      if (sample.error && task && Date.parse(scanned) >= Date.parse(sample.sampled_at)) continue
      const key = host + ':' + (proc.task_id || proc.pid)
      const row = rows.get(key) || {...run, key, task_id:proc.task_id, run_id:proc.run_id, name:proc.name || proc.config || proc.proc || proc.entry, server_id:host, recorded_at:scanned, pids:[], gpus:[]}
      row.started_at = proc.started_at || row.started_at || ''
      // 进程的日志路径直接来自现场采样，库内旧运行没有记录时也能展示。
      row.log_path = proc.log_path || row.log_path || ''
      // 归属无法唯一确定时只保留进程事实，不继承任何运行状态与轮次。
      row.status = proc.ambiguous ? 'output_ambiguous' : proc.phase || 'training_started'
      row.cache_progress = !proc.ambiguous && row.status === 'cache_preparing' ? proc.cache_progress : null
      if (!proc.ambiguous && Number.isInteger(proc.epoch)) {
        row.epoch = proc.epoch
        row.epoch_budget = proc.epoch_budget ?? row.epoch_budget
        row.epoch_seconds = proc.epoch_seconds ?? null
        row.epoch_finished_at = proc.epoch_finished_at ?? null
        row.recorded_at = sample.sampled_at
      }
      row.ambiguous = proc.ambiguous || ''
      row.pids.push(proc.pid)
      row.gpus = [...new Set([...row.gpus, ...(proc.gpus || [])])].sort((a,b) => a-b)
      row.sampled_at = sample.sampled_at
      row.confirmed = !sample.error && !proc.ambiguous
      row.stale = !!sample.error
      rows.set(key, row)
      linked.add(key)
    }
    // 采样成功（或沿用上次成功样本）时，该服已无对应进程的训练行不再算作活跃。
    if (!sample.error || sample.sampled_at) {
      for (const [key, row] of rows) if (row.server_id === host && running.has(row.status) && !linked.has(key)) rows.delete(key)
    }
    if (sample.error) for (const row of rows.values()) if (row.server_id === host) { row.stale = true; row.confirmed = false }
  }
  return [...rows.values()]
}
