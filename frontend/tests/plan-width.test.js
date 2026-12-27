import assert from 'node:assert/strict'
import test from 'node:test'
import {clampPlanWidth,DEFAULT_PLAN_WIDTH,MAX_PLAN_WIDTH,MIN_PLAN_WIDTH,readPlanWidth,savePlanWidth} from '../src/planWidth.js'

// 假的本地存储：只保留最后一次写入，用来核对保存与读回的往返。
const fakeStorage = () => { let saved = null; return {getItem(){return saved},setItem(_,next){saved=next},saved(){return saved}} }

test('计划栏宽度夹在最小与最大之间，并给右侧矩阵留出空间', () => {
  assert.equal(clampPlanWidth(300), 300)
  assert.equal(clampPlanWidth(300.6), 301)
  assert.equal(clampPlanWidth(10), MIN_PLAN_WIDTH)
  assert.equal(clampPlanWidth(900), MAX_PLAN_WIDTH)
  // 宽屏仍可拖到上限；窗口收窄时上限跟着降，但不低于最小宽度。
  assert.equal(clampPlanWidth(900, 1280), MAX_PLAN_WIDTH)
  assert.equal(clampPlanWidth(900, 900), 900 - 640)
  assert.equal(clampPlanWidth(900, 700), MIN_PLAN_WIDTH)
})

test('计划栏宽度存本机并在刷新后读回', () => {
  const storage = fakeStorage()
  assert.equal(readPlanWidth(storage), DEFAULT_PLAN_WIDTH)
  savePlanWidth(400, storage)
  assert.equal(storage.saved(), '400')
  assert.equal(readPlanWidth(storage), 400)
  // 存进去的是夹紧后的整数，超出上限的值读回时也不会跳。
  savePlanWidth(9999, storage)
  assert.equal(storage.saved(), String(MAX_PLAN_WIDTH))
  assert.equal(readPlanWidth(storage), MAX_PLAN_WIDTH)
})

test('本地存储不可用或记录脏时回落到默认宽度', () => {
  const blocked = {getItem(){throw new Error('blocked')},setItem(){throw new Error('blocked')}}
  assert.equal(readPlanWidth(blocked), DEFAULT_PLAN_WIDTH)
  assert.doesNotThrow(() => savePlanWidth(300, blocked))
  assert.equal(readPlanWidth(fakeStorage()), DEFAULT_PLAN_WIDTH)
  assert.equal(readPlanWidth(null), DEFAULT_PLAN_WIDTH)
  const dirty = fakeStorage()
  dirty.setItem('k', 'not-a-number')
  assert.equal(readPlanWidth(dirty), DEFAULT_PLAN_WIDTH)
})
