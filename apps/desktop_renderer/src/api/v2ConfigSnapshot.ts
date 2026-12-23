import { apiRequest } from './client'
import type { ConfigDiffRow, ConfigDiffSummary } from '../types/configCollection'

export interface ConfigTarget { siteId:string;launchId:string;deviceId:string;addressId:string }
export interface ConfigHistoryItem { task_id:string;session_id:string;observed_at_ns:string;outcome:'OBSERVED'|'RAW_ONLY'|'FAILED'|'CANCELLED'|'DRAIN_UNCONFIRMED';fact_count:number|null }
interface ConfigBinding {site_id:string;launch_id:string;device_id:string;address_id:string}
export interface NativeConfigContent extends ConfigBinding { task_id:string;observed_at_ns:string;running:string;saved:string;comparison:{rows:ConfigDiffRow[];summary:ConfigDiffSummary}|null }
const path='/api/v2/integer/catalog/config-snapshot'
const query=(target:ConfigTarget)=>new URLSearchParams({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId})
function requireScope(target:ConfigTarget,value:ConfigBinding) {
  if (value.site_id!==target.siteId || value.launch_id!==target.launchId || value.device_id!==target.deviceId || value.address_id!==target.addressId) throw new Error('配置快照局点或设备范围已变化')
}
const id=(value:unknown)=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)
export async function listNativeConfigHistory(target:ConfigTarget,signal?:AbortSignal) {
  const value=await apiRequest<ConfigBinding&{items:ConfigHistoryItem[]}>(path+'?'+query(target),{signal,coalesce:false})
  requireScope(target,value)
  if (!Array.isArray(value.items)||value.items.length>100||value.items.some(row=>!id(row.task_id)||!id(row.session_id)||!id(row.observed_at_ns)||!['OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(row.outcome)
      || (row.outcome==='OBSERVED'?row.fact_count!==2:row.fact_count!==null))) throw new Error('配置快照索引无效')
  return value.items
}
export async function readNativeConfigContent(target:ConfigTarget,taskId:string,signal?:AbortSignal) {
  if (!id(taskId)) throw new Error('配置快照标识无效')
  const value=await apiRequest<NativeConfigContent>(path+'/'+taskId+'?'+query(target),{signal,coalesce:false})
  requireScope(target,value)
  if (value.task_id!==taskId||!id(value.observed_at_ns)||typeof value.running!=='string'||typeof value.saved!=='string'||value.running.length>1048576||value.saved.length>1048576
      || (value.comparison!==null&&(!Array.isArray(value.comparison?.rows)||value.comparison.rows.length>6000))) throw new Error('配置快照正文无效')
  return value
}
