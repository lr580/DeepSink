import assert from 'node:assert/strict'
import test from 'node:test'
import {activeTasks,cacheProgressText,isWaiting,queueSummary} from '../src/shared.js'

const task = (id, status, server='old') => ({task_id:id, name:id, runs:status?[{run_id:'run-'+id, status, server_id:server}]:[]})
const board = tasks => ({tasks, servers:[{server_id:'old',last_scan_finished_at:'2026-12-12T00:00:00Z'}]})

test('等待运行不需要手工位置即可显示，完成与暂停不会进入排队', () => {
  const rows = activeTasks(board([task('after','queued_after'),task('gpu','waiting_for_gpu'),task('ready','cache_ready'),task('done','completed'),task('paused','paused'),task('definition')]), {})
  assert.deepEqual(rows.map(row=>row.task_id), ['after','gpu','ready'])
  assert.ok(rows.every(isWaiting))
  assert.deepEqual(queueSummary(rows, []), {running:0,waiting:3,total:3})
  assert.ok(rows.every(row=>!row.confirmed && !row.pids.length))
})

test('手工队列与服务器等待记录合并计数，重复记录和已执行任务不重复计入排队', () => {
  const rows = activeTasks(board([task('after','queued_after'),task('train','training_started'),task('cache','cache_preparing')]), {})
  assert.deepEqual(queueSummary(rows, ['after','manual','train','manual']), {running:2,waiting:2,total:4})
})

test('现场训练覆盖较旧的等待记录，不会同时展示为两个任务', () => {
  const rows = activeTasks(board([task('after','queued_after')]), {old:{sampled_at:'2026-12-12T01:00:00Z',processes:[{task_id:'after',run_id:'run-after',pid:42,training:true,phase:'training_started',gpus:[5]}]}})
  assert.equal(rows.length, 1)
  assert.equal(rows[0].confirmed, true)
  assert.equal(isWaiting(rows[0]), false)
  assert.deepEqual(queueSummary(rows, []), {running:1,waiting:0,total:1})
})

test('建库进程关联现有运行，当前日志轮次覆盖尚未同步的轮次', () => {
  const snapshot = board([task('cache','training_started'),task('train','training_started')])
  snapshot.tasks[1].runs[0].epoch = 0
  const sampled_at = '2026-12-12T01:00:00Z'
  const rows = activeTasks(snapshot, {old:{sampled_at,processes:[{task_id:'cache',run_id:'run-cache',pid:41,training:true,phase:'cache_preparing',gpus:[]},{task_id:'train',run_id:'run-train',pid:42,training:true,phase:'training_started',gpus:[2],epoch:1,epoch_budget:200}]}})
  assert.equal(rows.length, 2)
  const cache = rows.find(row=>row.task_id==='cache')
  assert.equal(cache.status, 'cache_preparing')
  assert.deepEqual(cache.pids, [41])
  assert.equal(cache.confirmed, true)
  const train = rows.find(row=>row.task_id==='train')
  assert.equal(train.epoch, 1)
  assert.equal(train.epoch_budget, 200)
  assert.equal(train.recorded_at, sampled_at)
})

test('建库进度显示当前划分，并在训练开始后清除', () => {
  const snapshot = board([task('cache','training_started')])
  const progress = {mode:'train',percent:37.4,completed:246,total:657,remaining:'1:01:43'}
  const process = {task_id:'cache',run_id:'run-cache',pid:41,training:true,phase:'cache_preparing',gpus:[],cache_progress:progress}
  const live = {old:{sampled_at:'2026-12-12T01:00:00Z',processes:[process]}}
  assert.equal(cacheProgressText(activeTasks(snapshot,live)[0].cache_progress),'246 / 657')
  process.phase = 'training_started'
  assert.equal(activeTasks(snapshot,live)[0].cache_progress,null)
})
