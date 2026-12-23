// @vitest-environment happy-dom
import { defineComponent,h } from 'vue'
import { mount,flushPromises } from '@vue/test-utils'
import { expect,it,vi } from 'vitest'
import GroundNativeMultiAddressHistory from './GroundNativeMultiAddressHistory.vue'
import type { HistorySelection } from '../../api/v2IntegerHistoryIndex'
const request=vi.hoisted(()=>vi.fn())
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
