import type { InfrastructureNode } from '../../../api/railInfrastructure'
import type { Section } from '../../../types/railTransitBaseData'

export type RailMapMode = 'unavailable' | 'schematic' | 'mixed' | 'formal'
export type RailMapOrderSource = 'sort_order' | 'source_order' | 'station_code' | 'unavailable'

export interface RailMapSegment {
  left: InfrastructureNode
  right: InfrastructureNode
  intervalUid: string | null
  increasing: Section | null
  decreasing: Section | null
  confirmed: boolean
}

export interface RailMapPresentation {
  mode: RailMapMode
  orderSource: RailMapOrderSource
  stations: InfrastructureNode[]
  segments: RailMapSegment[]
  mileageComplete: boolean
  title: string
  note: string
}

interface OrderedStations {
  source: RailMapOrderSource
  stations: InfrastructureNode[]
}

function finiteOrder(node: InfrastructureNode, field: 'sort_order' | 'source_order'): number | null {
  const value = node.station?.[field]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function orderByCompleteField(stations: InfrastructureNode[], field: 'sort_order' | 'source_order'): InfrastructureNode[] | null {
  const values = stations.map(station => finiteOrder(station, field))
  if (values.some(value => value == null) || new Set(values).size !== values.length) return null
  return [...stations].sort((left, right) => finiteOrder(left, field)! - finiteOrder(right, field)!)
}

function orderByValidatedCode(stations: InfrastructureNode[]): InfrastructureNode[] | null {
  const codes = stations.map(station => station.code.trim())
  if (!codes.length || codes.some(code => !/^\d+$/.test(code))) return null
  if (new Set(codes.map(code => code.length)).size !== 1 || new Set(codes).size !== codes.length) return null
  const ordered = [...stations].sort((left, right) => Number(left.code) - Number(right.code))
  const numbers = ordered.map(station => Number(station.code))
  if (numbers.some((value, index) => index > 0 && value !== numbers[index - 1]! + 1)) return null
  return ordered
}

function resolveStationOrder(stations: InfrastructureNode[]): OrderedStations {
  const bySortOrder = orderByCompleteField(stations, 'sort_order')
  if (bySortOrder) return { source: 'sort_order', stations: bySortOrder }
  const bySourceOrder = orderByCompleteField(stations, 'source_order')
  if (bySourceOrder) return { source: 'source_order', stations: bySourceOrder }
  const byStationCode = orderByValidatedCode(stations)
  if (byStationCode) return { source: 'station_code', stations: byStationCode }
  return { source: 'unavailable', stations: [] }
}

function formalMainlineSections(nodes: InfrastructureNode[]): Section[] {
  const sections = new Map<string, Section>()
  for (const node of nodes) {
    for (const section of node.sections) {
      if (
        section.enabled
        && section.interval_uid
        && section.section_kind === 'between_stations'
        && section.source_kind !== 'legacy_ap_derived'
        && (section.engineering_area_type || 'mainline') === 'mainline'
      ) sections.set(section.id, section)
    }
  }
  return [...sections.values()]
}

function segmentBetween(left: InfrastructureNode, right: InfrastructureNode, sections: Section[]): RailMapSegment {
  const candidates = sections.filter(section => (
    (section.start_node_uid === left.uid && section.end_node_uid === right.uid)
    || (section.start_node_uid === right.uid && section.end_node_uid === left.uid)
  ))
  const intervalUids = [...new Set(candidates.map(section => section.interval_uid!).filter(Boolean))]
  const completeIntervals = intervalUids.flatMap(intervalUid => {
    const sameInterval = candidates.filter(section => section.interval_uid === intervalUid)
    const increasing = sameInterval.filter(section => (
      section.direction_role === 'increasing'
      && section.start_node_uid === left.uid
      && section.end_node_uid === right.uid
    ))
    const decreasing = sameInterval.filter(section => (
      section.direction_role === 'decreasing'
      && section.start_node_uid === right.uid
      && section.end_node_uid === left.uid
    ))
    if (increasing.length === 1 && decreasing.length === 1) {
      return [{ intervalUid, increasing: increasing[0]!, decreasing: decreasing[0]! }]
    }
    return []
  })
  if (intervalUids.length === 1 && completeIntervals.length === 1) {
    const interval = completeIntervals[0]!
    return { left, right, ...interval, confirmed: true }
  }
  return { left, right, intervalUid: null, increasing: null, decreasing: null, confirmed: false }
}

function completeIncreasingMileage(stations: InfrastructureNode[]): boolean {
  const values = stations.map(station => station.station?.center_mileage_m)
  return values.every((value, index) => (
    typeof value === 'number'
    && Number.isFinite(value)
    && (index === 0 || value > (values[index - 1] as number))
  ))
}

export function buildRailMapPresentation(nodes: InfrastructureNode[]): RailMapPresentation {
  const mainlineStations = nodes.filter(node => (
    node.kind === 'station'
    && Boolean(node.station?.enabled)
    && node.station?.node_type === 'station'
    && node.station.participates_in_direction
  ))
  const ordered = resolveStationOrder(mainlineStations)
  if (mainlineStations.length < 2 || ordered.source === 'unavailable') {
    return {
      mode: 'unavailable', orderSource: 'unavailable', stations: [], segments: [], mileageComplete: false,
      title: '站序待确认',
      note: mainlineStations.length < 2
        ? '至少需要两个已确认的正线车站才能绘制线路。'
        : '车站排序字段不完整或存在冲突，已停止绘制以避免猜测站序。',
    }
  }

  const formalSections = formalMainlineSections(nodes)
  const segments = ordered.stations.slice(0, -1).map((station, index) => (
    segmentBetween(station, ordered.stations[index + 1]!, formalSections)
  ))
  const mileageComplete = completeIncreasingMileage(ordered.stations)
  const confirmedCount = segments.filter(segment => segment.confirmed).length
  const exactFormalCoverage = confirmedCount === segments.length && formalSections.length === segments.length * 2
  if (mileageComplete && exactFormalCoverage) {
    return {
      mode: 'formal', orderSource: ordered.source, stations: ordered.stations, segments, mileageComplete,
      title: '正式双线工程拓扑',
      note: '按正式中心里程与稳定区间关系展示。',
    }
  }
  if (confirmedCount > 0 || formalSections.length > 0) {
    return {
      mode: 'mixed', orderSource: ordered.source, stations: ordered.stations, segments, mileageComplete,
      title: '混合状态 · 部分工程关系已确认',
      note: '实线为已确认区间，虚线为待确认关系；未确认部分不代表正式工程区间。',
    }
  }
  return {
    mode: 'schematic', orderSource: ordered.source, stations: ordered.stations, segments, mileageComplete,
    title: '站序示意 · 正式里程待配置',
    note: '当前根据已确认的车站顺序展示，不代表正式工程里程和区间关系。',
  }
}
