import { afterEach,expect,it,vi } from 'vitest'
import { getNativeMrArchive,getNativeMrArchiveRawEvidence,getNativeMrChannelBusyResult,getNativeMrRadioStatisticsResult,getNativeMrHistory,getNativeMeshExactResult,nativeMrArchiveDownloadRequest,nativeMrArchiveRawDownloadRequest,type ExactMeshResultTarget,type MrHistoryTarget,type NativeMrArchiveRawTarget } from './v2NativeMrHistory'
const target:MrHistoryTarget={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',addressId:'22',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
const from=BigInt(Date.parse(target.from))*1_000_000n, before=BigInt(Date.parse(target.before))*1_000_000n
const item={task_id:17,session_id:18,source_id:19,generation_id:20,received_ns:String(from+1n),terminal_at_ns:String(from+2n),observed_address:'192.0.2.1',
  observations:[{ordinal:1,peer_name:'peer',peer_mac:'0100-0200-0300',bssid:'0100-0200-0301',interface:'WLAN-MeshLink1',reported_link_state:'Active(ax)',rssi:20,radio_mode:'ax',reported_online_time:'00h 00m 01s'}]}
const page={site_id:8,launch_id:target.launchId,device_id:11,address_id:22,role:'BACKUP',from_ns:String(from),before_ns:String(before),operation:'MR_MESH_LINK',
 evidence:'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED',items:[item],has_more:false,next_cursor:null}
const response=(value:unknown)=>new Response(JSON.stringify(value),{headers:{'Content-Type':'application/json'}})
afterEach(()=>vi.unstubAllGlobals())
it.each(['MR_CHANNEL_BUSY','MR_MESH_SWITCH_HISTORY','MR_MESH_LINK'] as const)('exports exact selected %s archive scope through the existing file response',operation=>{
 const request=nativeMrArchiveDownloadRequest(target,operation)
 expect(request.apiPath).toBe('/api/v2/integer/history-index/mesh-observation-export')
 expect(request.query).toEqual({site_id:target.siteId,requested_launch_id:target.launchId,device_id:target.deviceId,address_id:target.addressId,
   role:target.role,from_at:target.from,before_at:target.before,operation,origin:'NATIVE_CAPTURE',format:'json',include_raw_only:'true'})
 expect(request.suggestedName).toContain(operation==='MR_CHANNEL_BUSY'?'mr-channel-busy':operation==='MR_MESH_SWITCH_HISTORY'?'mr-switch-history':'mr-mesh-link')
})
it('peer command original receipt and terminal remain independent, exact route and selected role',async()=>{
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(page));vi.stubGlobal('fetch',fetchMock)
 expect((await getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).items).toEqual([item])
 const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.pathname).toContain('/mr-mesh-return/observations')
 expect(url.searchParams.get('role')).toBe('BACKUP')
 expect(url.searchParams.has('limit')).toBe(false)
})

it.each(['MR_CHANNEL_BUSY','MR_MESH_SWITCH_HISTORY'] as const)('requests and validates bounded %s archive pages',async operation=>{
 const row={site_id:8,operation,device_id:11,address_id:22,role:'BACKUP',task_id:17,session_id:18,observed_at_ns:String(from+1n),
   outcome:'RAW_ONLY',fact_count:null,raw_receipt_sha256:'b'.repeat(64),raw_locator:(operation==='MR_CHANNEL_BUSY'?'mr_channel_busy':'mr_mesh_switch_history')+'/session-18/1.raw'}
 const archive={site_id:8,launch_id:target.launchId,device_id:11,address_id:22,role:'BACKUP',from_ns:String(from),before_ns:String(before),operation,
   evidence:'NATIVE_LOCAL_SOURCE_TASKS_INDEXED',items:[row],next_cursor:null}
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(archive));vi.stubGlobal('fetch',fetchMock)
 expect((await getNativeMrArchive(target,{signal:new AbortController().signal,operation})).items).toEqual([{...row,site_id:'8',device_id:'11',address_id:'22',task_id:'17',session_id:'18'}])
 const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.pathname).toContain(operation==='MR_CHANNEL_BUSY'?'/mr-channel-busy/archive':'/mr-mesh-switch-history/archive')
 expect(url.searchParams.get('from_ns')).toBe(String(from))
 vi.stubGlobal('fetch',vi.fn(async()=>response({...archive,items:[{...row,raw_locator:'mr_mesh_link/session-18/1.raw'}]})))
 await expect(getNativeMrArchive(target,{signal:new AbortController().signal,operation})).rejects.toThrow('MR 归档记录')
})
const rawTarget:NativeMrArchiveRawTarget={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',addressId:'22',role:'BACKUP',
 operation:'MR_CHANNEL_BUSY',taskId:'17',sessionId:'18',receiptSha256:'b'.repeat(64)}
it('reads Channel Busy Facts only for the exact indexed task, session, role and Raw receipt',async()=>{
 const target={...rawTarget,outcome:'OBSERVED' as const,factCount:1}
 const observation={ordinal:1,radio:2,row_index:1,device_time:'12:01:02',ctl_busy:4,tx_busy:5,rx_busy:6,ext_busy:null,
   ctl_channel:36,channel_band:'5GHz',bandwidth_mhz:80,record_interval_seconds:60}
 const command={site_id:8,device_id:11,address_id:22,historical_role:'BACKUP',task_id:17,session_id:18,source_id:19,generation_id:20,
   received_ns:String(from+1n),terminal_at_ns:String(from+1n),origin:'NATIVE_CAPTURE',raw_sha256:'e'.repeat(64),
   observation_semantics:'OBSERVATION_ONLY',raw_receipt_sha256:target.receiptSha256,original_receipt_sha256:target.receiptSha256,
   observations:[observation]}
 const exact={site_id:8,launch_id:target.launchId,device_id:11,address_id:22,role:'BACKUP',operation:'MR_CHANNEL_BUSY',
   outcome:'OBSERVED',fact_count:1,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED',command}
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(exact));vi.stubGlobal('fetch',fetchMock)
 expect((await getNativeMrChannelBusyResult(target,new AbortController().signal)).command.observations).toEqual([observation])
 expect(new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost').pathname).toBe('/api/v2/integer/history-index/mr-channel-busy/17/result')
 vi.stubGlobal('fetch',vi.fn(async()=>response({...exact,command:{...command,raw_receipt_sha256:'c'.repeat(64)}})))
 await expect(getNativeMrChannelBusyResult(target,new AbortController().signal)).rejects.toThrow('事实证据不一致')
})
it.each(['OBSERVED', 'RAW_ONLY'] as const)('replays an exact MR radio statistics result with outcome %s', async outcome => {
 const observed = outcome === 'OBSERVED'
 const scope = {...rawTarget, operation:'MR_RADIO_STATISTICS' as const, outcome, factCount: observed ? 2 : null}
 const observations = observed ? [
   {ordinal:1,radio:2,raw_line_number:2,counter:'TxFrameAllCnt',component:null,unit:'frames',value:'12'},
   {ordinal:2,radio:2,raw_line_number:3,counter:'RxFrameAllBytes',component:null,unit:'bytes',value:'901'},
 ] : []
 const command = {site_id:8,device_id:11,address_id:22,historical_role:'BACKUP',task_id:17,session_id:18,
   source_id:19,generation_id:20,received_ns:String(from+1n),terminal_at_ns:String(from+1n),origin:'NATIVE_CAPTURE',
   raw_sha256:'e'.repeat(64),observation_semantics:observed ? 'DEVICE_REPORTED_RADIO_COUNTERS' : 'RAW_ONLY_UNPARSED',
   raw_receipt_sha256:scope.receiptSha256,original_receipt_sha256:scope.receiptSha256,radio:2,observations}
 const exact = {site_id:8,launch_id:scope.launchId,device_id:11,address_id:22,role:'BACKUP',operation:scope.operation,
   outcome,fact_count:scope.factCount,evidence:observed ? 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED' : 'NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED',command}
 const fetchMock = vi.fn(async (_input:RequestInfo|URL) => response(exact))
 vi.stubGlobal('fetch',fetchMock)
 const signal = new AbortController().signal
 expect((await getNativeMrRadioStatisticsResult(scope,signal)).command).toEqual(command)
 const url = new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.pathname).toBe('/api/v2/integer/history-index/mr-radio-statistics/17/result')
 expect(url.searchParams.get('session_id')).toBe(scope.sessionId)
 expect(url.searchParams.get('receipt_sha256')).toBe(scope.receiptSha256)
 for (const invalid of [
   {...exact,operation:'MR_CHANNEL_BUSY'},
   {...exact,command:{...command,observation_semantics:observed ? 'OBSERVATION_ONLY' : 'DEVICE_REPORTED_RADIO_COUNTERS'}},
   {...exact,command:{...command,session_id:99}},
   {...exact,command:{...command,raw_receipt_sha256:'f'.repeat(64)}},
 ]) {
   vi.stubGlobal('fetch',vi.fn(async () => response(invalid)))
   await expect(getNativeMrRadioStatisticsResult(scope,signal)).rejects.toThrow('事实证据不一致')
 }
})
it('binds MR archive Raw replay and save to the full selected record identity',async()=>{
 const request=nativeMrArchiveRawDownloadRequest(rawTarget)
 expect(request.apiPath).toBe('/api/v2/integer/history-index/mr-channel-busy/17/result/raw')
 expect(request.query).toEqual({site_id:'8',requested_launch_id:'a'.repeat(32),device_id:'11',address_id:'22',role:'BACKUP',session_id:'18',receipt_sha256:'b'.repeat(64)})
 const payload=new TextEncoder().encode('exact MR raw')
 const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',payload)),byte=>byte.toString(16).padStart(2,'0')).join('')
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>new Response(payload,{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':rawTarget.receiptSha256,'x-netconsole-raw-payload-sha256':digest}}))
 vi.stubGlobal('fetch',fetchMock)
 expect(await getNativeMrArchiveRawEvidence(rawTarget,new AbortController().signal)).toEqual(payload)
 const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.pathname).toBe(request.apiPath)
 expect(Object.fromEntries(url.searchParams)).toEqual(request.query)
})
it('routes exact MR switch-history Raw replay through its receipt-bound result endpoint',()=>{
 const target={...rawTarget,operation:'MR_MESH_SWITCH_HISTORY' as const}
 const request=nativeMrArchiveRawDownloadRequest(target)
 expect(request.apiPath).toBe('/api/v2/integer/history-index/mr-mesh-switch-history/17/result/raw')
 expect(request.query).toEqual({site_id:'8',requested_launch_id:target.launchId,device_id:'11',address_id:'22',role:'BACKUP',session_id:'18',receipt_sha256:'b'.repeat(64)})
})
it.each([
 {...rawTarget,taskId:'0'}, {...rawTarget,sessionId:'invalid'}, {...rawTarget,role:'UNKNOWN' as NativeMrArchiveRawTarget['role']},
 {...rawTarget,operation:'UNKNOWN' as NativeMrArchiveRawTarget['operation']},
 {...rawTarget,receiptSha256:'not-a-digest'},
])('rejects invalid MR archive Raw record identity before fetching',async invalid=>{
 const fetchMock=vi.fn()
 vi.stubGlobal('fetch',fetchMock)
 expect(()=>nativeMrArchiveRawDownloadRequest(invalid)).toThrow('MR')
 await expect(getNativeMrArchiveRawEvidence(invalid,new AbortController().signal)).rejects.toThrow('MR')
 expect(fetchMock).not.toHaveBeenCalled()
})
it('rejects MR archive Raw whose response receipt does not match the selected record',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response('raw',{headers:{'cache-control':'no-store','x-netconsole-raw-receipt-sha256':'c'.repeat(64),
  'x-netconsole-raw-payload-sha256':'d'.repeat(64)}})))
 await expect(getNativeMrArchiveRawEvidence(rawTarget,new AbortController().signal)).rejects.toThrow('MR Raw')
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

const pageWithRawLines=(lines:readonly unknown[])=>({...page,items:[{...item,observations:lines.map((line,i)=>({
  ...item.observations[0],ordinal:i+1,raw_line_number:line,
}))}]})

it('keeps original raw line gaps without changing observation order',async()=>{
  const located=pageWithRawLines([5,7])
  vi.stubGlobal('fetch',vi.fn(async()=>response(located)))
  expect((await getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).items).toEqual(located.items)
})

it.each([[0,7],[5,5],[7,5],[5,undefined],[undefined,7],[5,'7'],[5,7.5]])('rejects invalid raw lines %s and %s',async(first,second)=>{
  vi.stubGlobal('fetch',vi.fn(async()=>response(pageWithRawLines([first,second]))))
  await expect(getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).rejects.toThrow('MR')
})
