// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { expect, it, vi } from 'vitest'
import type { UnassociatedSyslogFact } from '../../api/v2CopySyslogHistory'
import GroundCopyUnassociatedSyslog from './GroundCopyUnassociatedSyslog.vue'

const mocks = vi.hoisted(() => ({ read: vi.fn(), readCopy: vi.fn(), clipboard: vi.fn(), request: vi.fn(), download: vi.fn() }))
vi.mock('../../api/v2CopySyslogHistory', () => ({ getEnrolledUnassociatedSyslogHistory: mocks.read,
  getCopyUnassociatedSyslogHistory: mocks.readCopy, enrolledUnassociatedSyslogRawDownloadRequest: mocks.request }))
vi.mock('../../platform/runtime', () => ({ getPlatformAdapter: () => ({ writeClipboardText: mocks.clipboard }), downloadBackendResource: mocks.download }))

it('labels the original source and only offers exact Raw Save As on an enrolled page', async () => {
  const row: UnassociatedSyslogFact = {
    received_ns:'1797912000123456789', session_id:77, raw_stream_id:77, sequence:1, run_id:77, segment_id:1,
    transport:'UDP', source_ip:'192.0.2.9', source_port:514, parse_state:'PARSED', format:null, priority:null,
    message:'WMESH', reported_time_text:null, device_time_with_offset:null, device_id:null, address_id:null,
    mapping_state:'UNMAPPED', origin:'MACHINE_RETURN',
    raw_evidence:{size:4,sha256:'a'.repeat(64),segment_receipt_sha256:'b'.repeat(64)},
  }
  mocks.read.mockResolvedValue({evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',items:[row],has_more:false,next_cursor:null})
  mocks.readCopy.mockResolvedValue({evidence:'MANIFEST_BOUND_COMMITTED_FACTS',items:[row],has_more:false,next_cursor:null})
  mocks.clipboard.mockResolvedValue({success:true})
  const request = { apiPath:'/api/v2/integer/history-index/syslog-facts', expectedSizeBytes:4 }
  mocks.request.mockReturnValue(request)
  mocks.download.mockResolvedValueOnce({status:'cancelled'})
  let finishSave: ((result: {status:'saved'}) => void) | undefined
  mocks.download.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
  const input = defineComponent({ emits:['update:modelValue'], setup(_, {emit}) {
    return () => h('input',{onInput:(event:Event)=>emit('update:modelValue',(event.target as HTMLInputElement).value)})
  } })
  const table = defineComponent({ props:['columns','data'], setup(props, {slots}) {
    return () => h('div', [h('output',props.columns.find((column:{key:string})=>column.key==='origin').displayValue(row)),
      slots['cell-actions']?.({row:props.data[0]})])
  } })
  const scope = {siteId:'12',launchId:'a'.repeat(32)}
  const wrapper = mount(GroundCopyUnassociatedSyslog, {
    props:{scope,range:[new Date('2026-12-22T00:00:00Z'),new Date('2026-12-23T00:00:00Z')],enrolled:true},
    global:{stubs:{ElInput:input,ElButton:{template:'<button><slot /></button>'},ElSelect:true,ElOption:true,NcDataTable:table}},
  })
  const query = () => wrapper.findAll('button').find(button=>button.text()==='查询未关联日志')!.trigger('click')
  const save = '[data-testid="save-unassociated-syslog-raw"]'
  try {
    await wrapper.get('input').setValue(row.source_ip)
    await query()
    await flushPromises()
    expect(wrapper.get('output').text()).toBe('其他电脑回传')
    await wrapper.findAll('button').find(button=>button.text()==='复制当前页')!.trigger('click')
    await flushPromises()
    expect(mocks.clipboard).toHaveBeenCalledWith(expect.stringContaining('其他电脑回传已核对'))
    expect(mocks.clipboard.mock.calls[0]?.[0]).not.toContain('本机原生')
    await wrapper.get(save).trigger('click')
    await flushPromises()
    expect(mocks.request).toHaveBeenCalledWith({...scope,sourceIp:row.source_ip,mappingState:'UNMAPPED',
      from:'2026-12-22T00:00:00.000Z',before:'2026-12-23T00:00:00.000Z'},row,{after:undefined})
    expect(mocks.download).toHaveBeenCalledWith(request)
    expect(wrapper.text()).toContain('已取消保存原始报文。')
    await wrapper.get(save).trigger('click')
    await wrapper.setProps({enrolled:false})
    finishSave?.({status:'saved'})
    await query()
    await flushPromises()
    expect(wrapper.find(save).exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已核验并保存所选原始报文。')
  } finally {
    wrapper.unmount()
  }
})
