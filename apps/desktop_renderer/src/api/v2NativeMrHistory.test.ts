import { afterEach,expect,it,vi } from 'vitest'
import { getNativeMrHistory,getNativeMeshExactResult,type ExactMeshResultTarget,type MrHistoryTarget } from './v2NativeMrHistory'
const target:MrHistoryTarget={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',addressId:'22',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
const from=BigInt(Date.parse(target.from))*1_000_000n, before=BigInt(Date.parse(target.before))*1_000_000n
const item={task_id:17,session_id:18,source_id:19,generation_id:20,received_ns:String(from+1n),terminal_at_ns:String(from+2n),observed_address:'192.0.2.1',
  observations:[{ordinal:1,peer_name:'peer',peer_mac:'0100-0200-0300',bssid:'0100-0200-0301',interface:'WLAN-MeshLink1',reported_link_state:'Active(ax)',rssi:20,radio_mode:'ax',reported_online_time:'00h 00m 01s'}]}
const page={site_id:8,launch_id:target.launchId,device_id:11,address_id:22,role:'BACKUP',from_ns:String(from),before_ns:String(before),operation:'MR_MESH_LINK',
 evidence:'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED',items:[item],has_more:false,next_cursor:null}
const response=(value:unknown)=>new Response(JSON.stringify(value),{headers:{'Content-Type':'application/json'}})
afterEach(()=>vi.unstubAllGlobals())
it('peer command original receipt and terminal remain independent, exact route and selected role',async()=>{
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(page));vi.stubGlobal('fetch',fetchMock)
 expect((await getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).items).toEqual([item])
 const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.pathname).toContain('/mr-mesh-return/observations')
 expect(url.searchParams.get('role')).toBe('BACKUP')
 expect(url.searchParams.has('limit')).toBe(false)
})
it.each([{...page,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED'},{...page,role:'PRIMARY'},
 {...page,items:[{...item,terminal_at_ns:String(from)}]},{...page,items:[{...item,received_ns:String(before)}]}])('rejects false peer scope or invalid original clock',async(value)=>{
 vi.stubGlobal('fetch',vi.fn(async()=>response(value)))
 await expect(getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).rejects.toThrow('MR')
})

it('reads exact AC batch result with true AC fields; does not accept another task or missing evidence',async()=>{
  const scope:ExactMeshResultTarget={siteId:'8',launchId:target.launchId,deviceId:'11',addressId:'22',address:'192.0.2.1',
    role:'BACKUP',operation:'AC_MESH_LINK',taskId:'17',sessionId:'18',receiptSha256:'a'.repeat(64),outcome:'OBSERVED',factCount:1}
  const c={...item,site_id:8,device_id:11,address_id:22,historical_role:'BACKUP',origin:'NATIVE_CAPTURE',
    observation_semantics:'OBSERVATION_ONLY',terminal_at_ns:item.received_ns,raw_sha256:'b'.repeat(64),raw_receipt_sha256:scope.receiptSha256,
    original_receipt_sha256:scope.receiptSha256,observations:[{ordinal:1,peer_name:'MR',peer_mac:'ABC',local_ap_name:'AP',local_mac:'DEF',device_clock:null,
      reported_link_state:'Active',rssi:0,rx_packets:12,tx_packets:0}]}
  const result={site_id:8,launch_id:scope.launchId,device_id:11,address_id:22,role:'BACKUP',operation:'AC_MESH_LINK',outcome:'OBSERVED',
    fact_count:1,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',command:c}
  const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(result));vi.stubGlobal('fetch',fetchMock)
  expect((await getNativeMeshExactResult(scope,new AbortController().signal)).command.observations).toEqual(c.observations)
  const query=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
  expect(query.pathname).toContain('/ac-mesh/17/result')
  expect(query.searchParams.get('session_id')).toBe('18')
  expect(query.searchParams.get('receipt_sha256')).toBe(scope.receiptSha256)
  for(const invalid of [{...c,task_id:99},{...c,historical_role:'PRIMARY'},{...c,raw_receipt_sha256:'f'.repeat(64)},{...c,observations:[]}]){
    vi.stubGlobal('fetch',vi.fn(async()=>response({...result,command:invalid})))
    await expect(getNativeMeshExactResult(scope,new AbortController().signal)).rejects.toThrow('不一致')
  }
})

it('reads manifest-bound copied original observations without claiming live source or peer authority',async()=>{
  const copiedPage={...page,evidence:'MANIFEST_BOUND_COPIED_NATIVE_TASKS_RAW_FACTS_RECONCILED',
    manifest_sha256:'d'.repeat(64),coverage:'COPIED_NATIVE_OBSERVED_COMMANDS_ONLY',
    items:[{...item,origin:'COPIED_NATIVE_CAPTURE',observation_semantics:'OBSERVATION_ONLY',site_id:8,device_id:11,address_id:22,
      historical_role:'BACKUP',terminal_at_ns:item.received_ns,raw_sha256:'e'.repeat(64),raw_receipt_sha256:'f'.repeat(64),original_receipt_sha256:'f'.repeat(64)}]}
  const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(copiedPage));vi.stubGlobal('fetch',fetchMock)
  expect((await getNativeMrHistory(target,{copied:true,signal:new AbortController().signal})).items).toEqual(copiedPage.items)
  const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
  expect(url.pathname).toContain('/copied-mesh-observations')
  expect(url.searchParams.get('operation')).toBe('MR_MESH_LINK')
  for(const invalid of [{...copiedPage,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED'},
    {...copiedPage,manifest_sha256:'missing'},{...copiedPage,coverage:'ALL'},
    {...copiedPage,items:[{...item,origin:'NATIVE_CAPTURE'}]}]){
    vi.stubGlobal('fetch',vi.fn(async()=>response(invalid)))
    await expect(getNativeMrHistory(target,{copied:true,signal:new AbortController().signal})).rejects.toThrow('MR')
  }
  await expect(getNativeMrHistory(target,{copied:true,peer:true,signal:new AbortController().signal})).rejects.toThrow('整站副本')
})
