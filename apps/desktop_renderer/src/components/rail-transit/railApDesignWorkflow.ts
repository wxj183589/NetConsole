import type { RailDesignCurve, RailDesignStation } from '../../api/railApDesign'

export const engineeringStages = [
  { key: 'foundation', title: '工程基础资料', views: [['project', '项目工程资料'], ['stations', '车站信息'], ['rules', '设计原则']] },
  { key: 'coordinates', title: 'CAD 坐标与里程', views: [['cad', 'CAD 设计基准'], ['mileage', '车站中心里程']] },
  { key: 'conditions', title: '正线工程条件', views: [['left_conditions', '左线工程条件'], ['right_conditions', '右线工程条件'], ['chainages', '长短链'], ['auxiliary', '存车线及辅助线路']] },
  { key: 'mainline', title: '正线 AP 布点', views: [['left', '左线正线'], ['right', '右线正线']] },
  { key: 'access', title: '出入线设计', views: [['access', '出入线 AP']] },
  { key: 'facilities', title: '车辆段与停车场', views: [['regions', '工程区域'], ['facilities', '人工数量']] },
  { key: 'review', title: '统计、校验与版本', views: [['statistics', '统计'], ['review', '校验与版本']] },
] as const

export type EngineeringStage = typeof engineeringStages[number]['key']
export type EngineeringView = typeof engineeringStages[number]['views'][number][0]
export const accessLineTypes = new Set(['depot_entry', 'depot_exit', 'depot_access', 'yard_entry', 'yard_exit', 'yard_access'])

interface StationPasteRow {
  line: number
  code: string
  name: string | undefined
  sequence: number | undefined
  station_type: string | undefined
  shared_center_m: number | undefined
  left_m: number | undefined
  right_m: number | undefined
  remark: string | undefined
}

interface StationPasteIssue {
  line: number
  reason: '重复或缺少车站编号' | '新增车站需要名称' | '顺序或工程里程无效'
}

function parseNumber(value: string | undefined): number | undefined {
  if (!value) return undefined
  return /^-?\d+(?:\.\d+)?$/.test(value) ? Number(value) : NaN
}

export function prepareStationPaste(text: string, stations: readonly RailDesignStation[]) {
  const existing = new Map(stations.map(station => [station.code, station]))
  const seen = new Set()
  const rows: StationPasteRow[] = []
  const issues: StationPasteIssue[] = []
  for (const [index, raw] of text.split(/\r?\n/).entries()) {
    if (!raw.trim()) continue
    const [code = '', name, rawSequence, station_type, rawShared, rawLeft, rawRight, remark] = raw.split('\t').map(cell => cell.trim())
    const line = index + 1
    const sequence = parseNumber(rawSequence)
    const shared_center_m = parseNumber(rawShared)
    const left_m = parseNumber(rawLeft)
    const right_m = parseNumber(rawRight)
    if (!code || seen.has(code)) {
      issues.push({ line, reason: '重复或缺少车站编号' })
    } else if (!existing.has(code) && !name) {
      issues.push({ line, reason: '新增车站需要名称' })
    } else if ((sequence != null && (!Number.isInteger(sequence) || sequence < 1))
      || [shared_center_m, left_m, right_m].some(value => value != null && !Number.isFinite(value))) {
      issues.push({ line, reason: '顺序或工程里程无效' })
    } else {
      rows.push({ line, code, name, sequence, station_type, shared_center_m, left_m, right_m, remark })
    }
    seen.add(code)
  }
  return { rows, issues }
}

export function applyStationPaste(stations: readonly RailDesignStation[], rows: StationPasteRow[], id: () => string): RailDesignStation[] {
  const existing = new Map(stations.map(station => [station.code, station]))
  for (const { line: _line, ...row } of rows) {
    const previous = existing.get(row.code) || { id: id(), code: row.code, name: '', platform_length_m: 140 }
    const update = Object.fromEntries(Object.entries(row).filter(([, value]) => value != null && value !== ''))
    existing.set(row.code, { ...previous, ...update })
  }
  return [...existing.values()].sort((a, b) => (a.sequence ?? Infinity) - (b.sequence ?? Infinity))
}

export function prepareCurvePaste(text: string): { rows: RailDesignCurve[]; issues: number[] } {
  const rows: RailDesignCurve[] = []
  const issues: number[] = []
  for (const [index, raw] of text.split(/\r?\n/).entries()) {
    if (!raw.trim()) continue
    const cells = raw.split('\t').map(cell => cell.trim())
    const legacy = !Number.isFinite(parseNumber(cells[0]))
    const [from, to, radius, direction, length, extra, last] = legacy ? cells.slice(1) : cells
    const code = legacy ? cells[0] : undefined
    const transition = legacy ? undefined : extra
    const remark = legacy ? extra : last
    const start_m = parseNumber(from)
    const end_m = parseNumber(to)
    const radius_m = parseNumber(radius)
    const length_m = parseNumber(length)
    const transition_length_m = parseNumber(transition)
    const curve_direction = direction === '左偏' || direction === 'left' ? 'left'
      : direction === '右偏' || direction === 'right' ? 'right' : undefined
    if (start_m == null || !Number.isFinite(start_m) || end_m == null || !Number.isFinite(end_m)
      || radius_m == null || !Number.isFinite(radius_m) || radius_m <= 0
      || (direction && !curve_direction) || (length_m != null && (!Number.isFinite(length_m) || length_m <= 0))
      || (transition_length_m != null && (!Number.isFinite(transition_length_m) || transition_length_m < 0))) {
      issues.push(index + 1)
    } else {
      rows.push({ ...(code ? { code } : {}), start_m, end_m, radius_m, curve_direction, length_m,
        ...(transition_length_m != null ? { transition_length_m } : {}), remark })
    }
  }
  return { rows, issues }
}
