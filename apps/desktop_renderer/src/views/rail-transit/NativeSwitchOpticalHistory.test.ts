// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
const mocks=vi.hoisted(()=>({apiRequest:vi.fn(),downloadBackendResource:vi.fn()}))
vi.mock('../../api/client',()=>mocks)
vi.mock('../../platform/runtime',()=>({downloadBackendResource:mocks.downloadBackendResource}))
import Panel from './NativeSwitchOpticalHistory.vue'
const props={siteId:'901',launchId:'a'.repeat(32),deviceId:'902',addressId:'903',interfaceName:'GE1/0/1'}
const stamp=String(BigInt(Date.parse('2026-12-20T10:10:00'))*1000000n)
const later=String(BigInt(Date.parse('2026-12-20T10:20:00'))*1000000n)
const item={task_id:12,session_id:13,observed_at_ns:stamp,captured_address:'192.0.2.82',role:'BACKUP',vendor:'H3C',rx_dbm:-2.1,tx_dbm:-1.8,
  state:'OBSERVED',receipt_sha256:'b'.repeat(64)}
const page={site_id:'901',launch_id:props.launchId,device_id:'902',address_id:'903',interface:'GE1/0/1',
 evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS',scanned_count:8,items:[item,{...item,task_id:"9007199254740994",observed_at_ns:later,rx_dbm:null,tx_dbm:null,state:'MISSING_RX'}],
 next_cursor:{task_id:"9007199254740995",observed_at_ns:later}}
it('plots only real physical-port readings, explains no historical AP association and pages the exact window',async()=>{
  mocks.apiRequest.mockReset().mockResolvedValueOnce(page).mockResolvedValueOnce({...page,items:[],scanned_count:0,next_cursor:null})
  const wrapper=mount(Panel,{props})
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click');await flushPromises()
  const url=new URL(mocks.apiRequest.mock.calls[0]![0],'http://localhost')
  expect(url.searchParams.get('device_id')).toBe('902')
  expect(url.searchParams.get('address_id')).toBe('903')
  expect(url.searchParams.get('interface')).toBe('GE1/0/1')
  expect(wrapper.text()).toContain('不代表该 AP 当时连接此端口')
  expect(wrapper.text()).toContain('-2.1')
  expect(wrapper.text()).toContain('-1.8')
  expect(wrapper.text()).toContain('未知')
  expect(wrapper.text()).toContain('原观测未报告收光')
  expect(wrapper.findAll('circle')).toHaveLength(1)
  await wrapper.get('[data-testid="switch-optical-history-next"]').trigger('click');await flushPromises()
  expect(new URL(mocks.apiRequest.mock.calls[1]![0],'http://localhost').searchParams.get('cursor_task')).toBe('9007199254740995')
  expect(wrapper.text()).toContain('本页没有本机完整端口观测')
  wrapper.unmount()
})
it('rejects nonnumeric transmit power from the exact history response',async()=>{
  mocks.apiRequest.mockReset().mockResolvedValueOnce({...page,items:[{...item,tx_dbm:'-1.8'}]})
  const wrapper=mount(Panel,{props})
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('观测无效')
  expect(wrapper.find('table').exists()).toBe(false)
  wrapper.unmount()
})
it('retains the verified page and retries its exact cursor after a continuation failure', async () => {
  mocks.apiRequest.mockReset()
    .mockResolvedValueOnce(page)
    .mockRejectedValueOnce(new Error('历史证据暂时不可读取'))
    .mockResolvedValueOnce({ ...page, items: [], scanned_count: 0, next_cursor: null })
  const wrapper = mount(Panel, { props })
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click')
  await flushPromises()

  const nextButton = '[data-testid="switch-optical-history-next"]'
  await wrapper.get(nextButton).trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('历史证据暂时不可读取')
  expect(wrapper.findAll('tbody tr')).toHaveLength(page.items.length)
  expect(wrapper.get('[data-testid="switch-optical-history-export"]').attributes('disabled')).toBeUndefined()
  await wrapper.get(nextButton).trigger('click')
  await flushPromises()

  expect(mocks.apiRequest.mock.calls[2]?.[0]).toBe(mocks.apiRequest.mock.calls[1]?.[0])
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('本页没有本机完整端口观测')
  wrapper.unmount()
})
it('exports the current exact switch optical History page through the managed Artifact channel',async()=>{
  mocks.apiRequest.mockReset().mockResolvedValueOnce({...page,scanned_count:2,items:page.items.slice(0,2),next_cursor:null})
  mocks.downloadBackendResource.mockReset().mockResolvedValueOnce({status:'saved'})
  const wrapper=mount(Panel,{props})
  await wrapper.findAll('input')[0]!.setValue('2026-12-20T09:00')
  await wrapper.findAll('input')[1]!.setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click');await flushPromises()
  await wrapper.get('[data-testid="switch-optical-history-export"]').trigger('click');await flushPromises()
  expect(mocks.downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
    apiPath:'/api/v2/integer/catalog/switch-port-inventory/optical-history/export',
    query:expect.objectContaining({site_id:'901',requested_launch_id:props.launchId,device_id:'902',address_id:'903',
      interface:'GE1/0/1',task_ids:'12,9007199254740994',session_ids:'13,13',receipt_sha256s:'b'.repeat(64)+','+'b'.repeat(64)}),
    suggestedName:'netconsole-v2-switch-optical-history-page.json',
  }))
  expect(wrapper.get('[role="status"]').text()).toContain('已保存')
  wrapper.unmount()
})
it('saves the selected original command with its exact task, session and receipt even when the port value is absent', async () => {
  const selected = { ...page.items[1]!, session_id: '9007199254740996', receipt_sha256: 'e'.repeat(64) }
  mocks.apiRequest.mockReset().mockResolvedValueOnce({ ...page, items: [item, selected] })
  mocks.downloadBackendResource.mockReset().mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
  const wrapper = mount(Panel, { props })
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(mocks.downloadBackendResource).not.toHaveBeenCalled()

  const rawButton = wrapper.get('[aria-label="保存任务 9007199254740994 的原始回显"]')
  await rawButton.trigger('click')
  await flushPromises()
  expect(mocks.downloadBackendResource).toHaveBeenCalledExactlyOnceWith({
    apiPath: '/api/v2/integer/tasks/history/9007199254740994/raw',
    query: { site_id: '901', requested_launch_id: props.launchId, session_id: selected.session_id, receipt_sha256: selected.receipt_sha256 },
    suggestedName: 'NetConsole-V2-Switch-Optical-9007199254740994.raw',
    filters: [{ name: '原始命令响应', extensions: ['raw'] }],
  })
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)

  await rawButton.trigger('click')
  await flushPromises()
  expect(mocks.downloadBackendResource.mock.calls[1]).toEqual(mocks.downloadBackendResource.mock.calls[0])
  expect(wrapper.get('[role="status"]').text()).toBe('交换机端口原始回显已保存。')
  wrapper.unmount()
})

it('ignores an obsolete Raw save result when the exact port changes', async () => {
  mocks.apiRequest.mockReset().mockResolvedValueOnce(page)
  let finish!: (result: { status: string; error?: string }) => void
  mocks.downloadBackendResource.mockReset().mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const wrapper = mount(Panel, { props })
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="switch-optical-history-raw"]').trigger('click')
  expect(wrapper.get('[data-testid="switch-optical-history-export"]').attributes('disabled')).toBeDefined()
  await wrapper.setProps({ interfaceName: 'GE1/0/2' })
  finish({ status: 'failed', error: '旧端口回显保存失败' })
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="switch-optical-history-raw"]').exists()).toBe(false)
  wrapper.unmount()
})

it('rejects wrong scope and hides obsolete in-flight result on changed port',async()=>{
  mocks.apiRequest.mockReset().mockResolvedValueOnce({...page,address_id:'904'})
  const wrapper=mount(Panel,{props})
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('范围或证据不一致')
  let resolve!:(value:unknown)=>void
  mocks.apiRequest.mockReturnValueOnce(new Promise(r=>{resolve=r}))
  await wrapper.get('button').trigger('click')
  await wrapper.setProps({interfaceName:'GE1/0/2'})
  resolve(page);await flushPromises()
  expect(wrapper.find('table').exists()).toBe(false)
  wrapper.unmount()
})

it('default exclusive upper minute includes the just-collected sample',async()=>{
  const now=new Date('2026-12-20T10:10:42.123')
  vi.setSystemTime(now)
  mocks.apiRequest.mockReset().mockResolvedValueOnce({...page,scanned_count:1,items:[{...item,observed_at_ns:String(BigInt(now.getTime())*1000000n)}],next_cursor:null})
  const wrapper=mount(Panel,{props})
  try{
    await wrapper.get('button').trigger('click');await flushPromises()
    const url=new URL(mocks.apiRequest.mock.calls[0]![0],'http://localhost')
    expect(url.searchParams.get('before_ns')).toBe(String(BigInt(new Date('2026-12-20T10:11:00').getTime())*1000000n))
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
  }finally{wrapper.unmount();vi.useRealTimers()}
})
it('refreshes a queried port after a newer Current observation and advances the default window', async () => {
  vi.setSystemTime(new Date('2026-12-20T10:10:42'))
  const empty = { ...page, items: [], scanned_count: 0, next_cursor: null }
  mocks.apiRequest.mockReset().mockResolvedValueOnce(empty).mockResolvedValueOnce({
    ...empty, items: [{ ...item, observed_at_ns: later }], scanned_count: 1,
  })
  const wrapper = mount(Panel, { props: { ...props, observedAtNs: stamp } })
  try {
    expect(mocks.apiRequest).not.toHaveBeenCalled()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(0)

    vi.setSystemTime(new Date('2026-12-20T10:20:42'))
    await wrapper.setProps({ observedAtNs: later })
    await flushPromises()

    const url = new URL(mocks.apiRequest.mock.calls[1]![0], 'http://localhost')
    expect(url.searchParams.get('device_id')).toBe(props.deviceId)
    expect(url.searchParams.get('address_id')).toBe(props.addressId)
    expect(url.searchParams.get('interface')).toBe(props.interfaceName)
    expect(url.searchParams.get('before_ns')).toBe(String(BigInt(new Date('2026-12-20T10:21:00').getTime()) * 1000000n))
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
  } finally { wrapper.unmount(); vi.useRealTimers() }
})

it('reuses an explicit window and does not reload the old query for a different port', async () => {
  const empty = { ...page, items: [], scanned_count: 0, next_cursor: null }
  mocks.apiRequest.mockReset().mockResolvedValue(empty)
  const wrapper = mount(Panel, { props: { ...props, observedAtNs: stamp } })
  await wrapper.findAll('input')[0]!.setValue('2026-12-20T09:00')
  await wrapper.findAll('input')[1]!.setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click')
  await flushPromises()
  await wrapper.setProps({ observedAtNs: later })
  await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledTimes(2)
  expect(mocks.apiRequest.mock.calls[1]![0]).toBe(mocks.apiRequest.mock.calls[0]![0])

  await wrapper.setProps({ addressId: '904', observedAtNs: stamp })
  await flushPromises()
  expect(mocks.apiRequest).toHaveBeenCalledTimes(2)
  expect(wrapper.find('table').exists()).toBe(false)
  wrapper.unmount()
})

it.each([Number.MAX_SAFE_INTEGER+1,'12','9223372036854775808','+12'])('rejects noncanonical wire task identity %s',async(task_id)=>{
  mocks.apiRequest.mockReset().mockResolvedValueOnce({...page,items:[{...item,task_id}]})
  const wrapper=mount(Panel,{props})
  await wrapper.get('[aria-label="收光历史开始"]').setValue('2026-12-20T09:00')
  await wrapper.get('[aria-label="收光历史结束"]').setValue('2026-12-20T11:00')
  await wrapper.get('button').trigger('click');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('观测无效')
  expect(wrapper.find('table').exists()).toBe(false)
  wrapper.unmount()
})
