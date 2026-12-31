import { apiRequest } from './client'
import type {BackendDownloadRequest} from '../../../desktop_electron/src/shared/bridge'
import { integerQuickPingIdText,validIntegerId } from './v2IntegerCatalog'
import { getRuntimeConfig,resolveApiUrl } from '../platform/runtime'
import { syslogHistoryDateNs, syslogHistoryNs } from './v2CopySyslogHistory'
import type { HistorySelection } from './v2IntegerHistoryIndex'
import type { V2CollectionHistoryItem } from './v2CollectionHistory'
export type MrHistoryTarget = Omit<HistorySelection,'kind'>
export interface MrHistoryCursor { received_ns:string; task_id:string|number }
export interface MrObservation {ordinal:number;raw_line_number?:number;peer_name:string;peer_mac:string;bssid:string;interface:string;reported_link_state:string;rssi:number;radio_mode:string;reported_online_time:string}
export interface AcObservation {ordinal:number;device_clock:string|null;local_ap_name:string;peer_name:string;peer_mac:string;local_mac:string;reported_link_state:string;rssi:number|null;rx_packets:string|number;tx_packets:string|number}
export interface MrCommand extends MrHistoryCursor {
  terminal_at_ns?:string;session_id:string|number;source_id:string|number;generation_id:string|number
  observed_address:string;observations:(MrObservation|AcObservation)[]
  site_id?:string|number;device_id?:string|number;address_id?:string|number;historical_role?:string;origin?:string
  raw_sha256?:string;raw_receipt_sha256?:string;original_receipt_sha256?:string
}
type MeshOperation='MR_MESH_LINK'|'AC_MESH_LINK'
function validMeshObservation(row:MrObservation|AcObservation,i:number,operation:MeshOperation){
  return !!row&&row.ordinal===i+1&&[row.peer_name,row.peer_mac,row.reported_link_state].every(v=>typeof v==='string')&&
    (operation==='AC_MESH_LINK'? 'local_ap_name' in row&&[row.local_ap_name,row.local_mac].every(v=>typeof v==='string')&&
      (row.rssi===null||Number.isSafeInteger(row.rssi))&&(row.device_clock===null||typeof row.device_clock==='string')&&
      [row.rx_packets,row.tx_packets].every(v=>v===0||!!integerQuickPingIdText(v))
      :'interface' in row&&Number.isSafeInteger(row.rssi)&&[row.bssid,row.interface,row.radio_mode,row.reported_online_time].every(v=>typeof v==='string'))
}
export interface ExactMeshResultTarget {
  siteId:string;launchId:string;deviceId:string;addressId:string;address:string;role:'PRIMARY'|'BACKUP'
  operation:MeshOperation;taskId:string;sessionId:string;receiptSha256:string;outcome:'OBSERVED'|'RAW_ONLY';factCount:number|null
}
interface ExactMeshCommand extends MrCommand{
  site_id:string|number;device_id:string|number;address_id:string|number;historical_role:string;origin:string
  observation_semantics:'OBSERVATION_ONLY'|'RAW_ONLY_UNPARSED';raw_sha256:string;raw_receipt_sha256:string;original_receipt_sha256:string
}
export interface ExactMeshResult{
  site_id:string|number;launch_id:string;device_id:string|number;address_id:string|number;role:string;operation:MeshOperation;
  outcome:'OBSERVED'|'RAW_ONLY';fact_count:number|null;evidence:string;command:ExactMeshCommand
}
function exactMeshPath(target:ExactMeshResultTarget,raw=false){
  if([target.siteId,target.deviceId,target.addressId,target.taskId,target.sessionId].some(v=>!validIntegerId(v))||
     !/^[a-f0-9]{64}$/.test(target.receiptSha256)||!['PRIMARY','BACKUP'].includes(target.role))
    throw Error('所选批次证据身份无效')
  const query=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,
    address_id:target.addressId,role:target.role,session_id:target.sessionId,receipt_sha256:target.receiptSha256})
  return '/api/v2/integer/history-index/'+(target.operation==='AC_MESH_LINK'?'ac':'mr')+'-mesh/'+target.taskId+'/result'+(raw?'/raw':'')+'?'+query
}
export async function getNativeMeshExactResult(target:ExactMeshResultTarget,signal:AbortSignal):Promise<ExactMeshResult>{
  const result=await apiRequest<ExactMeshResult>(exactMeshPath(target),{signal,coalesce:false})
  signal.throwIfAborted()
  return validateNativeMeshExactResult(result,target)
}
function validateNativeMeshExactResult(result:ExactMeshResult,target:ExactMeshResultTarget){
  const c=result?.command,rawOnly=target.outcome==='RAW_ONLY'
  if(!c||integerQuickPingIdText(result.site_id)!==target.siteId||result.launch_id!==target.launchId||
    integerQuickPingIdText(result.device_id)!==target.deviceId||integerQuickPingIdText(result.address_id)!==target.addressId||
    result.operation!==target.operation||result.role!==target.role||result.outcome!==target.outcome||result.fact_count!==target.factCount||
    result.evidence!==(rawOnly?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED')||
    integerQuickPingIdText(c.site_id)!==target.siteId||integerQuickPingIdText(c.device_id)!==target.deviceId||
    integerQuickPingIdText(c.address_id)!==target.addressId||c.historical_role!==target.role||c.observed_address!==target.address||
    integerQuickPingIdText(c.task_id)!==target.taskId||integerQuickPingIdText(c.session_id)!==target.sessionId||
    c.origin!=='NATIVE_CAPTURE'||c.observation_semantics!==(rawOnly?'RAW_ONLY_UNPARSED':'OBSERVATION_ONLY')||
    !integerQuickPingIdText(c.source_id)||!integerQuickPingIdText(c.generation_id)||syslogHistoryNs(c.received_ns)===null||
    c.terminal_at_ns!==c.received_ns||c.raw_receipt_sha256!==target.receiptSha256||c.original_receipt_sha256!==target.receiptSha256||
    !/^[a-f0-9]{64}$/.test(c.raw_sha256)||!Array.isArray(c.observations)||
    (rawOnly?target.factCount!==null||c.observations.length!==0:
      !Number.isSafeInteger(target.factCount)||c.observations.length!==target.factCount||!c.observations.length||c.observations.length>256||
      c.observations.some((row,i)=>!validMeshObservation(row,i,target.operation))))throw Error('本次批次原始回显或事实证据不一致')
  return result
}
export type NativeMeshLatestTarget=Omit<ExactMeshResultTarget,'taskId'|'sessionId'|'receiptSha256'|'outcome'|'factCount'>
interface LatestMeshResponse extends Omit<ExactMeshResult,'command'|'outcome'>{
  command:ExactMeshCommand|null;outcome:'OBSERVED'|'RAW_ONLY'|null;coverage:string
}
export async function getNativeMeshLatest(target:NativeMeshLatestTarget,signal:AbortSignal):Promise<{result:ExactMeshResult;exact:ExactMeshResultTarget}|null>{
  const query=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,role:target.role})
  const page=await apiRequest<LatestMeshResponse>('/api/v2/integer/history-index/'+(target.operation==='AC_MESH_LINK'?'ac':'mr')+'-mesh/latest?'+query,{signal,coalesce:false})
  signal.throwIfAborted()
  if(!page||integerQuickPingIdText(page.site_id)!==target.siteId||page.launch_id!==target.launchId||
    integerQuickPingIdText(page.device_id)!==target.deviceId||integerQuickPingIdText(page.address_id)!==target.addressId||
    page.role!==target.role||page.operation!==target.operation||page.coverage!=='LATEST_NATIVE_OBSERVED_OR_RAW_ONLY_COMMAND_NOT_LIVE_LINK_STATE')
    throw Error('最近一次 MESH 核证结果范围无效')
  if(page.command===null){
    if(page.outcome!==null||page.fact_count!==null||page.evidence!=='NATIVE_LOCAL_SOURCE_NO_VERIFIED_COMMAND')throw Error('最近一次 MESH 证据无效')
    return null
  }
  if(!page.command)throw Error("最近一次 MESH 证据无效")
  const taskId=integerQuickPingIdText(page.command.task_id),sessionId=integerQuickPingIdText(page.command.session_id)
  if(!taskId||!sessionId||!(page.outcome==='OBSERVED'||page.outcome==='RAW_ONLY'))throw Error('最近一次 MESH 任务身份无效')
  const exact:ExactMeshResultTarget={...target,taskId,sessionId,receiptSha256:page.command.raw_receipt_sha256,outcome:page.outcome,factCount:page.fact_count}
  return {result:validateNativeMeshExactResult({...page,command:page.command,outcome:page.outcome},exact),exact}
}
export function meshExactRawDownloadRequest(target:ExactMeshResultTarget):BackendDownloadRequest{
  const url=new URL(exactMeshPath(target,true),'http://localhost')
  return {apiPath:url.pathname,query:Object.fromEntries(url.searchParams),
    suggestedName:'NetConsole-V2-'+(target.operation==='AC_MESH_LINK'?'AC':'MR')+'-Mesh-'+target.deviceId+'-'+target.taskId+'.raw',
    filters:[{name:'原始命令响应',extensions:['raw']}]}
}
export async function getNativeMeshExactRaw(target:ExactMeshResultTarget,expectedDigest:string,signal:AbortSignal):Promise<Uint8Array>{
  return readNativeMeshExactRaw(target,signal,expectedDigest)
}
export function getNativeMrArchiveRaw(target:ExactMeshResultTarget,signal:AbortSignal):Promise<Uint8Array>{
  if(target.operation!=='MR_MESH_LINK')throw Error('原始证据必须来自所选 MR')
  return readNativeMeshExactRaw(target,signal)
}
async function readNativeMeshExactRaw(target:ExactMeshResultTarget,signal:AbortSignal,expectedDigest?:string):Promise<Uint8Array>{
  const runtime=getRuntimeConfig()
  const res=await fetch(resolveApiUrl(exactMeshPath(target,true)),{signal,redirect:'error',
    credentials:runtime.hostType==='electron'?'include':'same-origin',headers:runtime.apiToken?{'X-NetConsole-Session':runtime.apiToken}:undefined})
  const payloadDigest=res.headers.get('x-netconsole-raw-payload-sha256')
  if(!res.ok||res.headers.get('cache-control')!=='no-store'||res.headers.get('x-netconsole-raw-receipt-sha256')!==target.receiptSha256||
    !payloadDigest||!/^[a-f0-9]{64}$/.test(payloadDigest)||(expectedDigest!==undefined&&payloadDigest!==expectedDigest))throw Error('所选 Raw 收据校验不匹配')
  const payload=await res.arrayBuffer()
  if(!payload.byteLength||payload.byteLength>4*1024*1024)throw Error('所选 Raw 长度无效')
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',payload)),b=>b.toString(16).padStart(2,'0')).join('')
  if(digest!==payloadDigest)throw Error('所选 Raw SHA-256 校验不匹配')
  signal.throwIfAborted()
  return new Uint8Array(payload)
}

export type MrArchiveRow=Pick<V2CollectionHistoryItem,'site_id'|'operation'|'device_id'|'address_id'|'role'|'task_id'|'session_id'|
  'observed_at_ns'|'outcome'|'fact_count'|'raw_receipt_sha256'|'raw_locator'>
export type MrArchiveCursor=Pick<MrArchiveRow,'observed_at_ns'|'task_id'>
interface MrArchivePage {
  site_id:string|number; launch_id:string; device_id:string|number; address_id:string|number; role:string;
  operation:string; from_ns:string; before_ns:string; evidence:string; items:MrArchiveRow[]; next_cursor:MrArchiveCursor|null
}
type MrArchiveWireRow=Omit<MrArchiveRow,'site_id'|'device_id'|'address_id'|'task_id'|'session_id'> & {
  site_id:string|number; device_id:string|number; address_id:string|number; task_id:string|number; session_id:string|number
}
const mrArchiveRoutes = {
  MR_MESH_LINK: 'mr-mesh', MR_MESH_SWITCH_HISTORY: 'mr-mesh-switch-history',
  MR_CHANNEL_BUSY: 'mr-channel-busy', MR_RADIO_STATISTICS: 'mr-radio-statistics',
} as const
export type NativeMrArchiveOperation = keyof typeof mrArchiveRoutes
export interface NativeMrArchiveRawTarget {
  siteId:string;launchId:string;deviceId:string;addressId:string;role:'PRIMARY'|'BACKUP'
  operation:NativeMrArchiveOperation;taskId:string;sessionId:string;receiptSha256:string
}
export interface NativeMrCommandResultTarget extends NativeMrArchiveRawTarget {
  outcome:'OBSERVED'|'RAW_ONLY';factCount:number|null
}
export interface NativeMrChannelBusyObservation {
  ordinal:number;radio:number;row_index:number;device_time:string;ctl_busy:number|null;tx_busy:number|null;rx_busy:number|null;ext_busy:number|null
  ctl_channel:number;channel_band:string;bandwidth_mhz:number;record_interval_seconds:number
}
type NativeMrCommandResult<Row> = {
  outcome:'OBSERVED'|'RAW_ONLY';fact_count:number|null;command:{observations:Row[]}
}
export type NativeMrChannelBusyResult = NativeMrCommandResult<NativeMrChannelBusyObservation>
export interface NativeMrRadioStatisticsObservation {
  ordinal: number; radio: number; raw_line_number: number; counter: string; component: number | null; value: string; unit: 'bytes' | 'frames'
}
export type NativeMrRadioStatisticsResult = NativeMrCommandResult<NativeMrRadioStatisticsObservation> & {command: {radio: number}}
function validNativeMrChannelBusyObservation(row:NativeMrChannelBusyObservation,index:number):boolean {
  return !!row&&row.ordinal===index+1&&Number.isSafeInteger(row.radio)&&row.radio>=1&&row.radio<=3&&
    Number.isSafeInteger(row.row_index)&&row.row_index>=1&&row.row_index<=999&&
    /^(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$/.test(row.device_time)&&
    [row.ctl_busy,row.tx_busy,row.rx_busy,row.ext_busy].every(value=>value===null||Number.isSafeInteger(value)&&value>=0&&value<=100)&&
    Number.isSafeInteger(row.ctl_channel)&&row.ctl_channel>=1&&row.ctl_channel<=233&&
    typeof row.channel_band==='string'&&row.channel_band.length>=1&&row.channel_band.length<=16&&
    Number.isFinite(row.bandwidth_mhz)&&row.bandwidth_mhz>0&&row.bandwidth_mhz<=1000&&
    Number.isSafeInteger(row.record_interval_seconds)&&row.record_interval_seconds>=1&&row.record_interval_seconds<=3600
}
function nativeMrArchiveRawPath(target:NativeMrArchiveRawTarget):string {
  if([target.siteId,target.deviceId,target.addressId,target.taskId,target.sessionId].some(value=>!validIntegerId(value))||
    !['PRIMARY','BACKUP'].includes(target.role)||!Object.hasOwn(mrArchiveRoutes, target.operation)||
    !/^[a-f0-9]{64}$/.test(target.receiptSha256))
    throw Error('MR 归档 Raw 证据身份无效')
  const query=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,
    address_id:target.addressId,role:target.role,session_id:target.sessionId,receipt_sha256:target.receiptSha256})
  const route=mrArchiveRoutes[target.operation]
  return `/api/v2/integer/history-index/${route}/${target.taskId}/result/raw?${query}`
}
async function getNativeMrCommandResult<Row>(target:NativeMrCommandResultTarget,signal:AbortSignal,
  operation:'MR_CHANNEL_BUSY'|'MR_RADIO_STATISTICS',
  validObservations:(rows:Row[],radio:unknown)=>boolean,
){
  if(target.operation!==operation||(target.outcome==='RAW_ONLY'?target.factCount!==null:
    !Number.isSafeInteger(target.factCount)||target.factCount!<1||target.factCount!>256))
    throw Error('MR 历史事实范围无效')
  const rawPath=nativeMrArchiveRawPath(target)
  const path=rawPath.replace('/result/raw?','/result?')
  const result=await apiRequest<NativeMrCommandResult<Row> & {site_id:string|number;launch_id:string;device_id:string|number;address_id:string|number;role:string;operation:string;evidence:string;command:{site_id:string|number;device_id:string|number;address_id:string|number;historical_role:string;task_id:string|number;session_id:string|number;source_id:string|number;generation_id:string|number;received_ns:string;terminal_at_ns:string;origin:string;observation_semantics:string;raw_sha256:string;raw_receipt_sha256:string;original_receipt_sha256:string;observations:Row[];radio:number}}>(path,{signal,coalesce:false})
  signal.throwIfAborted()
  const rawOnly=target.outcome==='RAW_ONLY',command=result?.command
  const observedSemantics = operation === 'MR_RADIO_STATISTICS' ? 'DEVICE_REPORTED_RADIO_COUNTERS' : 'OBSERVATION_ONLY'
  const expectedSemantics = rawOnly ? 'RAW_ONLY_UNPARSED' : observedSemantics
  if(!command||integerQuickPingIdText(result.site_id)!==target.siteId||result.launch_id!==target.launchId||
    integerQuickPingIdText(result.device_id)!==target.deviceId||integerQuickPingIdText(result.address_id)!==target.addressId||
    result.role!==target.role||result.operation!==operation||result.outcome!==target.outcome||result.fact_count!==target.factCount||
    result.evidence!==(rawOnly?'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED')||
    integerQuickPingIdText(command.site_id)!==target.siteId||integerQuickPingIdText(command.device_id)!==target.deviceId||
    integerQuickPingIdText(command.address_id)!==target.addressId||command.historical_role!==target.role||
    integerQuickPingIdText(command.task_id)!==target.taskId||integerQuickPingIdText(command.session_id)!==target.sessionId||
    !integerQuickPingIdText(command.source_id)||!integerQuickPingIdText(command.generation_id)||syslogHistoryNs(command.received_ns)===null||
    command.terminal_at_ns!==command.received_ns||
    command.origin!=='NATIVE_CAPTURE'||command.observation_semantics!==expectedSemantics||
    !/^[a-f0-9]{64}$/.test(command.raw_sha256)||command.raw_receipt_sha256!==target.receiptSha256||command.original_receipt_sha256!==target.receiptSha256||
    !Array.isArray(command.observations)||command.observations.length!==(rawOnly?0:target.factCount)||
    !validObservations(command.observations,command.radio))
    throw Error('MR 原始回显或事实证据不一致')
  return result
}
export function getNativeMrChannelBusyResult(target:NativeMrCommandResultTarget,signal:AbortSignal):Promise<NativeMrChannelBusyResult>{
  return getNativeMrCommandResult<NativeMrChannelBusyObservation>(target,signal,'MR_CHANNEL_BUSY',(rows)=>
    rows.every(validNativeMrChannelBusyObservation)&&new Set(rows.map(row=>row.row_index)).size===rows.length)
}

const radioStatisticsCounters = ['TxFrameAllCnt','TxFrameAllBytes','RxFrameAllCnt','RxFrameAllBytes','TxRetryFrmCnt','TxErrFrmCnt','TxDiscardFrmCnt']
export function getNativeMrRadioStatisticsResult(target:NativeMrCommandResultTarget,signal:AbortSignal):Promise<NativeMrRadioStatisticsResult>{
  return getNativeMrCommandResult<NativeMrRadioStatisticsObservation>(target,signal,'MR_RADIO_STATISTICS',(rows,radio)=>{
    if (radio!==1&&radio!==2&&radio!==3) return false
    return rows.every((row,index)=>row?.ordinal===index+1&&row.radio===radio&&
      Number.isSafeInteger(row.raw_line_number)&&row.raw_line_number>0&&
      radioStatisticsCounters.includes(row.counter)&&row.unit===(row.counter.endsWith('Bytes')?'bytes':'frames')&&
      (row.component===null||radioStatisticsCounters.indexOf(row.counter)>=4&&Number.isSafeInteger(row.component)&&row.component>=1&&row.component<=4)&&
      typeof row.value==='string'&&/^(?:0|[1-9][0-9]{0,18})$/.test(row.value)&&BigInt(row.value)<=9223372036854775807n)&&
      new Set(rows.map(row=>row.counter+'/'+row.component)).size===rows.length
  })
}
export function nativeMrArchiveRawDownloadRequest(target:NativeMrArchiveRawTarget):BackendDownloadRequest {
  const url=new URL(nativeMrArchiveRawPath(target),'http://localhost')
  return {apiPath:url.pathname,query:Object.fromEntries(url.searchParams),
    suggestedName:`netconsole-v2-${target.operation.toLowerCase()}-${target.deviceId}-${target.taskId}.raw`,
    filters:[{name:'V2 MR Raw 原始证据',extensions:['raw']}]}
}
export async function getNativeMrArchiveRawEvidence(target:NativeMrArchiveRawTarget,signal:AbortSignal):Promise<Uint8Array> {
  const runtime=getRuntimeConfig()
  const response=await fetch(resolveApiUrl(nativeMrArchiveRawPath(target)),{signal,redirect:'error',
    credentials:runtime.hostType==='electron'?'include':'same-origin',headers:runtime.apiToken?{'X-NetConsole-Session':runtime.apiToken}:undefined})
  const payloadDigest=response.headers.get('x-netconsole-raw-payload-sha256')
  if(!response.ok||response.headers.get('cache-control')!=='no-store'||
    response.headers.get('x-netconsole-raw-receipt-sha256')!==target.receiptSha256||
    !payloadDigest||!/^[a-f0-9]{64}$/.test(payloadDigest))throw Error('MR Raw 收据校验不匹配')
  const payload=await response.arrayBuffer()
  if(!payload.byteLength||payload.byteLength>4*1024*1024)throw Error('MR Raw 长度无效')
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',payload)),byte=>byte.toString(16).padStart(2,'0')).join('')
  if(digest!==payloadDigest)throw Error('MR Raw SHA-256 校验不匹配')
  signal.throwIfAborted()
  return new Uint8Array(payload)
}
export async function getNativeMrArchive(target:MrHistoryTarget,{after,signal,operation='MR_MESH_LINK'}:{after?:MrArchiveCursor;signal:AbortSignal;operation?:NativeMrArchiveOperation}):Promise<MrArchivePage>{
  const from=syslogHistoryDateNs(target.from),before=syslogHistoryDateNs(target.before),limit=50
  const params=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,
    role:target.role,from_ns:String(from),before_ns:String(before),limit:String(limit)})
  if(after){params.set('after_ns',after.observed_at_ns);params.set('after_task_id',after.task_id)}
  const page=await apiRequest<Omit<MrArchivePage,'items'|'next_cursor'> & {
    items:MrArchiveWireRow[]; next_cursor:{observed_at_ns:string;task_id:string|number}|null
  }>(`/api/v2/integer/history-index/${mrArchiveRoutes[operation]}/archive?`+params,{signal,coalesce:false})
  signal.throwIfAborted()
  if(!page||integerQuickPingIdText(page.site_id)!==target.siteId||page.launch_id!==target.launchId||page.role!==target.role||
    integerQuickPingIdText(page.device_id)!==target.deviceId||integerQuickPingIdText(page.address_id)!==target.addressId||
    page.from_ns!==String(from)||page.before_ns!==String(before)||page.operation!==operation||
    page.evidence!=='NATIVE_LOCAL_SOURCE_TASKS_INDEXED'||!Array.isArray(page.items)||page.items.length>limit)
    throw Error('MR 归档索引范围无效。')
  let previous=after
  const items=page.items.map(row=>{
    const time=syslogHistoryNs(row?.observed_at_ns)
    const siteId=integerQuickPingIdText(row?.site_id),deviceId=integerQuickPingIdText(row?.device_id),addressId=integerQuickPingIdText(row?.address_id)
    const taskId=integerQuickPingIdText(row?.task_id),sessionId=integerQuickPingIdText(row?.session_id)
    if(!row||siteId!==target.siteId||row.operation!==operation||deviceId!==target.deviceId||addressId!==target.addressId||
      row.role!==target.role||!taskId||!sessionId||time===null||time<from||time>=before||
      !row.raw_receipt_sha256||!/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256)||
      typeof row.raw_locator!=='string'||!new RegExp(`^${operation.toLowerCase()}/session-${sessionId}/[1-9][0-9]*\\.raw$`).test(row.raw_locator)||
      !['OBSERVED','RAW_ONLY'].includes(row.outcome)||
      (row.outcome==='OBSERVED'?typeof row.fact_count!=='number'||!Number.isSafeInteger(row.fact_count)||row.fact_count<1||row.fact_count>256:row.fact_count!==null)||
      (previous&&(time<BigInt(previous.observed_at_ns)||time===BigInt(previous.observed_at_ns)&&BigInt(taskId)<=BigInt(previous.task_id))))
      throw Error('MR 归档记录或分页游标无效。')
    const normalized={...row,site_id:siteId,device_id:deviceId,address_id:addressId,task_id:taskId,session_id:sessionId}
    previous=normalized
    return normalized
  })
  const last=items.at(-1)
  if(page.next_cursor!==null&&(!page.next_cursor||items.length!==limit||!last||
    page.next_cursor.observed_at_ns!==last.observed_at_ns||integerQuickPingIdText(page.next_cursor.task_id)!==last.task_id))
    throw Error('MR 归档分页游标无效。')
  return {...page,items,next_cursor:page.next_cursor&&last?{observed_at_ns:last.observed_at_ns,task_id:last.task_id}:null}
}
interface MrPage {site_id:string|number;launch_id:string;device_id:string|number;address_id:string|number;role:string;operation:string;from_ns:string;before_ns:string;evidence:string;items:MrCommand[];has_more:boolean;next_cursor:MrHistoryCursor|null}
export function validMrRawLineNumbers(rows:readonly (MrObservation|AcObservation)[]):boolean {
  const lines=rows.map(row=>row && typeof row==='object' && 'interface' in row ? row.raw_line_number : undefined)
  return lines.every(line=>line===undefined)||lines.every((line,i)=>
    typeof line==='number'&&Number.isSafeInteger(line)&&line>(lines[i-1]??0))
}
export async function getNativeMrHistory(target:MrHistoryTarget,{after,signal,operation='MR_MESH_LINK',peer=false,limit=4}:{after?:MrHistoryCursor;signal:AbortSignal;operation?:'MR_MESH_LINK'|'AC_MESH_LINK';peer?:boolean;limit?:number}):Promise<MrPage>{
  const from=syslogHistoryDateNs(target.from),before=syslogHistoryDateNs(target.before)
  const params=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,
    role:target.role,from_ns:String(from),before_ns:String(before)})
  if(!Number.isSafeInteger(limit)||limit<1||limit>8||peer&&limit!==4)throw Error('MR 历史每页范围无效')
  if(!peer)params.set('limit',String(limit))
  if(after){params.set('after_ns',after.received_ns);params.set('after_task_id',String(after.task_id))}
  const page=await apiRequest<MrPage>('/api/v2/integer/history-index/'+(operation==='AC_MESH_LINK'?'ac':'mr')+'-mesh'+(peer?'-return/observations':'')+'?'+params,{signal,coalesce:false})
  signal.throwIfAborted()
  if(!page||integerQuickPingIdText(page.site_id)!==target.siteId||page.launch_id!==target.launchId||integerQuickPingIdText(page.device_id)!==target.deviceId||
    integerQuickPingIdText(page.address_id)!==target.addressId||page.role!==target.role||page.from_ns!==String(from)||page.before_ns!==String(before)||
    page.operation!==operation||page.evidence!==(peer?'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED')||!Array.isArray(page.items)||page.items.length>limit||typeof page.has_more!=='boolean')throw Error('MR 历史范围无效')
  let previous=after
  for(const item of page.items){
    const ns=syslogHistoryNs(item.received_ns),task=integerQuickPingIdText(item.task_id)
    if(ns===null||ns<from||ns>=before||!task||peer&&(syslogHistoryNs(item.terminal_at_ns)===null||BigInt(item.terminal_at_ns!)<ns)||!integerQuickPingIdText(item.session_id)||!integerQuickPingIdText(item.source_id)||!integerQuickPingIdText(item.generation_id)||
      typeof item.observed_address!=='string'||!Array.isArray(item.observations)||!item.observations.length||item.observations.length>256||
      (operation==='MR_MESH_LINK'&&!validMrRawLineNumbers(item.observations))||
      item.observations.some((row,i)=>!validMeshObservation(row,i,operation))||
      previous&&(ns<BigInt(previous.received_ns)||ns===BigInt(previous.received_ns)&&BigInt(task)<=BigInt(previous.task_id)))throw Error('MR 原始观测无效')
    previous=item
  }
  if(page.has_more? page.items.length!==limit||!page.next_cursor||!previous||page.next_cursor.received_ns!==previous.received_ns||integerQuickPingIdText(page.next_cursor.task_id)!==integerQuickPingIdText(previous.task_id):page.next_cursor!==null)throw Error('MR 历史游标无效')
  return page
}

export function meshObservationDownloadRequest(target:MrHistoryTarget,options:{ac?:boolean;peer?:boolean}):BackendDownloadRequest {
  return {apiPath:'/api/v2/integer/history-index/mesh-observation-export',
    query:{site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,role:target.role,
      from_at:target.from,before_at:target.before,operation:options.ac?'AC_MESH_LINK':'MR_MESH_LINK',origin:options.peer?'MACHINE_RETURN':'NATIVE_CAPTURE',format:'json'},
    suggestedName:`netconsole-v2-${options.ac?'ac':'mr'}-mesh-${options.peer?'returned':'local'}.json`,
    filters:[{name:'V2 Mesh-Link 已核证观测及原始回显 JSON',extensions:['json']}]}
}

export function nativeMrArchiveDownloadRequest(
  target:MrHistoryTarget,operation:NativeMrArchiveOperation,
):BackendDownloadRequest {
  const name=operation==='MR_MESH_SWITCH_HISTORY'?'mr-switch-history':operation==='MR_MESH_LINK'?'mr-mesh-link':mrArchiveRoutes[operation]
  return {apiPath:'/api/v2/integer/history-index/mesh-observation-export',
    query:{site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,
      role:target.role,from_at:target.from,before_at:target.before,operation,origin:'NATIVE_CAPTURE',format:'json',include_raw_only:'true'},
    suggestedName:'netconsole-v2-'+name+'-'+target.deviceId+'-'+target.addressId+'.json',
    filters:[{name:'V2 MR 归档事实及原始回显 JSON',extensions:['json']}]}
}
