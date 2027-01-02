import {expect,it,vi} from 'vitest'
import {verifyPageProbeChart} from './nativeHistoryPageProbeEvidence'
import {summarizeHistoryQuality} from './nativeHistoryQuality'
const quick=vi.hoisted(()=>vi.fn())
const heartbeat=vi.hoisted(()=>vi.fn())
vi.mock('../../api/v2IntegerCatalog',async original=>({...await original<typeof import('../../api/v2IntegerCatalog')>(),getIntegerQuickPingHistory:quick}))
vi.mock('../../api/v2IntegerHistoryIndex',async original=>({...await original<typeof import('../../api/v2IntegerHistoryIndex')>(),getEnrolledHeartbeatFact:heartbeat}))
const target={siteId:'19',launchId:'a'.repeat(32),deviceId:'17',addressId:'13',role:'BACKUP' as const,kind:'QUICK_PING' as const,
  from:'2026-12-21T00:00:00.000Z',before:'2026-12-21T00:01:00.000Z',name:'真实设备'}
const stamp='2026-12-21T00:00:00.123Z'
const receipt='a'.repeat(64)
const row={session_id:8,run_id:null,sequence:0,task_id:6,capture_launch_id:target.launchId,source_id:4,generation_id:5,
  device_id:17,address_id:13,role:'BACKUP' as const,received_at:stamp,received_utc:stamp,
  vehicle_location:{status:'UNLOCATED' as const,vehicle_id:null,fleet_code:null}}
const proof={model:'netconsole-v2-integer',schema_version:1,site_id:19,launch_id:target.launchId,task_id:6,session_id:8,source_id:4,generation_id:5,
  evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',target:{device_id:17,address_id:13,role:'BACKUP',approved_address:'192.0.2.13'},has_more:false,next_cursor:null,
  facts:[{probe_sequence:0,received_at:stamp,outcome:'REPLY',rtt_ms:0,raw_receipt_sha256:receipt},{probe_sequence:1,received_at:stamp,outcome:'NO_REPLY',rtt_ms:null,raw_receipt_sha256:receipt},
    {probe_sequence:2,received_at:'2026-12-21T00:00:00.200Z',outcome:'REPLY',rtt_ms:8,raw_receipt_sha256:receipt}]}

it('reconciles each selected page observation, caches one QP proof, preserves equal timestamp results and excludes samples outside the visible page',async()=>{
  quick.mockReset().mockResolvedValue(proof)
  heartbeat.mockReset().mockResolvedValue({received_at:stamp,probe_sequence:1,outcome:'REPLY',rtt_ms:3,observed_target:'192.0.2.14',timeout_ms:1000,machine_return:true})
  const hb={...target,kind:'HEARTBEAT' as const,addressId:'14'}
  const hbRow={...row,address_id:14,run_id:9,session_id:null,task_id:null,capture_launch_id:null,sequence:1}
  const result=await verifyPageProbeChart([{target,item:row},{target,item:{...row,sequence:1}},{target:hb,item:hbRow}],new AbortController().signal)
  expect(quick).toHaveBeenCalledOnce()
  expect(heartbeat).toHaveBeenCalledOnce()
  expect(result.map(r=>[r.received_at,r.status,r.rtt_display_ms,r.loss_percent])).toEqual([
    [stamp,'SUCCESS',0,0],[stamp,'PACKET_LOSS',null,100],[stamp,'SUCCESS',3,0]])
  expect(result[0]?.target_ip).toContain('192.0.2.13')
  expect(result[2]?.target_ip).toContain('其他电脑回传')
  expect(result[2]?.target_ip).toContain('192.0.2.14')
})
it('joins adjacent returned slots across different host runs without changing local identity', async () => {
  const hb={...target,kind:'HEARTBEAT' as const,address:'192.0.2.13'}
  const item={...row,run_id:50,session_id:null,task_id:null,capture_launch_id:null,sequence:1}
  const returned={received_at:stamp,probe_sequence:1,outcome:'NO_REPLY',rtt_ms:null,observed_target:hb.address,timeout_ms:1000,machine_return:true,origin_run_id:8}
  heartbeat.mockReset().mockResolvedValueOnce({...returned,origin_slot_sequence:4}).mockResolvedValueOnce({...returned,origin_slot_sequence:5})
  const rows=[{target:hb,item},{target:hb,item:{...item,run_id:51}}]
  const chart=await verifyPageProbeChart(rows,new AbortController().signal)
  expect(chart.map(r=>[r.proof.collection,r.proof.sequence])).toEqual([['50',1n],['51',1n]])
  const [quality]=summarizeHistoryQuality([hb],chart.map(r=>r.proof))
  expect(quality?.runs.map(run=>run.count)).toEqual([2])
  expect(quality?.missingSequences).toBe(0n)
  expect(quality?.total).toBe(2)

  heartbeat.mockReset().mockResolvedValue({...returned,origin_slot_sequence:4})
  const duplicate=await verifyPageProbeChart(rows,new AbortController().signal)
  expect(summarizeHistoryQuality([hb],duplicate.map(r=>r.proof))[0]).toMatchObject({
    total:2,missingReplies:2,continuityKnown:false,missingSequences:null,runs:[],
    lossEvents:[{collection:'50'},{collection:'51'}],
  })
})

it('does not present unknown returned Heartbeat continuity as zero', async () => {
  const hb={...target,kind:'HEARTBEAT' as const,address:'192.0.2.13'}
  const item={...row,run_id:50,session_id:null,task_id:null,capture_launch_id:null,sequence:1}
  heartbeat.mockReset().mockResolvedValue({received_at:stamp,probe_sequence:1,outcome:'REPLY',rtt_ms:3,observed_target:hb.address,timeout_ms:1000,machine_return:true})
  const chart=await verifyPageProbeChart([{target:hb,item}],new AbortController().signal)
  expect(summarizeHistoryQuality([hb],chart.map(r=>r.proof))[0]).toMatchObject({
    total:1,missingReplies:0,rttCount:1,p50:3,missingSequences:null,continuityKnown:false,
  })
})
it('rejects wrong source identity, missing proof, invalid raw receipt, duplicate or absent observation and cancellation',async()=>{
  for(const wrong of [{...proof,source_id:9},{...proof,evidence:undefined},{...proof,facts:proof.facts.slice(1)},
    {...proof,facts:proof.facts.map((fact,index)=>index===0?{...fact,raw_receipt_sha256:undefined}:fact)},
    {...proof,facts:proof.facts.map((fact,index)=>index===0?{...fact,raw_receipt_sha256:'not-a-receipt'}:fact)}]){
    quick.mockReset().mockResolvedValue(wrong)
    await expect(verifyPageProbeChart([{target,item:row}],new AbortController().signal)).rejects.toThrow()
  }
  quick.mockReset().mockResolvedValue(proof)
  await expect(verifyPageProbeChart([{target,item:row},{target,item:row}],new AbortController().signal)).rejects.toThrow('重复')
  const controller=new AbortController()
  quick.mockImplementation(async()=>{controller.abort();return proof})
  await expect(verifyPageProbeChart([{target,item:row}],controller.signal)).rejects.toThrow()
})

it('keeps equal per-task probe sequences distinct inside one Quick Ping session',async()=>{
  quick.mockReset()
  quick.mockImplementation(async(_site:string,_launch:string,task:string)=>({...proof,task_id:Number(task),
    facts:[{probe_sequence:0,received_at:stamp,outcome:'REPLY',rtt_ms:1,raw_receipt_sha256:receipt}]}))
  const result=await verifyPageProbeChart([
    {target,item:row},
    {target,item:{...row,sequence:0,task_id:7}},
  ],new AbortController().signal)
  expect(result.map(item=>item.proof.task)).toEqual(['6','7'])
  expect(quick.mock.calls.map(call=>call[2])).toEqual(['6','7'])
})

it('rejects a Heartbeat fact whose probe sequence does not match the selected page row', async () => {
  quick.mockReset().mockResolvedValue(proof)
  heartbeat.mockReset().mockResolvedValue({
    received_at: stamp, probe_sequence: 2, outcome: 'REPLY', rtt_ms: 3,
    observed_target: '192.0.2.14', timeout_ms: 1000, machine_return: true,
  })
  const hb = { ...target, kind: 'HEARTBEAT' as const, addressId: '14' }
  const hbRow = { ...row, address_id: 14, run_id: 9, session_id: null, task_id: null, capture_launch_id: null, sequence: 1 }
  await expect(verifyPageProbeChart([{ target: hb, item: hbRow }], new AbortController().signal))
    .rejects.toThrow('Heartbeat 原始证据不匹配')
})
