import { apiRequest } from './client'
import { getRuntimeConfig,getPlatformAdapter } from '../platform/runtime'
import type { V2MeshCycleRequest } from '../../../desktop_electron/src/shared/bridge'
export type MeshCycleScope={siteId:string;launchId:string}
export type MeshCycleOperation=V2MeshCycleRequest['operation']
export interface MeshCycleState {
  site_id:string;launch_id:string;cycle_id:string|null
  state:'idle'|'starting'|'preparing'|'running'|'waiting'|'stopping'|'stopped'|'failed'|'partial'|'drain_unconfirmed'|'round_limit'
  failure_reason:MeshCycleFailure|null
  active:boolean;target:V2MeshCycleRequest['target']|null;period_seconds:number|null;rounds_started:number;rounds_completed:number
  last:{task_id:string;session_id:string;outcome:'OBSERVED'|'RAW_ONLY'|'FAILED'|'CANCELLED';fact_count:number|null;raw_receipt_sha256:string|null;observed_at_ns:string|null}|null
}
export type MeshCycleFailure='WORKER_START_FAILED'|'TARGET_OR_CREDENTIAL_CHANGED'|'TASK_PREPARATION_FAILED'|'CREDENTIAL_DELIVERY_FAILED'|'COLLECTION_OR_TERMINAL_CHECK_FAILED'|'ROUND_NOT_OBSERVED'|'DRAIN_UNCONFIRMED'|'DRAIN_RECOVERED'|'ROUND_LIMIT'
const failures=['WORKER_START_FAILED','TARGET_OR_CREDENTIAL_CHANGED','TASK_PREPARATION_FAILED','CREDENTIAL_DELIVERY_FAILED','COLLECTION_OR_TERMINAL_CHECK_FAILED','ROUND_NOT_OBSERVED','DRAIN_UNCONFIRMED','DRAIN_RECOVERED','ROUND_LIMIT']
const validId=(value:unknown)=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const validCycle=(value:unknown)=>typeof value==='string'&&/^[0-9a-f]{32}$/.test(value)
function ensure(scope:MeshCycleScope,operation:MeshCycleOperation){
  const config=getRuntimeConfig(),current=config.integerPersistentReadOnly
  if(config.v2MeshCycle!==true||!config.v2RuntimeCollectionOperations?.includes(operation)||current?.siteId!==scope.siteId||current.launchId!==scope.launchId)throw new Error('Mesh-Link 周期采集当前不可用')
}
function verify(scope:MeshCycleScope,operation:MeshCycleOperation,v:MeshCycleState){
  ensure(scope,operation)
  if(v?.site_id!==scope.siteId||v.launch_id!==scope.launchId||
    !['idle','starting','preparing','running','waiting','stopping','stopped','failed','partial','drain_unconfirmed','round_limit'].includes(v.state)||
    (v.failure_reason!==null&&!failures.includes(v.failure_reason))||
    (['failed','partial','drain_unconfirmed','round_limit'].includes(v.state)!==(v.failure_reason!==null))||
    typeof v.active!=='boolean'||!Number.isSafeInteger(v.rounds_started)||!Number.isSafeInteger(v.rounds_completed)||
    v.rounds_completed<0||v.rounds_started<v.rounds_completed||
    v.active!==['starting','preparing','running','waiting','stopping'].includes(v.state)||
    (v.state==='idle'?v.cycle_id!==null||v.target!==null||v.period_seconds!==null:
      !validCycle(v.cycle_id)||!v.target||!validId(v.target.device_id)||!validId(v.target.address_id)||
      !['PRIMARY','BACKUP'].includes(v.target.role)||typeof v.target.address!=='string'||v.target.address.length>45||
      !Number.isInteger(v.period_seconds)||Number(v.period_seconds)<5||Number(v.period_seconds)>3600)||
    (v.last!==null&&(!validId(v.last.task_id)||!validId(v.last.session_id)||!['OBSERVED','RAW_ONLY','FAILED','CANCELLED'].includes(v.last.outcome)||
      (v.last.outcome==='OBSERVED'? !Number.isSafeInteger(v.last.fact_count)||v.last.fact_count!<1:v.last.fact_count!==null)||
      (['OBSERVED','RAW_ONLY'].includes(v.last.outcome)?typeof v.last.raw_receipt_sha256!=='string'||!/^[0-9a-f]{64}$/.test(v.last.raw_receipt_sha256)||typeof v.last.observed_at_ns!=='string'||!/^[1-9][0-9]{0,18}$/.test(v.last.observed_at_ns):v.last.raw_receipt_sha256!==null||v.last.observed_at_ns!==null))))
    throw new Error('Mesh-Link 周期状态或持久化证据无效')
  return v
}
function url(scope:MeshCycleScope,operation:MeshCycleOperation,cycleId?:string){
  ensure(scope,operation)
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  if(cycleId!==undefined){if(!validCycle(cycleId))throw new Error('Mesh-Link 周期身份未确认');params.set('cycle_id',cycleId)}
  return '/api/v2/integer/catalog/mesh-cycle/'+operation+(cycleId===undefined?'':'/stop')+'?'+params
}
export async function readMeshCycle(scope:MeshCycleScope,operation:MeshCycleOperation,signal?:AbortSignal){
  return verify(scope,operation,await apiRequest<MeshCycleState>(url(scope,operation),{signal,coalesce:false}))
}
export async function stopMeshCycle(scope:MeshCycleScope,operation:MeshCycleOperation,cycleId:string,signal?:AbortSignal){
  const result=verify(scope,operation,await apiRequest<MeshCycleState>(url(scope,operation,cycleId),{method:'POST',signal,coalesce:false}))
  if(result.cycle_id!==cycleId)throw Error('停止返回非所选周期')
  return result
}
export async function startMeshCycle(scope:MeshCycleScope,request:V2MeshCycleRequest){
  ensure(scope,request.operation)
  const action=getPlatformAdapter().startV2MeshCycle
  if(!action)throw new Error('当前正式 Mesh-Link 周期入口不可用')
  const result=await action(request)
  ensure(scope,request.operation)
  if(!result||!['accepted','failed','cancelled','unconfirmed'].includes(result.status)||result.status==='accepted'&&!validCycle(result.cycleId))throw new Error('Mesh-Link 周期启动未确认')
  return result
}
