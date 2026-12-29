import { apiRequest } from './client'
import { validIntegerId } from './v2IntegerCatalog'
import { readPersistedTaskHistory } from './v2PersistentTaskHistory'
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
function validComparison(value:NativeConfigContent['comparison'],original:string,modified:string):boolean {
  if(value===null)return true
  if(!value||!Array.isArray(value.rows)||value.rows.length>6000||!value.summary)return false
  const count=(number:unknown)=>typeof number==='number'&&Number.isSafeInteger(number)&&number>=0
  const line=(number:unknown)=>number===null|| (count(number)&&number!==0)
  if(!([value.summary.added,value.summary.removed,value.summary.modified].every(count)
    &&value.rows.every(row=>row&&['=','+','-','~'].includes(row.status)&&line(row.left_line)&&line(row.right_line)
      &&typeof row.left_text==='string'&&typeof row.right_text==='string')))return false
  // Match Python splitlines without recomputing the backend comparison.
  const lines=(text:string)=>{
    if(!text)return []
    const rows=text.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/)
    if(rows.at(-1)==='')rows.pop()
    return rows
  }
  const left=lines(original),right=lines(modified)
  let leftIndex=0,rightIndex=0,added=0,removed=0,modifiedBlocks=0,inModified=false
  for(const row of value.rows){
    if(row.left_line!==null){
      if(row.left_line!==leftIndex+1||left[leftIndex]!==row.left_text)return false
      leftIndex++
    }else if(row.left_text!=='')return false
    if(row.right_line!==null){
      if(row.right_line!==rightIndex+1||right[rightIndex]!==row.right_text)return false
      rightIndex++
    }else if(row.right_text!=='')return false
    if(row.status==='+'){if(row.left_line!==null||row.right_line===null)return false;added++}
    else if(row.status==='-'){if(row.right_line!==null||row.left_line===null)return false;removed++}
    else if(row.left_line===null||row.right_line===null||(row.status==='='&&row.left_text!==row.right_text))return false
    if(row.status==='~'&&!inModified)modifiedBlocks++
    inModified=row.status==='~'
  }
  return leftIndex===left.length&&rightIndex===right.length&&added===value.summary.added
    &&removed===value.summary.removed&&modifiedBlocks===value.summary.modified
}
export interface ConfigHistoryCursor { observed_at_ns:string;task_id:string }
export async function listNativeConfigHistory(target:ConfigTarget,signal?:AbortSignal,before?:ConfigHistoryCursor) {
  const params=query(target)
  if(before){
    if(!id(before.observed_at_ns)||!id(before.task_id))throw new Error('配置历史游标无效')
    params.set('before_observed_at_ns',before.observed_at_ns);params.set('before_task_id',before.task_id)
  }
  const value=await apiRequest<ConfigBinding&{items:ConfigHistoryItem[];has_more?:boolean}>(path+'?'+params,{signal,coalesce:false})
  requireScope(target,value)
  if (!Array.isArray(value.items)||value.items.length>100||(value.has_more!==undefined&&typeof value.has_more!=='boolean')||value.items.some(row=>!id(row.task_id)||!id(row.session_id)||!id(row.observed_at_ns)||!['OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(row.outcome)
      || (row.outcome==='OBSERVED'?row.fact_count!==2:row.fact_count!==null))) throw new Error('配置快照索引无效')
  let previous=before
  for(const row of value.items){
    if(previous&&(BigInt(row.observed_at_ns)>BigInt(previous.observed_at_ns)
      ||(row.observed_at_ns===previous.observed_at_ns&&BigInt(row.task_id)>=BigInt(previous.task_id))))throw new Error('配置历史顺序无效')
    previous=row
  }
  return {items:value.items,has_more:value.has_more}
}

export async function readNativeConfigRawReceipt(target: ConfigTarget & {role: 'PRIMARY' | 'BACKUP'}, row: ConfigHistoryItem, signal: AbortSignal) {
  const state = row.outcome === 'OBSERVED' && row.fact_count === 2 ? 'COMPLETED'
    : row.outcome === 'RAW_ONLY' && row.fact_count === null ? 'RAW_ONLY' : undefined
  if (!state || !validIntegerId(row.task_id)
    || !validIntegerId(row.session_id) || !validIntegerId(row.observed_at_ns)
    || !validIntegerId(target.deviceId) || !validIntegerId(target.addressId)) {
    throw new Error('配置快照 Raw 身份无效')
  }
  // Seek immediately above the selected session so an old snapshot does not require paging through newer tasks.
  const nextSession = String(BigInt(row.session_id) + 1n)
  const toWireId = (value: string) => Number.isSafeInteger(Number(value)) ? Number(value) : value
  const page = await readPersistedTaskHistory(target, {
    operation: 'CONFIG_SNAPSHOT', state,
    target: { deviceId: toWireId(target.deviceId), addressId: toWireId(target.addressId), role: target.role },
    cursor: validIntegerId(nextSession) ? nextSession : null, signal,
  })
  const task = page.items.find(item => String(item.session_id) === row.session_id && String(item.task_id) === row.task_id)
  if (!task || task.outcome !== row.outcome || task.fact_count !== row.fact_count
    || String(task.completed_at_ns) !== row.observed_at_ns || !task.raw_receipt_sha256) {
    throw new Error('配置快照 Raw 收据未核实')
  }
  return task.raw_receipt_sha256
}
export async function readNativeConfigContent(target:ConfigTarget,taskId:string,signal?:AbortSignal) {
  if (!id(taskId)) throw new Error('配置快照标识无效')
  const value=await apiRequest<NativeConfigContent>(path+'/'+taskId+'?'+query(target),{signal,coalesce:false})
  requireScope(target,value)
  if (value.task_id!==taskId||!id(value.observed_at_ns)||typeof value.running!=='string'||typeof value.saved!=='string'||value.running.length>1048576||value.saved.length>1048576
      || !validComparison(value.comparison,value.saved,value.running)) throw new Error('配置快照正文无效')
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
      ||!validComparison(value.comparison,value.left.content,value.right.content))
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

export interface ConfigBatchScope {siteId:string;launchId:string}
export interface ConfigBatchItem {
  device_id:string;address_id:string;role:'PRIMARY'|'BACKUP';address:string;
  state:string;reason:string|null;task_id:string|null;session_id:string|null;fact_count:number|null;raw_receipt_sha256:string|null
}
export interface ConfigBatchStatus {site_id:string;launch_id:string;batch_id:string|null;status:string;items:ConfigBatchItem[]}
const batchQuery=(scope:ConfigBatchScope)=>new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
export async function readConfigBatch(scope:ConfigBatchScope,signal?:AbortSignal,batchId?:string):Promise<ConfigBatchStatus>{
  const params=batchQuery(scope)
  if(batchId!==undefined){if(!/^[a-f0-9]{32}$/.test(batchId))throw new Error('配置批次范围已改变');params.set('batch_id',batchId)}
  const value=await apiRequest<ConfigBatchStatus>(path+(batchId===undefined?'/batch':'/batch/stop')+'?'+params,
    {signal,coalesce:false,...(batchId!==undefined?{method:'POST'}:{})})
  if(value.site_id!==scope.siteId||value.launch_id!==scope.launchId||!['idle','preflight','running','completed','partial','cancelled','failed','drain_unconfirmed'].includes(value.status)
      ||(value.batch_id===null?value.status!=='idle':!/^[a-f0-9]{32}$/.test(value.batch_id))||(batchId!==undefined&&value.batch_id!==batchId)
      ||!Array.isArray(value.items)||value.items.length>64||value.items.some(item=>!id(item.device_id)||!id(item.address_id)||!['PRIMARY','BACKUP'].includes(item.role)
        ||typeof item.address!=='string'||item.address.length>45||!['waiting','ready','queued','running','preparing','observed','raw_only','failed','cancelled','not_submitted','blocked','prepare_unconfirmed','drain_unconfirmed'].includes(item.state)
        ||(item.task_id!==null&&!id(item.task_id))||(item.session_id!==null&&!id(item.session_id))
        ||(item.state==='observed'&&(item.fact_count!==2||!id(item.task_id)||!id(item.session_id)||!item.raw_receipt_sha256||!/^[a-f0-9]{64}$/.test(item.raw_receipt_sha256)))))throw new Error('配置批次证据范围未确认')
  return value
}
export interface ConfigBatchPreview {
  device_id:string;name:string|null;role:'PRIMARY'|'BACKUP';address_id:string|null;address:string|null;eligible:boolean;reason:string|null
}
export async function previewConfigBatch(scope:ConfigBatchScope,deviceIds:string[],role:'PRIMARY'|'BACKUP',signal?:AbortSignal):Promise<ConfigBatchPreview[]> {
  if(!deviceIds.length||deviceIds.length>64||new Set(deviceIds).size!==deviceIds.length||!deviceIds.every(id))throw new Error('批量设备范围无效')
  const params=batchQuery(scope);params.set('role',role);deviceIds.forEach(value=>params.append('device_id',value))
  const value=await apiRequest<ConfigBatchScope&{site_id:string;launch_id:string;items:ConfigBatchPreview[]}>(path+'/batch-targets?'+params,{signal,coalesce:false})
  if(value.site_id!==scope.siteId||value.launch_id!==scope.launchId||!Array.isArray(value.items)||value.items.length!==deviceIds.length
      ||value.items.some((row,index)=>row.device_id!==deviceIds[index]||row.role!==role||typeof row.eligible!=='boolean'
        ||(row.eligible?(!id(row.address_id)||typeof row.address!=='string'||row.address.length>45||typeof row.name!=='string'||row.reason!==null)
          :(row.address_id!==null||row.address!==null||!['device_not_available','requested_address_missing','address_ambiguous_select_individually'].includes(row.reason??'')))))
    throw new Error('批量设备地址范围未确认')
  return value.items
}
