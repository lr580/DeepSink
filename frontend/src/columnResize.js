// 结果表列宽拖拽的纯计算：列宽按像素取整，且不小于最小列宽，避免拖到极窄后表头与数值塌在一起。
export const MIN_COLUMN_WIDTH = 120

// 把目标宽度限制在最小列宽以上并取整；表头与数值单元格共用同一份宽度，右侧对齐边线才会一起移动。
export const clampColumnWidth = (width, floor = MIN_COLUMN_WIDTH) => Math.max(floor, Math.round(width))

// 只替换被拖拽的那一列，其余列沿用锁定时的宽度，拖动一列不会带动相邻列跳动。
// 本身就比最小列宽还窄的列（如 Seed）以原宽为下限，拖动不会反而把它撑宽。
export const resizeColumn = (widths, index, width) => widths.map((value, i) => i === index ? clampColumnWidth(width, Math.min(MIN_COLUMN_WIDTH, value)) : value)
