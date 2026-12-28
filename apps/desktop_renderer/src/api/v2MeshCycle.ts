import { apiRequest } from './client'
import { getRuntimeConfig,getPlatformAdapter } from '../platform/runtime'
import type { V2MeshCycleRequest, V2MeshBatchTarget } from '../../../desktop_electron/src/shared/bridge'
type MeshCycleTarget = V2MeshBatchTarget & {readonly radio?:1|2|3}
export type MeshCycleScope={siteId:string;launchId:string}
export type MeshCycleOperation=V2MeshCycleRequest['operation']
export interface MeshCycleState {
  site_id:string;launch_id:string;cycle_id:string|null
  state:'idle'|'starting'|'preparing'|'running'|'waiting'|'stopping'|'stopped'|'failed'|'partial'|'drain_unconfirmed'|'round_limit'
  failure_reason:MeshCycleFailure|null
  active:boolean;target:MeshCycleTarget|null;period_seconds:number|null;rounds_started:number;rounds_completed:number
  members?:Omit<MeshCycleState,'site_id'|'launch_id'|'members'>[]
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
  if(v?.members!==undefined){
    if(operation==='mr-channel-busy'||v.site_id!==scope.siteId||v.launch_id!==scope.launchId||!validCycle(v.cycle_id)||v.target!==null||v.last!==null||
       !Array.isArray(v.members)||v.members.length!==2||v.members.some(m=>!m||typeof m!=='object'||'members' in m))throw Error('Mesh-Link 周期组身份无效')
    const members=v.members.map(member=>verify(scope,operation,{...member,site_id:v.site_id,launch_id:v.launch_id}))
    if(members.some(member=>member.members!==undefined||member.cycle_id!==v.cycle_id||member.period_seconds!==v.period_seconds||!member.target)||
       new Set(members.map(member=>member.target!.device_id)).size!==2||v.active!==members.some(member=>member.active)||
       v.rounds_started!==members.reduce((n,m)=>n+m.rounds_started,0)||v.rounds_completed!==members.reduce((n,m)=>n+m.rounds_completed,0))throw Error('Mesh-Link 周期组证据范围无效')
    const state=(v.active?['stopping','running','preparing','starting','waiting']:['drain_unconfirmed','partial','failed','round_limit','stopped']).find(s=>members.some(m=>m.state===s))
    if(v.state!==state||v.failure_reason!==(v.active?null:members.find(m=>m.state===state&&m.failure_reason)?.failure_reason??null))throw Error('Mesh-Link 周期组状态无效')
    return v
  }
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
      (operation==='mr-channel-busy'?(v.target.radio!==1&&v.target.radio!==2&&v.target.radio!==3):v.target.radio!==undefined)||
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
