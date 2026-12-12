import {Renderer,marked} from 'marked'

// 计划正文按 Markdown 渲染：原文由研究者维护，这里把原始 HTML 转成文本，并把相对链接改写到看板的只读文件路由，避免 v-html 注入脚本或链接 404。
const scheme = /^[a-z][a-z0-9+.-]*:/i, external = /^(https?:|mailto:)/i, entities = {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => entities[char])
}

// 正文里的资料链接改指向应用内文档查看页（#doc/<仓库内路径>），图片仍直接用 /files/ 原文件。
export function resolveDoc(href, base = '.') {
  if (/^\/#(?:overview|servers|plans|queue|tasks|results|help)(?:\?|$)/.test(href)) return href
  const target = resolveLink(href, base)
  if (!target || !target.startsWith('/files/')) return target
  return '/#doc/' + target.slice('/files/'.length)
}

// 相对链接以 link_base 为基准归一化：外部链接原样保留，片段链接原样保留，越出仓库根目录或不支持的协议返回 null，调用方改为纯文本。
export function resolveLink(href, base = '.') {
  const target = String(href ?? '').trim()
  if (!target) return null
  if (external.test(target)) return target
  if (scheme.test(target) || target.startsWith('//')) return null
  if (target.startsWith('#')) return target
  const cut = target.search(/[?#]/), path = cut < 0 ? target : target.slice(0, cut), suffix = cut < 0 ? '' : target.slice(cut)
  const segments = path.startsWith('/') ? [] : String(base || '.').split('/').filter(part => part && part !== '.')
  for (const part of path.split('/')) {
    if (!part || part === '.') continue
    if (part === '..') {
      if (!segments.length) return null
      segments.pop()
      continue
    }
    segments.push(part)
  }
  if (!segments.length) return null
  return '/files/' + segments.map(encodeURIComponent).join('/') + suffix
}

class BoardRenderer extends Renderer {
  constructor(base, sectionHref) {
    super()
    this.base = base
    this.sectionHref = sectionHref
  }

  // 原始 HTML 一律按文本显示，杜绝 v-html 执行正文里的标签。
  html({text}) {
    return escapeHtml(text)
  }

  link({href, title, tokens}) {
    const label = this.parser.parseInline(tokens), target = resolveDoc(href, this.base)
    if (!target) return label
    const section = target.startsWith('#')
    const page = target.startsWith('/#') && !target.startsWith('/#doc/')
    const url = section && this.sectionHref ? this.sectionHref(target.slice(1)) : target
    const name = title ? ' title="' + escapeHtml(title) + '"' : '', blank = section || page ? '' : ' target="_blank" rel="noopener noreferrer"'
    const hint = section ? '跳到本文对应章节' : page ? '打开看板页面' : external.test(url) ? '在新标签打开外部链接' : '在新标签打开站内资料查看页'
    return '<a href="' + escapeHtml(url) + '"' + name + ' data-tip="' + hint + '"' + blank + '>' + label + '</a>'
  }

  image({href, text, title}) {
    const url = resolveLink(href, this.base)
    if (!url) return escapeHtml(text)
    const name = title ? ' title="' + escapeHtml(title) + '"' : ''
    return '<img src="' + escapeHtml(url) + '" alt="' + escapeHtml(text) + '"' + name + ' loading="lazy">'
  }

  // 图示源码先转义为文本，挂载后由本地 Mermaid 渲染；普通代码块保持原有显示方式。
  code(token) {
    if ((token.lang || '').split(/\s+/)[0].toLowerCase() !== 'mermaid') return super.code(token)
    return '<figure class="mermaid-diagram"><div class="mermaid-canvas" role="img" aria-label="Mermaid 图示">正在绘制图示…</div><details><summary>查看图示源码</summary><pre><code>' + escapeHtml(token.text) + '</code></pre></details></figure>\n'
  }

  // 表格放进可横向滚动的容器，避免撑破弹窗。
  table(token) {
    return '<div class="table-wrap">' + super.table(token) + '</div>'
  }
}

export function renderMarkdown(source, base = '.', sectionHref) {
  return marked.parse(String(source ?? ''), {gfm:true, renderer:new BoardRenderer(base, sectionHref)})
}
