// 计划栏宽度：拖动左侧计划栏右缘调整，宽度限制在合理区间并记住本机偏好，刷新后保持；窄屏侧栏收起为下拉时布局不受影响。
export const DEFAULT_PLAN_WIDTH = 264
export const MIN_PLAN_WIDTH = 220
export const MAX_PLAN_WIDTH = 520
const STORAGE_KEY = 'deepsink.results.planWidth'

// 宽度取整后夹在最小与最大之间；给了窗口宽度时先给右侧矩阵留出 640px，上限随窗口收窄而下降，但不会低于最小宽度。
export const clampPlanWidth = (width, viewport = 0) => Math.min(viewport ? Math.max(MIN_PLAN_WIDTH, Math.min(MAX_PLAN_WIDTH, viewport - 640)) : MAX_PLAN_WIDTH, Math.max(MIN_PLAN_WIDTH, Math.round(width)))

// 浏览器可能禁用本机存储（隐私模式或策略限制）：读写都退化成默认宽度，不影响页面其余部分。
export const planWidthStorage = () => { try { return globalThis.localStorage ?? null } catch { return null } }

// 读取上次拖出的宽度；没有记录或记录不是有效正数时回到默认宽度。
export function readPlanWidth(storage = planWidthStorage()) { try { const saved = Number(storage?.getItem(STORAGE_KEY)); return Number.isFinite(saved) && saved > 0 ? clampPlanWidth(saved) : DEFAULT_PLAN_WIDTH } catch { return DEFAULT_PLAN_WIDTH } }

// 保存拖动结果：存夹紧后的整数，读回时不会再跳。
export function savePlanWidth(width, storage = planWidthStorage()) { try { storage?.setItem(STORAGE_KEY, String(clampPlanWidth(width))) } catch {} }
