// 统一悬停/键盘聚焦提示：全页只用一个固定定位气泡，按锚点所在层级挂到 body 或已打开的对话框；显示期间逐帧跟随锚点，滚出可视区就收起。
let layer = null
let active = null
let ticking = false
let placedAt = ''
const MARGIN = 9, GAP = 8

function ensureLayer() {
  if (!layer) {
    layer = document.createElement('div')
    layer.className = 'tip-layer'
    layer.setAttribute('role', 'tooltip')
    document.body.appendChild(layer)
  }
  return layer
}

function hide() {
  active = null
  if (layer) layer.classList.remove('on')
}

// 事件目标向上找最近的提示来源：v-tip 由指令写入 __tipText，v-html 渲染的链接用 data-tip，因此弹窗里后挂载、后插入的内容不用再单独绑定。
function ownerOf(node) {
  for (let el = node?.nodeType === 1 ? node : node?.parentElement; el; el = el.parentElement) {
    if (el.__tipText) return { el, text: el.__tipText }
    if (el.dataset?.tip) return { el, text: el.dataset.tip }
  }
  return null
}

// 锚点被页面滚动、表格横向滚动或弹窗内滚动移到可视区外时，气泡不该留在原位。
function visible(el) {
  const rect = el.getBoundingClientRect()
  if (!rect.width && !rect.height) return false
  if (rect.bottom <= 0 || rect.top >= window.innerHeight || rect.right <= 0 || rect.left >= window.innerWidth) return false
  for (let box = el.parentElement; box && box !== document.body; box = box.parentElement) {
    const style = getComputedStyle(box)
    if (!/auto|scroll|hidden/.test(style.overflow + style.overflowX + style.overflowY)) continue
    const clip = box.getBoundingClientRect()
    if (rect.bottom <= clip.top || rect.top >= clip.bottom || rect.right <= clip.left || rect.left >= clip.right) return false
  }
  return true
}

// 气泡优先放在锚点上方，上方放不下改放下方，最后把横纵坐标压回视口内，保证长提示在窄窗口里也不越界。
export function tipPosition(anchor, box, view, margin = MARGIN, gap = GAP) {
  const left = Math.min(Math.max(anchor.left + anchor.width / 2 - box.width / 2, margin), Math.max(margin, view.width - box.width - margin))
  const above = anchor.top - box.height - gap
  const top = Math.min(Math.max(above >= margin ? above : anchor.bottom + gap, margin), Math.max(margin, view.height - box.height - margin))
  return { left: Math.round(left), top: Math.round(top) }
}

// 提示内容可以是函数：悬停时才按锚点实际溢出和附加证据决定文本，避免对已直接可见的信息重复弹提示。
function resolve(text, el) {
  return (typeof text === 'function' ? text(el) : text) || ''
}

function render() {
  if (!active) return
  const { el } = active
  const text = resolve(active.text, el)
  if (!el.isConnected || !text) return hide()
  const node = ensureLayer()
  // 弹窗用 showModal 进入顶层，挂在 body 的气泡会被遮住，因此气泡跟随锚点所在的对话框。
  const host = el.closest('dialog[open]') || document.body
  if (node.parentElement !== host) host.appendChild(node)
  if (node.textContent !== text) node.textContent = text
  node.classList.add('on')
  node.style.left = '0px'
  node.style.top = '0px'
  const anchor = el.getBoundingClientRect()
  const { left, top } = tipPosition(anchor, node.getBoundingClientRect(), { width: window.innerWidth, height: window.innerHeight })
  node.style.left = left + 'px'
  node.style.top = top + 'px'
  placedAt = anchorKey(anchor)
}

function anchorKey(rect) {
  return [rect.left, rect.top, rect.width, rect.height, window.innerWidth, window.innerHeight].map(value => Math.round(value)).join()
}

// 显示期间逐帧核对锚点位置：滚动、弹窗内滚动、缩放、列宽自适应和数据刷新引起的重排都不会把气泡留在旧位置。
function track() {
  if (!active) { ticking = false; return }
  if (anchorKey(active.el.getBoundingClientRect()) !== placedAt) {
    if (visible(active.el)) render()
    else hide()
  }
  requestAnimationFrame(track)
}

function show(owner) {
  if (!owner?.text) return hide()
  active = owner
  render()
  if (!ticking) { ticking = true; requestAnimationFrame(track) }
}

if (typeof document !== 'undefined') {
  document.addEventListener('pointerover', event => { if (event.pointerType !== 'touch') show(ownerOf(event.target)) }, true)
  document.addEventListener('pointerout', event => { const owner = ownerOf(event.target); if (owner && !owner.el.contains(event.relatedTarget)) hide() }, true)
  document.addEventListener('focusin', event => show(ownerOf(event.target)), true)
  document.addEventListener('focusout', event => { const owner = ownerOf(event.target); if (owner && !owner.el.contains(event.relatedTarget)) hide() }, true)
  document.addEventListener('click', event => { if (ownerOf(event.target)) hide() }, true)
}

export const tip = {
  mounted(el, binding) {
    el.__tipText = binding.value
  },
  updated(el, binding) {
    el.__tipText = binding.value
    if (active?.el === el) { active.text = binding.value; render() }
  },
  unmounted(el) {
    delete el.__tipText
    if (active?.el === el) hide()
  },
}
