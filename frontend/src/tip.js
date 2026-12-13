// 统一悬停/键盘聚焦提示：固定定位气泡，避免被表格滚动容器裁剪，也不需要原生 title 的等待。
let layer = null
let watching = false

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
  if (layer) layer.classList.remove('on')
}

function place(el, text) {
  if (!text) return
  const node = ensureLayer()
  // 弹窗用 showModal 进入顶层，挂在 body 的气泡会被挡在后面，因此提示层跟随打开的 dialog。
  const host = el.closest('dialog[open]') || document.body
  if (node.parentElement !== host) host.appendChild(node)
  node.textContent = text
  node.classList.add('on')
  node.style.left = '0px'
  node.style.top = '0px'
  const box = node.getBoundingClientRect()
  const rect = el.getBoundingClientRect()
  const left = Math.max(9, Math.min(rect.left + rect.width / 2 - box.width / 2, window.innerWidth - box.width - 9))
  const above = rect.top - box.height - 8
  node.style.left = Math.round(left) + 'px'
  node.style.top = Math.round(above > 9 ? above : rect.bottom + 8) + 'px'
}

function listen(el) {
  if (el.__tipBound) return
  el.__tipBound = true
  const show = () => place(el, el.__tipText)
  el.addEventListener('pointerenter', show)
  el.addEventListener('focusin', show)
  el.addEventListener('pointerleave', hide)
  el.addEventListener('focusout', hide)
  el.addEventListener('click', hide)
  if (!watching) {
    watching = true
    window.addEventListener('scroll', hide, true)
  }
}

export const tip = {
  mounted(el, binding) {
    el.__tipText = binding.value
    listen(el)
  },
  updated(el, binding) {
    el.__tipText = binding.value
  },
  unmounted() {
    hide()
  },
}

// v-html 渲染出的链接带 data-tip，用事件委托挂到同一个气泡上。
function delegated(event) {
  const el = event.target.closest?.('[data-tip]')
  if (!el) return
  if (event.type === 'click') return hide()
  if (event.type === 'pointerout' || event.type === 'focusout') {
    if (!el.contains(event.relatedTarget)) hide()
    return
  }
  place(el, el.dataset.tip)
}

for (const type of ['pointerover', 'pointerout', 'focusin', 'focusout', 'click']) document.addEventListener(type, delegated, true)
