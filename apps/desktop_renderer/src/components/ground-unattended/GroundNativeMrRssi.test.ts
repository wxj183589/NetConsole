// @vitest-environment happy-dom
import {mount,flushPromises} from '@vue/test-utils'
import {expect,it,vi} from 'vitest'
import GroundNativeMrHistory from './GroundNativeMrHistory.vue'
import type {MrCommand,MrHistoryTarget} from '../../api/v2NativeMrHistory'
const mocks=vi.hoisted(()=>({history:vi.fn()}))
vi.mock('../../api/v2NativeMrHistory',async original=>({...await original<typeof import('../../api/v2NativeMrHistory')>(),getNativeMrHistory:mocks.history}))
const target:MrHistoryTarget={siteId:'1',launchId:'a'.repeat(32),deviceId:'3',addressId:'7',role:'BACKUP',from:'2026-12-24T00:00:00.000Z',before:'2026-12-24T00:01:00.000Z'}
const ns=String(BigInt(Date.parse(target.from))*1_000_000n+123_456_789n)
const row=(ordinal:number,rssi:number)=>({ordinal,rssi,peer_name:'AP',peer_mac:'0200-0000-000'+ordinal,bssid:'0200-0000-000'+ordinal,interface:'WLAN-MeshLink1',reported_link_state:'ACTIVE',radio_mode:'',reported_online_time:''})
const command=(task:number,observations:MrCommand['observations']):MrCommand=>({task_id:task,received_ns:ns,session_id:task+100,source_id:1,generation_id:1,observed_address:'192.0.2.1',observations})
it('plots only the current exact native page, keeps equal-time and zero actual values, opens actual command details and clears when scope changes',async()=>{
  const first=[command(21,[row(1,0),row(2,-55)]),command(22,[row(1,37)])]
  // Mixed actual values and same receive instant: no smoothing, aggregation or
  // implied negative RSSI conversion. Production API independently reconciles each.
  const cursor={received_ns:ns,task_id:22}
  mocks.history.mockReset().mockResolvedValueOnce({items:first,next_cursor:cursor,has_more:true}).mockResolvedValueOnce({items:[command(23,[row(1,-63)])],next_cursor:null,has_more:false})
  const wrapper=mount(GroundNativeMrHistory,{props:{target,focused:null},global:{stubs:{ElButton:{emits:['click'],template:'<button @click="$emit(\'click\')"><slot/></button>'}}}})
  try{
    await flushPromises()
    const points=()=>wrapper.findAll('[data-testid="native-mr-rssi-point"]')
    expect(points().map(p=>p.attributes('data-rssi'))).toEqual(['0','-55','37'])
    expect(points().map(p=>p.attributes('data-received-ns'))).toEqual([ns,ns,ns])
    expect(new Set(points().map(p=>p.attributes('cx'))).size).toBe(1)
    expect(wrapper.text()).toContain('Channel Busy 尚无正式原生采集证据')
    await points()[2].trigger('click')
    expect(wrapper.findAll('details')[1].attributes('open')).toBeDefined()
    await wrapper.findAll('button').find(b=>b.text()==='MR 下一页')!.trigger('click');await flushPromises()
    expect(mocks.history.mock.calls[1][1].after).toEqual(cursor)
    expect(points().map(p=>p.attributes('data-rssi'))).toEqual(['-63'])
    let complete!: (value:unknown)=>void
    mocks.history.mockImplementationOnce(()=>new Promise(resolve=>{complete=resolve}))
    await wrapper.setProps({target:{...target,addressId:'8'}})
    expect(points()).toHaveLength(0)
    complete({items:[],next_cursor:null,has_more:false});await flushPromises()
    expect(points()).toHaveLength(0)
    expect(wrapper.text()).toContain('没有匹配的已提交 MR 观测')
  }finally{wrapper.unmount()}
})
