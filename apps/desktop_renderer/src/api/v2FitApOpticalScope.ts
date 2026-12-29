type IntegerWireId = number | string

export interface FitApOpticalScope {
  siteId: IntegerWireId
  launchId: string
  fitApId: IntegerWireId
  addressId: IntegerWireId
}

export interface FitApOpticalPage {
  site_id: IntegerWireId
  launch_id: string
  fit_ap_id: IntegerWireId
  address_id: IntegerWireId
  next_cursor: string | null
  items: {
    interface: string
    ac_id: IntegerWireId
    source_id: IntegerWireId
    generation_id: IntegerWireId
    observed_at_ns: string
    rx_dbm: number | null
    tx_dbm: number | null
    module_status: string | null
    optical_status: string | null
  }[]
}

export const FIT_AP_OPTICAL_PAGE_SIZE = 40

export function fitApOpticalPath(scope: FitApOpticalScope, after?: string): string {
  const params = new URLSearchParams({
    site_id: String(scope.siteId),
    requested_launch_id: scope.launchId,
    fit_ap_id: String(scope.fitApId),
    address_id: String(scope.addressId),
    limit: String(FIT_AP_OPTICAL_PAGE_SIZE),
  })
  if (after !== undefined) params.set('after', after)
  return `/api/v2/integer/catalog/fit-ap-optical?${params}`
}

export function assertFitApOpticalPage(scope: FitApOpticalScope, page: FitApOpticalPage, after?: string): void {
  if (
    String(page.site_id) !== String(scope.siteId) || page.launch_id !== scope.launchId
    || String(page.fit_ap_id) !== String(scope.fitApId) || String(page.address_id) !== String(scope.addressId)
    || !Array.isArray(page.items) || page.items.length > FIT_AP_OPTICAL_PAGE_SIZE
    || page.items.some(row => (
      ![row.ac_id, row.source_id, row.generation_id].every(validOpticalHistoryId) ||
      typeof row.interface !== 'string' || !row.interface
      || typeof row.observed_at_ns !== 'string' || !/^\d+$/.test(row.observed_at_ns)
      || (row.rx_dbm !== null && !Number.isFinite(row.rx_dbm))
      || (row.tx_dbm !== null && !Number.isFinite(row.tx_dbm))
      || (row.module_status !== null && (typeof row.module_status !== 'string' || row.module_status.length > 80))
      || (row.optical_status !== null && (typeof row.optical_status !== 'string' || row.optical_status.length > 80))
    ))
    || (page.next_cursor !== null && (
      typeof page.next_cursor !== 'string' || !page.next_cursor || page.next_cursor.length > 80
      || page.next_cursor === after
    ))
  ) throw new Error('光衰读取范围已变化或响应无效')
}

export interface LocalOpticalHistoryCursor { observed_at_ns:string; task_id:IntegerWireId }
export interface LocalOpticalHistoryRange {fromNs:string;beforeNs:string;cursor?:LocalOpticalHistoryCursor}
type OpticalObservationLocation =
  | { status: 'UNKNOWN' | 'AMBIGUOUS' }
  | { status: 'LOCATED'; segment_id: IntegerWireId; from_station_id: IntegerWireId; to_station_id: IntegerWireId }
export interface LocalOpticalHistoryPage {
  site_id:IntegerWireId;launch_id:string;fit_ap_id:IntegerWireId;address_id:IntegerWireId
  from_ns:string;before_ns:string;evidence:'LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX'
  scanned_count:number;next_cursor:LocalOpticalHistoryCursor|null
  items:{task_id:IntegerWireId;session_id?:IntegerWireId;ac_id?:IntegerWireId;source_id:IntegerWireId;generation_id:IntegerWireId;captured_at_ns:string;completed_at_ns:string
    role:'PRIMARY'|'BACKUP';address:string;raw_receipt_sha256:string;observation_location?:OpticalObservationLocation;observations:{
      interface: string
      rx_dbm: number | null
      tx_dbm: number | null
      module_status?: string | null
      optical_status?: string | null
    }[]}[]
}
const validOpticalHistoryId=(value:unknown)=>(
  typeof value==='number'&&Number.isSafeInteger(value)&&value>0 ||
  typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
)
export function localOpticalHistoryPath(scope:FitApOpticalScope,range:LocalOpticalHistoryRange):string {
  if(![scope.siteId,scope.fitApId,scope.addressId,range.fromNs,range.beforeNs].every(validOpticalHistoryId)
    ||!/^[a-f0-9]{32}$/.test(scope.launchId)||BigInt(range.fromNs)>=BigInt(range.beforeNs)
    ||BigInt(range.beforeNs)-BigInt(range.fromNs)>31n*86400n*1000000000n
    ||range.cursor&&(!validOpticalHistoryId(range.cursor.task_id)||!validOpticalHistoryId(range.cursor.observed_at_ns)
      ||BigInt(range.cursor.observed_at_ns)<BigInt(range.fromNs)||BigInt(range.cursor.observed_at_ns)>=BigInt(range.beforeNs)))
    throw new Error('本机光衰历史时间范围无效')
  const query=new URLSearchParams({site_id:String(scope.siteId),requested_launch_id:scope.launchId,fit_ap_id:String(scope.fitApId),
    address_id:String(scope.addressId),from_ns:range.fromNs,before_ns:range.beforeNs,limit:'8'})
  if(range.cursor){query.set('cursor_ns',range.cursor.observed_at_ns);query.set('cursor_task',String(range.cursor.task_id))}
  return '/api/v2/integer/catalog/fit-ap-optical/local-history?'+query
}
export interface LocalOpticalHistoryRawReference {
  task_id: IntegerWireId
  session_id: IntegerWireId
  ac_id: IntegerWireId
  raw_receipt_sha256: string
}

export function localOpticalHistoryRawPath(scope: FitApOpticalScope, item: LocalOpticalHistoryRawReference): string {
  if (![scope.siteId, scope.fitApId, scope.addressId, item.task_id, item.session_id, item.ac_id].every(validOpticalHistoryId)
    || !/^[a-f0-9]{32}$/.test(scope.launchId) || !/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)) {
    throw new Error('本机光衰 Raw 证据身份无效')
  }
  const query = new URLSearchParams({
    site_id: String(scope.siteId), requested_launch_id: scope.launchId, fit_ap_id: String(scope.fitApId),
    address_id: String(scope.addressId), session_id: String(item.session_id), ac_id: String(item.ac_id),
    receipt_sha256: item.raw_receipt_sha256,
  })
  return '/api/v2/integer/catalog/fit-ap-optical/local-history/' + item.task_id + '/raw?' + query
}

export function assertLocalOpticalHistoryPage(scope:FitApOpticalScope,range:LocalOpticalHistoryRange,page:LocalOpticalHistoryPage):void {
  localOpticalHistoryPath(scope,range)
  const fail=()=>{throw new Error('本机光衰历史范围或原始证据不一致')}
  if(!page||String(page.site_id)!==String(scope.siteId)||page.launch_id!==scope.launchId||String(page.fit_ap_id)!==String(scope.fitApId)
    ||String(page.address_id)!==String(scope.addressId)||page.from_ns!==range.fromNs||page.before_ns!==range.beforeNs
    ||page.evidence!=='LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX'||!Number.isSafeInteger(page.scanned_count)||page.scanned_count<0
    ||page.scanned_count>8||!Array.isArray(page.items)||page.items.length>page.scanned_count)fail()
  let previousTime=BigInt(range.cursor?.observed_at_ns??range.fromNs)
  let previousId=BigInt(range.cursor?.task_id??0)
  const validPower=(value:unknown)=>value===null||typeof value==='number'&&Number.isFinite(value)
  const validStatus = (value: unknown) => value == null
    || (typeof value === 'string' && value.length <= 80 && /^[^\s\u0000-\u001f\u007f]+$/u.test(value))
  const seenTasks = new Set<bigint>([previousId])
  for(const row of page.items){
    const location = row.observation_location
    if (location !== undefined) {
      if (!location || typeof location !== 'object') fail()
      if (location.status === 'LOCATED') {
        if (Object.keys(location).length !== 4
          || ![location.segment_id, location.from_station_id, location.to_station_id].every(validOpticalHistoryId)
          || String(location.from_station_id) === String(location.to_station_id)) fail()
      } else if (!['UNKNOWN', 'AMBIGUOUS'].includes(location.status) || Object.keys(location).length !== 1) fail()
    }
    if(![row.task_id,row.source_id,row.generation_id,row.captured_at_ns,row.completed_at_ns].every(validOpticalHistoryId)
      ||(row.ac_id!==undefined&&!validOpticalHistoryId(row.ac_id))
      ||(row.session_id!==undefined&&!validOpticalHistoryId(row.session_id))
      ||!['PRIMARY','BACKUP'].includes(row.role)||typeof row.address!=='string'||!row.address||row.address.length>45
      ||!/^[0-9a-f]{64}$/.test(row.raw_receipt_sha256)||!Array.isArray(row.observations)||!row.observations.length
      ||row.observations.length>128||new Set(row.observations.map(o=>o.interface)).size!==row.observations.length
      ||row.observations.some(o => {
        const statuses = [o.module_status, o.optical_status]
        return typeof o.interface !== 'string' || !o.interface || !validPower(o.rx_dbm) || !validPower(o.tx_dbm)
          || !statuses.every(validStatus)
          || (o.rx_dbm === null && o.tx_dbm === null && !statuses.some(status => status && status !== 'unknown'))
      }))fail()
    const time=BigInt(row.completed_at_ns),task=BigInt(row.task_id)
    if (seenTasks.has(task)) fail()
    seenTasks.add(task)
    if(time<previousTime||time===previousTime&&task<=previousId||time>=BigInt(range.beforeNs))fail()
    previousTime=time;previousId=task
  }
  const mark=page.next_cursor
  if(mark!==null&&(!validOpticalHistoryId(mark.observed_at_ns)||!validOpticalHistoryId(mark.task_id)||page.scanned_count!==8
    ||BigInt(mark.observed_at_ns)<previousTime||BigInt(mark.observed_at_ns)===previousTime&&BigInt(mark.task_id)<previousId
    ||BigInt(mark.observed_at_ns)>=BigInt(range.beforeNs)
    ||range.cursor&&String(mark.task_id)===String(range.cursor.task_id)&&mark.observed_at_ns===range.cursor.observed_at_ns))fail()
}
