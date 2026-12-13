import assert from 'node:assert/strict'
import test from 'node:test'
import {MIN_COLUMN_WIDTH,clampColumnWidth,resizeColumn} from '../src/columnResize.js'

test('拖拽只改目标列，其余列沿用锁定时的宽度', () => {
  const widths = [312,267,200]
  assert.deepEqual(resizeColumn(widths,2,280), [312,267,280])
  assert.deepEqual(resizeColumn(widths,0,150.4), [150,267,200])
  // 原数组不能被就地改写，否则下一次拖动会从被改过的宽度起算。
  assert.deepEqual(widths, [312,267,200])
})

test('拖到最小列宽以下时停住，避免表头与数值塌陷', () => {
  assert.equal(MIN_COLUMN_WIDTH, 120)
  assert.equal(clampColumnWidth(20), MIN_COLUMN_WIDTH)
  assert.equal(clampColumnWidth(119.6), MIN_COLUMN_WIDTH)
  assert.equal(clampColumnWidth(260.7), 261)
  assert.deepEqual(resizeColumn([200,300],1,-500), [200,MIN_COLUMN_WIDTH])
})

test('原本就比最小列宽窄的列以原宽为下限，不会被拖得更宽', () => {
  const widths = [115,200]
  assert.deepEqual(resizeColumn(widths,0,-400), [115,200])
  assert.deepEqual(resizeColumn(widths,0,160), [160,200])
})
