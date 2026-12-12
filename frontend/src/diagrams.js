// 只有正文含图示时才加载 Mermaid；串行绘图避免多个章节并发修改临时 SVG。
let engine, sequence = 0, pending = Promise.resolve()

async function draw(figure) {
  if (!figure.isConnected) return
  const canvas = figure.querySelector('.mermaid-canvas')
  try {
    engine ||= import('mermaid').then(({default:mermaid}) => {
      mermaid.initialize({startOnLoad:false, securityLevel:'strict', suppressErrorRendering:true, theme:'neutral', fontFamily:'"Microsoft YaHei", "Segoe UI", sans-serif', flowchart:{htmlLabels:false, useMaxWidth:false}, er:{useMaxWidth:false}, state:{useMaxWidth:false}})
      return mermaid
    })
    const mermaid = await engine
    if (!figure.isConnected) return
    const {svg} = await mermaid.render('board-diagram-' + ++sequence, figure.querySelector('pre code').textContent)
    if (!figure.isConnected) return
    canvas.innerHTML = svg
    figure.dataset.diagramState = 'ready'
  } catch (error) {
    if (!figure.isConnected) return
    figure.dataset.diagramError = error instanceof Error ? error.message : String(error)
    console.warn('Mermaid 图示绘制失败：', error)
    canvas.textContent = '图示暂时无法绘制，可展开下方源码查看。'
    canvas.classList.add('error')
    canvas.setAttribute('role', 'status')
    figure.querySelector('details').open = true
    figure.dataset.diagramState = 'error'
  }
}

function renderDiagrams(element) {
  for (const figure of element.querySelectorAll('.mermaid-diagram')) {
    if (figure.dataset.diagramState) continue
    figure.dataset.diagramState = 'pending'
    pending = pending.then(() => draw(figure))
  }
}

// 挂载与更新都检查新增图示，覆盖异步读取文档、切换原文和切换计划的场景。
export const mermaidDiagrams = {mounted:renderDiagrams, updated:renderDiagrams}

// 等待已挂载的图示占好位置，再定位其下方的章节。
export function diagramsReady() {
  return pending
}
