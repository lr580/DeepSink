import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import {marked} from 'marked'
import {renderMarkdown} from '../src/markdown.js'
import {helpHref,splitSections,statusSection} from '../src/outline.js'

test('Mermaid 源码保持转义，不能通过代码块注入 HTML', () => {
  const html = renderMarkdown('~~~mermaid\nflowchart TB\n A["<img src=x onerror=alert(1)>"]\n~~~')
  assert.match(html, /class="mermaid-diagram"/)
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/)
  assert.doesNotMatch(html, /<img /)
  assert.match(html, /<summary>查看图示源码<\/summary>/)
})

test('普通代码块和资料链接沿用原有处理', () => {
  const html = renderMarkdown('~~~python\nprint("<hello>")\n~~~\n\n[协议](strict_v3_ablation_protocol.md)', 'docs')
  assert.match(html, /class="language-python"/)
  assert.doesNotMatch(html, /mermaid-diagram/)
  assert.match(html, /\/#doc\/docs\/strict_v3_ablation_protocol.md/)
})

test('帮助文档的业务关系、派发、ER 图和两张运行图均进入图示渲染入口', async () => {
  const source = await readFile(new URL('../../docs/board_help.md', import.meta.url), 'utf8')
  const diagrams = marked.lexer(source).filter(token => token.type === 'code' && token.lang === 'mermaid')
  assert.equal(diagrams.length, 5)
  assert.ok(diagrams.some(token => token.text.startsWith('erDiagram')))
  assert.ok(diagrams.some(token => token.text.startsWith('flowchart')))
  const html = renderMarkdown(source, 'docs')
  assert.equal([...html.matchAll(/class="mermaid-diagram"/g)].length, diagrams.length)
  assert.match(html, /queued_after/)
  assert.match(html, /resumed_from/)
})

test('帮助目录、状态标签和正文使用可重开的章节链接，看板入口保留筛选参数', async () => {
  const source = await readFile(new URL('../../docs/board_help.md', import.meta.url), 'utf8')
  const sections = splitSections(source, 'docs', helpHref)
  const ids = new Set(sections.map(section=>section.id))
  assert.equal(ids.size, sections.length)
  for(const section of sections){
    assert.equal(section.href, helpHref(section.id))
    for(const [,anchor] of section.html.matchAll(/href="#help\?anchor=([^"]+)"/g)) assert.ok(ids.has(decodeURIComponent(anchor)),anchor)
  }
  for(const status of ['active','closed','defined','queued','queued_after','cache_preparing','cache_ready','waiting_for_gpu','training_started','completed','paused','failed','blocked_cache','blocked_stage','preflight_revised','unknown','observed','metrics_available','audit_passed','output_ambiguous']){
    const heading=statusSection(status)
    assert.notEqual(heading,'状态流转')
    assert.ok(ids.has(heading),status)
  }
  assert.equal(statusSection('paused'),'暂停、失败与接续')
  assert.equal(sections.find(s=>s.id===statusSection('paused')).level,4)
  // 帮助页标注的显示名必须与 STATUS_LABELS 一致，旧显示名不再出现。
  assert.match(source,/`audit_passed`（已完成）/)
  assert.match(source,/`preflight_revised`（方案已改未训练）/)
  assert.doesNotMatch(source,/（审计通过）|（预检已修订）/)
  const html=sections.map(s=>s.html).join('')
  assert.match(html,/href="#help\?anchor=/)
  assert.match(html,/href="\/#results\?mode=plan&amp;plan=gla-reliability&amp;horizon=-1"/)
  assert.match(html,/href="\/#tasks\?q=gba_v3_seed_44"/)
})

test('资料页保留原有锚点，代码围栏内的标题不拆分', () => {
  const doc='## 说明\n[返回](#说明)\n~~~md\n### 示例\n~~~\n#### 细节'
  const sections=splitSections(doc,'docs')
  assert.equal(sections.length,1)
  assert.match(sections[0].html,/href="#说明"/)
  assert.deepEqual(splitSections(doc,'docs',helpHref).map(s=>s.id),['说明','细节'])
})
