// @vitest-environment happy-dom
import { defineComponent,h } from 'vue'
import { mount,flushPromises } from '@vue/test-utils'
import { expect,it,vi } from 'vitest'
import GroundNativeMultiAddressHistory from './GroundNativeMultiAddressHistory.vue'
import type { HistorySelection } from '../../api/v2IntegerHistoryIndex'
const request=vi.hoisted(()=>vi.fn())
const logs=vi.hoisted(()=>vi.fn())
const mesh=vi.hoisted(()=>vi.fn())
vi.mock('../../api/v2NativeMrHistory',async original=>({...await original<typeof import('../../api/v2NativeMrHistory')>(),getNativeMrHistory:mesh}))
vi.mock('../../api/v2CopySyslogHistory',async original=>({...await original<typeof import('../../api/v2CopySyslogHistory')>(),getEnrolledSyslogHistory:logs}))
vi.mock('../../api/v2IntegerHistoryIndex',async original=>({...await original<typeof import('../../api/v2IntegerHistoryIndex')>(),getIntegerHistoryIndex:request}))
const button=defineComponent({props:{disabled:Boolean},emits:['click'],setup(props,{slots,emit}){return()=>h('button',{disabled:props.disabled,onClick:()=>emit('click')},slots.default?.())}})
const binding={siteId:'19',launchId:'a'.repeat(32),kind:'HEARTBEAT' as const,deviceId:'17',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
const targets=[{...binding,addressId:'13',role:'BACKUP' as const,name:'A',address:'10.0.0.3'},{...binding,addressId:'14',role:'PRIMARY' as const,name:'A',address:'10.0.0.4'}]
it('retains all equal-time observations across bounded lane pages and does not advance on another lane failure',async()=>{
  let fail=true
  request.mockImplementation(async (selection:HistorySelection,options:{after?:{sequence:number}})=>{
    const lane=selection.addressId==='13'?1:2
    if(options.after&&lane===1&&fail)throw new Error('read failed')
    const seq=options.after?33:1
    const count=options.after?1:32
    const items=Array.from({length:count},(_,i)=>({run_id:lane,session_id:null,sequence:seq+i,task_id:null,capture_launch_id:null,
      source_id:4,generation_id:5,device_id:17,address_id:Number(selection.addressId),role:selection.role,
      received_utc:binding.from,received_at:binding.from}))
    return {items,has_more:!options.after,next_cursor:options.after?null:{received_utc:binding.from,collection_id:lane,sequence:32}}
  })
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets},global:{stubs:{ElButton:button}}})
  await flushPromises()
  const next=()=>wrapper.findAll('button').find(b=>['下一页','重试当前读取'].includes(b.text()))!
  expect(wrapper.findAll('li')).toHaveLength(32)
  expect(wrapper.text()).toContain('第 1 页')
  expect(wrapper.findAll('li').every(r=>r.text().includes('10.0.0.3'))).toBe(true)
  await next().trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('未跳过任何地址')
  expect(wrapper.text()).toContain('第 1 页')
  expect(wrapper.findAll('li')).toHaveLength(32)
  fail=false
  await next().trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('第 2 页')
  expect(wrapper.findAll('li')).toHaveLength(32)
  expect(wrapper.findAll('li')[0]!.text()).toContain('10.0.0.3')
  expect(wrapper.findAll('li').slice(1).every(r=>r.text().includes('10.0.0.4'))).toBe(true)
  await next().trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('第 3 页')
  expect(wrapper.findAll('li')).toHaveLength(2)
  expect(wrapper.findAll('li').every(r=>r.text().includes('10.0.0.4'))).toBe(true)
  expect(next().attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('interleaves verified nanosecond Syslog with probe milliseconds and never labels logs with a historical address role',async()=>{
  const base={session_id:6,run_id:null,sequence:0,task_id:8,capture_launch_id:binding.launchId,source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP'}
  const stamp='2026-12-21T00:00:00.123Z'
  request.mockResolvedValue({items:[{...base,received_utc:stamp,received_at:stamp}],has_more:false,next_cursor:null})
  const ns=BigInt(Date.parse(stamp))*1_000_000n
  const raw={device_id:17,address_id:13,session_id:9,raw_stream_id:3,run_id:1,segment_id:1,transport:'TCP',source_ip:'10.0.0.3',origin:'MACHINE_RETURN',mapping_state:'MAPPED',
    source_port:514,parse_state:'PARSED',format:'RFC5424',priority:1,reported_time_text:'设备钟',device_time_with_offset:null,message:'实际切换'}
  logs.mockResolvedValue({items:[{...raw,sequence:1,received_ns:String(ns-1n)},{...raw,sequence:2,received_ns:String(ns+1n)}],has_more:false,next_cursor:null})
  const probe={...targets[0]!,kind:'QUICK_PING' as const},log={...targets[0]!,kind:'SYSLOG' as const}
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[probe,log]},global:{stubs:{ElButton:button,HistoryV2TimeNavigator:true,V2SyslogRadioEventCell:true}}})
  await flushPromises()
  const rows=wrapper.findAll('li')
  expect(rows.map(row=>row.text())).toEqual([expect.stringContaining('实际切换'),expect.stringContaining('快速 Ping'),expect.stringContaining('实际切换')])
  expect(rows[0]!.text()).toContain('其他电脑回传')
  expect(rows[0]!.text()).not.toContain('备用管理地址')
  expect(rows[0]!.text()).toContain('.122999999')
  expect(rows[2]!.text()).toContain('.123000001')
  expect(logs).toHaveBeenCalledWith(expect.not.objectContaining({role:expect.anything()}),expect.objectContaining({limit:32}))
  await rows[1]!.findAll('button')[0]!.trigger('click')
  expect(wrapper.emitted('detail')?.[0]?.[1]).toMatchObject({kind:'QUICK_PING',addressId:'13',role:'BACKUP'})
  await rows[1]!.findAll('button')[1]!.trigger('click')
  expect(wrapper.emitted('nearby')?.[0]?.[1]).toMatchObject({kind:'QUICK_PING',addressId:'13',role:'BACKUP'})
  wrapper.unmount()
})

it('merges independent local and peer Mesh commands by original receive nanoseconds without fabricating transitions',async()=>{
  const base={session_id:8,run_id:null,sequence:0,task_id:9,capture_launch_id:binding.launchId,source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP'}
  const stamp='2026-12-21T00:00:00.123Z',ns=BigInt(Date.parse(stamp))*1_000_000n
  request.mockResolvedValue({items:[{...base,received_utc:stamp,received_at:stamp}],has_more:false,next_cursor:null})
  mesh.mockImplementation(async (_selection,options)=>({items:[{received_ns:String(ns+(options.peer?-1n:1n)),task_id:1,session_id:2,source_id:options.peer?20:4,generation_id:5,
    observed_address:'10.0.0.3',...(options.peer?{terminal_at_ns:String(ns+1_000_000_000n)}:{}),
    observations:[{ordinal:1,peer_name:'真实AP',peer_mac:'01:02:03:04:05:06',reported_link_state:'CONNECTED',rssi:-41,bssid:'abc',interface:'wlan1',radio_mode:'mesh',reported_online_time:'30'}]}],has_more:false,next_cursor:null}))
  const probe={...targets[0]!,kind:'QUICK_PING' as const},local={...targets[0]!,kind:'MR_MESH_LINK' as const,peer:false},peer={...local,peer:true}
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[probe,local,peer]},global:{stubs:{ElButton:button,HistoryV2TimeNavigator:true,V2SyslogRadioEventCell:true}}})
  await flushPromises()
  const rows=wrapper.findAll('li')
  expect(rows.map(row=>row.text())).toEqual([expect.stringContaining('其他电脑回传 MR'),expect.stringContaining('快速 Ping'),expect.stringContaining('本机 MR')])
  expect(rows[0]!.text()).toContain('.122999999')
  expect(rows[2]!.text()).toContain('.123000001')
  expect(rows[0]!.text()).not.toContain('CONNECTED')
  await rows[0]!.get('button').trigger('click')
  expect(wrapper.text()).toContain('任务终态时间')
  expect(wrapper.text()).toContain('真实AP')
  expect(wrapper.text()).toContain('CONNECTED')
  expect(mesh).toHaveBeenCalledWith(expect.objectContaining({deviceId:'17',addressId:'13',role:'BACKUP'}),expect.objectContaining({operation:'MR_MESH_LINK',peer:false}))
  expect(mesh).toHaveBeenCalledWith(expect.objectContaining({deviceId:'17',addressId:'13',role:'BACKUP'}),expect.objectContaining({operation:'MR_MESH_LINK',peer:true}))
  wrapper.unmount()
})
