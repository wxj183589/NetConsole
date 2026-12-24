// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { expect, it, vi } from 'vitest'
import type { UnassociatedSyslogFact } from '../../api/v2CopySyslogHistory'
import GroundCopyUnassociatedSyslog from './GroundCopyUnassociatedSyslog.vue'

const mocks = vi.hoisted(() => ({ read: vi.fn(), clipboard: vi.fn() }))
vi.mock('../../api/v2CopySyslogHistory', () => ({ getEnrolledUnassociatedSyslogHistory: mocks.read }))
vi.mock('../../platform/runtime', () => ({ getPlatformAdapter: () => ({ writeClipboardText: mocks.clipboard }) }))

it('labels the original source separately in the table and clipboard', async () => {
  const row: UnassociatedSyslogFact = {
    received_ns:'1797912000123456789', session_id:77, raw_stream_id:77, sequence:1, run_id:77, segment_id:1,
    transport:'UDP', source_ip:'192.0.2.9', source_port:514, parse_state:'PARSED', format:null, priority:null,
    message:'WMESH', reported_time_text:null, device_time_with_offset:null, device_id:null, address_id:null,
    mapping_state:'UNMAPPED', origin:'LEGACY_WMESH_CONVERSION',
  }
  mocks.read.mockResolvedValue({evidence:'ENROLLED_UNASSOCIATED_RAW_FACTS_RECONCILED',items:[row],has_more:false,next_cursor:null})
  mocks.clipboard.mockResolvedValue({success:true})
  const input = defineComponent({ emits:['update:modelValue'], setup(_, {emit}) {
    return () => h('input',{onInput:(event:Event)=>emit('update:modelValue',(event.target as HTMLInputElement).value)})
  } })
  const table = defineComponent({ props:['columns'], setup(props) {
    return () => h('output',props.columns.find((column:{key:string})=>column.key==='origin').displayValue(row))
  } })
  const wrapper = mount(GroundCopyUnassociatedSyslog, {
    props:{scope:{siteId:'12',launchId:'a'.repeat(32)},range:[new Date('2026-12-22T00:00:00Z'),new Date('2026-12-23T00:00:00Z')],enrolled:true},
    global:{stubs:{ElInput:input,ElButton:{template:'<button><slot /></button>'},ElSelect:true,ElOption:true,NcDataTable:table}},
  })
  try {
    await wrapper.get('input').setValue(row.source_ip)
    await wrapper.findAll('button').find(button=>button.text()==='查询未关联日志')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('output').text()).toBe('V1 历史转换')
    await wrapper.findAll('button').find(button=>button.text()==='复制当前页')!.trigger('click')
    await flushPromises()
    expect(mocks.clipboard).toHaveBeenCalledWith(expect.stringContaining('V1 历史转换已核对'))
    expect(mocks.clipboard.mock.calls[0]?.[0]).not.toContain('本机原生')
  } finally {
    wrapper.unmount()
  }
})
