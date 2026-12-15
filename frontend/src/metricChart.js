// 结果页画图的取数与几何计算：一张图只画一个指标，横轴是数据集，每个方案一条折线或一组柱子。
export const METRICS = ['MAE', 'MAPE', 'RMSE']
// 颜色、线型、点形状与填充图案各有一组，按系列序号循环分配；系列不超过 8 个时四种提示两两不同，不只靠颜色区分。
const COLORS = ['#227152', '#b4621a', '#2f5f9e', '#8a3b6d', '#4a7d24', '#a03a2c', '#5b4a9e', '#1f7a7a', '#8a6a1f', '#4b6470', '#a1547d', '#3a7a45']
const DASHES = ['', '7 4', '2.5 4', '11 3 2 3', '15 5', '5 3 2 3 2 3', '1 3', '9 3 3 3']
const MARKERS = ['circle', 'square', 'triangle', 'triangle-down', 'diamond', 'cross', 'plus', 'star']
const HATCHES = ['solid', 'slash', 'backslash', 'grid', 'dots', 'horizontal', 'vertical', 'cross']

export function seriesStyle(index) { return { color: COLORS[index % COLORS.length], dash: DASHES[index % DASHES.length], marker: MARKERS[index % MARKERS.length], hatch: HATCHES[index % HATCHES.length] } }

export function datasetNames(columns) { return [...new Set((columns || []).map(column => column[0]))] }

// 行标签按表格顺序拼出所有非空字段，运行编号只用于同名区分；图例因此与矩阵行一一对应。
function seriesName(label) {
  if (!label) return '未命名方案'
  const parts = Object.entries(label).filter(([key, value]) => key !== 'run_id' && value != null && value !== '').map(([key, value]) => key === 'Seed' ? 'seed ' + value : String(value))
  return parts.join(' · ') || '未命名方案'
}

function uniqueNames(names) { const counts = new Map(); return names.map(name => { const seen = counts.get(name) || 0; counts.set(name, seen + 1); return seen ? name + ' #' + (seen + 1) : name }) }

// 按当前页面的矩阵行取数：列索引来自 columns 里同名指标的列，缺值、非有限数值都留空，整行无值的方案不参与作图。
export function buildSeries(columns, rows, metric) {
  const datasets = datasetNames(columns)
  const at = new Map()
  ;(columns || []).forEach((column, index) => { if (column[1] === metric) at.set(column[0], index) })
  const items = (rows || []).map((row, index) => ({ index, row, base: seriesName(row.label), values: datasets.map(dataset => { const column = at.get(dataset); const value = column == null ? null : row.values?.[column]; return typeof value === 'number' && Number.isFinite(value) ? value : null }) }))
  const names = uniqueNames(items.map(item => item.base))
  const series = items.filter(item => item.values.some(value => value != null)).map(item => ({ index: item.index, key: names[item.index], name: names[item.index], baseline: item.row.origin === 'baseline', values: item.values, ...seriesStyle(item.index) }))
  return { datasets, series }
}

// y 轴按数据范围收紧而不从 0 开始：上下各留 8% 余量；误差指标不为负，收紧后落到 0 以下时贴回 0，此时不算截断。
export function plotDomain(series) {
  const values = (series || []).flatMap(item => item.values).filter(value => typeof value === 'number' && Number.isFinite(value))
  if (!values.length) return null
  const min = Math.min(...values), max = Math.max(...values)
  const pad = max === min ? Math.abs(max) * 0.05 || 0.5 : (max - min) * 0.08
  let lo = min - pad, hi = max + pad
  if (lo < 0 && min >= 0) lo = 0
  return { lo, hi, min, max, truncated: lo > 0 }
}

// 折线与柱状共用一套横轴：每个数据集占一条等宽带，点位与柱子都对齐带中心，切换图型时不跳位。
export function chartFrame({ datasets, series, width = 1120, height = 360 }) {
  const domain = plotDomain(series)
  if (!domain || !datasets.length) return null
  const left = 84, right = 26, top = 26, bottom = 56
  const band = (width - left - right) / datasets.length
  const plotHeight = height - top - bottom
  const x = index => left + band * (index + 0.5)
  const y = value => top + (domain.hi - value) / (domain.hi - domain.lo) * plotHeight
  const ticks = Array.from({ length: 5 }, (_, index) => domain.lo + (domain.hi - domain.lo) * index / 4)
  const groupWidth = band * 0.74
  return { width, height, left, right, top, bottom, band, plotHeight, x, y, ticks, groupWidth, barWidth: groupWidth / Math.max(1, series.length), ...domain }
}

// 柱状图里一个数据点的位置与高度：柱子从 y 轴下沿起画，高度是 y 轴收紧后的相对差值，不表示相对 0 的比例。
export function barRect(frame, datasetIndex, seriesIndex, value) {
  const width = frame.barWidth * 0.84, gap = frame.barWidth * 0.08
  const top = frame.y(value), base = frame.top + frame.plotHeight
  return { x: frame.left + frame.band * datasetIndex + (frame.band - frame.groupWidth) / 2 + frame.barWidth * seriesIndex + gap, y: top, width, height: Math.max(0, base - top) }
}

export function metricValue(value, digits = 2) { return typeof value === 'number' && Number.isFinite(value) ? (digits === 2 ? value.toFixed(2) : String(Math.round(value * 10000) / 10000)) : '—' }
