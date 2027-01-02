import { apiRequest } from './client'
import { validIntegerId } from './v2IntegerCatalog'

function identity(value:unknown):string {
  if (typeof value==='number' && (!Number.isSafeInteger(value)||value<=0)) throw new Error('设备档案身份无效')
  if ((typeof value!=='string' && typeof value!=='number') || !validIntegerId(String(value))) throw new Error('设备档案身份无效')
  return String(value)
}

export interface DeviceArchiveMetadata {
  vendor: string | null
  model: string | null
  serial: string | null
  source: 'USER_CONFIRMED'
  updated_at_ns: string
}
export interface ArchiveMetadataScope { siteId:string;launchId:string;deviceId:string }
interface Response { site_id:string;launch_id:string;device_id:string;metadata:DeviceArchiveMetadata|null }
export type DeviceArchiveMetadataEdit=Pick<DeviceArchiveMetadata,'vendor'|'model'|'serial'> & {expected_updated_at_ns:string|null}

function path(scope:ArchiveMetadataScope) {
  if(!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('档案局点范围无效')
  const params=new URLSearchParams({site_id:identity(scope.siteId),requested_launch_id:scope.launchId})
  return `/api/v2/integer/catalog/devices/${identity(scope.deviceId)}/archive-metadata?${params}`
}
function validate(scope:ArchiveMetadataScope,value:Response) {
  if (!value || identity(value.site_id)!==scope.siteId || value.launch_id!==scope.launchId || identity(value.device_id)!==scope.deviceId) throw new Error('档案设备范围已变化')
  const record=value.metadata
  if(record!==null && (!record || record.source!=='USER_CONFIRMED'
    || !/^[1-9][0-9]{0,18}$/.test(record.updated_at_ns) || BigInt(record.updated_at_ns)>9223372036854775807n
    || [record.vendor,record.model,record.serial].some(v=>v!==null && (typeof v!=='string'||!v||v.length>255||v.trim()!==v||/[\x00-\x1f\x7f]/.test(v))))) throw new Error('设备资料无法核实')
  return record
}
export async function getArchiveMetadata(scope:ArchiveMetadataScope,signal?:AbortSignal) {
  return validate(scope,await apiRequest<Response>(path(scope),{signal,coalesce:false}))
}
export async function putArchiveMetadata(scope:ArchiveMetadataScope,payload:DeviceArchiveMetadataEdit) {
  return validate(scope,await apiRequest<Response>(path(scope),{method:'PUT',body:JSON.stringify(payload),coalesce:false}))
}
