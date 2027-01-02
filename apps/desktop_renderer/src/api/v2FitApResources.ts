import { apiRequest } from './client'
import type { IntegerWireId } from './v2IntegerCatalog'

export interface FitApResourceScope {
  siteId: IntegerWireId
  launchId: string
  acId: IntegerWireId
  addressId: IntegerWireId
}

export interface FitApResourceCurrent {
  site_id: IntegerWireId
  launch_id: string
  ac_id: IntegerWireId
  address_id: IntegerWireId
  status: 'absent' | 'observed'
  source_id: IntegerWireId | null
  generation_id: IntegerWireId | null
  observed_at_ns: string | null
  evidence: string | null
  items: Record<string, unknown>[]
  group_names: string[]
  total_count: number
  filtered_total_count: number
  reported_states: { running:number; offline:number; other_known:number; unknown:number } | null
  next_cursor: string | null
}

export interface FitApResourceDetail {
  site_id: IntegerWireId
  launch_id: string
  ac_id: IntegerWireId
  address_id: IntegerWireId
  fit_ap_id: IntegerWireId
  ac_name: string
  ap_name: string
  status: 'unknown' | 'ambiguous' | 'observed'
  reason: string | null
  source_id: IntegerWireId | null
  generation_id: IntegerWireId | null
  observed_at_ns: string | null
  evidence: string | null
  resource: Record<string, unknown> | null
}

export interface FitApResourceGroupFilter { groupName?: string; ungrouped?: boolean }

function exactId(value: unknown): string {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return String(value)
  if (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n) return value
  throw new Error('AC FIT-AP 资源整数身份无效')
}

function scopeParams(scope: FitApResourceScope, cursor?: string, groupFilter?: FitApResourceGroupFilter, search = ''): URLSearchParams {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('AC FIT-AP 资源启动范围无效')
  const params = new URLSearchParams({
    site_id: exactId(scope.siteId), requested_launch_id: scope.launchId,
    ac_id: exactId(scope.acId), address_id: exactId(scope.addressId), limit: '1000',
  })
  if (cursor !== undefined) {
    parseCursor(cursor)
    params.set('cursor', cursor)
  }
  if (groupFilter?.groupName !== undefined) {
    if (!groupFilter.groupName.trim() || groupFilter.ungrouped) throw new Error('AC FIT-AP 资源分组筛选无效')
    params.set('group_name', groupFilter.groupName)
  } else if (groupFilter?.ungrouped) {
    params.set('ungrouped', 'true')
  }
  if (search.trim()) params.set('search', search.trim())
  return params
}

function parseCursor(cursor: string): { proof: string; offset: number } {
  const parsed = /^([a-f0-9]{64}):([1-9][0-9]{0,8})$/.exec(cursor)
  if (!parsed) throw new Error('AC FIT-AP 资源分页游标无效')
  return { proof: parsed[1], offset: Number(parsed[2]) }
}

export function fitApResourceCurrentPath(scope: FitApResourceScope, cursor?: string, groupFilter?: FitApResourceGroupFilter, search = ''): string {
  return `/api/v2/integer/catalog/ac-fit-ap-resources?${scopeParams(scope, cursor, groupFilter, search)}`
}

function validReportedStates(value: FitApResourceCurrent['reported_states'], total:number): boolean {
  if (!value || typeof value !== 'object' || Object.keys(value).length !== 4) return false
  const counts=[value.running,value.offline,value.other_known,value.unknown]
  return counts.every(count=>Number.isSafeInteger(count)&&count>=0)&&counts.reduce((sum,count)=>sum+count,0)===total
}

export function assertFitApResourceCurrent(scope: FitApResourceScope, value: FitApResourceCurrent, cursor?: string): void {
  const prior = cursor === undefined ? undefined : parseCursor(cursor)
  const offset = prior?.offset ?? 0
  if (
    exactId(value?.site_id) !== exactId(scope.siteId) || value.launch_id !== scope.launchId
    || exactId(value.ac_id) !== exactId(scope.acId) || exactId(value.address_id) !== exactId(scope.addressId)
    || !['absent', 'observed'].includes(value.status) || !Array.isArray(value.items) || value.items.length > 1000
    || !Array.isArray(value.group_names) || value.group_names.some(name => typeof name !== 'string' || !name.trim())
    || new Set(value.group_names).size !== value.group_names.length
    || !Number.isSafeInteger(value.total_count) || value.total_count < 0
    || !Number.isSafeInteger(value.filtered_total_count) || value.filtered_total_count < offset + value.items.length
    || value.filtered_total_count > value.total_count
    || (value.next_cursor === null ? offset + value.items.length !== value.filtered_total_count
      : typeof value.next_cursor !== 'string' || !value.items.length || offset + value.items.length >= value.filtered_total_count)
    || (value.status === 'observed' ? !validReportedStates(value.reported_states,value.total_count) : value.reported_states !== null)
    || (value.status === 'absent'
      ? value.source_id !== null || value.generation_id !== null || value.observed_at_ns !== null || value.evidence !== null || value.items.length !== 0 || value.total_count !== 0 || value.filtered_total_count !== 0 || value.group_names.length !== 0 || value.next_cursor !== null || prior !== undefined
      : !exactId(value.source_id) || !exactId(value.generation_id)
        || typeof value.observed_at_ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(value.observed_at_ns) || BigInt(value.observed_at_ns) > 9223372036854775807n
        || typeof value.evidence !== 'string' || !/^[a-f0-9]{64}$/.test(value.evidence)
        || value.items.some(item => !item || typeof item !== 'object' || Array.isArray(item)))
  ) throw new Error('AC FIT-AP 资源当前事实范围无效')
  if (value.next_cursor !== null) {
    const next = parseCursor(value.next_cursor)
    if (next.offset !== offset + value.items.length || (prior && next.proof !== prior.proof)) {
      throw new Error('AC FIT-AP 资源分页事实范围无效')
    }
  }
}

export async function getFitApResourceCurrent(scope: FitApResourceScope, signal?: AbortSignal, cursor?: string, groupFilter?: FitApResourceGroupFilter, search = ''): Promise<FitApResourceCurrent> {
  const value = await apiRequest<FitApResourceCurrent>(fitApResourceCurrentPath(scope, cursor, groupFilter, search), { signal, coalesce: false })
  assertFitApResourceCurrent(scope, value, cursor)
  return value
}

type RetiredFitApInstallation = {
  retired_device_id: IntegerWireId
  retired_address_id: IntegerWireId
  retired_mac: string
  retired_serial_number: string
}

type FitApRegistration =
  | { status: 'registered' | 'already_registered'; device_id: IntegerWireId; address_id: IntegerWireId }
  | ({ status: 'replacement_confirmation_required' } & RetiredFitApInstallation)

export async function registerDiscoveredFitAp(
  scope: FitApResourceScope, current: FitApResourceCurrent,
  endpoint: { role: 'PRIMARY' | 'BACKUP'; address: string },
  ap: { name: string; address: string; mac: string; serial: string },
  replacement?: string | RetiredFitApInstallation,
): Promise<FitApRegistration> {
  const params = new URLSearchParams({ site_id: exactId(scope.siteId), requested_launch_id: scope.launchId })
  if (current.status !== 'observed' || current.launch_id !== scope.launchId || exactId(current.site_id) !== exactId(scope.siteId)
    || exactId(current.ac_id) !== exactId(scope.acId) || exactId(current.address_id) !== exactId(scope.addressId)) {
    throw new Error('FIT-AP 登记观测范围已变更')
  }
  const result = await apiRequest<FitApRegistration & { site_id: IntegerWireId; launch_id: string }>(`/api/v2/integer/catalog/ac-fit-ap-resources/register?${params}`, {
    method: 'POST',
    body: JSON.stringify({
      ac_id: exactId(scope.acId), address_id: exactId(scope.addressId), ...endpoint,
      source_id: exactId(current.source_id), generation_id: exactId(current.generation_id),
      observed_at_ns: current.observed_at_ns, evidence: current.evidence,
      ap_name: ap.name, ap_ip: ap.address, ap_mac: ap.mac, serial_number: ap.serial,
      ...(typeof replacement === 'string' ? { retired_device_id: exactId(replacement) } : replacement && {
        retired_device_id: exactId(replacement.retired_device_id), retired_address_id: exactId(replacement.retired_address_id),
        retired_mac: replacement.retired_mac, retired_serial_number: replacement.retired_serial_number,
      }),
    }),
  })
  if (exactId(result.site_id) !== exactId(scope.siteId) || result.launch_id !== scope.launchId) throw new Error('FIT-AP 登记回读未确认')
  if (result.status === 'replacement_confirmation_required') {
    if (typeof replacement !== 'string' || exactId(result.retired_device_id) !== replacement
      || typeof result.retired_mac !== 'string' || !/^[0-9a-f]{12}$/.test(result.retired_mac)
      || typeof result.retired_serial_number !== 'string' || !result.retired_serial_number.trim()) {
      throw new Error('退役 FIT-AP 确认范围无效')
    }
    return {
      status: result.status, retired_device_id: exactId(result.retired_device_id),
      retired_address_id: exactId(result.retired_address_id), retired_mac: result.retired_mac,
      retired_serial_number: result.retired_serial_number,
    }
  }
  if (!['registered', 'already_registered'].includes(result.status)) throw new Error('FIT-AP 登记回读未确认')
  return { status: result.status, device_id: exactId(result.device_id), address_id: exactId(result.address_id) }
}

export async function getFitApResourceDetail(
  scope: FitApResourceScope & { fitApId: IntegerWireId }, current?: FitApResourceCurrent, signal?: AbortSignal,
): Promise<FitApResourceDetail> {
  const params = new URLSearchParams({
    site_id: exactId(scope.siteId), requested_launch_id: scope.launchId, ac_id: exactId(scope.acId),
    address_id: exactId(scope.addressId), fit_ap_id: exactId(scope.fitApId),
  })
  if (current && (exactId(current.site_id) !== exactId(scope.siteId) || current.launch_id !== scope.launchId
    || exactId(current.ac_id) !== exactId(scope.acId) || exactId(current.address_id) !== exactId(scope.addressId))) {
    throw new Error('V2 FIT-AP 详情范围无效')
  }
  if (current?.status === 'observed') {
    if (!current.source_id || !current.generation_id || !current.observed_at_ns || !current.evidence) {
      throw new Error('AC 资源观测证据不完整')
    }
    params.set('source_id', exactId(current.source_id))
    params.set('generation_id', exactId(current.generation_id))
    params.set('observed_at_ns', current.observed_at_ns)
    params.set('evidence', current.evidence)
  }
  const value = await apiRequest<FitApResourceDetail>(
    `/api/v2/integer/catalog/ac-fit-ap-resources/detail?${params}`, { signal, coalesce: false },
  )
  if (exactId(value?.site_id) !== exactId(scope.siteId) || value.launch_id !== scope.launchId
    || exactId(value.ac_id) !== exactId(scope.acId) || exactId(value.address_id) !== exactId(scope.addressId)
    || exactId(value.fit_ap_id) !== exactId(scope.fitApId) || typeof value.ac_name !== 'string'
    || typeof value.ap_name !== 'string' || !['unknown', 'ambiguous', 'observed'].includes(value.status)
    || (current?.status === 'observed' && (exactId(value.source_id) !== exactId(current.source_id)
      || exactId(value.generation_id) !== exactId(current.generation_id)
      || value.observed_at_ns !== current.observed_at_ns || value.evidence !== current.evidence))
    || (value.status === 'observed' ? !value.resource || typeof value.resource !== 'object'
      || !exactId(value.source_id) || !exactId(value.generation_id)
      || typeof value.observed_at_ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(value.observed_at_ns)
      || BigInt(value.observed_at_ns) > 9223372036854775807n || typeof value.evidence !== 'string' || !/^[a-f0-9]{64}$/.test(value.evidence)
      : value.resource !== null)) throw new Error('V2 FIT-AP 详情范围无效')
  return value
}

export type FitApAcWebSelection = FitApResourceScope & { role: 'PRIMARY' | 'BACKUP'; address: string }

export async function getFitApAcWebTarget(scope: FitApAcWebSelection, signal?: AbortSignal): Promise<string> {
  const params = scopeParams(scope)
  params.delete('limit')
  const value = await apiRequest<{
    site_id: IntegerWireId; launch_id: string; ac_id: IntegerWireId; address_id: IntegerWireId;
    role: string; address: string; url: string;
  }>(
    '/api/v2/integer/catalog/ac-web-target?' + params, { signal, coalesce: false },
  )
  const address = scope.address
  const ipv6 = address.includes(':')
  const host = ipv6 ? '[' + address + ']' : address
  if (exactId(value?.site_id) !== exactId(scope.siteId) || value.launch_id !== scope.launchId
    || exactId(value.ac_id) !== exactId(scope.acId) || exactId(value.address_id) !== exactId(scope.addressId)
    || value.role !== scope.role || value.address !== address
    || !(ipv6 ? /^[0-9a-f:.]+$/ : /^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$/).test(address)
    || value.url !== 'https://' + host + ':443' || new URL(value.url).hostname !== host) {
    throw new Error('AC Web 目标范围无效')
  }
  return value.url
}

export interface FitApUnauthenticatedRow {
  ap_name:string
  apid:string
  state_raw:string
  model:string
  serial_number:string
  dev_type:string
  work_mode:string
  ap_mac:string|null
}
export type FitApUnauthenticatedSelection = {
  role:'PRIMARY'|'BACKUP'
  address:string
  sourceId:IntegerWireId
  generationId:IntegerWireId
  observedAtNs:string
  evidence:string
}
export interface FitApUnauthenticatedPage {
  site_id:IntegerWireId
  launch_id:string
  ac_id:IntegerWireId
  address_id:IntegerWireId
  role:FitApUnauthenticatedSelection['role']
  address:string
  source_id:IntegerWireId
  generation_id:IntegerWireId
  observed_at_ns:string
  evidence:string
  status:'unknown'|'observed'
  reason:'not_captured'|'unsupported_or_rejected'|'unparseable'|'count_mismatch'|'evidence_unavailable'|'peer_evidence'|null
  items:FitApUnauthenticatedRow[]
  total_count:number|null
  next_offset:number|null
}

export async function getFitApUnauthenticatedCurrent(scope:FitApResourceScope, selected:FitApUnauthenticatedSelection,
    offset=0, signal?:AbortSignal):Promise<FitApUnauthenticatedPage> {
  if (!['PRIMARY','BACKUP'].includes(selected.role)||typeof selected.address!=='string'||!selected.address||selected.address.length>45
      ||exactId(selected.observedAtNs)!==selected.observedAtNs||!/^[a-f0-9]{64}$/.test(selected.evidence)
      ||!Number.isSafeInteger(offset)||offset<0||offset>1_000_000) throw new Error('AC 未认证 AP 观测范围无效')
  const query=scopeParams(scope)
  query.set('role',selected.role)
  query.set('address',selected.address)
  query.set('source_id',exactId(selected.sourceId))
  query.set('generation_id',exactId(selected.generationId))
  query.set('observed_at_ns',selected.observedAtNs)
  query.set('evidence',selected.evidence)
  query.set('offset',String(offset))
  query.set('limit','100')
  const value=await apiRequest<FitApUnauthenticatedPage>(`/api/v2/integer/catalog/ac-fit-ap-resources/unauthenticated?${query}`,{signal,coalesce:false})
  if (exactId(value?.site_id)!==exactId(scope.siteId)||value.launch_id!==scope.launchId
    ||exactId(value.ac_id)!==exactId(scope.acId)||exactId(value.address_id)!==exactId(scope.addressId)
    ||value.role!==selected.role||value.address!==selected.address||exactId(value.source_id)!==exactId(selected.sourceId)
    ||exactId(value.generation_id)!==exactId(selected.generationId)||value.observed_at_ns!==selected.observedAtNs||value.evidence!==selected.evidence
    ||!Array.isArray(value.items)||value.items.length>100
    ||(value.status==='unknown'
      ? !['not_captured','unsupported_or_rejected','unparseable','count_mismatch','evidence_unavailable','peer_evidence'].includes(value.reason||'')
        ||offset!==0||value.items.length!==0||value.total_count!==null||value.next_offset!==null
      : value.status!=='observed'||value.reason!==null||value.total_count===null||!Number.isSafeInteger(value.total_count)
        ||value.total_count<offset+value.items.length
        ||(value.next_offset===null?offset+value.items.length!==value.total_count:
          value.items.length===0||value.next_offset!==offset+value.items.length||value.next_offset>=value.total_count)
        ||value.items.some(row=>!row||typeof row!=='object'||!['ap_name','apid','state_raw','model','serial_number','dev_type','work_mode'].every(
          key=>typeof row[key as keyof FitApUnauthenticatedRow]==='string')||!(row.ap_mac===null||typeof row.ap_mac==='string'))))
    throw new Error('AC 未认证 AP 返回观测范围无效')
  return value
}
