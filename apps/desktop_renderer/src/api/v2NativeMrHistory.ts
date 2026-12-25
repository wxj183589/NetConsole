import { apiRequest } from './client'
import type {BackendDownloadRequest} from '../../../desktop_electron/src/shared/bridge'
import { integerQuickPingIdText } from './v2IntegerCatalog'
import { syslogHistoryDateNs, syslogHistoryNs } from './v2CopySyslogHistory'
import type { HistorySelection } from './v2IntegerHistoryIndex'
export type MrHistoryTarget = Omit<HistorySelection,'kind'>
export interface MrHistoryCursor { received_ns:string; task_id:string|number }
export interface MrObservation {ordinal:number;raw_line_number?:number;peer_name:string;peer_mac:string;bssid:string;interface:string;reported_link_state:string;rssi:number;radio_mode:string;reported_online_time:string}
export interface AcObservation {ordinal:number;device_clock:string|null;local_ap_name:string;peer_name:string;peer_mac:string;local_mac:string;reported_link_state:string;rssi:number|null;rx_packets:string|number;tx_packets:string|number}
export interface MrCommand extends MrHistoryCursor {terminal_at_ns?:string;session_id:string|number;source_id:string|number;generation_id:string|number;observed_address:string;observations:(MrObservation|AcObservation)[]}
interface MrPage {site_id:string|number;launch_id:string;device_id:string|number;address_id:string|number;role:string;operation:string;from_ns:string;before_ns:string;evidence:string;items:MrCommand[];has_more:boolean;next_cursor:MrHistoryCursor|null}

export function validMrRawLineNumbers(rows:readonly (MrObservation|AcObservation)[]):boolean {
  const lines=rows.map(row=>row && typeof row==='object' && 'interface' in row ? row.raw_line_number : undefined)
  return lines.every(line=>line===undefined)||lines.every((line,i)=>
    typeof line==='number'&&Number.isSafeInteger(line)&&line>(lines[i-1]??0))
}

export async function getNativeMrHistory(target:MrHistoryTarget,{after,signal,operation='MR_MESH_LINK',peer=false}:{after?:MrHistoryCursor;signal:AbortSignal;operation?:'MR_MESH_LINK'|'AC_MESH_LINK';peer?:boolean}):Promise<MrPage>{
  const from=syslogHistoryDateNs(target.from),before=syslogHistoryDateNs(target.before)
  const params=new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,
    role:target.role,from_ns:String(from),before_ns:String(before)})
  if(!peer)params.set('limit','4')
  if(after){params.set('after_ns',after.received_ns);params.set('after_task_id',String(after.task_id))}
  const page=await apiRequest<MrPage>('/api/v2/integer/history-index/'+(operation==='AC_MESH_LINK'?'ac':'mr')+'-mesh'+(peer?'-return/observations':'')+'?'+params,{signal,coalesce:false})
  signal.throwIfAborted()
  if(!page||integerQuickPingIdText(page.site_id)!==target.siteId||page.launch_id!==target.launchId||integerQuickPingIdText(page.device_id)!==target.deviceId||
    integerQuickPingIdText(page.address_id)!==target.addressId||page.role!==target.role||page.from_ns!==String(from)||page.before_ns!==String(before)||
    page.operation!==operation||page.evidence!==(peer?'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED':'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED')||!Array.isArray(page.items)||page.items.length>4||typeof page.has_more!=='boolean')throw Error('MR 历史范围无效')
  let previous=after
  for(const item of page.items){
    const ns=syslogHistoryNs(item.received_ns),task=integerQuickPingIdText(item.task_id)
    if(ns===null||ns<from||ns>=before||!task||peer&&(syslogHistoryNs(item.terminal_at_ns)===null||BigInt(item.terminal_at_ns!)<ns)||!integerQuickPingIdText(item.session_id)||!integerQuickPingIdText(item.source_id)||!integerQuickPingIdText(item.generation_id)||
      typeof item.observed_address!=='string'||!Array.isArray(item.observations)||!item.observations.length||item.observations.length>256||
      (operation==='MR_MESH_LINK'&&!validMrRawLineNumbers(item.observations))||
      item.observations.some((row,i)=>!row||row.ordinal!==i+1||[row.peer_name,row.peer_mac,row.reported_link_state].some(v=>typeof v!=='string')||
        (operation==='AC_MESH_LINK'? !('local_ap_name' in row)||[row.local_ap_name,row.local_mac].some(v=>typeof v!=='string')||
          (row.rssi!==null&&!Number.isSafeInteger(row.rssi))||(row.device_clock!==null&&typeof row.device_clock!=='string')||
          [row.rx_packets,row.tx_packets].some(v=>v!==0&&!integerQuickPingIdText(v))
          :!('interface' in row)||!Number.isSafeInteger(row.rssi)||[row.bssid,row.interface,row.radio_mode,row.reported_online_time].some(v=>typeof v!=='string')))||
      previous&&(ns<BigInt(previous.received_ns)||ns===BigInt(previous.received_ns)&&BigInt(task)<=BigInt(previous.task_id)))throw Error('MR 原始观测无效')
    previous=item
  }
  if(page.has_more? page.items.length!==4||!page.next_cursor||!previous||page.next_cursor.received_ns!==previous.received_ns||integerQuickPingIdText(page.next_cursor.task_id)!==integerQuickPingIdText(previous.task_id):page.next_cursor!==null)throw Error('MR 历史游标无效')
  return page
}

export function meshObservationDownloadRequest(target:MrHistoryTarget,options:{ac?:boolean;peer?:boolean}):BackendDownloadRequest {
  return {apiPath:'/api/v2/integer/history-index/mesh-observation-export',
    query:{site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,role:target.role,
      from_at:target.from,before_at:target.before,operation:options.ac?'AC_MESH_LINK':'MR_MESH_LINK',origin:options.peer?'MACHINE_RETURN':'NATIVE_CAPTURE',format:'json'},
    suggestedName:`netconsole-v2-${options.ac?'ac':'mr'}-mesh-${options.peer?'returned':'local'}.json`,
    filters:[{name:'V2 Mesh-Link 已核证观测及原始回显 JSON',extensions:['json']}]}
}
