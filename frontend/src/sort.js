// 表格列排序的共用逻辑：一次只保留一个排序列与方向，空值恒排末尾，相等值再按次关键字定序。
const collator = new Intl.Collator('zh', {numeric:true, sensitivity:'base'})
export const noSort = {key:'',dir:1}

const missing = value => value == null || value === '' || (typeof value === 'number' && !Number.isFinite(value))

// 地址栏用 sort=<列名>&dir=desc 保存；列名不在本表允许范围时回落默认顺序，避免分享链接带上无效列。
export function readSort(query, keys) {
  const key = keys.includes(query?.sort) ? query.sort : ''
  return key ? {key,dir:query.dir === 'desc' ? -1 : 1} : {...noSort}
}

// 写回地址栏：没有排序时不带参数，保持与加入排序前的链接一致。
export function sortParams(sort) {
  return sort.key ? {sort:sort.key,dir:sort.dir < 0 ? 'desc' : 'asc'} : {}
}

// 点同一列在升序与降序之间切换，点其他列从升序开始。
export function nextSort(current, key) {
  return {key,dir:current.key === key ? -current.dir : 1}
}

// rows 保持传入顺序即默认顺序；accessors 为每列取值，取不到时返回 null 使该行沉底，dir 只影响有值的比较。
export function sortRows(rows, sort, accessors, tie) {
  const read = sort.key ? accessors[sort.key] : null
  if (!read) return rows
  const tieKey = tie || (() => '')
  return [...rows].sort((a, b) => {
    const left = read(a), right = read(b), leftEmpty = missing(left), rightEmpty = missing(right)
    if (leftEmpty !== rightEmpty) return leftEmpty ? 1 : -1
    if (!leftEmpty) {
      const result = typeof left === 'number' && typeof right === 'number' ? left - right : collator.compare(String(left), String(right))
      if (result) return sort.dir * result
    }
    return collator.compare(String(tieKey(a) ?? ''), String(tieKey(b) ?? ''))
  })
}
