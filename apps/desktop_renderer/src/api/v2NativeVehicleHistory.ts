import { apiRequest } from './client'
import { validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
import type { RailTransitTask } from '../types/railTransitWeb'

export type NativeVehicleHistoryKind = 'QUICK_PING' | 'HEARTBEAT' | 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'MR_CHANNEL_BUSY'
export type NativeVehicleHistoryCursor =
  | { received_utc: string; collection_id: IntegerWireId; sequence: IntegerWireId | 0 }
  | { received_ns: string; task_id: IntegerWireId }
export type NativeVehicleHistoryFact =
  | {
      kind: 'QUICK_PING' | 'HEARTBEAT'; outcome: 'REPLY' | 'NO_REPLY'; rtt_ms: number | null
      receipt_sha256: string; origin: string; task_id: IntegerWireId; capture_launch_id?: string
      session_id?: IntegerWireId; run_id?: IntegerWireId; sequence: IntegerWireId | 0
    }
  | {
      kind: 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'MR_CHANNEL_BUSY'; outcome: 'OBSERVED' | 'RAW_ONLY'
      receipt_sha256: string; origin: string; observation_semantics: string; task_id: IntegerWireId
      session_id: IntegerWireId; source_id: IntegerWireId; generation_id: IntegerWireId
      observations: Record<string, unknown>[]
    }
export interface NativeVehicleHistoryItem {
  received_at: string
  received_utc: string
  source_id: IntegerWireId
  generation_id: IntegerWireId
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  vehicle_location: {
    status: 'MATCHED' | 'UNASSIGNED' | 'AMBIGUOUS'
    vehicle_id: IntegerWireId | null
    fleet_code: string | null
    assignment_ids: IntegerWireId[]
  }
  fact: NativeVehicleHistoryFact
  raw_ref: {
    kind: NativeVehicleHistoryKind
    task_id: IntegerWireId
    collection_id: IntegerWireId
    sequence?: IntegerWireId | 0
    receipt_sha256: string
    capture_launch_id?: string
    raw_locator?: string
  }
}
export interface NativeVehicleHistoryPage {
  site_id: IntegerWireId
  launch_id: string
  vehicle_id: IntegerWireId
  assignment_id: IntegerWireId
  kind: NativeVehicleHistoryKind
  received_from: string
  received_before: string
  items: NativeVehicleHistoryItem[]
  has_more: boolean
  next_cursor: NativeVehicleHistoryCursor | null
}
export interface NativeVehicleHistoryQuery {
  siteId: string
  launchId: string
  vehicleId: string
  assignmentId: string
  kind: NativeVehicleHistoryKind
  receivedFrom: string
  receivedBefore: string
  cursor?: NativeVehicleHistoryCursor
  limit?: number
}

function isId(value: unknown): value is IntegerWireId {
  return (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value))
    || (typeof value === 'number' && Number.isSafeInteger(value) && value > 0)
}

function isSequence(kind: NativeVehicleHistoryKind, value: unknown): value is IntegerWireId | 0 {
  return kind === 'QUICK_PING' ? value === 0 || isId(value) : isId(value)
}

function matchesAssignment(location: NativeVehicleHistoryItem['vehicle_location'], query: NativeVehicleHistoryQuery): boolean {
  const { status, vehicle_id, fleet_code, assignment_ids } = location
  if (status === 'MATCHED') {
    return String(vehicle_id) === query.vehicleId
      && assignment_ids.length === 1 && String(assignment_ids[0]) === query.assignmentId
  }
  return vehicle_id === null && fleet_code === null
    && (status === 'AMBIGUOUS' ? assignment_ids.length > 0 : assignment_ids.length === 0)
}

function isItem(value: unknown, kind: NativeVehicleHistoryKind): value is NativeVehicleHistoryItem {
  if (!value || typeof value !== 'object') return false
  const item = value as NativeVehicleHistoryItem
  const common = typeof item.received_at === 'string' && typeof item.received_utc === 'string'
    && isId(item.source_id) && isId(item.generation_id) && isId(item.device_id) && isId(item.address_id)
    && (item.role === 'PRIMARY' || item.role === 'BACKUP')
    && !!item.vehicle_location && ['MATCHED', 'UNASSIGNED', 'AMBIGUOUS'].includes(item.vehicle_location.status)
    && (item.vehicle_location.vehicle_id === null || isId(item.vehicle_location.vehicle_id))
    && Array.isArray(item.vehicle_location.assignment_ids) && item.vehicle_location.assignment_ids.every(isId)
    && !!item.fact && item.fact.kind === kind && !!item.raw_ref && item.raw_ref.kind === kind
    && isId(item.raw_ref.task_id) && isId(item.raw_ref.collection_id)
    && /^[a-f0-9]{64}$/.test(item.fact.receipt_sha256) && item.raw_ref.receipt_sha256 === item.fact.receipt_sha256
  if (!common) return false
  if (kind === 'MR_MESH_LINK' || kind === 'MR_MESH_SWITCH_HISTORY' || kind === 'MR_CHANNEL_BUSY') {
    return (item.fact.outcome === 'OBSERVED' || item.fact.outcome === 'RAW_ONLY')
      && item.fact.origin === 'NATIVE_CAPTURE' && typeof item.fact.observation_semantics === 'string'
      && isId(item.fact.task_id) && String(item.fact.task_id) === String(item.raw_ref.task_id)
      && isId(item.fact.session_id) && String(item.fact.session_id) === String(item.raw_ref.collection_id)
      && isId(item.fact.source_id) && String(item.fact.source_id) === String(item.source_id)
      && isId(item.fact.generation_id) && String(item.fact.generation_id) === String(item.generation_id)
      && Array.isArray(item.fact.observations)
      && typeof item.raw_ref.raw_locator === 'string'
  }
  return (item.fact.outcome === 'REPLY' || item.fact.outcome === 'NO_REPLY')
    && (item.fact.rtt_ms === null || typeof item.fact.rtt_ms === 'number' && Number.isFinite(item.fact.rtt_ms))
    && typeof item.fact.origin === 'string' && isId(item.fact.task_id) && isSequence(kind, item.fact.sequence)
    && isSequence(kind, item.raw_ref.sequence)
    && (kind !== 'QUICK_PING' || (
      String(item.fact.task_id) === String(item.raw_ref.task_id) && validIntegerId(String(item.raw_ref.task_id))
      && isId(item.fact.session_id) && String(item.fact.session_id) === String(item.raw_ref.collection_id)
      && validIntegerId(String(item.raw_ref.collection_id))
      && (item.raw_ref.sequence === 0 || item.raw_ref.sequence === 1 || item.raw_ref.sequence === 2)
      && item.fact.sequence === item.raw_ref.sequence
      && typeof item.raw_ref.capture_launch_id === 'string' && /^[a-f0-9]{32}$/.test(item.raw_ref.capture_launch_id)
      && item.fact.capture_launch_id === item.raw_ref.capture_launch_id
    ))
}

export async function getNativeVehicleHistory(query: NativeVehicleHistoryQuery, signal?: AbortSignal): Promise<NativeVehicleHistoryPage> {
  const params = new URLSearchParams({
    site_id: query.siteId, requested_launch_id: query.launchId, vehicle_id: query.vehicleId,
    assignment_id: query.assignmentId, kind: query.kind, received_from: query.receivedFrom,
    received_before: query.receivedBefore, limit: String(query.limit ?? 32),
  })
  if (query.cursor) {
    if ('received_ns' in query.cursor) {
      params.set('after_received_ns', query.cursor.received_ns)
      params.set('after_task_id', String(query.cursor.task_id))
    } else {
      params.set('after_received_utc', query.cursor.received_utc)
      params.set('after_collection_id', String(query.cursor.collection_id))
      params.set('after_sequence', String(query.cursor.sequence))
    }
  }
  const page = await apiRequest<NativeVehicleHistoryPage>(
    '/api/v2/integer/history-index/vehicle-assignment?' + params,
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
  if (!page || !isId(page.site_id) || String(page.site_id) !== query.siteId || page.launch_id !== query.launchId
    || String(page.vehicle_id) !== query.vehicleId || String(page.assignment_id) !== query.assignmentId
    || page.kind !== query.kind || !Array.isArray(page.items) || page.items.length > (query.limit ?? 32)
    || typeof page.has_more !== 'boolean' || (page.has_more !== !!page.next_cursor)
    || page.items.some((item) => !isItem(item, query.kind) || !matchesAssignment(item.vehicle_location, query))
    || page.next_cursor !== null && (('received_ns' in page.next_cursor)
      ? (query.kind !== 'MR_MESH_LINK' && query.kind !== 'MR_MESH_SWITCH_HISTORY' && query.kind !== 'MR_CHANNEL_BUSY')
        || !/^[1-9][0-9]{0,19}$/.test(page.next_cursor.received_ns) || !isId(page.next_cursor.task_id)
      : (query.kind === 'MR_MESH_LINK' || query.kind === 'MR_MESH_SWITCH_HISTORY' || query.kind === 'MR_CHANNEL_BUSY')
        || typeof page.next_cursor.received_utc !== 'string'
        || !isId(page.next_cursor.collection_id) || !isSequence(query.kind, page.next_cursor.sequence))) {
    throw new Error('Native vehicle History response identity or shape is invalid')
  }
  return page
}

export function startNativeVehicleQualityHistoryExport(query: NativeVehicleHistoryQuery): Promise<RailTransitTask> {
  const params = new URLSearchParams({ site_id: query.siteId, requested_launch_id: query.launchId })
  return apiRequest<RailTransitTask>(
    '/api/v2/integer/history-index/vehicle-assignment/export?' + params,
    {
      method: 'POST',
      body: JSON.stringify({
        vehicle_id: query.vehicleId, assignment_id: query.assignmentId, kind: query.kind,
        received_from: query.receivedFrom, received_before: query.receivedBefore,
      }),
    },
  )
}
