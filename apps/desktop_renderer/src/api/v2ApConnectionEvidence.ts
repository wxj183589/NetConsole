import {apiRequest} from './client'
import {integerQuickPingIdText,validIntegerId,type IntegerWireId} from './v2IntegerCatalog'
import {syslogHistoryDateNs,syslogHistoryNs} from './v2CopySyslogHistory'
import type {VehicleHistoryLocation} from './v2IntegerHistoryIndex'
import {getRuntimeConfig,resolveApiUrl} from '../platform/runtime'
import type {MrHistoryTarget} from './v2NativeMrHistory'
import type {BackendDownloadRequest} from '../../../desktop_electron/src/shared/bridge'

export interface ApConnectionCursor {
  received_ns:string;session_id:IntegerWireId;raw_stream_id:IntegerWireId;sequence:IntegerWireId
}
const events={MESH_LINKUP:'LINK_UP',MESH_LINKDOWN:'LINK_DOWN',MESH_ACTIVELINK_SWITCH:'ACTIVE_LINK_SWITCH',
  APMGR_AP_ONLINE:'AP_ONLINE',APMGR_AP_OFFLINE:'AP_OFFLINE',
  APMGR_LOG_ONLINE:'AP_ONLINE',APMGR_LOG_OFFLINE:'AP_OFFLINE'} as const
export const switchPositionReasons = {
  SWITCH_UNCONFIRMED: '主链路切换报告未确认',
  DEVICE_TIME_UNAVAILABLE: '设备报告时间缺少有效 UTC 偏移',
  PEER_RADIO_UNAVAILABLE: '未核证切入端 Radio MAC',
  REPORTER_VEHICLE_UNCONFIRMED: '未核证报告地址的车辆归属',
  EVENT_TIME_ASSOCIATIONS_UNAVAILABLE: '缺少覆盖报告时间与接收时间的同一车辆归属',
  PEER_RADIO_PERIOD_UNAVAILABLE: '缺少切入端 Radio 的有效期证据',
} as const
export interface ApConnectionEvent {
  site_id:IntegerWireId;source_id:IntegerWireId;generation_id:IntegerWireId;device_id:IntegerWireId;address_id:IntegerWireId
  current_catalog_role:'PRIMARY'|'BACKUP';historical_role:null;task_id:IntegerWireId;task_session_id:IntegerWireId
  reporter_role_evidence?:'PRIMARY'|'BACKUP'
  reporter_vehicle_location?:VehicleHistoryLocation
  reported_switch_vehicle?:{status:'UNKNOWN'}|{status:'MATCHED';vehicle_id:IntegerWireId;fleet_code:string;
    effective_from:string;effective_until:string|null}
  position_evidence?:unknown
  reported_switch_position?:{status:'UNKNOWN';reason:keyof typeof switchPositionReasons}
  raw_session_id:IntegerWireId;raw_stream_id:IntegerWireId;run_id:IntegerWireId;segment_id:IntegerWireId;sequence:IntegerWireId
  received_ns:string;reported_time_text:string|null;device_time_with_offset:string|null
  raw_locator:string;raw_sha256:string;segment_receipt_sha256:string;raw_bytes:number;origin:'NATIVE_CAPTURE'|'MACHINE_RETURN'
  reported_event_type:keyof typeof events;event_kind:typeof events[keyof typeof events]|null;evidence_state:'PARSED'|'PARTIAL'|'MALFORMED'
  ap_name:string|null;ap_reported_state:string|null
  peer_mac:string|null;previous_peer_mac:string|null;peer_radio_mac:string|null;previous_peer_radio_mac:string|null;old_active_link_missing:boolean|null
  ap_device_id:null;previous_ap_device_id:null;ap_identity_state:'UNKNOWN';previous_ap_identity_state:'UNKNOWN'
  transport:'TCP'|'UDP';source_ip:string;source_port:number
  reported_rssi:number|null;previous_reported_rssi:number|null;interface_name:string|null;reason_code:string|null;reason_raw:string|null;switch_reason_code:number|null
  source_catalog_name:string|null;source_catalog_name_state:'CURRENT_STATIC_REGISTRATION'|'UNAVAILABLE'
}
interface ApConnectionPage {
  model:string;schema_version:number;site_id:IntegerWireId;launch_id:string;device_id:IntegerWireId;address_id:IntegerWireId
  current_catalog_role:string;source_id:null;generation_id:null;received_from_ns:string;received_before_ns:string
  time_basis:string;evidence:string;coverage:string;projection:string;cursor_scope:string;scan_limit:number;scanned_count:number
  items:ApConnectionEvent[];has_more:boolean;next_cursor:ApConnectionCursor|null
}
const path='/api/v2/integer/history-index/ap-connection-events'
const exportPath='/api/v2/integer/history-index/wmesh-event-export'
const digest=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v)
const id=(v:unknown)=>integerQuickPingIdText(v)!==null
const textOrNull=(v:unknown)=>v===null||typeof v==='string'
function cursorOf(row:ApConnectionEvent):ApConnectionCursor{
  return {received_ns:row.received_ns,session_id:row.raw_session_id,raw_stream_id:row.raw_stream_id,sequence:row.sequence}
}
function validCursor(v:ApConnectionCursor,from:bigint,before:bigint){
  const ns=syslogHistoryNs(v?.received_ns)
  return ns!==null&&ns>=from&&ns<before&&[v.session_id,v.raw_stream_id,v.sequence].every(id)
}
function compare(a:ApConnectionCursor,b:ApConnectionCursor){
  const av=[a.received_ns,a.session_id,a.raw_stream_id,a.sequence],bv=[b.received_ns,b.session_id,b.raw_stream_id,b.sequence]
  for(let i=0;i<4;i++){const x=BigInt(av[i]),y=BigInt(bv[i]);if(x!==y)return x<y?-1:1}
  return 0
}
function query(target:MrHistoryTarget,after?:ApConnectionCursor){
  const from=syslogHistoryDateNs(target.from),before=syslogHistoryDateNs(target.before)
  if(from>=before||before-from>31n*86400n*1000000000n||[target.siteId,target.deviceId,target.addressId].some(v=>!validIntegerId(v))||!['PRIMARY','BACKUP'].includes(target.role))
    throw Error('AP 连接证据查询范围无效')
  const q=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,
    role:target.role,received_from_ns:String(from),received_before_ns:String(before),scan_limit:'32'})
  if(after){
    if(!validCursor(after,from,before))throw Error('AP 连接证据游标无效')
    q.set('after_received_ns',after.received_ns);q.set('after_session_id',String(after.session_id));q.set('after_raw_stream_id',String(after.raw_stream_id));q.set('after_sequence',String(after.sequence))
  }
  return {q,from,before}
}
function validateRow(row:ApConnectionEvent,target:MrHistoryTarget,from:bigint,before:bigint){
  const kind=events[row?.reported_event_type]
  const vehicle=row?.reporter_vehicle_location
  const position=row?.reported_switch_position
  const eventPosition=row?.position_evidence as Record<string,unknown>|undefined
  const switchVehicle=row?.reported_switch_vehicle
  const expectedApReportedState=kind==='AP_ONLINE'?'RUN':kind==='AP_OFFLINE'?'IDLE':null
  if(!row||integerQuickPingIdText(row.site_id)!==target.siteId||integerQuickPingIdText(row.device_id)!==target.deviceId||
    integerQuickPingIdText(row.address_id)!==target.addressId||row.current_catalog_role!==target.role||row.historical_role!==null||
    ![row.source_id,row.generation_id,row.task_id,row.task_session_id,row.raw_session_id,row.raw_stream_id,row.run_id,row.segment_id,row.sequence].every(id)||
    !validCursor(cursorOf(row),from,before)||!Object.hasOwn(events,row.reported_event_type)||
    !['PARSED','PARTIAL','MALFORMED'].includes(row.evidence_state)||
    row.event_kind!==(row.evidence_state==='PARSED'?events[row.reported_event_type]:null)||
    (row.reporter_role_evidence!==undefined&&(row.origin!=='NATIVE_CAPTURE'||row.evidence_state!=='PARSED'||
      !row.reported_event_type.startsWith('MESH_')||!['PRIMARY','BACKUP'].includes(row.reporter_role_evidence)))||
    (vehicle!==undefined&&(!row.reporter_role_evidence||!vehicle||(vehicle.status==='MATCHED'
      ? !id(vehicle.vehicle_id)||typeof vehicle.fleet_code!=='string'||!vehicle.fleet_code.trim()
      : vehicle.status!=='UNLOCATED'||vehicle.vehicle_id!==null||vehicle.fleet_code!==null)))||
    (switchVehicle!==undefined&&(!switchVehicle||row.reported_event_type!=='MESH_ACTIVELINK_SWITCH'||
      (switchVehicle.status==='MATCHED'?(row.origin!=='NATIVE_CAPTURE'||row.event_kind!=='ACTIVE_LINK_SWITCH'||
        !row.device_time_with_offset||vehicle?.status!=='MATCHED'||!id(switchVehicle.vehicle_id)||
        String(switchVehicle.vehicle_id)!==String(vehicle.vehicle_id)||switchVehicle.fleet_code!==vehicle.fleet_code||
        typeof switchVehicle.effective_from!=='string'||!textOrNull(switchVehicle.effective_until)):
        switchVehicle.status!=='UNKNOWN')))||
    (position!==undefined&&(!position||row.reported_event_type!=='MESH_ACTIVELINK_SWITCH'||position.status!=='UNKNOWN'||
      !Object.hasOwn(switchPositionReasons,position.reason)||(position.reason==='SWITCH_UNCONFIRMED')!==(row.event_kind===null)))||
    (eventPosition!==undefined&&(!eventPosition||row.reported_event_type!=='MESH_ACTIVELINK_SWITCH'||
      (eventPosition.status==='MATCHED'&&(row.origin!=='NATIVE_CAPTURE'||row.event_kind!=='ACTIVE_LINK_SWITCH'||
        eventPosition.time_basis!=='DEVICE_REPORTED'||eventPosition.received_ns!==row.received_ns||
        eventPosition.device_time_with_offset!==row.device_time_with_offset||switchVehicle?.status!=='MATCHED'||
        eventPosition.vehicle_id!==switchVehicle.vehicle_id||eventPosition.fleet_code!==switchVehicle.fleet_code))))||
    !textOrNull(row.ap_name)||!textOrNull(row.ap_reported_state)||
    (row.evidence_state==='PARSED'&&expectedApReportedState!==null&&row.ap_reported_state!==expectedApReportedState)||
    row.ap_device_id!==null||row.previous_ap_device_id!==null||row.ap_identity_state!=='UNKNOWN'||row.previous_ap_identity_state!=='UNKNOWN'||
    !['NATIVE_CAPTURE','MACHINE_RETURN'].includes(row.origin)||!digest(row.raw_sha256)||!digest(row.segment_receipt_sha256)||
    !Number.isSafeInteger(row.raw_bytes)||row.raw_bytes<1||row.raw_bytes>65535||
    typeof row.raw_locator!=='string'||(row.origin==='NATIVE_CAPTURE'?row.raw_locator!==`syslog/run-${row.run_id}-session-${row.raw_session_id}-stream-${row.raw_stream_id}/${row.segment_id}.raw`:!/^machine-transfer\/[a-f0-9]{16}-[1-9][0-9]{0,18}\.raw$/.test(row.raw_locator))||
    !['TCP','UDP'].includes(row.transport)||typeof row.source_ip!=='string'||!Number.isSafeInteger(row.source_port)||row.source_port<0||row.source_port>65535||
    ![row.reported_time_text,row.device_time_with_offset,row.peer_mac,row.previous_peer_mac,row.peer_radio_mac,row.previous_peer_radio_mac,row.interface_name,row.reason_code,row.reason_raw].every(textOrNull)||
    ![row.reported_rssi,row.previous_reported_rssi,row.switch_reason_code].every(v=>v===null||Number.isSafeInteger(v))||
    !(row.old_active_link_missing===null||typeof row.old_active_link_missing==='boolean')||
    !['CURRENT_STATIC_REGISTRATION','UNAVAILABLE'].includes(row.source_catalog_name_state)||
    (row.source_catalog_name_state==='CURRENT_STATIC_REGISTRATION'?typeof row.source_catalog_name!=='string':row.source_catalog_name!==null))
    throw Error('AP 连接事件证据范围或语义无效')
}
export async function readApConnectionEvents(target:MrHistoryTarget,options:{after?:ApConnectionCursor;signal:AbortSignal}){
  const {q,from,before}=query(target,options.after)
  const page=await apiRequest<ApConnectionPage>(path+'?'+q,{signal:options.signal,coalesce:false})
  options.signal.throwIfAborted()
  if(!page||page.model!=='netconsole-v2-ap-connection-events'||page.schema_version!==1||
    integerQuickPingIdText(page.site_id)!==target.siteId||page.launch_id!==target.launchId||integerQuickPingIdText(page.device_id)!==target.deviceId||
    integerQuickPingIdText(page.address_id)!==target.addressId||page.current_catalog_role!==target.role||page.source_id!==null||page.generation_id!==null||
    page.received_from_ns!==String(from)||page.received_before_ns!==String(before)||page.time_basis!=='ORIGINAL_RECEIVED_NS_BEFORE_EXCLUSIVE'||
    page.evidence!=='MAPPED_COMMITTED_TASKS_RAW_FACTS_RECONCILED'||page.coverage!=='COMMITTED_MAPPED_CLOSED_SYSLOG_ROWS_ONLY_RAW_ONLY_UNMAPPED_OR_MISSING_NOT_ENUMERATED'||
    page.projection!=='REPORTED_WMESH_AND_APMGR_EVENTS_ONLY_NOT_CONNECTION_STATE'||page.cursor_scope!=='SCANNED_MAPPED_SYSLOG_ROWS_NOT_RETURNED_EVENTS'||
    page.scan_limit!==32||!Number.isSafeInteger(page.scanned_count)||page.scanned_count<0||page.scanned_count>32||!Array.isArray(page.items)||
    page.items.length>page.scanned_count||typeof page.has_more!=='boolean')throw Error('AP 连接事件页范围无效')
  let previous=options.after
  for(const row of page.items){
    validateRow(row,target,from,before)
    const cursor=cursorOf(row)
    if(previous&&compare(cursor,previous)<=0)throw Error('AP 连接事件重复或顺序无效')
    previous=cursor
  }
  if(page.has_more? !page.scanned_count||!page.next_cursor||!validCursor(page.next_cursor,from,before)||
      !!options.after&&compare(page.next_cursor,options.after)<=0||!!previous&&compare(page.next_cursor,previous)<0:page.next_cursor!==null)
    throw Error('AP 连接事件分页游标无效')
  return page
}
export async function readApConnectionRaw(target:MrHistoryTarget,row:ApConnectionEvent,options:{after?:ApConnectionCursor;signal:AbortSignal}){
  const {q,from,before}=query(target,options.after)
  validateRow(row,target,from,before)
  if(row.origin==='MACHINE_RETURN')q.set('raw_origin',row.origin)
  Object.entries({source_id:row.source_id,generation_id:row.generation_id,raw_task_id:row.task_id,raw_task_session_id:row.task_session_id,
    raw_session_id:row.raw_session_id,raw_stream_id:row.raw_stream_id,raw_sequence:row.sequence,raw_sha256:row.raw_sha256,
    segment_receipt_sha256:row.segment_receipt_sha256}).forEach(([key,value])=>q.set(key,String(value)))
  const runtime=getRuntimeConfig()
  const response=await fetch(resolveApiUrl(path+'?'+q),{signal:options.signal,redirect:'error',
    credentials:runtime.hostType==='electron'?'include':'same-origin',headers:runtime.apiToken?{'X-NetConsole-Session':runtime.apiToken}:undefined})
  if(!response.ok||response.headers.get('cache-control')!=='no-store'||
    response.headers.get('content-type')?.split(';',1)[0].trim()!=='application/octet-stream'||
    response.headers.get('x-netconsole-raw-payload-sha256')!==row.raw_sha256||
    response.headers.get('x-netconsole-raw-receipt-sha256')!==row.segment_receipt_sha256)throw Error('所选原始报文收据未核证')
  const bytes=new Uint8Array(await response.arrayBuffer())
  if(bytes.length!==row.raw_bytes)throw Error('原始报文长度不符')
  const actual=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('')
  if(actual!==row.raw_sha256)throw Error('原始报文 SHA-256 校验不符')
  options.signal.throwIfAborted()
  return bytes
}

export function apConnectionEventDownloadRequest(target:MrHistoryTarget):BackendDownloadRequest{
  return {apiPath:exportPath,query:{site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,
    address_id:target.addressId,role:target.role,from_at:new Date(target.from).toISOString(),before_at:new Date(target.before).toISOString(),
    event_type:'APMGR_ALL',format:'json'},suggestedName:'netconsole-v2-ap-connection-events.json',
    filters:[{name:'V2 已核证 AP 接入事件及原始报文 JSON',extensions:['json']}] }
}
