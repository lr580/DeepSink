import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'

// 运行记录与合并表同口径：界面默认两位小数，排序与筛选仍用原始值。
test('运行记录指标默认保留两位小数且排序用原值', async () => {
  const source = await readFile(new URL('../src/Results.vue', import.meta.url), 'utf8')
  assert.match(source, /const runMetricText=\(run,metric\)=>\{const value=runOverall\(run,metric\);if\(value==null\)return '—';const shown=metric==='MAPE'\?value\*100:value;return digits\.value===2\?shown\.toFixed\(2\):num\(shown\)\}/)
  assert.match(source, /mae:\(\{run\}\)=>runOverall\(run,'MAE'\),mape:\(\{run\}\)=>runOverall\(run,'MAPE'\)/)
})

// 页头的 seed 多选与服务器下拉在按计划看、自选运行里共用一套，且都写进地址栏。
test('页头 seed 多选、服务器下拉与差值对比模式两端共用', async () => {
  const source = await readFile(new URL('../src/Results.vue', import.meta.url), 'utf8')
  const menus = await readFile(new URL('../src/ResultFilterMenus.vue', import.meta.url), 'utf8')
  assert.match(source, /:seeds="seedChoices" :seed-picks="seedPicks"/)
  assert.match(source, /:seeds="customSeedChoices" :seed-picks="customSeedPicks"/)
  assert.match(source, /<select v-model="f\.server" aria-label="服务器"><option value="">全部服务器<\/option>/)
  assert.match(source, /差值对比模式/)
  assert.doesNotMatch(source, /启用基准运行/)
  assert.match(source, /seedPicks\.value\.length\)params\.seeds=/)
  assert.match(source, /customSeedPicks\.value\.length\)params\.cseeds=/)
  assert.match(menus, /v-if="seeds\.length"/)
})
