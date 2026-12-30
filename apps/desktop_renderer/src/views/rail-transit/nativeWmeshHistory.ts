import { switchPositionReasons, type ApConnectionEvent } from '../../api/v2ApConnectionEvidence'
import { syslogHistoryNs, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import type { IntegerSyslogHistoryFact, IntegerSyslogHistoryPage, IntegerSyslogHistoryScope, IntegerSyslogHistoryScopeDiscovery } from '../../api/v2IntegerSyslog'

export type NativeWmeshEventType = 'WMESH_ALL' | 'MESH_ACTIVELINK_SWITCH' | 'MESH_LINKUP' | 'MESH_LINKDOWN' | 'IFNET_PHY_UPDOWN' | 'MR_LOG'
export type NativeWmeshMacField = 'PEER' | 'RADIO'
export interface NativeWmeshBinding { siteId: string; launchId: string }
export interface NativeWmeshSelection {
  deviceId: string; addressId: string; address: string; role: 'PRIMARY' | 'BACKUP'
  startTime: string; endTime: string; eventType?: NativeWmeshEventType; keyword?: string; mac?: string; macField?: NativeWmeshMacField
}

export function isWireId(value: unknown): value is IntegerWireId {
  return (typeof value === 'number' && Number.isSafeInteger(value) && value > 0)
    || (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n)
}

export function validWmeshWindow(startTime: string, endTime: string): boolean {
  const span = Date.parse(endTime) - Date.parse(startTime)
  return Number.isFinite(span) && span > 0 && span <= 86_400_000
}

const WMESH_TYPES = ['MESH_ACTIVELINK_SWITCH', 'MESH_LINKUP', 'MESH_LINKDOWN'] as const

export function isWmeshLinkQuery(eventType: string): boolean {
  return eventType === 'WMESH_ALL' || (WMESH_TYPES as readonly string[]).includes(eventType)
}

/** Only complete explicit MACs can be compared; no prefix or AP/vehicle inference. */
export function nativeWmeshMac(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const mac = value.trim()
  if (!/^(?:[0-9a-f]{12}|(?:[0-9a-f]{2}:){5}[0-9a-f]{2}|(?:[0-9a-f]{2}-){5}[0-9a-f]{2}|(?:[0-9a-f]{4}-){2}[0-9a-f]{4}|(?:[0-9a-f]{4}\.){2}[0-9a-f]{4})$/i.test(mac)) return null
  return mac.replace(/[-:.]/g, '').toLowerCase()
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

export type NativeWmeshRow = IntegerSyslogHistoryFact | MappedSyslogFact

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
  let previous=0n
  for(const row of page.items){
    if(!isWireId(row.sequence)||BigInt(row.sequence)<=previous||typeof row.received_ns!=='string'||!/^\d{1,20}$/.test(row.received_ns))
      throw new Error('Syslog 历史接收序号或时间无效，未显示结果。')
    previous=BigInt(row.sequence)
  }
  return filterNativeWmeshRows(selection,page.items)
}

/** Already scope/ordered validated enrolled page; filtering cannot manufacture missing events. */
export function filterNativeWmeshRows<T extends NativeWmeshRow>(selection:NativeWmeshSelection,items:readonly T[],requireCurrentIp=true):T[] {
  const eventType = selection.eventType ?? 'MESH_ACTIVELINK_SWITCH'
  if (!['WMESH_ALL', ...WMESH_TYPES, 'IFNET_PHY_UPDOWN', 'MR_LOG'].includes(eventType)) throw new Error('不支持的 MR 日志或 WMESH 事件类型。')
  const keyword = selection.keyword?.trim().toLowerCase() ?? ''
  if (keyword.length > 256) throw new Error('日志搜索词不能超过 256 个字符。')
  const macText = selection.mac?.trim() ?? ''
  const mac = macText ? nativeWmeshMac(macText) : null
  const macField = selection.macField ?? 'PEER'
  if (macText && (!mac || !isWmeshLinkQuery(eventType) || !['PEER', 'RADIO'].includes(macField))) {
    throw new Error('请选择 WMESH 链路事件，并输入完整 Peer 或 radio MAC。')
  }
  const from = BigInt(Date.parse(selection.startTime)) * 1_000_000n
  const until = BigInt(Date.parse(selection.endTime)) * 1_000_000n
  const selected: T[] = []
  for (const row of items) {
    const received = BigInt(row.received_ns)
    const radio = row.radio_event
    const matchesType = eventType === 'MR_LOG' || (eventType === 'WMESH_ALL'
      ? radio?.family === 'WMESH' && (WMESH_TYPES as readonly string[]).includes(radio.event_type ?? '')
      : radio?.family === (eventType === 'IFNET_PHY_UPDOWN' ? 'IFNET' : 'WMESH') && radio.event_type === eventType)
    const knownMacs = radio && (radio.state === 'PARSED' || radio.state === 'PARTIAL')
      ? (macField === 'RADIO' ? [radio.previous_peer_radio_mac, radio.peer_radio_mac] : [radio.previous_peer_mac, radio.peer_mac]) : []
    const matchesMac = !mac || knownMacs.some(value => nativeWmeshMac(value) === mac)
    // Role comes only from the selected Catalog address. Do not assign a role
    // to an unmapped/ambiguous or different-address fact from its IP alone.
    if (received >= from && received < until && row.mapping_state === 'MAPPED'
        && isWireId(row.device_id) && String(row.device_id) === selection.deviceId
        && isWireId(row.address_id) && String(row.address_id) === selection.addressId && (!requireCurrentIp || row.source_ip === selection.address)
        && matchesType && matchesMac
        && (!keyword || (typeof row.message === 'string' && row.message.toLowerCase().includes(keyword)))) selected.push(row)
  }
  // Sequence validates the approved capture order; display in actual receive
  // clock order. Equal timestamps retain capture order, not a causal claim.
  return selected.sort((a, b) => BigInt(a.received_ns) < BigInt(b.received_ns) ? -1
    : BigInt(a.received_ns) > BigInt(b.received_ns) ? 1 : 0)
}

export function wmeshReceivedTime(value: string): string {
  const date = new Date(Number(BigInt(value) / 1_000_000n))
  if (!Number.isFinite(date.getTime())) return '未记载'
  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hour12: false }).format(date)
}

/** Exact received timestamp, independent of the optional device-reported clock. */
export function wmeshReceivedUtc(receivedNs: string): string {
  const ns = BigInt(receivedNs)
  const wholeSeconds = ns / 1_000_000_000n
  return new Date(Number(wholeSeconds * 1000n)).toISOString().replace(/\.000Z$/, `.${String(ns % 1_000_000_000n).padStart(9, '0')}Z`)
}

const eventPositionReasons: Readonly<Record<string, string>> = {
  ...switchPositionReasons,
  NATIVE_SWITCH_PROVENANCE_UNAVAILABLE: '缺少本机采集的切换证据',
  VEHICLE_ADDRESS_ASSIGNMENT_AMBIGUOUS: '报告地址的车辆归属存在冲突',
  EVENT_TIME_ASSIGNMENT_OUTSIDE_SELECTION: '报告时间的车辆归属超出所选有效期',
  DESTINATION_MESH_MAC_UNAVAILABLE: '缺少切入端 MESH MAC 证据',
  FIT_AP_RADIO_PERIOD_UNAVAILABLE: '缺少切入端 Radio 的有效期证据',
  FIT_AP_RADIO_AMBIGUOUS: '切入端 Radio 对应多个 AP',
  FIT_AP_SEGMENT_PERIOD_UNAVAILABLE: '缺少 AP 的区间有效期证据',
  FIT_AP_SEGMENT_PERIOD_OVERLAP: 'AP 的区间有效期重叠',
  INVALID_EVENT_POSITION_EVIDENCE: '事件位置证据不完整',
}

function unresolvedWmeshEventPosition(status: 'UNKNOWN' | 'AMBIGUOUS', reason: string) {
  return { status, reason, location: null, eventTime: null, macPeriod: null,
    summary: status === 'AMBIGUOUS' ? '事件位置冲突' : '事件位置未确认',
    reasonLabel: Object.hasOwn(eventPositionReasons, reason) ? eventPositionReasons[reason] : reason }
}

export function wmeshEventPosition(value: unknown, fallback?: ApConnectionEvent['reported_switch_position']) {
  if (!value || typeof value !== 'object' || !('status' in value)) {
    return fallback ? unresolvedWmeshEventPosition(fallback.status, fallback.reason) : null
  }
  const { status, reason, ap_device_id, segment_id, from_station_id, to_station_id, event_time_ns, mac_evidence } = value as Record<string, unknown>
  if ((status === 'UNKNOWN' || status === 'AMBIGUOUS') && typeof reason === 'string' && reason.trim()) {
    return unresolvedWmeshEventPosition(status, reason)
  }
  if (status !== 'MATCHED' || typeof reason !== 'string' || !reason.trim()
    || !isWireId(ap_device_id) || !isWireId(segment_id) || !isWireId(from_station_id) || !isWireId(to_station_id)
    || typeof event_time_ns !== 'string' || syslogHistoryNs(event_time_ns) === null
    || !mac_evidence || typeof mac_evidence !== 'object' || !('period_id' in mac_evidence) || !isWireId(mac_evidence.period_id)) {
    return unresolvedWmeshEventPosition('UNKNOWN', 'INVALID_EVENT_POSITION_EVIDENCE')
  }
  const location = `AP ${ap_device_id} · 区间 ${segment_id}（端站 ${from_station_id} / ${to_station_id}）`
  const eventTime = wmeshReceivedUtc(event_time_ns)
  const macPeriod = String(mac_evidence.period_id)
  const summary = `已核证事件位置：${location} · 报告事件时间 UTC ${eventTime} · MAC 有效期 ID ${macPeriod}`
  return { status, reason, location, eventTime, macPeriod, summary, reasonLabel: null }
}

/** A bounded extract of the already displayed records, not a full history export.
 * Spreadsheet-safe text cells retain commas, quotes and multi-line log messages.
 */
export function nativeWmeshEvidenceCsv(rows: readonly NativeWmeshRow[], selection: NativeWmeshSelection, deviceName: string): string {
  const cell = (value: string | number | boolean | null | undefined): string => {
    let text = String(value ?? '')
    if (typeof value === 'string' && /^[\s\uFEFF]*[=+@-]|^[\t\r\n]/.test(text)) text = "'" + text
    return '"' + text.replace(/"/g, '""') + '"'
  }
  const header = ['MR 设备', '当前目录管理地址角色', '来源 IP', '接收时间 UTC', '设备钟原文', '设备时间（带偏移）', '传输协议', '来源端口',
    '事件类型', '无线事件解析状态', 'Syslog 格式', 'Syslog 解析状态', '切出 Peer', 'Peer', '报告 RSSI', '切出报告 RSSI', '接口', '物理状态', '原因代码',
    '主链路切换原因代码', '切出链路缺失', '切出端 radio MAC（报告）', '切入端 radio MAC（报告）', 'Peer 数量（日志报告）',
    '链路数量（日志报告）', 'Peer radio mode（报告）', '断开原因（原报告）', '接口类型', '日志内容', '采集来源']
  const lines = rows.map(row => {
    const radio = row.radio_event
    return [deviceName, selection.role === 'PRIMARY' ? '主用' : '备用', row.source_ip, wmeshReceivedUtc(row.received_ns), row.reported_time_text,
      row.device_time_with_offset, row.transport, row.source_port, radio?.event_type, radio?.state, row.format, row.parse_state, radio?.previous_peer_mac, radio?.peer_mac,
      radio?.reported_rssi, radio?.previous_reported_rssi, radio?.interface_name, radio?.physical_state, radio?.reason_code,
      radio?.switch_reason_code, radio?.old_active_link_missing, radio?.previous_peer_radio_mac, radio?.peer_radio_mac,
      radio?.reported_peer_quantity, radio?.reported_link_quantity, radio?.reported_peer_radio_mode, radio?.reason_raw, radio?.interface_type, row.message, 'origin' in row ? row.origin : undefined].map(cell).join(',')
  })
  return [header.map(cell).join(','), ...lines].join('\r\n') + '\r\n'
}
