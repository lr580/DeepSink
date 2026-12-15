import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {METRICS,barRect,buildSeries,chartFrame,datasetNames,metricValue,plotDomain,seriesStyle} from '../src/metricChart.js'

const columns = [['GLA', 'MAE'], ['GLA', 'MAPE'], ['GLA', 'RMSE'], ['SD', 'MAE'], ['SD', 'MAPE'], ['SD', 'RMSE']]
const rows = [
  {label: {Model: 'RAFT', Condition: 'v3', Seed: 42}, values: [10, 12, 20, 4, 5, 8], origin: 'own'},
  {label: {Model: 'LargeST', Condition: null, Seed: null}, values: [9, 11, 19, 3.5, 4.5, 7], origin: 'baseline'},
]

test('数据集顺序取指标列的顺序并去重，指标只取同名列', () => {
  assert.deepEqual(datasetNames(columns), ['GLA', 'SD'])
  assert.deepEqual(METRICS, ['MAE', 'MAPE', 'RMSE'])
  const mape = buildSeries(columns, rows, 'MAPE')
  assert.deepEqual(mape.datasets, ['GLA', 'SD'])
  assert.deepEqual(mape.series.map(item => item.values), [[12, 5], [11, 4.5]])
  // 基准（文献）行与表格一样标出来源，不因画图被排除。
  assert.deepEqual(mape.series.map(item => item.baseline), [false, true])
})

test('整行没有该指标的方案不进图，同名方案补序号区分', () => {
  const sparse = [
    {label: {Model: 'RAFT', Condition: 'v3', Seed: 42}, values: [10, null, 20, 4, null, 8], origin: 'own'},
    {label: {Model: 'RAFT', Condition: 'v3', Seed: 42}, values: [11, null, 21, 5, null, 9], origin: 'own'},
    {label: {Model: 'RAFT', Condition: 'v3', Seed: 43}, values: [12, null, 22, 6, null, 10], origin: 'own'},
    {label: {Model: 'RAFT', Condition: 'v3', Seed: 44}, values: [null, null, null, null, null, null], origin: 'own'},
  ]
  const mape = buildSeries(columns, sparse, 'MAPE')
  assert.equal(mape.series.length, 0)
  const mae = buildSeries(columns, sparse, 'MAE')
  assert.deepEqual(mae.series.map(item => item.name), ['RAFT · v3 · seed 42', 'RAFT · v3 · seed 42 #2', 'RAFT · v3 · seed 43'])
})

test('y 轴按数据范围收紧、未从 0 开始，误差指标贴近 0 时再贴回 0', () => {
  const domain = plotDomain(buildSeries(columns, rows, 'MAE').series)
  assert.ok(domain.lo > 0)
  assert.ok(domain.truncated)
  assert.equal(domain.min, 3.5)
  assert.equal(domain.max, 10)
  // 数据含 0 时收紧后不能越过 0，此时不算截断。
  const zeroed = plotDomain([{values: [0, 10]}])
  assert.equal(zeroed.lo, 0)
  assert.equal(zeroed.truncated, false)
  // 单值也有可用的上下界。
  const single = plotDomain([{values: [8]}])
  assert.ok(single.hi > 8 && single.lo < 8)
})

test('每个系列的颜色、线型、点形状与柱状填充图案都不同，不只靠颜色', () => {
  const styles = Array.from({length: 12}, (_, index) => seriesStyle(index))
  assert.equal(new Set(styles.map(item => item.color)).size, 12)
  assert.deepEqual(styles.slice(0, 6).map(item => item.dash), ['', '7 4', '2.5 4', '11 3 2 3', '15 5', '5 3 2 3 2 3'])
  assert.deepEqual(styles.slice(0, 6).map(item => item.marker), ['circle', 'square', 'triangle', 'triangle-down', 'diamond', 'cross'])
  assert.equal(new Set(styles.map(item => item.marker)).size, 8)
  assert.deepEqual(styles.slice(0, 6).map(item => item.hatch), ['solid', 'slash', 'backslash', 'grid', 'dots', 'horizontal'])
  // 8 条以内四种提示的组合两两不同，8 条以上才开始复用。
  const eight = Array.from({length: 8}, (_, index) => seriesStyle(index))
  assert.equal(new Set(eight.map(item => JSON.stringify(item))).size, 8)
})

test('折线点位与柱状柱子共用同一条横轴，柱子组内不重叠', () => {
  const built = buildSeries(columns, rows, 'MAE')
  const frame = chartFrame({datasets: built.datasets, series: built.series})
  assert.ok(frame.x(1) > frame.x(0))
  // 数值越大画得越高（y 越小）。
  assert.ok(frame.y(3.5) > frame.y(10))
  const first = barRect(frame, 0, 0, 10), second = barRect(frame, 0, 1, 10)
  assert.ok(first.x + first.width <= second.x)
  assert.ok(Math.min(...frame.ticks) === frame.lo && Math.max(...frame.ticks) === frame.hi)
  assert.ok(first.height > 0)
  assert.equal(barRect(frame, 0, 0, frame.lo).height, 0)
})

test('数值按两位小数或原始精度显示，缺值留破折号', () => {
  assert.equal(metricValue(12.345), '12.35')
  assert.equal(metricValue(12.345, 0), '12.345')
  assert.equal(metricValue(null), '—')
  assert.equal(metricValue(Number.NaN), '—')
})

test('弹窗渲染折线图、y 轴截断说明与可点选的图例', async () => {
  const plugins = [{name: 'test-tooltip', enforce: 'pre', load(id) { if (id.replaceAll('\\', '/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}' }}]
  const server = await createServer({root: fileURLToPath(new URL('..', import.meta.url)), plugins, optimizeDeps: {noDiscovery: true, include: []}, server: {middlewareMode: true, hmr: false}})
  try {
    const {default: MetricChart} = await server.ssrLoadModule('/src/MetricChart.vue')
    const html = await renderToString(createSSRApp(MetricChart, {columns, rows, digits: 2}))
    assert.match(html, /class="metric-chart"/)
    assert.match(html, /<polyline/)
    assert.match(html, /按数据范围收紧、未从 0 开始/)
    assert.match(html, /RAFT · v3 · seed 42/)
    assert.match(html, /class="tag lit"[^>]*>文献/)
    assert.equal((html.match(/class="legend-item/g) || []).length, 2)
    assert.match(html, /MAE 10\.00/)
    // 8 种点形状都要有真实的 symbol 定义，避免缺项退化成同一个方块。
    for (const marker of ['circle', 'square', 'triangle', 'triangle-down', 'diamond', 'cross', 'plus', 'star']) assert.match(html, new RegExp(`id="mk-${marker}"`))
    // 正文只留标题、控件与图；y 轴截断说明改挂在轴旁标记与图表悬停上。
    assert.match(html, /class="axis-badge"/)
    assert.match(html, />y 轴 ≠ 0</)
    assert.doesNotMatch(html, /class="chart-note/)
    assert.doesNotMatch(html, /条方案 ·/)
    assert.doesNotMatch(html, /折线与柱状只是画法不同/)
  } finally {
    await server.close()
  }
})
