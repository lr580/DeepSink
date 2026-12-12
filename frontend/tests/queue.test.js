import assert from 'node:assert/strict'
import test from 'node:test'
import {activeTasks,isWaiting,queueSummary} from '../src/shared.js'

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
