type IntegerWireId = number | string

export const TRACKSIDE_AP_COLUMNS = [
  ['site', '站点'], ['device_name', '车站交换机'], ['switch_vendor', '交换机厂商'],
  ['interface_name', '接口'], ['link_status', '链路'], ['ap_mac', 'AP MAC'], ['ap_name', 'AP名称'],
  ['switch_rx_power', '交换机侧收光光衰'], ['switch_optical_status', '交换机侧光衰状态'],
  ['ap_rx_power', 'AP侧收光光衰'], ['ap_optical_status', 'AP侧光衰状态'], ['updated_at', '业务更新时间'],
] as const
export type TracksideApColumn = typeof TRACKSIDE_AP_COLUMNS[number][0]

export interface TracksideApBusinessScope { siteId: IntegerWireId; launchId: string }
export interface TracksideApFilters {
  apName?: string; station?: string; stationId?: IntegerWireId
  organizationId?: IntegerWireId; includeDescendants?: boolean
}
export interface TracksideApOrganization {
  org_id: IntegerWireId
  name: string
  kind: 'line' | 'station' | 'depot' | 'parking_yard' | 'other'
}
export interface TracksideApPlacement {
  site_id: IntegerWireId
  launch_id: string
  fit_ap_id: IntegerWireId
  ap_name: string
  organization: TracksideApOrganization | null
  planning_count: number
  items: {
    segment_id: IntegerWireId
    from_organization: TracksideApOrganization
    to_organization: TracksideApOrganization
    direction: string
    organization_relation: 'unassigned' | 'endpoint' | 'not_endpoint'
  }[]
  next_cursor: IntegerWireId | null
}
export interface TracksideApBusinessRow {
  fit_ap_id: IntegerWireId
  ac_id: IntegerWireId | null
  switch_device_id?: IntegerWireId | null
  switch_address_id?: IntegerWireId | null
  planning_state: 'segment_recorded' | 'not_recorded'
  planning_count?: number
  organization?: TracksideApOrganization | null
  association_state: 'reported_ip_match' | 'ambiguous' | 'not_observed' | 'unavailable'
  ap_optical_state: 'observed' | 'rx_unavailable' | 'ambiguous' | 'not_observed' | 'unavailable'
  lldp_observed_at_ns: string | null
  ap_optical_observed_at_ns: string | null
  switch_port_observed_at_ns?: string | null
  site: string | null
  device_name: string | null
  switch_vendor: string | null
  switch_vendor_source?: 'USER_CONFIRMED' | null
  switch_vendor_updated_at_ns?: string | null
  interface_name: string | null
  link_status: string | null
  ap_mac: string | null
  ap_name: string
  switch_rx_power: number | null
  switch_optical_status: string | null
  ap_rx_power: number | null
  ap_optical_status: string | null
  updated_at: string | null
}
export interface TracksideApEvidenceFilters {
  opticalState?: TracksideApBusinessRow['ap_optical_state']
  associationState?: TracksideApBusinessRow['association_state']
  reportedQuery?: string
  rxThresholdDbm?: number
  opticalAnomalyOnly?: boolean
}
export interface TracksideApBusinessPage {
  site_id: IntegerWireId
  launch_id: string
  items: TracksideApBusinessRow[]
  next_cursor: IntegerWireId | null
  facts_status: 'available' | 'unavailable'
  verified_zero_switch_observations: number | null
  scanned_count?: number
  rx_threshold_dbm?: number
}

export interface TracksideApInventorySummary {
  site_id: IntegerWireId
  launch_id: string
  inventory_count: number
  planned_count: number
  assigned_station_count: number
  linked_ac_count: number
}

export type TracksideApReportedState = 'running'|'offline'|'other_known'|'unknown'
export interface TracksideApReportedItem {
  fit_ap_id: IntegerWireId
  ap_name: string
  station: string|null
  ac_id: IntegerWireId|null
  state: TracksideApReportedState
  reason: 'reported'|'unlinked'|'not_observed'|'ambiguous'
  observed_at_ns: string|null
  ac_address_id: IntegerWireId|null
  ac_role: 'PRIMARY'|'BACKUP'|null
  ac_address: string|null
}
export interface TracksideApReportedPage {
  site_id: IntegerWireId
  launch_id: string
  inventory_count: number
  reported_count: number
  counts:Record<TracksideApReportedState,number>
  first_observed_at_ns: string|null
  last_observed_at_ns: string|null
  items: TracksideApReportedItem[]
  next_cursor: IntegerWireId|null
}

export function tracksideApReportedStatesPath(scope:TracksideApBusinessScope,filters:TracksideApFilters={},after?:IntegerWireId):string {
  const params=tracksideFilterParams(scope,filters)
  if(after!==undefined)params.set('after_id',tracksideApId(after))
  return '/api/v2/integer/catalog/trackside-ap/reported-states?'+params
}
export function assertTracksideApReportedPage(scope:TracksideApBusinessScope,page:TracksideApReportedPage,after?:IntegerWireId):void {
  const fail=()=>{throw new Error('AC 报告状态范围或证据无效')}
  const keys=['running','offline','other_known','unknown'] as const
  if(!page||tracksideApId(page.site_id)!==tracksideApId(scope.siteId)||page.launch_id!==scope.launchId
    ||!Number.isSafeInteger(page.inventory_count)||page.inventory_count<0||page.inventory_count>10000
    ||!Number.isSafeInteger(page.reported_count)||page.reported_count<0||page.reported_count>page.inventory_count
    ||!page.counts||Object.keys(page.counts).length!==4||keys.some(key=>!Number.isSafeInteger(page.counts[key])||page.counts[key]<0)
    ||keys.reduce((sum,key)=>sum+page.counts[key],0)!==page.inventory_count
    ||page.inventory_count-page.counts.unknown>page.reported_count
    ||!Array.isArray(page.items)||page.items.length>40||page.items.length>page.inventory_count)fail()
  const stamp=(value:string|null):bigint=>BigInt(tracksideApId(value))
  if(page.reported_count?(page.first_observed_at_ns===null||page.last_observed_at_ns===null
    ||stamp(page.first_observed_at_ns)>stamp(page.last_observed_at_ns))
    :page.first_observed_at_ns!==null||page.last_observed_at_ns!==null)fail()
  let last=after===undefined?0n:BigInt(tracksideApId(after))
  const pageCounts={running:0,offline:0,other_known:0,unknown:0}
  let pageReported=0
  for(const row of page.items){
    const id=BigInt(tracksideApId(row.fit_ap_id))
    if(id<=last||typeof row.ap_name!=='string'||!row.ap_name||row.station!==null&&typeof row.station!=='string'
      ||!keys.includes(row.state)||!['reported','unlinked','not_observed','ambiguous'].includes(row.reason))fail()
    last=id
    pageCounts[row.state]++
    if(row.ac_id!==null)tracksideApId(row.ac_id)
    if(row.reason==='reported'){
      pageReported++
      if(row.ac_id===null||row.ac_address_id===null||row.observed_at_ns===null||!['PRIMARY','BACKUP'].includes(String(row.ac_role))
        ||typeof row.ac_address!=='string'||!row.ac_address||stamp(row.observed_at_ns)<stamp(page.first_observed_at_ns)
        ||stamp(row.observed_at_ns)>stamp(page.last_observed_at_ns))fail()
      tracksideApId(row.ac_address_id)
    }else if(row.state!=='unknown'||row.observed_at_ns!==null||row.ac_address_id!==null||row.ac_role!==null||row.ac_address!==null)fail()
  }
  if(keys.some(key=>pageCounts[key]>page.counts[key])||pageReported>page.reported_count)fail()
  if(page.next_cursor!==null&&(page.items.length!==40||tracksideApId(page.next_cursor)!==String(last)))fail()
}

const PAGE_LIMIT = 40
export function tracksideApId(value: unknown): string {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return String(value)
  if (typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n) return value
  throw new Error('轨旁 AP 整数身份无效')
}
function tracksideFilterParams(scope: TracksideApBusinessScope, filters: TracksideApFilters): URLSearchParams {
  if (!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('轨旁 AP 启动范围无效')
  const params = new URLSearchParams({ site_id: tracksideApId(scope.siteId), requested_launch_id: scope.launchId })
  if (filters.apName) params.set('ap_name', filters.apName)
  if (filters.station && filters.stationId !== undefined) throw new Error('站点名称与身份不能同时筛选')
  if ((filters.station || filters.stationId !== undefined) && filters.organizationId !== undefined
    || filters.includeDescendants && filters.organizationId === undefined) throw new Error('组织范围不能与站点筛选混合')
  if (filters.organizationId !== undefined) {
    params.set('organization_id', tracksideApId(filters.organizationId))
    if (filters.includeDescendants) params.set('include_descendants', '1')
  }
  if (filters.station) params.set('station', filters.station)
  if (filters.stationId !== undefined) params.set('station_id', tracksideApId(filters.stationId))
  return params
}
const FULL_MAC = /^(?:(?:[a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}|(?:[a-fA-F0-9]{4}[-.]){2}[a-fA-F0-9]{4}|[a-fA-F0-9]{12})$/
function reportedQueryMatches(row:TracksideApBusinessRow, query:string):boolean {
  if(row.association_state!=='reported_ip_match')return false
  if(FULL_MAC.test(query))return typeof row.ap_mac==='string'&&row.ap_mac.replace(/[-:.]/g,'').toLowerCase()===query.replace(/[-:.]/g,'').toLowerCase()
  return [row.device_name,row.interface_name,row.ap_mac].some(value=>typeof value==='string'&&value.toLowerCase().includes(query.toLowerCase()))
}
function applyEvidenceFilters(params:URLSearchParams, filters:TracksideApEvidenceFilters) {
  if(filters.rxThresholdDbm!==undefined){
    if(typeof filters.rxThresholdDbm!=='number'||!Number.isFinite(filters.rxThresholdDbm))throw new Error('收光阈值无效')
    params.set('rx_threshold_dbm',String(filters.rxThresholdDbm))
  }
  if(filters.opticalAnomalyOnly){
    if(filters.rxThresholdDbm===undefined)throw new Error('请先应用收光阈值')
    params.set('optical_anomaly_only','1')
  }

  if(filters.reportedQuery!==undefined){
    const value=filters.reportedQuery
    if(typeof value!=='string'||!value||value.trim()!==value||[...value].length>200||/[\x00-\x1f]/.test(value))throw new Error('交换机/接口/MAC检索无效')
    params.set('reported_query',value)
  }
  if (filters.opticalState !== undefined) {
    if (!Object.hasOwn(TRACKSIDE_OPTICAL_EVIDENCE_LABELS, filters.opticalState)) throw new Error('光衰筛选无效')
    params.set('optical_state',filters.opticalState)
  }
  if (filters.associationState !== undefined) {
    if (!Object.hasOwn(TRACKSIDE_ASSOCIATION_EVIDENCE_LABELS,filters.associationState)) throw new Error('关联筛选无效')
    params.set('association_state',filters.associationState)
  }
}
export function tracksideApWorkbookQuery(scope:TracksideApBusinessScope,selection:({ids:IntegerWireId[];rxThresholdDbm?:number})|({filters:TracksideApFilters}&TracksideApEvidenceFilters)):Record<string,string>{
  if('ids' in selection){
    const ids=selection.ids.map(tracksideApId)
    if(!ids.length||ids.length>64||new Set(ids).size!==ids.length)throw new Error('每份勾选报告最多64个明确 AP')
    const params=tracksideFilterParams(scope,{})
    applyEvidenceFilters(params,{rxThresholdDbm:selection.rxThresholdDbm})
    return Object.fromEntries([...params,['mode','selected'],['selected_ids',ids.join(',')]])
  }
  const params=tracksideFilterParams(scope,selection.filters)
  applyEvidenceFilters(params,selection)
  if(!['ap_name','station','station_id','organization_id','reported_query','optical_anomaly_only'].some(k=>params.has(k)))throw new Error('请先应用明确筛选范围')
  params.set('mode','filtered')
  return Object.fromEntries(params)
}
export function tracksideApPath(scope: TracksideApBusinessScope, after?: IntegerWireId, filters: TracksideApFilters & TracksideApEvidenceFilters = {}): string {
  const params = tracksideFilterParams(scope, filters)
  applyEvidenceFilters(params,filters)
  params.set('limit', String(PAGE_LIMIT))
  if (after !== undefined) params.set('after_id', tracksideApId(after))
  return `/api/v2/integer/catalog/trackside-ap?${params}`
}
export function tracksideApSummaryPath(scope: TracksideApBusinessScope, filters: TracksideApFilters = {}): string {
  return `/api/v2/integer/catalog/trackside-ap/summary?${tracksideFilterParams(scope, filters)}`
}
export function tracksideApPlacementPath(scope: TracksideApBusinessScope, fitApId: IntegerWireId, after?: IntegerWireId): string {
  const params = tracksideFilterParams(scope, {})
  params.set('fit_ap_id', tracksideApId(fitApId))
  params.set('limit', String(PAGE_LIMIT))
  if (after !== undefined) params.set('after_id', tracksideApId(after))
  return `/api/v2/integer/catalog/trackside-ap/placement?${params}`
}
function assertTracksideOrganization(organization: TracksideApOrganization): void {
  tracksideApId(organization.org_id)
  if (typeof organization.name !== 'string' || !organization.name
    || !['line', 'station', 'depot', 'parking_yard', 'other'].includes(organization.kind)) throw new Error('AP 组织归属无效')
}
export function assertTracksideApPlacement(
  scope: TracksideApBusinessScope, fitApId: IntegerWireId, result: TracksideApPlacement, after?: IntegerWireId,
): void {
  if (!result || tracksideApId(result.site_id) !== tracksideApId(scope.siteId)
    || result.launch_id !== scope.launchId || tracksideApId(result.fit_ap_id) !== tracksideApId(fitApId)
    || typeof result.ap_name !== 'string' || !result.ap_name || !Number.isSafeInteger(result.planning_count)
    || result.planning_count < 0 || !Array.isArray(result.items) || result.items.length > PAGE_LIMIT
    || result.items.length > result.planning_count) throw new Error('轨旁规划范围或数量无效')
  if (result.organization !== null) assertTracksideOrganization(result.organization)
  let last = after === undefined ? 0n : BigInt(tracksideApId(after))
  for (const segment of result.items) {
    const id = BigInt(tracksideApId(segment.segment_id))
    assertTracksideOrganization(segment.from_organization)
    assertTracksideOrganization(segment.to_organization)
    const start = tracksideApId(segment.from_organization.org_id), end = tracksideApId(segment.to_organization.org_id)
    const direct = result.organization === null ? null : tracksideApId(result.organization.org_id)
    const relation = direct === null ? 'unassigned' : direct === start || direct === end ? 'endpoint' : 'not_endpoint'
    if (id <= last || start === end || typeof segment.direction !== 'string' || !segment.direction
      || segment.organization_relation !== relation) throw new Error('轨旁规划关系无效')
    last = id
  }
  if (result.next_cursor === null) {
    if (after === undefined && result.planning_count !== result.items.length) throw new Error('轨旁规划分页不完整')
  } else if (!result.items.length || BigInt(tracksideApId(result.next_cursor)) !== last) {
    throw new Error('轨旁规划分页游标无效')
  }
}

export function assertTracksideApSummary(scope: TracksideApBusinessScope, summary: TracksideApInventorySummary): void {
  const total = summary?.inventory_count
  if (!summary || tracksideApId(summary.site_id) !== tracksideApId(scope.siteId) || summary.launch_id !== scope.launchId
    || !Number.isSafeInteger(total) || total < 0
    || ![summary.planned_count, summary.assigned_station_count, summary.linked_ac_count]
      .every((count) => Number.isSafeInteger(count) && count >= 0 && count <= total)) {
    throw new Error('轨旁 AP 资源统计范围或数量无效')
  }
}

const timestamp = (value: unknown): boolean => value === null || (
  typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n
)
const nullableText = (value: unknown): boolean => value === null || typeof value === 'string'
const nullablePower = (value: unknown): boolean => value === null || (typeof value === 'number' && Number.isFinite(value))

export function assertTracksideApPage(
  scope: TracksideApBusinessScope, page: TracksideApBusinessPage, after?: IntegerWireId,
  filters: TracksideApEvidenceFilters = {},
): void {
  const filtered = filters.opticalState !== undefined || filters.associationState !== undefined || filters.reportedQuery !== undefined || filters.opticalAnomalyOnly === true
  const available = page?.facts_status === 'available'
  if (
    !page || tracksideApId(page.site_id) !== tracksideApId(scope.siteId) || page.launch_id !== scope.launchId
    || !Array.isArray(page.items) || page.items.length > PAGE_LIMIT
    || (available ? !Number.isSafeInteger(page.verified_zero_switch_observations)
      || (page.verified_zero_switch_observations as number) < 0
      : page.facts_status !== 'unavailable' || page.verified_zero_switch_observations !== null)
  ) throw new Error('轨旁 AP 页面范围或事实状态无效')
  if(page.rx_threshold_dbm!==filters.rxThresholdDbm)throw new Error('轨旁 AP 收光阈值响应不一致')
  if ((filters.reportedQuery !== undefined || filters.opticalAnomalyOnly) && !available) throw new Error('已核证关联不可读取，不能报告零匹配')
  if (filtered && (!Number.isSafeInteger(page.scanned_count) || page.scanned_count! < page.items.length
    || page.scanned_count! > 10000 || (page.next_cursor !== null && (page.items.length !== PAGE_LIMIT || page.scanned_count! <= page.items.length))))
    throw new Error('轨旁 AP 观测筛选范围或分页不完整')
  let last = after === undefined ? 0n : BigInt(tracksideApId(after))
  for (const row of page.items) {
    if (!row) throw new Error('轨旁 AP 记录无效')
    if ((filters.opticalState !== undefined && row.ap_optical_state !== filters.opticalState)
      || (filters.associationState !== undefined && row.association_state !== filters.associationState)
      || (filters.reportedQuery !== undefined && !reportedQueryMatches(row,filters.reportedQuery)))
      throw new Error('轨旁 AP 观测状态与请求筛选不符')
    const current = BigInt(tracksideApId(row.fit_ap_id))
    if (row.organization != null) assertTracksideOrganization(row.organization)
    if (row.planning_count !== undefined && (!Number.isSafeInteger(row.planning_count) || row.planning_count < 0
      || (row.planning_count > 0) !== (row.planning_state === 'segment_recorded'))) throw new Error('AP 规划数量无效')
    const portTime = row.switch_port_observed_at_ns ?? null
    const observedPort = row.link_status !== null || row.switch_rx_power !== null
    if (row.ac_id !== null) tracksideApId(row.ac_id)
    if (row.switch_device_id != null) tracksideApId(row.switch_device_id)
    if (row.switch_address_id != null) tracksideApId(row.switch_address_id)
    if ((row.switch_address_id != null && row.switch_device_id == null)
      || (row.switch_device_id != null && row.association_state !== 'reported_ip_match')) {
      throw new Error('轨旁 AP 交换机关联身份无效')
    }
    if (
      current <= last || typeof row.ap_name !== 'string' || !row.ap_name
      || !['segment_recorded', 'not_recorded'].includes(row.planning_state)
      || !['reported_ip_match', 'ambiguous', 'not_observed', 'unavailable'].includes(row.association_state)
      || !['observed', 'rx_unavailable', 'ambiguous', 'not_observed', 'unavailable'].includes(row.ap_optical_state)
      || ![row.site, row.device_name, row.switch_vendor, row.interface_name, row.link_status, row.ap_mac,
        row.switch_optical_status, row.ap_optical_status].every(nullableText)
      || ![row.switch_rx_power, row.ap_rx_power].every(nullablePower)
      || (row.switch_vendor !== null ? (
        row.association_state !== 'reported_ip_match' || row.switch_device_id == null
        || row.switch_vendor_source !== 'USER_CONFIRMED' || !row.switch_vendor_updated_at_ns
        || !timestamp(row.switch_vendor_updated_at_ns) || BigInt(row.switch_vendor_updated_at_ns) <= 0n
        || !row.switch_vendor || row.switch_vendor.length > 255 || row.switch_vendor.trim() !== row.switch_vendor
        || /[\x00-\x1f\x7f]/.test(row.switch_vendor)
      ) : row.switch_vendor_source != null || row.switch_vendor_updated_at_ns != null)
      || (row.link_status !== null && !['UP', 'DOWN', 'ADM', 'STBY'].includes(row.link_status))
      || !timestamp(portTime)
      || (observedPort ? (
        portTime === null || row.association_state !== 'reported_ip_match' || row.switch_address_id == null
        || !timestamp(row.lldp_observed_at_ns) || row.lldp_observed_at_ns === null
        || BigInt(portTime) < BigInt(row.lldp_observed_at_ns)
        || !timestamp(row.updated_at) || row.updated_at === null || BigInt(row.updated_at) < BigInt(portTime)
      ) : portTime !== null)
      || row.switch_optical_status !== (filters.rxThresholdDbm===undefined||row.switch_rx_power===null?null:row.switch_rx_power<filters.rxThresholdDbm?'abnormal':'normal')
      || row.ap_optical_status !== (filters.rxThresholdDbm===undefined||row.ap_rx_power===null?null:row.ap_rx_power<filters.rxThresholdDbm?'abnormal':'normal')
      || (filters.opticalAnomalyOnly && ![row.switch_optical_status,row.ap_optical_status].includes('abnormal'))
      || ![row.updated_at, row.lldp_observed_at_ns, row.ap_optical_observed_at_ns].every(timestamp)
      || (row.association_state === 'reported_ip_match'
        ? !row.device_name || !row.interface_name || !row.lldp_observed_at_ns
        : row.device_name !== null || row.interface_name !== null || row.ap_mac !== null || row.lldp_observed_at_ns !== null)
      || (row.ap_optical_state === 'observed'
        ? row.ap_rx_power === null || row.ap_optical_observed_at_ns === null
        : row.ap_rx_power !== null || (
          row.ap_optical_state === 'rx_unavailable' ? row.ap_optical_observed_at_ns === null : row.ap_optical_observed_at_ns !== null
        ))
      || (!available && (row.association_state !== 'unavailable' || row.ap_optical_state !== 'unavailable'
        || row.updated_at !== null || row.ap_optical_observed_at_ns !== null))
    ) throw new Error('轨旁 AP 记录的身份或事实状态无效')
    // The business row timestamp is not a collection run or Static archive
    // timestamp. It is precisely the newest independently displayed evidence.
    const observations = [row.lldp_observed_at_ns, row.ap_optical_observed_at_ns, portTime]
      .filter((stamp): stamp is string => stamp !== null)
    const latest = observations.reduce<string | null>((previous, stamp) =>
      previous === null || BigInt(stamp) > BigInt(previous) ? stamp : previous, null)
    if (row.updated_at !== latest) throw new Error('轨旁 AP 业务更新时间与实际观测不一致')
    last = current
  }
  if (page.next_cursor !== null && (!page.items.length || BigInt(tracksideApId(page.next_cursor)) !== last)) {
    throw new Error('轨旁 AP 分页游标无效')
  }
}

export function tracksideApDisplayValue(row: TracksideApBusinessRow, key: TracksideApColumn): string {
  const value = row[key]
  if (value === null) return '未知'
  if (key === 'switch_optical_status' || key === 'ap_optical_status') return value === 'abnormal' ? '低于阈值' : value === 'normal' ? '阈值内' : String(value)
  if (key !== 'updated_at') return String(value)
  // Keep the exact witnessed ns timestamp; readable local time is only a
  // presentation of the same timestamp, not a current collection claim.
  const instant = new Date(Number(BigInt(value) / 1000000n))
  return Number.isNaN(instant.getTime()) ? String(value) : `${instant.toLocaleString()} · ${value} ns`
}

// Copy the exact visible page, not a station-wide export. Neutralize spreadsheet
// formula prefixes in device-supplied text and keep verified numeric powers numeric.
function spreadsheetText(value: string): string {
  const plain = value.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, ' ')
  return /^\s*[=+\-@"]/u.test(plain) ? `'${plain}` : plain
}
export function tracksideApPageTsv(rows: TracksideApBusinessRow[]): string {
  return [
    TRACKSIDE_AP_COLUMNS.map(([, label]) => label).join('\t'),
    ...rows.map((row) => TRACKSIDE_AP_COLUMNS.map(([key]) => {
      const value = row[key]
      if (typeof value === 'number' && Number.isFinite(value)) return String(value)
      return spreadsheetText(tracksideApDisplayValue(row, key))
    }).join('\t')),
  ].join('\r\n')
}

export const TRACKSIDE_OPTICAL_EVIDENCE_LABELS: Record<TracksideApBusinessRow['ap_optical_state'], string> = {
  observed: '已观测收光', rx_unavailable: '观测无收光值', ambiguous: '光衰观测歧义',
  not_observed: '未观测光衰', unavailable: '光衰事实不可用',
}
export const TRACKSIDE_ASSOCIATION_EVIDENCE_LABELS: Record<TracksideApBusinessRow['association_state'], string> = {
  reported_ip_match: '已验证关联', ambiguous: '关联歧义', not_observed: '未观测关联', unavailable: '关联事实不可用',
}
export function countTracksidePageEvidence(rows: TracksideApBusinessRow[]) {
  const optical = { observed: 0, rx_unavailable: 0, ambiguous: 0, not_observed: 0, unavailable: 0 }
  const association = { reported_ip_match: 0, ambiguous: 0, not_observed: 0, unavailable: 0 }
  for (const row of rows) {
    optical[row.ap_optical_state]++
    association[row.association_state]++
  }
  return { optical, association }
}

// A selected-address read is not a coherent whole-site snapshot. Export only
// actual returned Current rows, with per-row witnessed time, exact displayed
// management address and role. Null powers stay unknown; never fake zero.
export interface TracksideApOpticalFactExportRow {
  name: string
  address: string
  role: 'PRIMARY' | 'BACKUP'
  interface: string
  observed_at_ns: string
  rx_dbm: number | null
  tx_dbm: number | null
}

export function tracksideApOpticalFactTsv(rows: readonly TracksideApOpticalFactExportRow[]): string {
  const headings = ['AP名称', '管理地址角色', '管理地址', '接口', '收光(dBm)', '发光(dBm)', '观测时间(UTC)', '观测时间戳(ns，文本)']
  const power = (value: number | null) => {
    if (value === null) return '未知'
    if (!Number.isFinite(value)) throw new Error('光衰读数无效')
    return String(value)
  }
  return [
    headings.join('\t'),
    ...rows.map(row => {
      const stamp = tracksideApId(row.observed_at_ns)
      const time = new Date(Number(BigInt(stamp) / 1000000n))
      // Explicit text prevents spreadsheets rounding a 19-digit exact ns.
      return [spreadsheetText(row.name), row.role === 'PRIMARY' ? '主管理' : '备用',
        spreadsheetText(row.address), spreadsheetText(row.interface), power(row.rx_dbm), power(row.tx_dbm),
        time.toISOString(), `'${stamp}`].join('\t')
    }),
  ].join('\r\n')
}

export type TracksideApSelectionRole = 'PRIMARY' | 'BACKUP'
export interface TracksideApSelection {
  site_id: IntegerWireId
  launch_id: string
  organization_id: IntegerWireId
  organization_name: string
  include_descendants: boolean
  role: TracksideApSelectionRole
  target_count: number
  ready_count: number
  items: {
    device_id: IntegerWireId; name: string; organization_name: string
    ac_id: IntegerWireId | null; address_id: IntegerWireId | null; address: string | null
    state: 'ready' | 'missing_ac' | 'missing_address' | 'ambiguous_address'
  }[]
}
export function tracksideApSelectionPath(scope: TracksideApBusinessScope, filters: TracksideApFilters, role: TracksideApSelectionRole): string {
  if ((filters.stationId === undefined && filters.organizationId === undefined) || filters.station
    || !['PRIMARY', 'BACKUP'].includes(role)) throw new Error('须选择已登记组织与管理地址角色')
  const params = tracksideFilterParams(scope, filters)
  params.set('role', role)
  return `/api/v2/integer/catalog/trackside-ap/selection?${params}`
}
export function assertTracksideApSelection(scope: TracksideApBusinessScope, filters: TracksideApFilters,
                                          role: TracksideApSelectionRole, value: TracksideApSelection) {
  const expected = filters.stationId ?? filters.organizationId
  if (expected === undefined || !value || tracksideApId(value.site_id) !== tracksideApId(scope.siteId)
    || value.launch_id !== scope.launchId || tracksideApId(value.organization_id) !== tracksideApId(expected)
    || value.include_descendants !== Boolean(filters.includeDescendants) || value.role !== role
    || typeof value.organization_name !== 'string' || !value.organization_name || !Array.isArray(value.items)
    || value.items.length > 5000 || value.target_count !== value.items.length) throw new Error('全站 AP 范围无效')
  let last = 0n
  let ready = 0
  for (const item of value.items) {
    const id = BigInt(tracksideApId(item.device_id))
    if (item.ac_id !== null) tracksideApId(item.ac_id)
    if (item.address_id !== null) tracksideApId(item.address_id)
    if (id <= last || typeof item.name !== 'string' || !item.name || typeof item.organization_name !== 'string' || !item.organization_name
      || (item.address_id === null ? item.address !== null : typeof item.address !== 'string' || !item.address)
      || !['ready', 'missing_ac', 'missing_address', 'ambiguous_address'].includes(item.state)
      || (item.state === 'ready' ? item.ac_id === null || item.address_id === null
        : item.state === 'missing_ac' ? item.ac_id !== null : item.ac_id === null || item.address_id !== null)) {
      throw new Error('全站 AP 目标身份无效')
    }
    if (item.state === 'ready') ready++
    last = id
  }
  if (value.ready_count !== ready) throw new Error('全站 AP 目标统计不一致')
}
