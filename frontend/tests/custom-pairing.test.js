import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import {customNotices,noticeLine,pairTone,windowVaried} from '../src/customPairing.js'

// 配对结论分两类：元数据缺失属缺数据，判据不同属口径不同；基准行与已配对行都不提示。
test('配对结论按元数据不足与口径不同分色', () => {
  assert.equal(pairTone({baseline:true,paired:true}), '')
  assert.equal(pairTone({baseline:false,paired:true}), '')
  assert.equal(pairTone({baseline:false,paired:false,pair_kind:'unknown'}), 'unknown')
  assert.equal(pairTone({baseline:false,paired:false,pair_kind:'mismatch'}), 'mismatch')
  assert.equal(pairTone({baseline:false,paired:false}), 'mismatch')
  assert.equal(pairTone(null), '')
})

// 窗口列只在取值不唯一时出现；未知窗口按破折号参与比较，混机或漏登记不会被掩盖。
test('窗口列只在取值不唯一时出现', () => {
  assert.equal(windowVaried([{input_len:12,output_len:12},{input_len:12,output_len:12}]), false)
  assert.equal(windowVaried([{input_len:12,output_len:12},{input_len:12,output_len:6}]), true)
  assert.equal(windowVaried([{input_len:12,output_len:12},{input_len:null,output_len:null}]), true)
  assert.equal(windowVaried([]), false)
})

// 待核对分组：关闭基准时只留缺运行与缺指标；开启后补上元数据不足与口径不同，并按判据计数。
test('待核对分组按缺数据与口径不同归类', () => {
  const runs = [
    {run_id:'run-base',baseline:true,paired:true,values:{overall:{MAE:1}},reasons:{}},
    {run_id:'run-43',baseline:false,paired:false,pair_kind:'mismatch',pair_label:'seed',pair_reason:'seed 不一致：候选 43，基准 42',values:{overall:{MAE:2}},reasons:{}},
    {run_id:'run-gla',baseline:false,paired:false,pair_kind:'mismatch',pair_label:'数据集',pair_reason:'数据集 不一致：候选 GLA，基准 SD',values:{overall:{MAE:3}},reasons:{}},
    {run_id:'run-unknown',baseline:false,paired:false,pair_kind:'unknown',pair_label:'seed',pair_reason:'seed 未知，无法确认配对（候选 None，基准 42）',values:{overall:{MAE:4}},reasons:{}},
    {run_id:'run-gap',baseline:true,paired:true,values:{},reasons:{overall:'没有 overall 指标'}},
  ]
  const value = customNotices({runs,missing:[{run_id:'run-ghost',reason:'运行不在任务库'}],scopes:['overall'],scopeLabel:scope=>scope==='overall'?'Overall':scope,showPairing:false})
  assert.deepEqual(value.map(group=>group.key), ['missing','gaps'])
  assert.equal(value[1].items[0].text, '基准缺 Overall：没有 overall 指标')
  const paired = customNotices({runs,missing:[{run_id:'run-ghost',reason:'运行不在任务库'}],scopes:['overall'],scopeLabel:scope=>scope==='overall'?'Overall':scope,showPairing:true})
  assert.deepEqual(paired.map(group=>group.key), ['missing','gaps','unknown','mismatch'])
  const mismatch = paired.find(group=>group.key==='mismatch')
  assert.equal(mismatch.items.length, 2)
  assert.equal(mismatch.detail, 'seed 1、数据集 1')
  assert.equal(paired.find(group=>group.key==='unknown').items[0].run_id, 'run-unknown')
})

// 摘要行只写条数，口径不同再带判据分布，明细折叠后逐条展开。
test('摘要行先说条数再说判据分布', () => {
  const groups = [
    {key:'missing',short:'缺少运行',items:[{}]},
    {key:'mismatch',short:'口径不同',detail:'数据集 9、seed 4',items:new Array(13).fill({})},
  ]
  assert.equal(noticeLine(groups), '缺少运行 1；口径不同 13（数据集 9、seed 4）')
  assert.equal(noticeLine([]), '')
})

test('自选运行默认不判配对，基准开关与窗口列决定列结构', async () => {
  const source = await readFile(new URL('../src/Results.vue',import.meta.url),'utf8')
  // 基准开关只认 URL 明确的 baseline=1：裸进入、带 base 的旧视图与成果视图都按不勾选处理。
  assert.match(source, /customBaseline=ref\(q\.baseline==='1'\)/)
  assert.match(source, /customBaseline\.value=next\.baseline==='1'/)
  assert.doesNotMatch(source, /!!next\.base/)
  assert.doesNotMatch(source, /!!q\.base/)
  assert.match(source, /<th v-if="customBaseline">角色/)
  assert.match(source, /<th v-if="customBaseline">配对/)
  assert.match(source, /<th v-if="windowVariedFlag">窗口/)
  assert.match(source, /if\(target==='custom'\)customView\.value=next\.custom_view==='value'\?'value':'delta'/)
  assert.match(source, /baseline:customBaseline\.value\?'1':'0'/)
  assert.match(source, /<details class="custom-notice" v-if="customNotice\.length">/)
  assert.doesNotMatch(source, /class="warn" v-for="row in unpaired"/)
})

test('自选运行左栏的搜索、批量与基准入口只筛候选', async () => {
  const source = await readFile(new URL('../src/Results.vue',import.meta.url),'utf8')
  // 搜索覆盖 seed、条件、状态与服务器，并写进地址栏。
  assert.match(source, /matches\(runTerm\.value,task\.name,run\.run_id,task\.model,task\.dataset,task\.condition,task\.seed,run\.status,statusName\(run\.status\),hostName\(run\.server_id\)\)/)
  assert.match(source, /rt:runTerm\.value/)
  assert.match(source, /runTerm\.value=String\(next\.rt\|\|''\)/)
  // 候选筛选不参与对比口径：runPick* 只出现在列表过滤里，不进 paramsOf。
  assert.match(source, /!runPickAll\.value\|\|runHasMetrics\(run\)/)
  assert.match(source, /!runPickComplete\.value\|\|runMetaComplete\(\{task,run\}\)/)
  assert.match(source, /!runPickSameBase\.value\|\|!customBaseline\.value\|\|sameBasePick\(\{task,run\}\)/)
  assert.doesNotMatch(source, /params\.(all|complete|sameBase)=/)
  // 截断显式化、全选确认、滚动不跳位（列表不再把已选排到最前）。
  // 默认全部展示、不静默截断；条数很大时只给缩小范围的提示。
  assert.match(source, /const runOptions=computed\(\(\)=>runOptionsAll\.value\)/)
  assert.doesNotMatch(source, /runOptionsAll\.value\.slice\(/)
  assert.match(source, /v-if="runOptionsTotal>LIST_HINT">共 \{\{runOptionsTotal\}\} 条，可用搜索或筛选缩小/)
  assert.match(source, /additions\.length>20&&!window\.confirm/)
  assert.doesNotMatch(source, /\.sort\(\(a,b\)=>Number\(customRuns\.value\.includes/)
  // 基准入口挂在启用开关上，被移出时给提示而不是静默回落。
  assert.match(source, /<div class="base-pick" v-if="customBaseline">/)
  assert.match(source, /baseNotice\.value=previous\?'基准 '\+previous\+' 已不在自选集合里/)
  assert.match(source, /v-if="customBaseline&&baseNotice"/)
  // 空态三态与左栏宽度的键盘微调。
  assert.match(source, /runListState==='loading'/)
  assert.match(source, /runListState==='empty'/)
  assert.match(source, /runListState==='none'/)
  assert.match(source, /@click="clearListFilters"/)
  assert.match(source, /event\.shiftKey\?64:16/)
  assert.match(source, /@keydown="keyboardPlanWidth"/)
  assert.doesNotMatch(source, /调整计划栏宽度/)
  // 自选运行页头不再保留「N 条运行 · 只看数值」这行摘要。
  assert.doesNotMatch(source, /条运行\{\{customBaseline\?/)
  assert.doesNotMatch(source, /只看数值，不判配对/)
})

test('服务器口径二维切换与标准差开关写进地址栏并随视图保存', async () => {
  const source = await readFile(new URL('../src/Results.vue',import.meta.url),'utf8')
  const matrix = await readFile(new URL('../src/ComparisonMatrix.vue',import.meta.url),'utf8')
  const menus = await readFile(new URL('../src/ResultFilterMenus.vue',import.meta.url),'utf8')
  // 合并开关默认勾选，服务器多选默认两台都勾；都写进地址栏，随成果视图回放。
  assert.match(source, /customMerge=ref\(q\.smerge!=='0'\)/)
  assert.match(source, /customServerPicks=ref\(/)
  assert.match(source, /:Object\.keys\(hosts\)/)
  assert.match(source, /customStd=ref\(q\.std==='1'\)/)
  assert.match(source, /customMerge\.value=next\.smerge!=='0'/)
  assert.match(source, /customStd\.value=next\.std==='1'/)
  assert.match(source, /smerge:customMerge\.value\?'1':'0'/)
  assert.match(source, /std:customStd\.value\?'1':''/)
  // 取数与导出同一口径：合并传 smerge，只勾一台时传 server，标准差传 std。
  assert.match(source, /if\(customMerge\.value\)query\.set\('smerge','1'\)/)
  assert.match(source, /if\(customServerPicks\.value\.length===1\)query\.set\('server',customServerPicks\.value\[0\]\)/)
  assert.match(source, /if\(customStd\.value\)query\.set\('std','1'\)/)
  // 忽略 condition 默认不勾选（缺 icond 按不勾选），切换后立即重取；参数写进地址栏并随视图保存。
  assert.match(source, /customIgnoreCondition=ref\(q\.icond==='1'\)/)
  assert.match(source, /customIgnoreCondition\.value=next\.icond==='1'/)
  assert.match(source, /icond:customIgnoreCondition\.value\?'1':'0'/)
  assert.match(source, /query\.set\('icond',customIgnoreCondition\.value\?'1':'0'\)/)
  assert.match(source, /customMerge,\(\)=>customServerPicks\.value\.join\(','\),customIgnoreCondition,/)
  assert.match(source, /<span>忽略 condition<\/span>/)
  assert.match(source, /'条件：'\+conditions\.join\('、'\)/)
  assert.match(source, /'seed：'\+\(seeds\.length\?seeds\.join\('、'\):'—'\)\+'（n='\+n\+'）'/)
  // 合并表单元格支持标准差第二行；合并时服务器列收起，来源机器与聚合样本数只在指标悬停里说明。
  assert.match(source, /:std="customStd"/)
  assert.match(matrix, /const spreadText=/)
  assert.match(matrix, /small class="sd"/)
  assert.match(source, /执行机：'\+row\.servers\.map\(hostName\)/)
  assert.doesNotMatch(source, /（混机）/)
  // 悬停按行分块，且不塞完整运行编号：编号统一用短号，完整号放 title 或跳转入口。
  assert.match(source, /parts\.join\('\\n'\)/)
  assert.doesNotMatch(source, /customCellTip[^\n]*run_id/)
  assert.match(source, /export const shortId|shortId\(row\.run_id\)/)
  assert.match(source, /shortId\(s\.run_id\)/)
  // 自选运行也能画图：复用指标对比图组件，按当前合并表取数。
  assert.match(source, /customLayout==='matrix'&&customMatrixRows\.length[^>]*@click="chartOpen=true"/)
  assert.match(source, /<MetricChart :columns="customMatrixColumns" :rows="matrixRows" :digits="digits"\/>/)
  // 服务器改成与 Seed、数据集一致的多选下拉（带全选/清空），不再是平铺复选框。
  assert.match(source, /:servers="Object\.keys\(hosts\)" :server-picks="customServerPicks"/)
  assert.match(source, /@update:server-picks="customServerPicks=\$event"/)
  assert.doesNotMatch(source, /<div class="server-picks"/)
  assert.match(menus, /@click="selectAllServers">全选/)
  assert.match(menus, /@click="clearServers">清空/)
  // 按运行视图一次 run 一行，机器与开始时间固定保留。
  assert.match(source, /<th>服务器<span class="col-grip"><\/span><\/th><th>时间/)
  assert.match(source, /clockTime\(row\.started_at\)/)
})

test('运行记录不再把轮次、服务器与结果做成列', async () => {
  const source = await readFile(new URL('../src/Results.vue',import.meta.url),'utf8')
  const table = /<tbody><tr v-for="\{task,run\} in runRowsSorted"[\s\S]*?<\/tbody>/.exec(source)
  assert.ok(table, '未找到运行记录表体')
  assert.match(source, /const runIdentity=\(task,run\)=>\[task\.model,task\.condition\|\|task\.name/)
  assert.match(source, /runIdentityText\(task,run\)/)
  assert.doesNotMatch(source, /<th>轮次<\/th>/)
  assert.doesNotMatch(source, /<th>服务器<\/th>/)
  assert.doesNotMatch(source, /<th>结果<\/th>/)
  assert.doesNotMatch(table[0], /run\.epoch\?\?/)
  assert.match(source, /'轮次 '\+\(run\.epoch\?\?'—'\)/)
})
