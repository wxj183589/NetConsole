import { getEnrolledHeartbeatRawEvidence } from '../../api/v2IntegerHistoryIndex'
import type { NativeVehicleHistoryItem, NativeVehicleHistoryPage } from '../../api/v2NativeVehicleHistory'

export function vehicleHeartbeatRawReplay(
  scope: { siteId: string; launchId: string },
  page: Pick<NativeVehicleHistoryPage, 'received_from' | 'received_before'>,
  item: NativeVehicleHistoryItem,
): ((signal: AbortSignal) => Promise<Uint8Array>) | undefined {
  const { fact, raw_ref: raw, vehicle_location: location, role } = item
  if (fact.kind !== 'HEARTBEAT' || fact.origin !== 'NATIVE_CAPTURE' || fact.sequence === 0) return
  const selection = {
    siteId: scope.siteId, launchId: scope.launchId, kind: fact.kind,
    deviceId: String(item.device_id), addressId: String(item.address_id), role,
    from: page.received_from, before: page.received_before, collectionId: String(raw.collection_id),
  }
  return signal => getEnrolledHeartbeatRawEvidence(selection, {
    run_id: raw.collection_id, sequence: fact.sequence, session_id: null, task_id: null, capture_launch_id: null,
    source_id: item.source_id, generation_id: item.generation_id, device_id: item.device_id, address_id: item.address_id,
    role, received_at: item.received_at, received_utc: item.received_utc,
    vehicle_location: location.status === 'MATCHED'
      ? { status: 'MATCHED', vehicle_id: location.vehicle_id, fleet_code: location.fleet_code }
      : { status: 'UNLOCATED', vehicle_id: null, fleet_code: null },
  }, raw.receipt_sha256, signal)
}
