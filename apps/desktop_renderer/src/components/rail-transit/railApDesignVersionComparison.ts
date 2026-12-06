import type { RailDesignData, RailDesignPoint } from '../../api/railApDesign'

function stableValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stableValue)
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b))
      .map(([key, item]) => [key, stableValue(item)]))
  }
  return value
}

export function compareRailDesignVersions(base: RailDesignData, current: RailDesignData) {
  const same = (before: unknown, after: unknown) => JSON.stringify(stableValue(before)) === JSON.stringify(stableValue(after))
  const before = new Map(base.points.map(point => [point.id, point]))
  const after = new Map(current.points.map(point => [point.id, point]))
  const added: RailDesignPoint[] = []
  const removed: RailDesignPoint[] = []
  const changed: { before: RailDesignPoint; after: RailDesignPoint; fields: string[] }[] = []
  const pointFields = [
    ['code', '设计编号'], ['mileage_m', '工程公里标（m）'], ['chainage_segment', '长短链'],
    ['owner_station_id', '归属车站'], ['interval_id', '物理区间'], ['side', '所属线路'],
    ['auxiliary_id', '辅助线路'], ['direction', '线路方向'], ['distance_to_prev_m', '距上个 AP（m）'],
    ['quantity', '数量'], ['active', '有效'], ['locked', '锁定点位'], ['remark', '备注'],
  ] as const
  for (const point of current.points) {
    const previous = before.get(point.id)
    if (!previous) added.push(point)
    else if (!same(previous, point)) changed.push({
      before: previous, after: point,
      fields: pointFields.filter(([key]) => !same(previous[key], point[key])).map(([, title]) => title),
    })
  }
  for (const point of base.points) if (!after.has(point.id)) removed.push(point)
  const sections = ([
    ['project_engineering', '项目工程资料'], ['stations', '车站信息'], ['left', '左线工程条件'],
    ['right', '右线工程条件'], ['chainages', '长短链'], ['chainage_segments', '连续里程分段'],
    ['rules', '设计原则'], ['auxiliary', '辅助线路'], ['regions', '工程区域'], ['facility_counts', '人工数量'],
  ] as const).filter(([key]) => !same(base[key], current[key])).map(([, title]) => title)
  return { added, removed, changed, sections }
}
