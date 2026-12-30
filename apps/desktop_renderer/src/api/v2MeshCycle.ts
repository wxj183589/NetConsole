import { apiRequest } from './client'
import { getRuntimeConfig,getPlatformAdapter } from '../platform/runtime'
import type { V2MeshCycleRequest, V2MeshBatchTarget } from '../../../desktop_electron/src/shared/bridge'
type MeshCycleTarget = V2MeshBatchTarget & {readonly radio?:1|2|3}
export type MeshCycleScope={siteId:string;launchId:string}
export type MeshCycleOperation=V2MeshCycleRequest['operation']
export function isMrRadioCycle(operation:MeshCycleOperation):operation is 'mr-channel-busy' | 'mr-radio-statistics' {
  return operation==='mr-channel-busy'||operation==='mr-radio-statistics'
}
export interface MeshCycleState {
  site_id:string;launch_id:string;cycle_id:string|null;online_session_id?:string
  state:'idle'|'starting'|'preparing'|'running'|'waiting'|'stopping'|'stopped'|'failed'|'partial'|'drain_unconfirmed'|'round_limit'
  failure_reason:MeshCycleFailure|null
  active:boolean;target:MeshCycleTarget|null;period_seconds:number|null;rounds_started:number;rounds_completed:number
  members?:Omit<MeshCycleState,'site_id'|'launch_id'|'members'>[]
  last:{task_id:string;session_id:string;outcome:'OBSERVED'|'RAW_ONLY'|'FAILED'|'CANCELLED';fact_count:number|null;raw_receipt_sha256:string|null;observed_at_ns:string|null}|null
}
export type MeshCycleFailure='WORKER_START_FAILED'|'TARGET_OR_CREDENTIAL_CHANGED'|'TASK_PREPARATION_FAILED'|'CREDENTIAL_DELIVERY_FAILED'|'COLLECTION_OR_TERMINAL_CHECK_FAILED'|'ROUND_NOT_OBSERVED'|'DRAIN_UNCONFIRMED'|'DRAIN_RECOVERED'|'ROUND_LIMIT'
export interface OnlineMrSessionRound {
  round_number:number;task_id:string;session_id:string;confirmed:boolean
  state:string;outcome:'OBSERVED'|'RAW_ONLY'|'FAILED'|'CANCELLED'|'DRAIN_UNCONFIRMED'|null
  fact_count:number|null;raw_receipt_sha256:string|null;completed_at_ns:string|null
}
export interface OnlineMrSessionSummary {
  online_session_id:string;target:V2MeshBatchTarget;period_seconds:number
  state:'RUNNING'|'INTERRUPTED'|'STOPPED'|'PARTIAL'|'FAILED'|'DRAIN_UNCONFIRMED'|'ROUND_LIMIT'
  created_at_ns:string;closed_at_ns:string|null
  group?:OnlineMrGroupRef&{position:1|2}
}
export interface OnlineMrGroupRef {origin_launch_id:string;cycle_id:string}
export interface OnlineMrGroup extends OnlineMrGroupRef {
  site_id:string;launch_id:string;members:[OnlineMrSessionSummary,OnlineMrSessionSummary]
}
export interface OnlineMrSessionPage extends OnlineMrSessionSummary {
  site_id:string;launch_id:string;items:OnlineMrSessionRound[];next_round:number|null
}
export interface OnlineMrSessionHistoryPage {
  site_id:string;launch_id:string;items:OnlineMrSessionSummary[];next_session_id:string|null
}
const onlineMrSessionsPath='/api/v2/integer/catalog/mesh-cycle/mr-mesh-link/sessions'
const failures=['WORKER_START_FAILED','TARGET_OR_CREDENTIAL_CHANGED','TASK_PREPARATION_FAILED','CREDENTIAL_DELIVERY_FAILED','COLLECTION_OR_TERMINAL_CHECK_FAILED','ROUND_NOT_OBSERVED','DRAIN_UNCONFIRMED','DRAIN_RECOVERED','ROUND_LIMIT']
const validId=(value:unknown)=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const validCycle=(value:unknown)=>typeof value==='string'&&/^[0-9a-f]{32}$/.test(value)
function ensure(scope:MeshCycleScope,operation:MeshCycleOperation){
  const config=getRuntimeConfig(),current=config.integerPersistentReadOnly
  if(config.v2MeshCycle!==true||!config.v2RuntimeCollectionOperations?.includes(operation)||current?.siteId!==scope.siteId||current.launchId!==scope.launchId)throw new Error('Mesh-Link 周期采集当前不可用')
}
function verify(scope:MeshCycleScope,operation:MeshCycleOperation,v:MeshCycleState){
  ensure(scope,operation)
  if(v?.online_session_id!==undefined&&(operation!=='mr-mesh-link'||v.state==='idle'||v.members!==undefined||!validId(v.online_session_id)))
    throw Error('Online MR 会话身份无效')
  if(v?.members!==undefined){
    if(isMrRadioCycle(operation)||v.site_id!==scope.siteId||v.launch_id!==scope.launchId||!validCycle(v.cycle_id)||v.target!==null||v.last!==null||
       !Array.isArray(v.members)||v.members.length!==2||v.members.some(m=>!m||typeof m!=='object'||'members' in m))throw Error('Mesh-Link 周期组身份无效')
    const members=v.members.map(member=>verify(scope,operation,{...member,site_id:v.site_id,launch_id:v.launch_id}))
    const sessionIds=members.flatMap(member=>member.online_session_id??[])
    if(members.some(member=>member.members!==undefined||member.cycle_id!==v.cycle_id||member.period_seconds!==v.period_seconds||!member.target)||
       (sessionIds.length!==0&&new Set(sessionIds).size!==2)||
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
      (isMrRadioCycle(operation)?(v.target.radio!==1&&v.target.radio!==2&&v.target.radio!==3):v.target.radio!==undefined)||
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
function validOnlineMrSessionSummary(session:OnlineMrSessionSummary):boolean {
  return !!session && validId(session.online_session_id) &&
    (session.group===undefined||!!session.group&&validCycle(session.group.origin_launch_id)&&validCycle(session.group.cycle_id)&&
      (session.group.position===1||session.group.position===2)) &&
    ['RUNNING','INTERRUPTED','STOPPED','PARTIAL','FAILED','DRAIN_UNCONFIRMED','ROUND_LIMIT'].includes(session.state) &&
    Number.isSafeInteger(session.period_seconds) && session.period_seconds>=5 && session.period_seconds<=3600 &&
    validId(session.created_at_ns) &&
    (['RUNNING','INTERRUPTED'].includes(session.state)?session.closed_at_ns===null:validId(session.closed_at_ns)) &&
    validId(session.target?.device_id) && validId(session.target?.address_id) && ['PRIMARY','BACKUP'].includes(session.target?.role) &&
    typeof session.target.address==='string' && /^[0-9a-fA-F:.]{1,45}$/.test(session.target.address)
}
export async function readOnlineMrGroup(scope:MeshCycleScope,group:OnlineMrGroupRef,signal?:AbortSignal):Promise<OnlineMrGroup>{
  ensure(scope,'mr-mesh-link')
  if(!validCycle(group.origin_launch_id)||!validCycle(group.cycle_id))throw Error('MR 周期组身份无效')
  const query=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  const page=await apiRequest<OnlineMrGroup>(
    onlineMrSessionsPath+'/groups/'+group.origin_launch_id+'/'+group.cycle_id+'?'+query,{signal,coalesce:false})
  signal?.throwIfAborted()
  ensure(scope,'mr-mesh-link')
  if(!page||page.site_id!==scope.siteId||page.launch_id!==scope.launchId||
    page.origin_launch_id!==group.origin_launch_id||page.cycle_id!==group.cycle_id||
    !Array.isArray(page.members)||page.members.length!==2||
    page.members.some((member,index)=>!validOnlineMrSessionSummary(member)||member.group?.position!==index+1||
      member.group.origin_launch_id!==group.origin_launch_id||member.group.cycle_id!==group.cycle_id)||
    page.members[0].online_session_id===page.members[1].online_session_id||
    page.members[0].target.device_id===page.members[1].target.device_id||
    page.members[0].target.address_id===page.members[1].target.address_id||
    page.members[0].period_seconds!==page.members[1].period_seconds)
    throw Error('MR 周期组成员或范围无效')
  return page
}
export async function listOnlineMrSessionHistory(scope:MeshCycleScope,beforeSessionId:string|null=null,signal?:AbortSignal):Promise<OnlineMrSessionHistoryPage>{
  ensure(scope,'mr-mesh-link')
  if(beforeSessionId!==null&&!validId(beforeSessionId))throw Error('Online MR 历史游标无效')
  const query=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  if(beforeSessionId!==null)query.set('before_session_id',beforeSessionId)
  const page=await apiRequest<OnlineMrSessionHistoryPage>(onlineMrSessionsPath+'?'+query,{signal,coalesce:false})
  signal?.throwIfAborted()
  ensure(scope,'mr-mesh-link')
  if(!page||page.site_id!==scope.siteId||page.launch_id!==scope.launchId||!Array.isArray(page.items)||page.items.length>32||
    (page.next_session_id!==null&&(page.items.length!==32||page.next_session_id!==page.items.at(-1)?.online_session_id)))
    throw Error('Online MR 历史会话范围无效')
  let previousId=beforeSessionId
  for(const session of page.items){
    if(!validOnlineMrSessionSummary(session)||session.state==='RUNNING'||
      (previousId!==null&&BigInt(session.online_session_id)>=BigInt(previousId)))
      throw Error('Online MR 历史会话身份或状态无效')
    previousId=session.online_session_id
  }
  return page
}
export async function readOnlineMrSession(scope:MeshCycleScope,onlineSessionId:string,afterRound=0,signal?:AbortSignal):Promise<OnlineMrSessionPage>{
  ensure(scope,'mr-mesh-link')
  if(!validId(onlineSessionId)||!Number.isSafeInteger(afterRound)||afterRound<0||afterRound>100000)
    throw Error('Online MR 会话身份或轮次游标无效')
  const query=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  if(afterRound!==0)query.set('after_round',String(afterRound))
  const page=await apiRequest<OnlineMrSessionPage>(onlineMrSessionsPath+'/'+onlineSessionId+'?'+query,{signal,coalesce:false})
  signal?.throwIfAborted()
  ensure(scope,'mr-mesh-link')
  if(!page||page.site_id!==scope.siteId||page.launch_id!==scope.launchId||page.online_session_id!==onlineSessionId||
    !validOnlineMrSessionSummary(page)||
    !Array.isArray(page.items)||page.items.length>32||
    (page.next_round!==null&&(page.items.length!==32||page.next_round!==afterRound+page.items.length||page.next_round>=100000)))
    throw Error('Online MR 会话范围或证据无效')
  const terminal={OBSERVED:'COMPLETED',RAW_ONLY:'RAW_ONLY',FAILED:'FAILED',CANCELLED:'CANCELLED',DRAIN_UNCONFIRMED:'DRAIN_UNCONFIRMED'}
  const taskIds=new Set<string>(),sessionIds=new Set<string>()
  page.items.forEach((row,index)=>{
    const observed=row?.outcome==='OBSERVED',rawOnly=row?.outcome==='RAW_ONLY'
    if(!row||row.round_number!==afterRound+index+1||row.round_number>100000||!validId(row.task_id)||!validId(row.session_id)||
      taskIds.has(row.task_id)||sessionIds.has(row.session_id)||typeof row.confirmed!=='boolean'||
      (row.outcome===null?row.confirmed||!['ADMITTED','DISPATCH_CLAIMED','RUNNING','PREPARATION_ABANDONED'].includes(row.state)||row.completed_at_ns!==null:
        terminal[row.outcome]!==row.state||!validId(row.completed_at_ns))||
      (row.confirmed&&row.outcome==='DRAIN_UNCONFIRMED')||
      (observed?(!Number.isSafeInteger(row.fact_count)||row.fact_count!<1||row.fact_count!>256):row.fact_count!==null)||
      ((observed||rawOnly||row.raw_receipt_sha256!==null)&&!/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256??'')))
      throw Error('Online MR 会话轮次证据无效')
    taskIds.add(row.task_id);sessionIds.add(row.session_id)
  })
  return page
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
