// Markdown 章节切分与锚点工具，帮助页与资料查看页共用同一套目录与跳转规则。
import {renderMarkdown} from './markdown.js'

export function slug(text) {
  return String(text || '').replace(/\s+/g, '')
}

export function helpHref(title) {
  return '#help?anchor=' + encodeURIComponent(slug(title))
}

// 状态标签和目录共用章节地址，历史的「状态流转」链接仍可打开。
export function statusSection(status) {
  if (['active','closed'].includes(status)) return '计划（plans）'
  if (status === 'defined') return '任务（tasks）'
  if (['queued','queued_after','cache_preparing','cache_ready','waiting_for_gpu','training_started','completed'].includes(status)) return '执行主线'
  if (['paused','failed'].includes(status)) return '暂停、失败与接续'
  if (['blocked_cache','blocked_stage','preflight_revised'].includes(status)) return '预检与依赖阻塞'
  if (['metrics_available','audit_passed','output_ambiguous','observed','unknown'].includes(status)) return '结果与证据如何决定运行状态'
  return '状态流转'
}

// 帮助页展开到第四级；资料查看页保留原有两级目录。代码块中的井号不是标题。
export function splitSections(source, base, sectionHref) {
  const blocks = []
  let current = { level: 0, text: '', lines: [] }
  let fence = ''
  for (const line of String(source || '').split(/\r?\n/)) {
    const marker = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line)
    if (marker && !fence) fence = marker[1]
    else if (marker && marker[1].startsWith(fence) && !marker[2].trim()) fence = ''
    const hit = !fence && /^(#{2,4})\s+(.*)$/.exec(line)
    if (hit && (sectionHref || hit[1].length <= 3)) {
      blocks.push(current)
      current = { level: hit[1].length, text: hit[2].trim(), lines: [] }
    } else current.lines.push(line)
  }
  blocks.push(current)
  const used = {}
  return blocks
    .filter(block => block.text || block.lines.join('').trim())
    .map(block => {
      const key = block.text ? slug(block.text) : 'top'
      used[key] = (used[key] || 0) + 1
      const id = used[key] > 1 ? key + '-' + used[key] : key
      return {id, href:sectionHref?.(id), level:block.level, text:block.text, html:renderMarkdown(block.lines.join('\n'), base, sectionHref)}
    })
}

export function scrollToId(id, behavior = 'smooth') {
  const element = document.getElementById(id)
  if (!element) return false
  element.scrollIntoView({behavior, block:'start'})
  return true
}

// 正文里的 #章节 链接走页内滚动，避免被哈希路由当成页面切换。
export function headingClick(event) {
  const link = event.target.closest('a')
  if (!link) return
  const href = link.getAttribute('href') || ''
  if (!href.startsWith('#')) return
  event.preventDefault()
  const id = decodeURIComponent(href.slice(1))
  if (!scrollToId(id)) scrollToId(slug(id))
}
