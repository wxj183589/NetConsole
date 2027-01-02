import { apiRequest } from './client'
import type { IntegerSyslogRadioEvent } from './v2SyslogRadioEvent'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
import { getRuntimeConfig, resolveApiUrl } from '../platform/runtime'

export interface SyslogReplaySelection {
  siteId: string
  launchId: string
  kind: 'SYSLOG'
  deviceId: string
  addressId: string
  from: string
  before: string
  runId?: string
  sessionId?: string
  transport?: 'TCP'|'UDP'
  keyword?: string
}
export interface CopySyslogCursor {
  received_ns: string
  session_id: IntegerWireId
  raw_stream_id: IntegerWireId
  sequence: IntegerWireId
}
export interface CopySyslogObservation extends CopySyslogCursor {
  run_id: IntegerWireId
  segment_id: IntegerWireId
  transport: 'TCP' | 'UDP'
  source_ip: string
  source_port: number
  parse_state: 'PARSED' | 'UNINTERPRETED'
  format: string | null
  priority: number | null
  message: string | null
  reported_time_text: string | null
  device_time_with_offset: string | null
  origin?: 'NATIVE_CAPTURE' | 'MACHINE_RETURN'
  radio_event?: IntegerSyslogRadioEvent | null
  raw_evidence?: { size: number; sha256: string; segment_receipt_sha256: string }
}
export interface MappedSyslogFact extends CopySyslogObservation {
  device_id: IntegerWireId
  address_id: IntegerWireId
  mapping_state: 'MAPPED'
}
export interface CopySyslogPage {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  device_id: IntegerWireId
  address_id: IntegerWireId
  received_from_ns: string
  received_before_ns: string
  run_id?: IntegerWireId
  session_id?: IntegerWireId
  evidence: 'MANIFEST_BOUND_COMMITTED_FACTS' | 'ENROLLED_TASKS_RAW_FACTS_RECONCILED'
  coverage: 'MAPPED_COMMITTED_FACTS_ONLY'
  filter?: { transport: ''|'TCP'|'UDP'; keyword: string }
  items: MappedSyslogFact[]
  has_more: boolean
  next_cursor: CopySyslogCursor | null
}
const MAX_NS = 9223372036854775807n
export function syslogHistoryNs(value: unknown): bigint | null {
  if (typeof value !== 'string' || !/^(0|[1-9][0-9]{0,18})$/.test(value)) return null
  const number = BigInt(value)
  return number <= MAX_NS ? number : null
}
export function syslogHistoryDateNs(value: string): bigint {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value) || !Number.isFinite(Date.parse(value)) || new Date(value).toISOString() !== value) throw new Error('副本 Syslog 时间范围无效')
  const ns = BigInt(Date.parse(value)) * 1_000_000n
  if (ns < 0n || ns > MAX_NS) throw new Error('副本 Syslog 时间范围无效')
  return ns
}
function cursorKey(cursor: CopySyslogCursor, from: bigint, before: bigint): bigint[] {
  const ns = syslogHistoryNs(cursor?.received_ns), session = integerQuickPingIdText(cursor?.session_id)
  const stream = integerQuickPingIdText(cursor?.raw_stream_id), seq = integerQuickPingIdText(cursor?.sequence)
  if (ns === null || ns < from || ns >= before || !session || !stream || !seq) throw new Error('副本 Syslog 游标无效')
  return [ns, BigInt(session), BigInt(stream), BigInt(seq)]
}
function compare(a: bigint[], b: bigint[]) {
  for (let i = 0; i < a.length; i++) { if (a[i]! < b[i]!) return -1; if (a[i]! > b[i]!) return 1 }
  return 0
}

/** Native storage row contract common to approved live and copied mapped Syslog facts. */
export function assertMappedSyslogFact(row: MappedSyslogFact, selection: SyslogReplaySelection): void {
  assertCopySyslogObservation(row)
  if (integerQuickPingIdText(row.device_id) !== selection.deviceId || integerQuickPingIdText(row.address_id) !== selection.addressId
      || (selection.runId !== undefined && integerQuickPingIdText(row.run_id) !== selection.runId)
      || (selection.sessionId !== undefined && integerQuickPingIdText(row.session_id) !== selection.sessionId)
      || row.mapping_state !== 'MAPPED') throw new Error('Syslog 事实无效或映射不匹配')
}
function validDigest(value: unknown): boolean {
  return typeof value === 'string' && /^[0-9a-f]{64}$/.test(value)
}
function validRadioEvent(event: IntegerSyslogRadioEvent | null | undefined): boolean {
  if(event===undefined||event===null)return true
  if(!['PARSED','PARTIAL','MALFORMED','UNSUPPORTED','RAW_ONLY'].includes(event.state)||
      ![null,'WMESH','IFNET','CFGMAN'].includes(event.family))return false
  const types={WMESH:['MESH_LINKUP','MESH_LINKDOWN','MESH_ACTIVELINK_SWITCH'],IFNET:['IFNET_PHY_UPDOWN'],CFGMAN:['CFGMAN_CFGCHANGED']}
  if(event.family===null ? event.event_type!==null||!['UNSUPPORTED','RAW_ONLY'].includes(event.state) :
       !types[event.family].includes(event.event_type ?? '')||['UNSUPPORTED','RAW_ONLY'].includes(event.state))return false
  return [event.peer_mac,event.previous_peer_mac,event.interface_name,event.physical_state,event.reason_code,event.peer_radio_mac,event.previous_peer_radio_mac,event.reason_raw,event.interface_type]
    .every(value=>value==null||typeof value==='string') &&
    [event.reported_rssi,event.previous_reported_rssi,event.switch_reason_code,event.reported_peer_quantity,event.reported_link_quantity,event.reported_peer_radio_mode]
    .every(value=>value==null||Number.isSafeInteger(value)) &&
    (event.old_active_link_missing==null||typeof event.old_active_link_missing==='boolean')
}
function assertCopySyslogObservation(row: CopySyslogObservation): void {
  if (!row || !integerQuickPingIdText(row.run_id) || !integerQuickPingIdText(row.segment_id) || (row.transport !== 'TCP' && row.transport !== 'UDP')
      || typeof row.source_ip !== 'string' || !row.source_ip.length || row.source_ip.length > 64 || /\s|[\x00-\x1f]/.test(row.source_ip)
      || !validRadioEvent(row.radio_event)
      || (row.origin !== undefined && row.origin !== 'NATIVE_CAPTURE' && row.origin !== 'MACHINE_RETURN')
      || !Number.isInteger(row.source_port) || row.source_port < 1 || row.source_port > 65535 || (row.parse_state !== 'PARSED' && row.parse_state !== 'UNINTERPRETED')
      || (row.priority !== null && (!Number.isInteger(row.priority) || row.priority < 0 || row.priority > 191))
      || [row.format, row.message, row.reported_time_text, row.device_time_with_offset].some(value => value !== null && typeof value !== 'string')) throw new Error('Syslog 事实无效或映射不匹配')
  if (row.raw_evidence !== undefined && (!row.raw_evidence || !row.origin
      || !Number.isSafeInteger(row.raw_evidence.size) || row.raw_evidence.size < 0 || row.raw_evidence.size > 65535
      || !validDigest(row.raw_evidence.sha256) || !validDigest(row.raw_evidence.segment_receipt_sha256))) {
    throw new Error('Syslog 原始报文证据无效')
  }
}

/** Only for a separately opened stopped-copy scope. Stored mappings and received nanoseconds, not inferred role/Radio classification. */
type SyslogPageOptions = { after?: CopySyslogCursor; limit?: number; signal?: AbortSignal }
const SYSLOG_FACTS_PATH = '/api/v2/integer/history-index/syslog-facts'
export function getCopySyslogHistory(selection: SyslogReplaySelection, options: SyslogPageOptions = {}): Promise<CopySyslogPage> {
  return getVerifiedSyslogHistory(selection, 'MANIFEST_BOUND_COMMITTED_FACTS', options)
}
export function getEnrolledSyslogHistory(selection: SyslogReplaySelection, options: SyslogPageOptions = {}): Promise<CopySyslogPage> {
  return getVerifiedSyslogHistory(selection, 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', options)
}
function mappedHistoryQuery(selection: SyslogReplaySelection, evidence: CopySyslogPage['evidence'], { after, limit = 32 }: SyslogPageOptions) {
  const from = syslogHistoryDateNs(selection.from), before = syslogHistoryDateNs(selection.before)
  if (selection.kind !== 'SYSLOG' || ![selection.siteId, selection.deviceId, selection.addressId].every(validIntegerId)
    || ![selection.runId, selection.sessionId].every(value => value === undefined || validIntegerId(value))
    || !/^[0-9a-f]{32}$/.test(selection.launchId) || from >= before || before - from > 31n * 86_400_000_000_000n
    || !Number.isInteger(limit) || limit < 1 || limit > 64) throw new Error('副本 Syslog 查询范围无效')
  const transport=selection.transport ?? '', keyword=selection.keyword ?? ''
  const filtered=Boolean(transport||keyword)
  if (!['','TCP','UDP'].includes(transport)||typeof keyword!=='string'||keyword.length>128||/[\x00-\x1f\x7f]/.test(keyword)
    || filtered&&evidence!=='ENROLLED_TASKS_RAW_FACTS_RECONCILED')throw new Error('Syslog 筛选范围无效')
  const params = new URLSearchParams({ site_id: selection.siteId, requested_launch_id: selection.launchId,
    device_id: selection.deviceId, address_id: selection.addressId, received_from_ns: String(from), received_before_ns: String(before), limit: String(limit) })
  if (selection.runId !== undefined) params.set('run_id', selection.runId)
  if (selection.sessionId !== undefined) params.set('session_id', selection.sessionId)
  if(transport)params.set('transport',transport)
  if(keyword)params.set('keyword',keyword)
  const previous = after ? cursorKey(after, from, before) : undefined
  if (after) {
    params.set('after_received_ns', after.received_ns); params.set('after_session_id', String(after.session_id))
    params.set('after_raw_stream_id', String(after.raw_stream_id)); params.set('after_sequence', String(after.sequence))
  }
  return { params, from, before, limit, transport, keyword, filtered, previous }
}
async function getVerifiedSyslogHistory(selection: SyslogReplaySelection, evidence: CopySyslogPage['evidence'], options: SyslogPageOptions): Promise<CopySyslogPage> {
  const { params, from, before, limit, transport, keyword, filtered, previous: cursor } = mappedHistoryQuery(selection, evidence, options)
  const { signal } = options
  let previous = cursor
  signal?.throwIfAborted()
  const page = await apiRequest<CopySyslogPage>(SYSLOG_FACTS_PATH + '?' + params, { signal, coalesce: false })
  signal?.throwIfAborted()
  if (!page || page.model !== 'netconsole-v2-integer' || page.schema_version !== 1 || integerQuickPingIdText(page.site_id) !== selection.siteId || page.launch_id !== selection.launchId
    || integerQuickPingIdText(page.device_id) !== selection.deviceId || integerQuickPingIdText(page.address_id) !== selection.addressId
    || (page.run_id === undefined ? undefined : integerQuickPingIdText(page.run_id)) !== selection.runId
    || (page.session_id === undefined ? undefined : integerQuickPingIdText(page.session_id)) !== selection.sessionId
    || page.received_from_ns !== String(from) || page.received_before_ns !== String(before) || page.evidence !== evidence || page.coverage !== 'MAPPED_COMMITTED_FACTS_ONLY'
    || !Array.isArray(page.items) || page.items.length > limit || typeof page.has_more !== 'boolean'
    || (filtered ? page.filter?.transport!==transport||page.filter?.keyword!==keyword : page.filter!==undefined)) throw new Error('副本 Syslog 历史范围或证据不匹配')
  for (const row of page.items) {
    assertMappedSyslogFact(row, selection)
    if (transport&&row.transport!==transport || keyword&&(!row.message||!row.message.includes(keyword))) throw new Error('Syslog 筛选结果不匹配')
    const current = cursorKey(row, from, before)
    if (previous && compare(previous, current) >= 0) throw new Error('副本 Syslog 历史顺序无效')
    previous = current
  }
  if (page.has_more ? page.items.length !== limit || !page.next_cursor || !previous || compare(previous, cursorKey(page.next_cursor, from, before)) !== 0 : page.next_cursor !== null) throw new Error('副本 Syslog 历史分页无效')
  return page
}

function enrolledSyslogRawQuery(selection: SyslogReplaySelection, row: MappedSyslogFact, options: SyslogPageOptions) {
  assertMappedSyslogFact(row, selection)
  return exactRawQuery(row, mappedHistoryQuery(selection, 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', options))
}

function exactRawQuery(row: CopySyslogObservation, { params, from, before, previous }: {
  params: URLSearchParams; from: bigint; before: bigint; previous?: bigint[]
}) {
  const cursor = cursorKey(row, from, before)
  const evidence = row.raw_evidence
  if (!evidence || !row.origin || (previous && compare(previous, cursor) >= 0)) throw new Error('Syslog 原始报文范围无效')
  Object.entries({ raw_run_id: row.run_id, raw_segment_id: row.segment_id, raw_session_id: row.session_id,
    raw_stream_id: row.raw_stream_id, raw_sequence: row.sequence, raw_received_ns: row.received_ns,
    raw_origin: row.origin, raw_sha256: evidence.sha256, segment_receipt_sha256: evidence.segment_receipt_sha256,
  }).forEach(([key, value]) => params.set(key, String(value)))
  return { params, evidence }
}

export async function readEnrolledSyslogRaw(selection: SyslogReplaySelection, row: MappedSyslogFact, options: SyslogPageOptions): Promise<Uint8Array> {
  const { params, evidence } = enrolledSyslogRawQuery(selection, row, options)
  const { signal } = options
  signal?.throwIfAborted()
  const runtime = getRuntimeConfig()
  const response = await fetch(resolveApiUrl(SYSLOG_FACTS_PATH + '?' + params), { signal, redirect: 'error',
    credentials: runtime.hostType === 'electron' ? 'include' : 'same-origin',
    headers: runtime.apiToken ? { 'X-NetConsole-Session': runtime.apiToken } : undefined,
  })
  if (!response.ok || response.headers.get('cache-control') !== 'no-store'
      || response.headers.get('content-type')?.split(';', 1)[0].trim() !== 'application/octet-stream'
      || response.headers.get('x-netconsole-raw-payload-sha256') !== evidence.sha256
      || response.headers.get('x-netconsole-raw-receipt-sha256') !== evidence.segment_receipt_sha256) throw new Error('Syslog 原始报文收据未核证')
  const bytes = new Uint8Array(await response.arrayBuffer())
  if (bytes.length !== evidence.size) throw new Error('Syslog 原始报文长度不符')
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const actual = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  if (actual !== evidence.sha256) throw new Error('Syslog 原始报文 SHA-256 校验不符')
  signal?.throwIfAborted()
  return bytes
}

export function enrolledSyslogRawDownloadRequest(
  selection: SyslogReplaySelection, row: MappedSyslogFact, options: SyslogPageOptions = {},
) {
  return rawDownloadRequest(row, enrolledSyslogRawQuery(selection, row, options))
}

function rawDownloadRequest(row: CopySyslogObservation, { params, evidence }: ReturnType<typeof exactRawQuery>) {
  return {
    apiPath: SYSLOG_FACTS_PATH,
    query: Object.fromEntries(params),
    suggestedName: `NetConsole-V2-Syslog-${row.run_id}-${row.session_id}-${row.raw_stream_id}-${row.sequence}.raw`,
    expectedSizeBytes: evidence.size, expectedSha256: evidence.sha256,
  }
}

export type UnassociatedSyslogState = 'UNMAPPED' | 'AMBIGUOUS'
export interface UnassociatedSyslogSelection {
  siteId: string
  launchId: string
  sourceIp: string
  mappingState: UnassociatedSyslogState
  from: string
  before: string
}
export interface UnassociatedSyslogFact extends CopySyslogObservation {
  device_id: null
  address_id: null
  mapping_state: UnassociatedSyslogState
}
export interface UnassociatedSyslogPage extends Omit<CopySyslogPage, 'device_id' | 'address_id' | 'coverage' | 'items'> {
  source_ip: string
  mapping_state: UnassociatedSyslogState
  coverage: 'UNASSOCIATED_COMMITTED_FACTS_ONLY'
  items: UnassociatedSyslogFact[]
}

export function getCopyUnassociatedSyslogHistory(selection: UnassociatedSyslogSelection, options: SyslogPageOptions = {}) {
  return getVerifiedUnassociatedSyslogHistory(selection, options, 'MANIFEST_BOUND_COMMITTED_FACTS')
}
export function getEnrolledUnassociatedSyslogHistory(selection: UnassociatedSyslogSelection, options: SyslogPageOptions = {}) {
  return getVerifiedUnassociatedSyslogHistory(selection, options, 'ENROLLED_TASKS_RAW_FACTS_RECONCILED')
}

function assertUnassociatedSyslogFact(row: UnassociatedSyslogFact, selection: UnassociatedSyslogSelection) {
  assertCopySyslogObservation(row)
  if (row.source_ip !== selection.sourceIp || row.mapping_state !== selection.mappingState || row.device_id !== null || row.address_id !== null)
    throw new Error('副本未关联 Syslog 保存状态或来源不匹配')
}

export function enrolledUnassociatedSyslogRawDownloadRequest(
  selection: UnassociatedSyslogSelection, row: UnassociatedSyslogFact, options: SyslogPageOptions = {},
) {
  assertUnassociatedSyslogFact(row, selection)
  return rawDownloadRequest(row, exactRawQuery(row, unassociatedHistoryQuery(selection, options)))
}

function unassociatedHistoryQuery(selection: UnassociatedSyslogSelection, {after, limit = 32}: SyslogPageOptions) {
  const from = syslogHistoryDateNs(selection.from), before = syslogHistoryDateNs(selection.before)
  if (!validIntegerId(selection.siteId) || !/^[0-9a-f]{32}$/.test(selection.launchId)
      || !/^[0-9a-f:.]{1,45}$/.test(selection.sourceIp) || !['UNMAPPED', 'AMBIGUOUS'].includes(selection.mappingState)
      || from >= before || before - from > 31n * 86_400_000_000_000n
      || !Number.isInteger(limit) || limit < 1 || limit > 64) throw new Error('副本未关联 Syslog 查询范围无效')
  const params = new URLSearchParams({site_id:selection.siteId, requested_launch_id:selection.launchId,
    source_ip:selection.sourceIp, mapping_state:selection.mappingState, received_from_ns:String(from), received_before_ns:String(before),limit:String(limit)})
  const previous = after ? cursorKey(after, from, before) : undefined
  if (after) {
    params.set('after_received_ns', after.received_ns); params.set('after_session_id', String(after.session_id))
    params.set('after_raw_stream_id', String(after.raw_stream_id)); params.set('after_sequence', String(after.sequence))
  }
  return { params, from, before, limit, previous }
}

async function getVerifiedUnassociatedSyslogHistory(
  selection: UnassociatedSyslogSelection, options: SyslogPageOptions, evidence: CopySyslogPage['evidence'],
): Promise<UnassociatedSyslogPage> {
  const { params, from, before, limit, previous: cursor } = unassociatedHistoryQuery(selection, options)
  let previous = cursor
  const { signal } = options
  const page = await apiRequest<UnassociatedSyslogPage>(`/api/v2/integer/history-index/syslog-unassociated-facts?${params}`, {signal, coalesce:false})
  if (!page || page.model !== 'netconsole-v2-integer' || page.schema_version !== 1 || integerQuickPingIdText(page.site_id) !== selection.siteId
      || page.launch_id !== selection.launchId || page.source_ip !== selection.sourceIp || page.mapping_state !== selection.mappingState
      || page.received_from_ns !== String(from) || page.received_before_ns !== String(before)
      || page.evidence !== evidence || page.coverage !== 'UNASSOCIATED_COMMITTED_FACTS_ONLY'
      || !Array.isArray(page.items) || page.items.length > limit || typeof page.has_more !== 'boolean') throw new Error('副本未关联 Syslog 范围或证据不匹配')
  for (const row of page.items) {
    assertUnassociatedSyslogFact(row, selection)
    const current = cursorKey(row, from, before)
    if (previous && compare(previous,current) >= 0) throw new Error('副本 Syslog 历史顺序无效')
    previous = current
  }
  if (page.has_more ? page.items.length !== limit || !page.next_cursor || !previous || compare(previous,cursorKey(page.next_cursor,from,before)) !== 0 : page.next_cursor !== null)
    throw new Error('副本 Syslog 历史分页无效')
  return page
}
