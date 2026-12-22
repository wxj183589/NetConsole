import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import type { IntegerSyslogHistoryFact, IntegerSyslogHistoryPage, IntegerSyslogHistoryScope, IntegerSyslogHistoryScopeDiscovery } from '../../api/v2IntegerSyslog'

export type NativeWmeshEventType = 'MESH_ACTIVELINK_SWITCH' | 'MESH_LINKUP' | 'MESH_LINKDOWN'
export interface NativeWmeshBinding { siteId: string; launchId: string }
export interface NativeWmeshSelection {
  deviceId: string; addressId: string; address: string; role: 'PRIMARY' | 'BACKUP'
  startTime: string; endTime: string; eventType?: NativeWmeshEventType
}

export function isWireId(value: unknown): value is IntegerWireId {
  return (typeof value === 'number' && Number.isSafeInteger(value) && value > 0)
    || (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
}

export function validWmeshWindow(startTime: string, endTime: string): boolean {
  const span = Date.parse(endTime) - Date.parse(startTime)
  return Number.isFinite(span) && span > 0 && span <= 86_400_000
}

export function approvedWmeshScope(binding: NativeWmeshBinding, value: IntegerSyslogHistoryScopeDiscovery): IntegerSyslogHistoryScope {
  if (!isWireId(value.site_id) || String(value.site_id) !== binding.siteId || value.launch_id !== binding.launchId
      || typeof value.capture_launch_id !== 'string' || !/^[0-9a-f]{32}$/.test(value.capture_launch_id)
      || !isWireId(value.run_id) || !isWireId(value.session_id) || !isWireId(value.raw_stream_id) || !isWireId(value.segment_id)) {
    throw new Error('当前局点没有可读取的已验证 Syslog 历史范围，未显示切换证据。')
  }
  return { captureLaunchId: value.capture_launch_id, runId: value.run_id, sessionId: value.session_id,
    rawStreamId: value.raw_stream_id, segmentId: value.segment_id }
}

export function selectNativeWmeshHistory(binding: NativeWmeshBinding, expected: IntegerSyslogHistoryScope,
  selection: NativeWmeshSelection, page: IntegerSyslogHistoryPage): IntegerSyslogHistoryFact[] {
  if (!isWireId(page.site_id) || String(page.site_id) !== binding.siteId || page.launch_id !== binding.launchId
      || page.capture_launch_id !== expected.captureLaunchId || !isWireId(page.run_id) || String(page.run_id) !== String(expected.runId)
      || !isWireId(page.session_id) || String(page.session_id) !== String(expected.sessionId)
      || !isWireId(page.raw_stream_id) || String(page.raw_stream_id) !== String(expected.rawStreamId)
      || !isWireId(page.segment_id) || String(page.segment_id) !== String(expected.segmentId) || !Array.isArray(page.items)
      || page.items.length > 64 || page.has_more !== false || page.next_cursor !== null
      || !validWmeshWindow(selection.startTime, selection.endTime)
      || !isWireId(selection.deviceId) || !isWireId(selection.addressId)) {
    throw new Error('Syslog 历史来源、范围或分页证据不一致，未显示结果。')
  }
  const eventType = selection.eventType ?? 'MESH_ACTIVELINK_SWITCH'
  if (!['MESH_ACTIVELINK_SWITCH', 'MESH_LINKUP', 'MESH_LINKDOWN'].includes(eventType)) throw new Error('不支持的 WMESH 事件类型。')
  const from = BigInt(Date.parse(selection.startTime)) * 1_000_000n
  const until = BigInt(Date.parse(selection.endTime)) * 1_000_000n
  let previous = 0n
  const selected: IntegerSyslogHistoryFact[] = []
  for (const row of page.items) {
    if (!isWireId(row.sequence) || BigInt(row.sequence) <= previous || typeof row.received_ns !== 'string' || !/^[0-9]{1,20}$/.test(row.received_ns)) {
      throw new Error('Syslog 历史接收序号或时间无效，未显示结果。')
    }
    previous = BigInt(row.sequence)
    const received = BigInt(row.received_ns)
    // Role comes only from the selected Catalog address. Do not assign a role
    // to an unmapped/ambiguous or different-address fact from its IP alone.
    if (received >= from && received < until && row.mapping_state === 'MAPPED'
        && isWireId(row.device_id) && String(row.device_id) === selection.deviceId
        && isWireId(row.address_id) && String(row.address_id) === selection.addressId && row.source_ip === selection.address
        && row.radio_event?.family === 'WMESH' && row.radio_event.event_type === eventType) selected.push(row)
  }
  return selected
}

export function wmeshReceivedTime(value: string): string {
  const date = new Date(Number(BigInt(value) / 1_000_000n))
  if (!Number.isFinite(date.getTime())) return '未记载'
  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hour12: false }).format(date)
}
