import { getIntegerSyslogHistory, getIntegerSyslogHistoryScope, type IntegerSyslogHistoryScope } from './v2IntegerSyslog'
import { integerQuickPingIdText, validIntegerId } from './v2IntegerCatalog'
import { assertMappedSyslogFact, syslogHistoryDateNs, syslogHistoryNs, type MappedSyslogFact, type SyslogReplaySelection } from './v2CopySyslogHistory'

export interface LiveSyslogReplayPage {
  items: MappedSyslogFact[]
  has_more: false
  next_cursor: null
  evidence: 'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT'
  coverage: 'APPROVED_SEGMENT_MAPPED_ONLY'
}

/** Verify the independently granted fixed closed segment without reading any facts. */
export async function getLiveSyslogReplayScope(binding: Pick<SyslogReplaySelection, 'siteId' | 'launchId'>, signal?: AbortSignal): Promise<IntegerSyslogHistoryScope> {
  const discovered = await getIntegerSyslogHistoryScope(binding.siteId, binding.launchId, signal)
  if (!discovered || integerQuickPingIdText(discovered.site_id) !== binding.siteId || discovered.launch_id !== binding.launchId
    || typeof discovered.capture_launch_id !== 'string' || !/^[0-9a-f]{32}$/.test(discovered.capture_launch_id)
    || [discovered.run_id, discovered.session_id, discovered.raw_stream_id, discovered.segment_id].some(id => !integerQuickPingIdText(id))) throw new Error('独立批准的 Syslog 历史段暂不可读')
  return { captureLaunchId: discovered.capture_launch_id, runId: discovered.run_id!, sessionId: discovered.session_id!,
    rawStreamId: discovered.raw_stream_id!, segmentId: discovered.segment_id! }
}

/** Native live product only has an independent read grant to one verified, closed Syslog segment (at most 64 rows). */
export async function getLiveSyslogReplay(selection: SyslogReplaySelection, signal?: AbortSignal): Promise<LiveSyslogReplayPage> {
  const from = syslogHistoryDateNs(selection.from), before = syslogHistoryDateNs(selection.before)
  if (selection.kind !== 'SYSLOG' || ![selection.siteId, selection.deviceId, selection.addressId].every(validIntegerId) || !/^[0-9a-f]{32}$/.test(selection.launchId)
    || from >= before || before - from > 31n * 86_400_000_000_000n) throw new Error('Syslog 查询范围无效')
  const scope = await getLiveSyslogReplayScope(selection, signal)
  const page = await getIntegerSyslogHistory(selection.siteId, selection.launchId, scope, { limit: 64, signal })
  if (!page || integerQuickPingIdText(page.site_id) !== selection.siteId || page.launch_id !== selection.launchId || page.capture_launch_id !== scope.captureLaunchId
    || integerQuickPingIdText(page.run_id) !== String(scope.runId) || integerQuickPingIdText(page.session_id) !== String(scope.sessionId)
    || integerQuickPingIdText(page.raw_stream_id) !== String(scope.rawStreamId) || integerQuickPingIdText(page.segment_id) !== String(scope.segmentId)
    || !Array.isArray(page.items) || page.items.length > 64 || page.has_more !== false || page.next_cursor !== null) throw new Error('已批准 Syslog 历史段范围不匹配')
  const items: MappedSyslogFact[] = []
  let last = 0n
  for (const row of page.items) {
    const sequence = integerQuickPingIdText(row?.sequence), ns = syslogHistoryNs(row?.received_ns)
    if (!sequence || BigInt(sequence) <= last || ns === null) throw new Error('Syslog 历史段记录顺序无效')
    last = BigInt(sequence)
    // Current catalog is a selection only. Use saved source mapping and original
    // receive time; do not infer roles, wireless state or messages from Raw here.
    if (row.mapping_state !== 'MAPPED' || integerQuickPingIdText(row.device_id) !== selection.deviceId
      || integerQuickPingIdText(row.address_id) !== selection.addressId || ns < from || ns >= before) continue
    const mapped: MappedSyslogFact = { received_ns: row.received_ns, session_id: scope.sessionId, raw_stream_id: scope.rawStreamId,
      sequence: row.sequence, run_id: scope.runId, segment_id: scope.segmentId, transport: row.transport as MappedSyslogFact['transport'],
      source_ip: row.source_ip, source_port: row.source_port, parse_state: row.parse_state as MappedSyslogFact['parse_state'],
      format: row.format, priority: row.priority, message: row.message, reported_time_text: row.reported_time_text,
      device_time_with_offset: row.device_time_with_offset, radio_event: row.radio_event, device_id: row.device_id!, address_id: row.address_id!, mapping_state: 'MAPPED' }
    assertMappedSyslogFact(mapped, selection); items.push(mapped)
  }
  return { items, has_more: false, next_cursor: null, evidence: 'INDEPENDENTLY_VERIFIED_CLOSED_SEGMENT', coverage: 'APPROVED_SEGMENT_MAPPED_ONLY' }
}
