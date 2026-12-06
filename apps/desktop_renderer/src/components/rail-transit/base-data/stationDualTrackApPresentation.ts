import type { InfrastructureNode, StationApResource } from '../../../api/railInfrastructure'
import type { PublishedDesignPoint } from '../../../api/railApDesignAssociation'
import type { Section } from '../../../types/railTransitBaseData'
import { t } from '../../../i18n/runtime'
import { formatRailActualChainage, formatRailChainageSource, formatRailDesignChainage } from '../../../utils/railChainage'
import { buildRailMapPresentation } from './railMapPresentation'

export interface TrackAnchor {
  uid: string
  label: string
  mileage: string
  kind: 'station' | 'endpoint' | 'pending'
  active: boolean
}

export type TrackApPoint = {
  mileage: string
  mileageM: number
  statusLabel: string
  online: boolean
} & ({ ap: StationApResource; design?: never } | { ap?: never; design: PublishedDesignPoint })

export interface TrackOwnerRun {
  ownerUid: string
  ownerLabel: string
  points: TrackApPoint[]
}

export interface PendingTrackAp {
  ap: StationApResource
  ownerLabel: string
  reason: 'mileage' | 'direction' | 'interval' | 'owner' | 'special'
}

type TrackDirection = 'up' | 'down'

export interface TrackInterval {
  uid: string
  label: string
  source: 'formal' | 'workbook_station_chainage' | 'pending'
  mileageBounds?: [number, number]
  tracks: Record<TrackDirection, TrackOwnerRun[]>
  pending: PendingTrackAp[]
}

export interface StationDualTrackLayout {
  anchors: [TrackAnchor, TrackAnchor, TrackAnchor]
  intervals: [TrackInterval, TrackInterval]
  pending: PendingTrackAp[]
  orderPending: boolean
  designPending?: PublishedDesignPoint[]
}

interface PhysicalInterval {
  uid: string
  label: string
  anchor: TrackAnchor
  sections: Record<TrackDirection, Section>
}

interface TrackSide {
  anchor: TrackAnchor
  interval?: PhysicalInterval
}

function endpointsMatch(
  design: PublishedDesignPoint, side: TrackSide, station: InfrastructureNode, left: boolean, allowMissing = false,
): boolean {
  const adjacent = side.anchor.uid
  const from = design.from_station_uid
  const to = design.to_station_uid
  return Boolean(adjacent && adjacent !== station.uid
    && ((!from && allowMissing) || from === (left ? adjacent : station.uid))
    && ((!to && allowMissing) || to === (left ? station.uid : adjacent)))
}

function designInterval(
  side: TrackSide, station: InfrastructureNode, left: boolean,
  designs: PublishedDesignPoint[], stations: ReadonlyMap<string, InfrastructureNode>,
): { uid: string; label: string } | undefined {
  const adjacent = side.anchor.kind === 'station' && stations.get(side.anchor.uid)
  if (!adjacent) return
  const ids = new Set(designs.filter(design => (
    design.point.active !== false && !design.point.auxiliary_id
    && design.point.interval_source === 'workbook_station_chainage'
    && design.point.interval_id
    && endpointsMatch(design, side, station, left)
  )).map(design => design.point.interval_id))
  if (ids.size !== 1) return
  const uid = [...ids][0]!
  const conflicting = designs.some(design => design.point.active !== false
    && !design.point.auxiliary_id
    && design.point.interval_source === 'workbook_station_chainage'
    && design.point.interval_id === uid
    && !endpointsMatch(design, side, station, left))
  if (conflicting) return
  const adjacentLabel = adjacent.code || adjacent.name
  const stationLabel = station.code || station.name
  return {
    uid,
    label: left ? `${adjacentLabel}–${stationLabel}` : `${stationLabel}–${adjacentLabel}`,
  }
}

function stationAnchor(node: InfrastructureNode, active = false): TrackAnchor {
  return {
    uid: node.uid, label: [node.code, node.name].filter(Boolean).join(' '),
    mileage: formatRailChainageSource(node.station?.center_mileage_text, node.station?.center_mileage_m), kind: 'station', active,
  }
}

export function apLinkOnline(ap: StationApResource): boolean {
  return ['up', 'online', 'normal', '正常'].includes((ap.link_status || '').toLocaleLowerCase())
}

function pairedIntervals(nodes: InfrastructureNode[], station: InfrastructureNode): [PhysicalInterval[], PhysicalInterval[]] {
  const left: PhysicalInterval[] = []
  const right: PhysicalInterval[] = []
  const stationById = new Map(nodes.filter(node => node.kind === 'station').map(node => [node.uid, node]))
  const sectionById = new Map(nodes.flatMap(node => node.sections).map(section => [section.id, section]))
  const byInterval = new Map<string, Section[]>()
  for (const section of sectionById.values()) {
    if (!section.interval_uid || !section.enabled || section.source_kind === 'legacy_ap_derived'
      || (section.engineering_area_type || 'mainline') !== 'mainline'
      || !['between_stations', 'terminal_extension'].includes(section.section_kind)) continue
    const group = byInterval.get(section.interval_uid) || []
    group.push(section)
    byInterval.set(section.interval_uid, group)
  }
  for (const [uid, group] of byInterval) {
    const up = group.find(section => section.direction_role === 'increasing')
    const down = group.find(section => section.direction_role === 'decreasing')
    if (group.length !== 2 || !up || !down || up.section_kind !== down.section_kind || up.path_code !== down.path_code) continue
    const lower = up.start_node_uid
    const higher = up.end_node_uid
    if (!lower || !higher || lower === higher || (lower !== station.uid && higher !== station.uid)) continue
    const reverse = down.start_node_uid === higher && down.end_node_uid === lower
    const terminal = up.section_kind === 'terminal_extension'
    // The existing terminal extension generator stores both directions in the same endpoint order.
    if (!reverse && !(terminal && down.start_node_uid === lower && down.end_node_uid === higher)) continue
    const isLeft = higher === station.uid
    const otherUid = isLeft ? lower : higher
    const other = stationById.get(otherUid)
    const otherType = isLeft ? up.start_node_type : up.end_node_type
    if (terminal ? otherType !== 'terminal_endpoint' : !other || otherType !== 'station') continue
    const anchor: TrackAnchor = terminal ? {
      uid: otherUid, label: (isLeft ? up.start_station : up.end_station) || t('station_dual_track.endpoint', '线路端点'),
      mileage: formatRailChainageSource(station.station?.terminal_endpoint_mileage_text), kind: 'endpoint', active: false,
    } : stationAnchor(other!)
    const from = isLeft ? other?.code || anchor.label : station.code || station.name
    const to = isLeft ? station.code || station.name : other?.code || anchor.label
    const side = isLeft ? left : right
    side.push({ uid, label: `${from}–${to}`, anchor, sections: { up, down } })
  }
  return [left, right]
}

export function resolveStationTrackSides(
  nodes: InfrastructureNode[], station: InfrastructureNode,
): [TrackSide, TrackSide] {
  const ordered = buildRailMapPresentation(nodes).stations
  const index = ordered.findIndex(item => item.uid === station.uid)
  const [left, right] = pairedIntervals(nodes, station)
  const singleStation = Boolean(station.station?.enabled && station.station.participates_in_direction
    && nodes.filter(node => node.kind === 'station' && node.station?.enabled && node.station.participates_in_direction).length === 1)

  function side(candidates: PhysicalInterval[], neighbor: InfrastructureNode | undefined, orderKnown: boolean): TrackSide {
    const interval = candidates.length === 1 ? candidates[0] : undefined
    if (interval && (!neighbor || interval.anchor.uid === neighbor.uid)
      && !(orderKnown && !neighbor && interval.anchor.kind === 'station')) return { anchor: interval.anchor, interval }
    if (neighbor) return { anchor: stationAnchor(neighbor) }
    if (orderKnown) return {
      anchor: {
        uid: '', label: station.station?.terminal_endpoint_label || t('station_dual_track.endpoint', '线路端点'),
        mileage: formatRailChainageSource(station.station?.terminal_endpoint_mileage_text), kind: 'endpoint', active: false,
      },
    }
    return { anchor: { uid: '', label: t('station_dual_track.adjacentPending', '相邻车站待配置'), mileage: '', kind: 'pending', active: false } }
  }

  return [
    side(left, index < 0 ? undefined : ordered[index - 1], index >= 0 || singleStation),
    side(right, index < 0 ? undefined : ordered[index + 1], index >= 0 || singleStation),
  ]
}

export function buildStationDualTrackLayout(
  nodes: InfrastructureNode[], station: InfrastructureNode,
  sides: [TrackSide, TrackSide], stationAps: StationApResource[], neighborAps: StationApResource[],
  designs: PublishedDesignPoint[] = [],
): StationDualTrackLayout {
  const stations = new Map(nodes.filter(node => node.kind === 'station').map(node => [node.uid, node]))
  const pending: PendingTrackAp[] = []
  function toTrackInterval(side: TrackSide, left: boolean): TrackInterval {
    const derived = side.interval ? undefined : designInterval(side, station, left, designs, stations)
    const interval = side.interval ?? derived
    const section = side.interval?.sections.up
    const adjacentMileage = stations.get(side.anchor.uid)?.station?.center_mileage_m
    const stationMileage = station.station?.center_mileage_m
    const start = section?.section_mileage_start_m ?? adjacentMileage
    const end = section?.section_mileage_end_m ?? stationMileage
    return {
      uid: interval?.uid || '',
      label: interval?.label || t('station_dual_track.intervalPending', '正式区间待配置'),
      source: side.interval ? 'formal' : derived ? 'workbook_station_chainage' : 'pending',
      mileageBounds: typeof start === 'number' && typeof end === 'number' && start !== end
        ? [Math.min(start, end), Math.max(start, end)] : undefined,
      tracks: { up: [], down: [] },
      pending: [],
    }
  }
  const intervals: [TrackInterval, TrackInterval] = [toTrackInterval(sides[0], true), toTrackInterval(sides[1], false)]
  const sectionIndex = new Map<string, { interval: TrackInterval; direction: TrackDirection }>()
  sides.forEach(({ interval }, index) => {
    if (interval) {
      sectionIndex.set(interval.sections.up.id, { interval: intervals[index]!, direction: 'up' })
      sectionIndex.set(interval.sections.down.id, { interval: intervals[index]!, direction: 'down' })
    }
  })
  const points = new Map<string, { ownerUid: string; ownerLabel: string; point: TrackApPoint }[]>()
  const designPending: PublishedDesignPoint[] = []
  const rows = new Map<string, StationApResource>()
  for (const ap of [...stationAps, ...neighborAps.filter(item => sectionIndex.has(item.assignment?.section_uid || ''))]) {
    const identity = ap.ap_identity_entity_id || ap.row_id
    if (!rows.has(identity)) rows.set(identity, ap)
  }
  for (const ap of rows.values()) {
    const assignment = ap.assignment
    const owner = assignment && stations.get(assignment.station_uid)
    const ownerLabel = owner ? stationAnchor(owner).label : assignment?.station_name || t('station_dual_track.ownerPending', '归属车站待配置')
    const match = assignment && sectionIndex.get(assignment.section_uid)
    const mileage = ap.mileage
    const mileageM = mileage?.meters
    let reason: PendingTrackAp['reason'] | undefined
    if (assignment && assignment.area_type !== 'section' && assignment.area_type !== 'unspecified') reason = 'special'
    else if (!match) reason = 'interval'
    else if (assignment?.direction !== match.direction) reason = 'direction'
    else if (!owner) reason = 'owner'
    else if (!mileage?.valid || typeof mileageM !== 'number' || !Number.isFinite(mileageM)) reason = 'mileage'

    if (reason) {
      const target = reason === 'special' ? pending : match?.interval.pending || pending
      target.push({ ap, ownerLabel, reason })
      continue
    }
    if (!match || !owner || typeof mileageM !== 'number' || !mileage) continue
    const key = `${match.interval.uid}:${match.direction}`
    const group = points.get(key) || []
    const online = apLinkOnline(ap)
    group.push({
      ownerUid: owner.uid, ownerLabel,
      point: {
        ap, mileage: formatRailActualChainage(mileage), mileageM, online,
        statusLabel: online ? t('station_dual_track.online', '在线') : ap.link_status || t('station_dual_track.unknown', '未知'),
      },
    })
    points.set(key, group)
  }

  for (const design of designs) {
    const point = design.point
    if (point.active === false) continue
    const index = intervals.findIndex((interval, index) => {
      const exactEndpoints = endpointsMatch(design, sides[index]!, station, index === 0)
      if (interval.source === 'formal') {
        return exactEndpoints || (point.interval_id === interval.uid
          && endpointsMatch(design, sides[index]!, station, index === 0, true))
      }
      return interval.source === 'workbook_station_chainage' && exactEndpoints
        && point.interval_source === interval.source && point.interval_id === interval.uid
    })
    const direction = point.direction
    if (point.auxiliary_id || index < 0 || !design.owner_station_uid || (direction !== 'up' && direction !== 'down')
      || typeof point.mileage_m !== 'number' || !Number.isFinite(point.mileage_m)) {
      designPending.push(design)
      continue
    }
    const interval = intervals[index]!
    const key = `${interval.uid}:${direction}`
    const group = points.get(key) || []
    const owner = stations.get(design.owner_station_uid)
    group.push({
      ownerUid: design.owner_station_uid, ownerLabel: owner ? stationAnchor(owner).label : design.owner_station_name,
      point: {
        design, mileage: formatRailDesignChainage(point), mileageM: point.mileage_m, online: false,
        statusLabel: design.association?.review_required ? t('railApDesign.association.review', '关联待复核')
          : design.association ? t('railApDesign.track.linked', '已关联') : t('railApDesign.track.design', '设计点位'),
      },
    })
    points.set(key, group)
  }

  for (const interval of intervals) {
    for (const direction of ['down', 'up'] as const) {
      const group = points.get(`${interval.uid}:${direction}`) || []
      group.sort((a, b) => a.point.mileageM - b.point.mileageM
        || (a.point.ap?.row_id || a.point.design!.point.id).localeCompare(b.point.ap?.row_id || b.point.design!.point.id))
      for (const { ownerUid, ownerLabel, point } of group) {
        const run = interval.tracks[direction].at(-1)
        if (run?.ownerUid === ownerUid) run.points.push(point)
        else interval.tracks[direction].push({ ownerUid, ownerLabel, points: [point] })
      }
    }
  }
  return {
    anchors: [sides[0].anchor, stationAnchor(station, true), sides[1].anchor],
    intervals, pending, designPending, orderPending: sides.some(({ anchor }) => anchor.kind === 'pending'),
  }
}
