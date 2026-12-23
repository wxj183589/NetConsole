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
function validComparison(value:NativeConfigContent['comparison']):boolean {
  if(value===null)return true
  if(!value||!Array.isArray(value.rows)||value.rows.length>6000||!value.summary)return false
  const count=(number:unknown)=>typeof number==='number'&&Number.isSafeInteger(number)&&number>=0
  const line=(number:unknown)=>number===null|| (count(number)&&number!==0)
  return [value.summary.added,value.summary.removed,value.summary.modified].every(count)
    &&value.rows.every(row=>row&&['=','+','-','~'].includes(row.status)&&line(row.left_line)&&line(row.right_line)
      &&typeof row.left_text==='string'&&typeof row.right_text==='string')
}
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
      || !validComparison(value.comparison)) throw new Error('配置快照正文无效')
  return value
}

export interface ConfigSnapshotChoice extends ConfigTarget { taskId:string;configType:'running'|'saved' }
interface ComparisonSide {device_id:string;address_id:string;task_id:string;config_type:'running'|'saved';observed_at_ns:string;content:string}
export interface NativeConfigComparison {site_id:string;launch_id:string;left:ComparisonSide;right:ComparisonSide;comparison:NativeConfigContent['comparison']}
export async function compareNativeConfigs(left:ConfigSnapshotChoice,right:ConfigSnapshotChoice,signal?:AbortSignal):Promise<NativeConfigComparison> {
  if(left.siteId!==right.siteId||left.launchId!==right.launchId||!id(left.taskId)||!id(right.taskId)
      ||![left.configType,right.configType].every(type=>type==='running'||type==='saved'))throw new Error('配置对比范围已改变')
  const params=query(left)
  params.set('task_id',left.taskId);params.set('config_type',left.configType)
  params.set('right_device_id',right.deviceId);params.set('right_address_id',right.addressId)
  params.set('right_task_id',right.taskId);params.set('right_config_type',right.configType)
  const value=await apiRequest<NativeConfigComparison>(path+'/compare?'+params,{signal,coalesce:false})
  const matches=(side:ComparisonSide,choice:ConfigSnapshotChoice)=>side?.device_id===choice.deviceId&&side.address_id===choice.addressId
    &&side.task_id===choice.taskId&&side.config_type===choice.configType&&id(side.observed_at_ns)
    &&typeof side.content==='string'&&side.content.length<=1048576
  if(value.site_id!==left.siteId||value.launch_id!==left.launchId||!matches(value.left,left)||!matches(value.right,right)
      ||!validComparison(value.comparison))
    throw new Error('配置快照对比结果未确认')
  return value
}

import type { V2ConfigExportRequest } from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter,getRuntimeConfig } from '../platform/runtime'
export async function exportNativeConfig(siteId:string,launchId:string,request:V2ConfigExportRequest) {
  const current=()=>{const cfg=getRuntimeConfig();return cfg.integerPersistentReadOnly?.siteId===siteId
    &&cfg.integerPersistentReadOnly.launchId===launchId&&cfg.v2RuntimeCollectionOperations?.includes('config-snapshot')}
  if(!current())throw new Error('配置导出局点已变化')
  const action=getPlatformAdapter().exportV2ConfigSnapshot
  if(!action)throw new Error('本机配置导出不可用')
  const result=await action(request)
  if(!current()||!['saved','cancelled','exists','failed'].includes(result.status))throw new Error('配置导出未确认')
  return result.status
}
