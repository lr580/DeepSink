import assert from 'node:assert/strict'
import test from 'node:test'
import {filtersOf,readTasksQuery,tasksParams} from '../src/tasksQuery.js'

// 地址栏缺参数时回到默认视图：第一页、任务视图、只看待处理来源。
test('缺省参数回到第一页的任务视图', () => {
  assert.deepEqual(readTasksQuery({}), {q:'',dataset:'',model:'',seed:'',host:'',status:'',metric:'',plan:'',page:1,view:'tasks',rstatus:'pending',open:''})
  assert.deepEqual(tasksParams(readTasksQuery({})), {q:'',dataset:'',model:'',seed:'',server:'',status:'',metric:'',plan:''})
})

// 服务器参数在地址栏叫 server，与结果页和同步回执跳转一致。
test('地址栏参数按任务页字段回放', () => {
  const state=readTasksQuery({q:'gla',server:'old',status:'已完成',metric:'yes',plan:'gla',page:'3',view:'review',rstatus:'resolved',open:'review-1'})
  assert.deepEqual({...state}, {q:'gla',dataset:'',model:'',seed:'',host:'old',status:'已完成',metric:'yes',plan:'gla',page:3,view:'review',rstatus:'resolved',open:'review-1'})
  assert.deepEqual(tasksParams(state), {q:'gla',dataset:'',model:'',seed:'',server:'old',status:'已完成',metric:'yes',plan:'gla',page:'3',view:'review',rstatus:'resolved',open:'review-1'})
})

// 非法页码、未知视图与未知处理状态回落默认值，分享链接不会带回无效条件。
test('无效参数回落默认值', () => {
  const state=readTasksQuery({page:'0',view:'runs',rstatus:'done',open:3})
  assert.equal(state.page,1)
  assert.equal(state.view,'tasks')
  assert.equal(state.rstatus,'pending')
  assert.equal(state.open,'')
  assert.equal(readTasksQuery({page:'2.5'}).page,1)
})

// 初始计划只在地址栏没有计划筛选时补位，翻页、展开与筛选各写各的参数。
test('筛选、页码与展开项分别写回地址栏', () => {
  assert.equal(readTasksQuery({},'scale').plan,'scale')
  assert.equal(readTasksQuery({plan:'reliability'},'scale').plan,'reliability')
  assert.deepEqual(tasksParams({...readTasksQuery({}),page:2}), {q:'',dataset:'',model:'',seed:'',server:'',status:'',metric:'',plan:'',page:'2'})
  assert.deepEqual(tasksParams({...readTasksQuery({view:'review',open:'review-9'})}), {q:'',dataset:'',model:'',seed:'',server:'',status:'',metric:'',plan:'',view:'review',open:'review-9'})
  assert.deepEqual(filtersOf(readTasksQuery({view:'review',page:4})), {q:'',dataset:'',model:'',seed:'',host:'',status:'',metric:'',plan:''})
})
