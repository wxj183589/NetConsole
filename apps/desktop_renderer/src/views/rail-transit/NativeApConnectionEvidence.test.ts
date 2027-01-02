// @vitest-environment happy-dom
import {shallowMount,flushPromises} from '@vue/test-utils'
import {afterEach,expect,it,vi} from 'vitest'
import NativeApConnectionEvidence from './NativeApConnectionEvidence.vue'
import {readApConnectionEvents,type ApConnectionEvent} from '../../api/v2ApConnectionEvidence'
import type {MrHistoryTarget} from '../../api/v2NativeMrHistory'
const m=vi.hoisted(()=>({api:vi.fn(),clipboard:vi.fn(),download:vi.fn()}))
vi.mock('../../api/client',async original=>({...await original<typeof import('../../api/client')>(),apiRequest:m.api}))
vi.mock('../../platform/runtime',async original=>({...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig:()=>({hostType:'electron',apiToken:'local-session'}),resolveApiUrl:(path:string)=>'http://127.0.0.1'+path,
  getPlatformAdapter:()=>({writeClipboardText:m.clipboard}),downloadBackendResource:m.download}))
afterEach(()=>{vi.resetAllMocks();vi.unstubAllGlobals()})
const target:MrHistoryTarget={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',addressId:'22',role:'BACKUP',
  from:'2026-12-24T00:00:00.000Z',before:'2026-12-24T01:00:00.000Z'}
const from=String(BigInt(Date.parse(target.from))*1000000n),before=String(BigInt(Date.parse(target.before))*1000000n)
const received=String(BigInt(from)+987654321n)
const rawBytes=new TextEncoder().encode('<189>Dec 24 08:00:00 MR WMESH/5/MESH_ACTIVELINK_SWITCH: original')
const hex=(digest:ArrayBuffer)=>Array.from(new Uint8Array(digest),x=>x.toString(16).padStart(2,'0')).join('')
function row(sha:string,second=false):ApConnectionEvent{
  return {site_id:8,device_id:11,address_id:22,current_catalog_role:'BACKUP',historical_role:null,source_id:1,generation_id:2,
    task_id:31,task_session_id:32,raw_session_id:3,raw_stream_id:4,run_id:5,segment_id:6,sequence:second?35:34,received_ns:received,
    reported_time_text:'Dec 24 08:00:00',device_time_with_offset:null,raw_locator:'syslog/run-5-session-3-stream-4/6.raw',
    raw_sha256:sha,segment_receipt_sha256:'b'.repeat(64),raw_bytes:rawBytes.length,origin:'NATIVE_CAPTURE',
    reported_event_type:'MESH_ACTIVELINK_SWITCH',event_kind:second?null:'ACTIVE_LINK_SWITCH',evidence_state:second?'PARTIAL':'PARSED',
    ap_name:null,ap_reported_state:null,
    peer_mac:'0200-0000-0002',previous_peer_mac:second?null:'0200-0000-0001',peer_radio_mac:'0200-0000-00b1',previous_peer_radio_mac:'0200-0000-00a1',
    old_active_link_missing:false,ap_device_id:null,previous_ap_device_id:null,ap_identity_state:'UNKNOWN',previous_ap_identity_state:'UNKNOWN',
    transport:'TCP',source_ip:'192.0.2.22',source_port:514,reported_rssi:-41,previous_reported_rssi:-52,interface_name:'WLAN-MeshLink1',reason_code:null,
    reason_raw:'Better RSSI',switch_reason_code:3,source_catalog_name:'本地采集机',source_catalog_name_state:'CURRENT_STATIC_REGISTRATION'}
}
const header={model:'netconsole-v2-ap-connection-events',schema_version:1,site_id:8,launch_id:target.launchId,device_id:11,address_id:22,current_catalog_role:'BACKUP',source_id:null,generation_id:null,
  received_from_ns:from,received_before_ns:before,time_basis:'ORIGINAL_RECEIVED_NS_BEFORE_EXCLUSIVE',evidence:'MAPPED_COMMITTED_TASKS_RAW_FACTS_RECONCILED',
  coverage:'COMMITTED_MAPPED_CLOSED_SYSLOG_ROWS_ONLY_RAW_ONLY_UNMAPPED_OR_MISSING_NOT_ENUMERATED',projection:'REPORTED_WMESH_AND_APMGR_EVENTS_ONLY_NOT_CONNECTION_STATE',
  cursor_scope:'SCANNED_MAPPED_SYSLOG_ROWS_NOT_RETURNED_EVENTS',scan_limit:32}
const stubs={ElButton:{props:['disabled'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'}}
it('shows the captured WMESH reporter role and receipt-time vehicle independently of the current address role',async()=>{
  const sha='a'.repeat(64)
  const old={...row(sha),sequence:35,received_ns:String(BigInt(received)+1n)}
  const unlocated={...old,sequence:36,reporter_role_evidence:'BACKUP',
    reporter_vehicle_location:{status:'UNLOCATED',vehicle_id:null,fleet_code:null}}
  const matched={...old,sequence:37,reporter_role_evidence:'BACKUP',device_time_with_offset:'2026-12-24T08:00:00+08:00',
    reporter_vehicle_location:{status:'MATCHED',vehicle_id:71,fleet_code:'Train-71'},
    reported_switch_vehicle:{status:'MATCHED',vehicle_id:71,fleet_code:'Train-71',
      effective_from:'2026-12-24T00:00:00.000Z',effective_until:null},
    reported_switch_position:{status:'UNKNOWN',reason:'PEER_RADIO_PERIOD_UNAVAILABLE'}}
  const located = { ...matched, sequence: 38, position_evidence: {
    status: 'MATCHED', reason: 'EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED', ap_device_id: '9007199254740993', segment_id: 9,
    from_station_id: 12, to_station_id: 13, event_time_ns: String(BigInt(from) + 123456789n),
    mac_evidence: { period_id: 17 }, time_basis: 'DEVICE_REPORTED', device_time_with_offset: matched.device_time_with_offset,
    received_ns: matched.received_ns, vehicle_id: 71, fleet_code: 'Train-71',
  } }
  const ambiguous = { ...matched, sequence: 39, position_evidence: {
    status: 'AMBIGUOUS', reason: 'FIT_AP_RADIO_AMBIGUOUS',
  } }
  m.api.mockResolvedValue({...header,items:[{...row(sha),reporter_role_evidence:'PRIMARY',
    reported_switch_position:{status:'UNKNOWN',reason:'DEVICE_TIME_UNAVAILABLE'},
    reporter_vehicle_location:{status:'MATCHED',vehicle_id:71,fleet_code:'Train-71'}},old,unlocated,matched,located,ambiguous],
    scanned_count:6,has_more:false,next_cursor:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    const rows=wrapper.findAll('[data-testid="ap-connection-row"]')
    expect(rows).toHaveLength(6)
    expect(rows[0]!.text()).toContain('当前目录备用地址')
    expect(rows[0]!.text()).toContain('采集时报告地址：主用')
    expect(rows[0]!.text()).toContain('接收时车辆归属：Train-71')
    expect(rows[0]!.text()).toContain('事件位置未确认 · 设备报告时间缺少有效 UTC 偏移')
    expect(rows[0]!.text()).toContain('AP 身份未确认')
    expect(rows[1]!.text()).toContain('采集时地址角色未核证')
    expect(rows[1]!.text()).not.toContain('接收时车辆归属')
    expect(rows[2]!.text()).toContain('接收时车辆归属：未确认')
    expect(rows[3]!.text()).toContain('报告时间对应车辆：Train-71')
    expect(rows[3]!.text()).toContain('事件位置未确认 · 缺少切入端 Radio 的有效期证据')
    expect(rows[4]!.text()).toContain('已核证事件位置：AP 9007199254740993 · 区间 9（端站 12 / 13）')
    expect(rows[4]!.text()).toContain('报告事件时间 UTC 2026-12-24T00:00:00.123456789Z · MAC 有效期 ID 17')
    expect(rows[4]!.text()).not.toMatch(/事件位置未确认|AP 身份未确认/)
    expect(rows[4]!.find('[data-testid="ap-connection-raw-read"]').exists()).toBe(true)
    expect(rows[5]!.text()).toContain('事件位置冲突 · 切入端 Radio 对应多个 AP')
    expect(rows[5]!.text()).not.toMatch(/缺少切入端 Radio 的有效期证据|已核证事件位置/)
  }finally{wrapper.unmount()}
})

it.each([
  {reporter_role_evidence:'OTHER'},
  {reporter_role_evidence:'PRIMARY',origin:'MACHINE_RETURN',raw_session_id:32,raw_stream_id:32,run_id:32,segment_id:1,
    raw_locator:'machine-transfer/0123456789abcdef-31.raw'},
  {reporter_role_evidence:'PRIMARY',reported_event_type:'APMGR_AP_ONLINE',event_kind:'AP_ONLINE',
    ap_name:'Station-AP-01',ap_reported_state:'RUN'},
  {reporter_vehicle_location:{status:'MATCHED',vehicle_id:71,fleet_code:'Train-71'}},
  {reporter_role_evidence:'PRIMARY',reporter_vehicle_location:{status:'MATCHED',vehicle_id:'0',fleet_code:'Train-71'}},
  {reporter_role_evidence:'PRIMARY',reporter_vehicle_location:{status:'UNLOCATED',vehicle_id:null,fleet_code:'Train-71'}},
  {reported_switch_vehicle:{status:'MATCHED',vehicle_id:71,fleet_code:'Train-71',
    effective_from:'2026-12-24T00:00:00.000Z',effective_until:null}},
  {reported_switch_position:{status:'MATCHED',reason:'DEVICE_TIME_UNAVAILABLE'}},
  {reported_switch_position:{status:'UNKNOWN',reason:'SWITCH_UNCONFIRMED'}},
  {reported_switch_position:{status:'UNKNOWN',reason:'NOT_SUPPORTED'}},
  {position_evidence:{status:'MATCHED',reason:'EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED'}},
])('rejects reporter role or vehicle data without exact native WMESH evidence',async(change)=>{
  m.api.mockResolvedValue({...header,items:[{...row('a'.repeat(64)),...change}],scanned_count:1,has_more:false,next_cursor:null})
  await expect(readApConnectionEvents(target,{signal:new AbortController().signal})).rejects.toThrow()
})

it('exports the exact selected AP connection scope through the V2 Artifact save flow',async()=>{
  m.download.mockResolvedValue({status:'saved'})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    await wrapper.get('[data-testid="ap-connection-export"]').trigger('click');await flushPromises()
    expect(m.download).toHaveBeenCalledWith({apiPath:'/api/v2/integer/history-index/wmesh-event-export',
      query:{site_id:'8',requested_launch_id:target.launchId,device_id:'11',address_id:'22',role:'BACKUP',
        from_at:target.from,before_at:target.before,event_type:'APMGR_ALL',format:'json'},
      suggestedName:'netconsole-v2-ap-connection-events.json',filters:[{name:'V2 已核证 AP 接入事件及原始报文 JSON',extensions:['json']}]})
    expect(wrapper.get('[data-testid="ap-connection-export-status"]').text()).toContain('已保存')
  }finally{wrapper.unmount()}
})
it.each([
  ['APMGR_AP_ONLINE','AP_ONLINE'],
  ['APMGR_AP_OFFLINE','AP_OFFLINE'],
  ['APMGR_LOG_ONLINE','AP_ONLINE'],
  ['APMGR_LOG_OFFLINE','AP_OFFLINE'],
] as const)('accepts the APMGR %s event in the API contract',async(reported_event_type,event_kind)=>{
  const event={...row('a'.repeat(64)),reported_event_type,event_kind,ap_name:'Station-AP-01',ap_reported_state:event_kind==='AP_ONLINE'?'RUN':'IDLE'}
  const page={...header,items:[event],scanned_count:1,has_more:false,next_cursor:null}
  m.api.mockResolvedValue(page)
  const signal=new AbortController().signal
  await expect(readApConnectionEvents(target,{signal})).resolves.toEqual(page)
  expect(m.api).toHaveBeenCalledWith(expect.stringContaining('/api/v2/integer/history-index/ap-connection-events?'),
    expect.objectContaining({signal,coalesce:false}))
})

it.each([
  {reported_event_type:'APMGR_AP_CREATED',event_kind:null},
  {reported_event_type:'APMGR_AP_ONLINE',event_kind:'AP_OFFLINE'},
  {reported_event_type:'APMGR_AP_OFFLINE',event_kind:'AP_OFFLINE',evidence_state:'PARTIAL'},
  {reported_event_type:'APMGR_AP_ONLINE',event_kind:'AP_ONLINE',ap_reported_state:'IDLE'},
  {reported_event_type:'APMGR_AP_OFFLINE',event_kind:'AP_OFFLINE',ap_reported_state:'RUN'},
  {reported_event_type:'APMGR_LOG_ONLINE',event_kind:'AP_ONLINE',ap_reported_state:'IDLE'},
  {reported_event_type:'APMGR_LOG_OFFLINE',event_kind:'AP_ONLINE',ap_reported_state:'RUN'},
] as const)('rejects an invalid or inconsistent APMGR event from the API contract',async(change)=>{
  m.api.mockResolvedValue({...header,items:[{...row('a'.repeat(64)),...change}],scanned_count:1,has_more:false,next_cursor:null})
  await expect(readApConnectionEvents(target,{signal:new AbortController().signal})).rejects.toThrow('AP 连接事件证据范围或语义无效')
})

it.each(['NATIVE_CAPTURE','MACHINE_RETURN'] as const)('verifies and copies one %s raw packet from the selected scan page',async(origin)=>{
  const sha=hex(await crypto.subtle.digest('SHA-256',rawBytes))
  const cursor={received_ns:received,session_id:3,raw_stream_id:4,sequence:33}
  const rows=[row(sha),row(sha,true)]
  if(origin==='MACHINE_RETURN'){
    Object.assign(rows[0]!,{origin,raw_session_id:32,raw_stream_id:32,run_id:32,segment_id:1,
      raw_locator:'machine-transfer/0123456789abcdef-31.raw',source_catalog_name:'回传采集机'})
    rows[1]!.received_ns=String(BigInt(received)+1n)
  }
  let tampered=false,late=false,finish!:()=>void,oldSignal:AbortSignal|undefined
  m.api.mockImplementation(async (path:string,options:RequestInit)=>{
    const q=new URL(path,'http://localhost').searchParams
    expect(q.get('received_from_ns')).toBe(from);expect(q.get('received_before_ns')).toBe(before)
    expect(q.get('role')).toBe('BACKUP');expect(q.get('address_id')).toBe('22')
    if(late){oldSignal=options.signal??undefined;await new Promise<void>(r=>{finish=r})}
    if(q.has('after_sequence')){
      expect(q.get('after_sequence')).toBe('33');expect(q.get('after_received_ns')).toBe(received)
      expect(q.get('after_session_id')).toBe('3');expect(q.get('after_raw_stream_id')).toBe('4')
      return {...header,items:rows,has_more:false,next_cursor:null,scanned_count:2}
    }
    return {...header,items:[],has_more:true,next_cursor:cursor,scanned_count:32}
  })
  vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
    const q=new URL(String(input)).searchParams
    expect(q.get('after_sequence')).toBe('33')
    expect(q.get('raw_origin')).toBe(origin==='MACHINE_RETURN'?origin:null)
    expect(q.get('raw_task_id')).toBe('31');expect(q.get('raw_task_session_id')).toBe('32')
    expect(q.get('raw_session_id')).toBe(origin==='MACHINE_RETURN'?'32':'3')
    expect(q.get('raw_stream_id')).toBe(origin==='MACHINE_RETURN'?'32':'4')
    expect(q.get('raw_sequence')).toBe('34');expect(q.get('source_id')).toBe('1');expect(q.get('generation_id')).toBe('2')
    expect(q.get('raw_sha256')).toBe(sha);expect(q.get('segment_receipt_sha256')).toBe('b'.repeat(64))
    const data=rawBytes.slice();if(tampered)data[0]^=1
    return new Response(data,{headers:{'cache-control':'no-store','content-type':'application/octet-stream','x-netconsole-raw-payload-sha256':sha,
      'x-netconsole-raw-receipt-sha256':'b'.repeat(64)}})
  }))
  m.clipboard.mockResolvedValue({success:true})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="ap-connection-coverage"]').text()).toContain('本页 0 条')
    expect(wrapper.get('[data-testid="ap-connection-next"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="ap-connection-next"]').trigger('click');await flushPromises()
    expect(wrapper.findAll('[data-testid="ap-connection-row"]')).toHaveLength(2)
    expect(wrapper.text()).toContain('设备报告主链路切换')
    expect(wrapper.text()).toContain('证据不足，不确认事件')
    expect(wrapper.text()).toContain('AP 身份未确认')
    expect(wrapper.text()).toContain('采集时地址角色未核证')
    expect(wrapper.text()).toContain('Dec 24 08:00:00')
    expect(wrapper.text()).toContain(origin==='MACHINE_RETURN'?'已有回传记录':'本机原生采集')
    await wrapper.findAll('[data-testid="ap-connection-raw-read"]')[0].trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(wrapper.text()).toContain('原始字节'))
    expect(wrapper.text()).toContain('MR WMESH/5/MESH_ACTIVELINK_SWITCH: original')
    await wrapper.get('[data-testid="ap-connection-raw-copy"]').trigger('click');await flushPromises()
    expect(m.clipboard).toHaveBeenCalledWith(btoa(String.fromCharCode(...rawBytes)))
    tampered=true
    await wrapper.findAll('[data-testid="ap-connection-raw-read"]')[0].trigger('click');await flushPromises()
    await vi.waitFor(()=>expect(wrapper.text()).toContain('原始报文 SHA-256 校验不符'))
    expect(wrapper.find('[data-testid="ap-connection-raw-copy"]').exists()).toBe(false)
    late=true
    await wrapper.get('[data-testid="ap-connection-prev"]').trigger('click');await flushPromises()
    await wrapper.setProps({target:{...target,addressId:'23'}});await flushPromises()
    expect(oldSignal?.aborted).toBe(true)
    finish();await flushPromises()
    expect(wrapper.find('[data-testid="ap-connection-coverage"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ap-connection-row"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
it('rejects an unverified inferred AP or forged event while retaining no misleading result',async()=>{
  const sha=hex(await crypto.subtle.digest('SHA-256',rawBytes))
  m.api.mockResolvedValue({...header,items:[{...row(sha),ap_device_id:123}],has_more:false,next_cursor:null,scanned_count:1})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('证据范围或语义无效')
    expect(wrapper.find('[data-testid="ap-connection-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ap-connection-raw-read"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})

it('shows APMGR reports and pairs only same-source same-generation same-name reports',async()=>{
  const sha='a'.repeat(64)
  const online={...row(sha),reported_event_type:'APMGR_AP_ONLINE',event_kind:'AP_ONLINE',ap_name:'Station-AP-01',ap_reported_state:'RUN'} as const
  const offline={...row(sha),reported_event_type:'APMGR_LOG_OFFLINE',event_kind:'AP_OFFLINE',ap_name:'Station-AP-01',ap_reported_state:'IDLE',
    sequence:35,received_ns:String(BigInt(received)+1_234_567_890n)} as const
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    m.api.mockResolvedValue({...header,items:[online,{...offline,source_id:99,sequence:35},
      {...offline,generation_id:99,sequence:36},{...offline,ap_name:'Station-AP-02',sequence:37},
      {...offline,sequence:38}],scanned_count:5,has_more:false,next_cursor:null})
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('APMGR 报告 AP 上线')
    expect(wrapper.text()).toContain('APMGR 报告 AP 下线')
    expect(wrapper.text()).toContain('设备报告 AP 名称：Station-AP-01')
    expect(wrapper.text()).not.toContain('报告 Peer MAC：')
    await wrapper.get('[data-testid="ap-interval-find"]').trigger('click')
    const evidence=wrapper.get('[data-testid="ap-reconnect-evidence"]')
    expect(evidence.text()).toContain('1.23456789 s')
    expect(evidence.text()).toContain('不能证明实际在线时长')
    expect(evidence.findAll('[data-testid="ap-reconnect-raw"]')).toHaveLength(2)
  }finally{wrapper.unmount()}
})

it.each([
  ['incomplete report',{event_kind:null,evidence_state:'PARTIAL',ap_name:null}],
  ['duplicate online report',{reported_event_type:'APMGR_AP_ONLINE',event_kind:'AP_ONLINE',ap_reported_state:'RUN'}],
  ['equal receive time',{received_ns:received}],
] as const)('withholds an APMGR interval after a %s',async(_label,change)=>{
  const sha='a'.repeat(64)
  const online={...row(sha),reported_event_type:'APMGR_AP_ONLINE',event_kind:'AP_ONLINE',ap_name:'Station-AP-01',ap_reported_state:'RUN'} as const
  const candidate={...row(sha),reported_event_type:'APMGR_AP_OFFLINE',event_kind:'AP_OFFLINE',ap_name:'Station-AP-01',ap_reported_state:'IDLE',
    sequence:35,received_ns:String(BigInt(received)+1n),...change} as const
  const offline={...row(sha),reported_event_type:'APMGR_AP_OFFLINE',event_kind:'AP_OFFLINE',ap_name:'Station-AP-01',ap_reported_state:'IDLE',
    sequence:36,received_ns:String(BigInt(received)+2n)} as const
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    m.api.mockResolvedValue({...header,items:[online,candidate,offline],scanned_count:3,has_more:false,next_cursor:null})
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    await wrapper.get('[data-testid="ap-interval-find"]').trigger('click')
    const evidence=wrapper.get('[data-testid="ap-reconnect-evidence"]')
    expect(evidence.text()).toContain('无法配对')
    expect(evidence.text()).not.toContain('两条 APMGR 上下线报告的接收时间差')
    expect(evidence.findAll('[data-testid="ap-reconnect-raw"]')).toHaveLength(1)
  }finally{wrapper.unmount()}
})

it.each([
  ['earlier device time','2026-12-28T04:00:00.000001+00:00',false],
  ['equal device time','2026-12-28T04:00:00.000002+00:00',false],
  ['later device time','2026-12-28T04:00:00.000003+00:00',true],
  ['unconfirmed device time',null,true],
] as const)('handles an APMGR offline report with %s across receive windows',async(_label,offlineClock,paired)=>{
  const sha='a'.repeat(64)
  const onlineClock='2026-12-28T12:00:00.000002+08:00'
  const following={...target,from:target.before,before:'2026-12-24T02:00:00.000Z'}
  const followingBefore=String(BigInt(Date.parse(following.before))*1_000_000n)
  const online={...row(sha),reported_event_type:'APMGR_LOG_ONLINE',event_kind:'AP_ONLINE',ap_name:'ap1',ap_reported_state:'RUN',
    received_ns:String(BigInt(before)-1n),reported_time_text:onlineClock,device_time_with_offset:onlineClock} as const
  const offline={...row(sha),reported_event_type:'APMGR_LOG_OFFLINE',event_kind:'AP_OFFLINE',ap_name:'ap1',ap_reported_state:'IDLE',
    sequence:35,received_ns:before,reported_time_text:offlineClock?.replace('+00:00','Z')??'Dec 28 12:00:01',device_time_with_offset:offlineClock,
    task_id:41,task_session_id:42,raw_session_id:7,raw_stream_id:8,run_id:9,raw_locator:'syslog/run-9-session-7-stream-8/6.raw',source_port:49152} as const
  m.api.mockResolvedValueOnce({...header,items:[online],scanned_count:1,has_more:false,next_cursor:null})
    .mockResolvedValueOnce({...header,received_from_ns:before,received_before_ns:followingBefore,
      items:[offline],scanned_count:1,has_more:false,next_cursor:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  const read=()=>wrapper.get('[data-testid="ap-connection-read"]').trigger('click')
  try{
    await read();await flushPromises()
    await wrapper.get('[data-testid="ap-interval-find"]').trigger('click')
    await wrapper.setProps({target:following})
    await read();await flushPromises()
    const evidence=wrapper.get('[data-testid="ap-reconnect-evidence"]')
    expect(evidence.findAll('[data-testid="ap-reconnect-raw"]')).toHaveLength(paired?2:1)
    expect(evidence.text()).toContain(paired?'0.000000001 s':'设备报告时间倒序或相同，无法配对')
    if(!offlineClock)expect(evidence.text()).toContain('设备报告时序未确认')
    expect(wrapper.get('[data-testid="ap-connection-row"]').text()).toContain('历史 AP 整数身份未确认')
    expect(wrapper.get('[data-testid="ap-connection-row"]').find('[data-testid="ap-connection-raw-read"]').exists()).toBe(true)
  }finally{wrapper.unmount()}
})

it('keeps verified AP events and the original continuation after a failed first-page refresh',async()=>{
  const sha=hex(await crypto.subtle.digest('SHA-256',rawBytes))
  m.api.mockResolvedValueOnce({...header,items:[row(sha)],scanned_count:32,has_more:true,
    next_cursor:{received_ns:received,session_id:3,raw_stream_id:4,sequence:35}})
    .mockRejectedValueOnce(new Error('refresh failed'))
    .mockResolvedValueOnce({...header,items:[{...row(sha),sequence:36}],scanned_count:1,has_more:false,next_cursor:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    const read=wrapper.get('[data-testid="ap-connection-read"]')
    await read.trigger('click');await flushPromises()
    const verified=wrapper.get('[data-testid="ap-connection-row"]').text()
    await read.trigger('click');await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('仍显示上次核证')
    expect(wrapper.get('[data-testid="ap-connection-row"]').text()).toBe(verified)
    await wrapper.get('[data-testid="ap-connection-next"]').trigger('click');await flushPromises()
    expect(m.api).toHaveBeenLastCalledWith(expect.stringContaining('after_sequence=35'),expect.any(Object))
    expect(wrapper.get('[data-testid="ap-connection-row"]').text()).toContain('序号 36')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})

it('filters reported Peer and Radio MACs exactly across scanned batches without merging distinct evidence',async()=>{
  const sha=hex(await crypto.subtle.digest('SHA-256',rawBytes))
  const first={...row(sha),peer_mac:'0200-0000-00b1',peer_radio_mac:'0200-0000-00a1'}
  const second={...row(sha,true),previous_peer_mac:'02:00:00:00:00:B1',peer_radio_mac:'0200-0000-00a2'}
  const third={...row(sha),sequence:36,peer_radio_mac:'0200-0000-00b1'}
  m.api.mockResolvedValueOnce({...header,items:[first,second],scanned_count:32,has_more:true,
    next_cursor:{received_ns:received,session_id:3,raw_stream_id:4,sequence:35}})
  m.api.mockResolvedValueOnce({...header,items:[third],scanned_count:1,has_more:false,next_cursor:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  const input=()=>wrapper.get('[data-testid="ap-connection-mac"]')
  const field=()=>wrapper.get('[data-testid="ap-connection-mac-field"]')
  const visible=()=>wrapper.findAll('[data-testid="ap-connection-row"]')
  try{
    await input().setValue('00:B1')
    expect(wrapper.get('[role="alert"]').text()).toContain('完整 MAC')
    await input().setValue('02:00:00:00:00:b1')
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    expect(visible()).toHaveLength(2)
    expect(visible().every(entry=>entry.text().includes('AP 身份未确认'))).toBe(true)
    expect(wrapper.get('[data-testid="ap-connection-coverage"]').text()).toContain('本批筛选显示 2 条')
    await field().setValue('RADIO')
    expect(visible()).toHaveLength(0)
    expect(wrapper.get('[data-testid="ap-connection-coverage"]').text()).toContain('仍有下一批日志')
    await wrapper.get('[data-testid="ap-connection-next"]').trigger('click');await flushPromises()
    expect(visible()).toHaveLength(1)
    expect(visible()[0]!.text()).toContain('序号 36')
    expect(m.api).toHaveBeenLastCalledWith(expect.stringContaining('after_sequence=35'),expect.any(Object))
    await wrapper.setProps({target:{...target,deviceId:'12'}})
    expect((input().element as HTMLInputElement).value).toBe('')
    expect((field().element as HTMLSelectElement).value).toBe('PEER')
    expect(visible()).toHaveLength(0)
  }finally{wrapper.unmount()}
})

it('reads both exact original reports for a reconnect across scan pages and acquisition sessions',async()=>{
  const downBytes=new TextEncoder().encode('WMESH/5/MESH_LINKDOWN: Mesh link on interface WLAN-MeshLink1 is down: peer MAC = 0200-0000-0002, RSSI = 15, reason: Weak RSSI (local).')
  const upBytes=new TextEncoder().encode('WMESH/5/MESH_LINKUP: Mesh link on interface WLAN-MeshLink2 is up: peer MAC = 0200-0000-0002, peer radio mode = 3, RSSI = 25')
  const down={...row(hex(await crypto.subtle.digest('SHA-256',downBytes))),reported_event_type:'MESH_LINKDOWN',event_kind:'LINK_DOWN',raw_bytes:downBytes.length} as const
  const resumedAt=String(BigInt(received)+1_234_567_890n)
  const up={...row(hex(await crypto.subtle.digest('SHA-256',upBytes))),reported_event_type:'MESH_LINKUP',event_kind:'LINK_UP',raw_bytes:upBytes.length,
    received_ns:resumedAt,peer_mac:'02:00:00:00:00:02',task_id:41,task_session_id:42,raw_session_id:7,raw_stream_id:8,run_id:9,
    raw_locator:'syslog/run-9-session-7-stream-8/6.raw',interface_name:'WLAN-MeshLink2',segment_receipt_sha256:'c'.repeat(64)} as const
  const firstCursor={received_ns:received,session_id:3,raw_stream_id:4,sequence:34}
  const emptyCursor={...firstCursor,sequence:60}
  m.api.mockResolvedValueOnce({...header,items:[down],scanned_count:32,has_more:true,next_cursor:firstCursor})
  m.api.mockResolvedValueOnce({...header,items:[],scanned_count:32,has_more:true,next_cursor:emptyCursor})
  m.api.mockResolvedValueOnce({...header,items:[{...row(up.raw_sha256),received_ns:String(BigInt(received)+1n)},
    {...up,source_ip:'192.0.2.23',task_session_id:90,sequence:28},
    {...up,origin:'MACHINE_RETURN',raw_locator:'machine-transfer/aaaaaaaaaaaaaaaa-1.raw',task_session_id:91,sequence:29},
    {...up,source_id:99,sequence:30},{...up,peer_mac:'0200-0000-0022',sequence:31},up],scanned_count:6,has_more:false,next_cursor:null})
  const fetchRaw=vi.fn(async(input:RequestInfo|URL)=>{
    const q=new URL(String(input)).searchParams
    const isDown=q.get('raw_task_id')==='31'
    const event=isDown?down:up
    expect(q.get('after_sequence')).toBe(isDown?null:'60')
    expect(q.get('address_id')).toBe(target.addressId)
    expect(q.get('source_id')).toBe(String(event.source_id))
    expect(q.get('raw_task_session_id')).toBe(String(event.task_session_id))
    expect(q.get('raw_session_id')).toBe(String(event.raw_session_id))
    expect(q.get('raw_sha256')).toBe(event.raw_sha256)
    expect(q.get('segment_receipt_sha256')).toBe(event.segment_receipt_sha256)
    return new Response(isDown?downBytes:upBytes,{headers:{'cache-control':'no-store','content-type':'application/octet-stream',
      'x-netconsole-raw-payload-sha256':event.raw_sha256,'x-netconsole-raw-receipt-sha256':event.segment_receipt_sha256}})
  })
  vi.stubGlobal('fetch',fetchRaw)
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  const evidence=()=>wrapper.get('[data-testid="ap-reconnect-evidence"]')
  try{
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    await wrapper.get('[data-testid="ap-reconnect-find"]').trigger('click')
    expect(evidence().text()).toContain('未找到匹配的结束报告')
    await wrapper.get('[data-testid="ap-connection-next"]').trigger('click');await flushPromises()
    expect(evidence().text()).toContain('未找到匹配的结束报告')
    expect(wrapper.find('[data-testid="ap-connection-row"]').exists()).toBe(false)
    expect(evidence().text()).toContain('任务会话 32 · Raw 会话 3')
    await evidence().get('[data-testid="ap-reconnect-raw"]').trigger('click')
    await vi.waitFor(()=>expect(evidence().get('pre').text()).toContain('MESH_LINKDOWN:'))
    expect(fetchRaw).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-testid="ap-connection-next"]').trigger('click');await flushPromises()
    expect(evidence().text()).toContain('1.23456789 s')
    expect(evidence().text()).toContain('任务会话 32 · Raw 会话 3')
    expect(evidence().text()).toContain('任务会话 42 · Raw 会话 7')
    expect(evidence().text()).toContain('日志可能缺段')
    const endpoints=evidence().findAll('[data-testid="ap-reconnect-raw"]')
    expect(endpoints).toHaveLength(2)
    await endpoints[1]!.trigger('click')
    await vi.waitFor(()=>expect(evidence().get('pre').text()).toContain('MESH_LINKUP:'))
    expect(fetchRaw).toHaveBeenCalledTimes(2)
    await wrapper.setProps({target:{...target,addressId:'23'}})
    expect(wrapper.find('[data-testid="ap-reconnect-evidence"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})

it('continues a reconnect at the adjacent receive-window boundary and opens each Raw in its original window',async()=>{
  const sha=hex(await crypto.subtle.digest('SHA-256',rawBytes))
  const following={...target,from:target.before,before:'2026-12-24T02:00:00.000Z'}
  const followingBefore=String(BigInt(Date.parse(following.before))*1_000_000n)
  const down={...row(sha),received_ns:String(BigInt(before)-1n),reported_event_type:'MESH_LINKDOWN',event_kind:'LINK_DOWN'} as const
  const up={...row(sha),received_ns:before,task_id:41,task_session_id:42,sequence:36,reported_event_type:'MESH_LINKUP',event_kind:'LINK_UP'} as const
  m.api.mockResolvedValueOnce({...header,items:[],scanned_count:32,has_more:true,
    next_cursor:{received_ns:received,session_id:3,raw_stream_id:4,sequence:33}})
    .mockResolvedValueOnce({...header,items:[down],scanned_count:1,has_more:false,next_cursor:null})
    .mockRejectedValueOnce(new Error('新窗口暂不可读'))
    .mockResolvedValueOnce({...header,received_from_ns:before,received_before_ns:followingBefore,
      items:[{...up,source_id:99,sequence:35},up],scanned_count:2,has_more:false,next_cursor:null})
  const fetchRaw=vi.fn(async(input:RequestInfo|URL)=>{
    const q=new URL(String(input)).searchParams,isDown=q.get('raw_task_id')==='31'
    expect(q.get('received_from_ns')).toBe(isDown?from:before)
    expect(q.get('received_before_ns')).toBe(isDown?before:followingBefore)
    expect(q.get('after_sequence')).toBe(isDown?'33':null)
    expect(q.get('raw_task_session_id')).toBe(isDown?'32':'42')
    expect(q.get('raw_sequence')).toBe(isDown?'34':'36')
    return new Response(rawBytes,{headers:{'cache-control':'no-store','content-type':'application/octet-stream',
      'x-netconsole-raw-payload-sha256':sha,'x-netconsole-raw-receipt-sha256':'b'.repeat(64)}})
  })
  vi.stubGlobal('fetch',fetchRaw)
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  const evidence=()=>wrapper.get('[data-testid="ap-reconnect-evidence"]')
  const read=()=>wrapper.get('[data-testid="ap-connection-read"]').trigger('click')
  try{
    await read();await flushPromises()
    await wrapper.get('[data-testid="ap-connection-next"]').trigger('click');await flushPromises()
    await wrapper.get('[data-testid="ap-reconnect-find"]').trigger('click')
    await wrapper.setProps({target:following})
    expect(evidence().text()).toContain('设备报告链路断开')
    expect(wrapper.find('[data-testid="ap-connection-row"]').exists()).toBe(false)
    await read();await flushPromises()
    expect(wrapper.text()).toContain('新窗口暂不可读')
    expect(evidence().text()).not.toContain('两条报告的接收时间差')
    await read();await flushPromises()
    expect(evidence().text()).toContain('0.000000001 s')
    const endpoints=evidence().findAll('[data-testid="ap-reconnect-raw"]')
    expect(endpoints).toHaveLength(2)
    for(let i=0;i<endpoints.length;i++){
      await endpoints[i]!.trigger('click')
      await vi.waitFor(()=>expect(evidence().get('pre').text()).toContain('original'))
      expect(fetchRaw).toHaveBeenCalledTimes(i+1)
    }
  }finally{wrapper.unmount()}
})

it('keeps all-zero reports unconfirmed and stops a reconnect across adjacent receive windows',async()=>{
  const sha='a'.repeat(64)
  const following={...target,from:target.before,before:'2026-12-24T02:00:00.000Z'}
  const followingBefore=String(BigInt(Date.parse(following.before))*1_000_000n)
  const down={...row(sha),received_ns:String(BigInt(before)-1n),reported_event_type:'MESH_LINKDOWN',event_kind:'LINK_DOWN'} as const
  const unknownDown={...down,received_ns:String(BigInt(before)-2n),sequence:33,peer_mac:'0000-0000-0000',event_kind:null,evidence_state:'PARTIAL'} as const
  const unknownUp={...row(sha),received_ns:before,sequence:35,reported_event_type:'MESH_LINKUP',event_kind:null,
    evidence_state:'PARTIAL',peer_mac:'0000-0000-0000'} as const
  const up={...row(sha),received_ns:String(BigInt(before)+1n),sequence:36,reported_event_type:'MESH_LINKUP',event_kind:'LINK_UP'} as const
  m.api.mockResolvedValueOnce({...header,items:[unknownDown,down],scanned_count:2,has_more:false,next_cursor:null})
    .mockResolvedValueOnce({...header,received_from_ns:before,received_before_ns:followingBefore,
      items:[unknownUp,up],scanned_count:2,has_more:false,next_cursor:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  const read=()=>wrapper.get('[data-testid="ap-connection-read"]').trigger('click')
  try{
    await read();await flushPromises()
    const unknown=wrapper.findAll('[data-testid="ap-connection-row"]')[0]!
    expect(unknown.text()).toContain('证据不足，不确认事件')
    expect(unknown.text()).toContain('0000-0000-0000')
    expect(unknown.find('[data-testid="ap-reconnect-find"]').exists()).toBe(false)
    expect(unknown.find('[data-testid="ap-connection-raw-read"]').exists()).toBe(true)
    await wrapper.get('[data-testid="ap-reconnect-find"]').trigger('click')
    await wrapper.setProps({target:following})
    await read();await flushPromises()
    const evidence=wrapper.get('[data-testid="ap-reconnect-evidence"]')
    expect(evidence.text()).toContain('无法配对')
    expect(evidence.text()).not.toContain('两条报告的接收时间差')
    expect(evidence.findAll('[data-testid="ap-reconnect-raw"]')).toHaveLength(1)
  }finally{wrapper.unmount()}
})

it.each([
  ['gap',{from:'2026-12-24T01:01:00.000Z'},false],
  ['overlap',{from:'2026-12-24T00:59:00.000Z'},false],
  ['different address',{addressId:'23'},false],
  ['different MR',{deviceId:'12'},false],
  ['different catalog role',{role:'PRIMARY'},false],
  ['incomplete old window',{},true],
] as const)('clears reconnect evidence before starting a %s query',async(_label,change,more)=>{
  const down={...row('a'.repeat(64)),reported_event_type:'MESH_LINKDOWN',event_kind:'LINK_DOWN'} as const
  m.api.mockResolvedValue({...header,items:[down],scanned_count:more?32:1,has_more:more,
    next_cursor:more?{received_ns:received,session_id:3,raw_stream_id:4,sequence:34}:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    await wrapper.get('[data-testid="ap-reconnect-find"]').trigger('click')
    expect(wrapper.find('[data-testid="ap-reconnect-evidence"]').exists()).toBe(true)
    await wrapper.setProps({target:{...target,from:target.before,before:'2026-12-24T02:00:00.000Z',...change}})
    expect(wrapper.find('[data-testid="ap-reconnect-evidence"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})

it.each(['equal receive time','partial endpoint','second disconnect'] as const)('withholds a reconnect interval after %s',async(kind)=>{
  const sha='a'.repeat(64)
  const down={...row(sha),reported_event_type:'MESH_LINKDOWN',event_kind:'LINK_DOWN'} as const
  const up={...row(sha),reported_event_type:'MESH_LINKUP',event_kind:'LINK_UP',sequence:36,received_ns:String(BigInt(received)+2n)} as const
  const nextRow=kind==='equal receive time'?{...up,sequence:35,received_ns:received}:kind==='partial endpoint'?
    {...up,sequence:35,received_ns:String(BigInt(received)+1n),evidence_state:'PARTIAL',event_kind:null,peer_mac:null}:
    {...down,sequence:35,received_ns:String(BigInt(received)+1n)}
  m.api.mockResolvedValue({...header,items:[down,nextRow,up],scanned_count:3,has_more:false,next_cursor:null})
  const wrapper=shallowMount(NativeApConnectionEvidence,{props:{target},global:{stubs}})
  try{
    await wrapper.get('[data-testid="ap-connection-read"]').trigger('click');await flushPromises()
    await wrapper.findAll('[data-testid="ap-reconnect-find"]')[0]!.trigger('click')
    const evidence=wrapper.get('[data-testid="ap-reconnect-evidence"]')
    expect(evidence.text()).toContain('无法配对')
    expect(evidence.findAll('[data-testid="ap-reconnect-raw"]')).toHaveLength(1)
    expect(evidence.text()).toContain('设备报告链路断开')
    expect(evidence.text()).not.toContain('两条报告的接收时间差')
  }finally{wrapper.unmount()}
})
