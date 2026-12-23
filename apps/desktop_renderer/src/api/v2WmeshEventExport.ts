import type { BackendDownloadRequest } from '../../../desktop_electron/src/shared/bridge'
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
