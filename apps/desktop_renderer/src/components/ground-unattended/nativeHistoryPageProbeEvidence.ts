import { getIntegerQuickPingHistory, integerQuickPingIdText, quickPingHistoryTarget, type IntegerQuickPingHistory } from '../../api/v2IntegerCatalog'
import { exactHistoryReceiptTime, getEnrolledHeartbeatFact, historyReceiptUtc, historyScopeMatches, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'

export type PageProbe = {target:HistorySelection & {name:string};item:HistoryIndexItem}
export type VerifiedPageProbe = {
  target: PageProbe['target']; source: string; generation: string; collection: string; sequence: bigint
  task?: string; originSlot?: { run: string; sequence: bigint }
  observedAddress: string | null; returned: boolean; receivedAt: string
  outcome: 'REPLY' | 'NO_REPLY'; rttMs: number | null
}
export type VerifiedProbeChartRow = Record<string, unknown> & { proof: VerifiedPageProbe }
const native='ENROLLED_TASKS_RAW_FACTS_RECONCILED',peer='ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED'
function inputId(value:unknown){
  const id=integerQuickPingIdText(value)
  if(!id)throw Error('探测历史身份无效')
  return id
}
function validOutcome(fact:{outcome:string;rtt_ms:number|null}){
  return fact.outcome==='REPLY'?typeof fact.rtt_ms==='number'&&Number.isFinite(fact.rtt_ms)&&fact.rtt_ms>=0&&fact.rtt_ms<=60_000:
    fact.outcome==='NO_REPLY'&&fact.rtt_ms===null
}
function validRawReceipt(value:unknown){
  return typeof value==='string'&&/^[a-f0-9]{64}$/.test(value)
}
/** Only the exact already-loaded metadata page is eligible for plotting.
 * Reconcile every selected observation independently; do not use the other
 * probes returned in a complete QP run to extend the page or time scope. */
export async function verifyPageProbeChart(rows:PageProbe[],signal:AbortSignal):Promise<VerifiedProbeChartRow[]>{
  if(rows.length>32)throw Error('本页探测数量超出上限')
  const chart:VerifiedProbeChartRow[]=[]
  const qp=new Map<string,IntegerQuickPingHistory>(),seen=new Set<string>(),labels=new Map<string,Map<string,string>>()
  for(const {target,item} of rows){
    signal.throwIfAborted()
    const {name,...selection}=target
    const device=inputId(item.device_id),address=inputId(item.address_id),source=inputId(item.source_id),generation=inputId(item.generation_id)
    if(device!==selection.deviceId||address!==selection.addressId||item.role!==selection.role
      ||!exactHistoryReceiptTime(item.received_at,item.received_utc)||item.received_utc<selection.from||item.received_utc>=selection.before)throw Error('本页探测与所选范围不匹配')
    const collection=inputId(item.run_id??item.session_id)
    const sequence=selection.kind==='QUICK_PING' && item.sequence===0 ? 0n : BigInt(inputId(item.sequence))
    const taskIdentity=selection.kind==='QUICK_PING'?inputId(item.task_id):undefined
    const identity=[selection.kind,device,address,item.role,source,generation,collection,taskIdentity??'',sequence].join(':')
    if(seen.has(identity))throw Error('本页重复探测身份')
    seen.add(identity)
    let fact:{received_at:string;outcome:string;rtt_ms:number|null},observedAddress:string|null,returned=false
    let originSlot:VerifiedPageProbe['originSlot']
    if(selection.kind==='QUICK_PING'){
      const task=taskIdentity!,session=inputId(item.session_id),capture=item.capture_launch_id
      if(item.run_id!==null||!capture||!/^[a-f0-9]{32}$/.test(capture)||typeof item.sequence!=='number'||![0,1,2].includes(item.sequence))throw Error('本页快速 Ping 身份无效')
      const key=[selection.siteId,selection.launchId,task,session,capture,device,address,item.role,source,generation,selection.from,selection.before].join(':')
      const prior=capture===selection.launchId?undefined:capture
      let result=qp.get(key)
      if(!result){
        result=await getIntegerQuickPingHistory(selection.siteId,selection.launchId,task,session,
          {priorLaunchId:prior,receivedFrom:selection.from,receivedBefore:selection.before,limit:3,signal})
        signal.throwIfAborted()
        const bound=quickPingHistoryTarget(result.target)
        if(!historyScopeMatches(result,selection)||result.model!=='netconsole-v2-integer'||result.schema_version!==1||
          inputId(result.task_id)!==task||inputId(result.session_id)!==session||result.prior_launch_id!==prior||
          inputId(result.source_id)!==source||inputId(result.generation_id)!==generation||
          !bound||bound.deviceId!==device||bound.addressId!==address||bound.role!==selection.role||
          result.evidence!==native&&result.evidence!==peer||result.has_more!==false||result.next_cursor!==null||
          !Array.isArray(result.facts)||result.facts.length>3||new Set(result.facts.map(f=>f.probe_sequence)).size!==result.facts.length||
          result.facts.some(f=>typeof f.probe_sequence!=='number'||![0,1,2].includes(f.probe_sequence)||!validOutcome(f)||!validRawReceipt(f.raw_receipt_sha256)||
            !historyReceiptUtc(f.received_at)||historyReceiptUtc(f.received_at)!<selection.from||historyReceiptUtc(f.received_at)!>=selection.before))throw Error('本页快速 Ping 原始完成证明不匹配')
        qp.set(key,result)
      }
      const matching=result.facts.find(f=>f.probe_sequence===item.sequence)
      if(!matching||matching.received_at!==item.received_at)throw Error('已提交探测与原始快速 Ping 结果不匹配')
      fact=matching;observedAddress=quickPingHistoryTarget(result.target)!.approvedAddress;returned=result.evidence===peer
    }else{
      const verified=await getEnrolledHeartbeatFact(selection,item,signal)
      signal.throwIfAborted()
      if(verified.received_at!==item.received_at||integerQuickPingIdText(verified.probe_sequence)!==sequence.toString()||!validOutcome(verified))throw Error('本页 Heartbeat 原始证据不匹配')
      fact=verified;observedAddress=verified.observed_target;returned=verified.machine_return===true
      if(returned&&verified.origin_run_id!==undefined&&verified.origin_slot_sequence!==undefined){
        originSlot={run:inputId(verified.origin_run_id),sequence:BigInt(inputId(verified.origin_slot_sequence))}
      }
    }
    const baseLabel=[name,selection.kind==='QUICK_PING'?'快速 Ping':'Heartbeat',item.role==='PRIMARY'?'主':'备',
      observedAddress??'实际探测地址未记录',returned?'其他电脑回传':'本机',`来源 ${source}/代次 ${generation}`].join(' / ')
    const identities=labels.get(baseLabel)??new Map<string,string>()
    labels.set(baseLabel,identities)
    const targetKey=device+':'+address
    if(!identities.has(targetKey))identities.set(targetKey,identities.size?baseLabel+'（另一登记地址 '+(identities.size+1)+'）':baseLabel)
    chart.push({target_ip:identities.get(targetKey)!,received_at:fact.received_at,status:fact.outcome==='REPLY'?'SUCCESS':'PACKET_LOSS',
      rtt_display_ms:fact.rtt_ms,loss_percent:fact.outcome==='REPLY'?0:100,
      proof:{target,source,generation,collection,sequence,observedAddress,returned,originSlot,receivedAt:item.received_utc,
        ...(taskIdentity ? {task:taskIdentity} : {}),outcome:fact.outcome==='REPLY'?'REPLY':'NO_REPLY',rttMs:fact.rtt_ms}})
  }
  return chart
}
