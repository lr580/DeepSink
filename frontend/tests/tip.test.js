import assert from 'node:assert/strict'
import test from 'node:test'
import {tipPosition} from '../src/tip.js'

const rect = (left, top, width, height) => ({left, top, width, height, right: left + width, bottom: top + height})
const view = {width: 1000, height: 800}

test('气泡默认贴在锚点上方并水平居中', () => {
  assert.deepEqual(tipPosition(rect(400, 300, 100, 30), {width: 200, height: 60}, view), {left: 350, top: 232})
})

test('上方放不下时改放到锚点下方', () => {
  assert.deepEqual(tipPosition(rect(400, 40, 100, 30), {width: 200, height: 60}, view), {left: 350, top: 78})
})

test('贴左右边缘时把气泡压回视口内', () => {
  assert.deepEqual(tipPosition(rect(950, 300, 100, 30), {width: 300, height: 60}, view), {left: 691, top: 232})
  assert.deepEqual(tipPosition(rect(0, 300, 20, 30), {width: 300, height: 60}, view), {left: 9, top: 232})
})

test('超长提示在窗口底部也不越界', () => {
  assert.deepEqual(tipPosition(rect(400, 760, 100, 40), {width: 300, height: 200}, view), {left: 300, top: 552})
  assert.deepEqual(tipPosition(rect(400, 880, 100, 40), {width: 300, height: 200}, view), {left: 300, top: 591})
})

test('气泡比视口还高时从上边距开始，不出现负坐标', () => {
  assert.deepEqual(tipPosition(rect(400, 300, 100, 30), {width: 300, height: 900}, view), {left: 300, top: 9})
})
