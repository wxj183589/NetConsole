import type { BackendDownloadRequest } from '../../../desktop_electron/src/shared/bridge'
import { syslogHistoryDateNs } from './v2CopySyslogHistory'
type NativeWmeshBinding = {siteId:string;launchId:string}
type NativeWmeshSelection = {deviceId:string;addressId:string;role:'PRIMARY'|'BACKUP';startTime:string;endTime:string;eventType?:string;mac?:string;macField?:'PEER'|'RADIO';keyword?:string}

/** Normal approved save: exact selected address, never a whole-site Raw export. */
export function wmeshEventDownloadRequest(binding:NativeWmeshBinding, selection:NativeWmeshSelection):BackendDownloadRequest {
  const query:Record<string,string> = {site_id:binding.siteId,requested_launch_id:binding.launchId,
    device_id:selection.deviceId,address_id:selection.addressId,role:selection.role,from_at:new Date(selection.startTime).toISOString(),
    before_at:new Date(selection.endTime).toISOString(),event_type:selection.eventType??'MESH_ACTIVELINK_SWITCH',format:'json'}
  if(selection.mac?.trim()){query.mac=selection.mac.trim();query.mac_field=selection.macField??'PEER'}
  if(selection.keyword?.trim())query.keyword=selection.keyword.trim()
  return {apiPath:'/api/v2/integer/history-index/wmesh-event-export',query,suggestedName:'netconsole-v2-wmesh-events.json',
    filters:[{name:'V2 已核证事件及原始报文 JSON',extensions:['json']}]}
}

/** Exact selected address and original message payloads, never a whole-site segment. */
export function syslogMessageDownloadRequest(binding:NativeWmeshBinding, selection:Pick<NativeWmeshSelection,'deviceId'|'addressId'|'role'|'startTime'|'endTime'>):BackendDownloadRequest {
  const {deviceId,addressId,role,startTime,endTime}=selection
  const from = syslogHistoryDateNs(startTime), before = syslogHistoryDateNs(endTime)
  if (from >= before || before - from > 31n * 86_400_000_000_000n) throw new Error('所选地址 Syslog 导出时间范围无效')
  return {...wmeshEventDownloadRequest(binding,{deviceId,addressId,role,startTime,endTime,eventType:'SYSLOG_ALL'}),
    suggestedName:'netconsole-v2-syslog-messages.json',
    filters:[{name:'V2 所选地址原始日志与事实 JSON',extensions:['json']}]}
}
