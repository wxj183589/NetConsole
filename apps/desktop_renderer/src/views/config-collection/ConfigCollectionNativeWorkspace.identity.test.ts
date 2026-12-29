// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { createHash, webcrypto } from 'node:crypto'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'

const m = vi.hoisted(() => ({ api: vi.fn(), collect: vi.fn(), start: vi.fn(), exportFile: vi.fn(), download: vi.fn() }))
const site = '8', launch = 'a'.repeat(32)
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: '8', launchId: 'a'.repeat(32) },
    v2RuntimeCollectionOperations: ['config-snapshot'], v2ConfigBatch: true }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
  resolveApiUrl: (path: string) => 'http://localhost' + path,
  getPlatformAdapter: () => ({ requestV2NativeCollection: m.collect, startV2ConfigBatch: m.start,
    exportV2ConfigSnapshot: m.exportFile, downloadBackendResource: m.download }),
}))
vi.mock('../../api/client', () => ({ apiRequest: m.api }))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue', () => ({ default: { name: 'ConfigDiffViewer', props: ['model'], template: '<div />' } }))
import ConfigCollectionNativeWorkspace from './ConfigCollectionNativeWorkspace.vue'
import { listNativeConfigHistory, readNativeConfigContent } from '../../api/v2ConfigSnapshot'

afterEach(() => { setSiteContextMode('legacy'); clearSiteContext(); vi.clearAllMocks(); vi.unstubAllGlobals() })

it('returns validated page metadata and accepts older responses without has_more', async () => {
  const { wrapper } = open()
  try {
    await flushPromises()
    const target = { siteId: site, launchId: launch, deviceId: '9007199254740993', addressId: '11' }
    m.api.mockResolvedValueOnce({ site_id: site, launch_id: launch, device_id: target.deviceId, address_id: target.addressId, items: [], has_more: true })
    await expect(listNativeConfigHistory(target)).resolves.toEqual({ items: [], has_more: true })
    m.api.mockResolvedValueOnce({ site_id: site, launch_id: launch, device_id: target.deviceId, address_id: target.addressId, items: [] })
    await expect(listNativeConfigHistory(target)).resolves.toEqual({ items: [], has_more: undefined })
    m.api.mockResolvedValueOnce({ site_id: site, launch_id: launch, device_id: target.deviceId, address_id: target.addressId, items: [], has_more: 'false' })
    await expect(listNativeConfigHistory(target)).rejects.toThrow('配置快照索引无效')
  } finally { wrapper.unmount() }
})

it('rejects configuration history rows that are not strictly newest-first on the initial page', async () => {
  const { wrapper } = open()
  try {
    await flushPromises()
    const target = { siteId: site, launchId: launch, deviceId: '9007199254740993', addressId: '11' }
    const binding = { site_id: site, launch_id: launch, device_id: target.deviceId, address_id: target.addressId }
    const row = (task_id: string, observed_at_ns: string) => ({
      task_id, session_id: '31', observed_at_ns, outcome: 'OBSERVED', fact_count: 2,
    })
    m.api.mockResolvedValueOnce({ ...binding, items: [row('22', '2000'), row('21', '1000')], has_more: false })
    await expect(listNativeConfigHistory(target)).resolves.toMatchObject({ items: expect.any(Array) })
    m.api.mockResolvedValueOnce({ ...binding, items: [row('21', '1000'), row('22', '2000')], has_more: false })
    await expect(listNativeConfigHistory(target)).rejects.toThrow('配置历史顺序无效')
    m.api.mockResolvedValueOnce({ ...binding, items: [row('22', '2000'), row('22', '2000')], has_more: false })
    await expect(listNativeConfigHistory(target)).rejects.toThrow('配置历史顺序无效')
  } finally { wrapper.unmount() }
})

it('opens retired devices only in a read-only history mode', async () => {
  const { wrapper, devices, choose } = open()
  try {
    await flushPromises()
    const retired={...devices[0]!,retired:true,name:'Retired switch'}
    m.api.mockImplementation(async(path:string)=>{
      const url=new URL(path,'http://localhost'),query=url.searchParams
      if(url.pathname.endsWith('/catalog/devices'))return {site_id:site,launch_id:launch,items:[retired],next_cursor:null,has_more:false}
      if(url.pathname.endsWith('/catalog/devices/'+retired.device_id))return {site_id:site,launch_id:launch,device:retired,controller_id:null,controller_name:null,
        addresses:{items:[{address_id:'11',role:'PRIMARY',address:'192.0.2.1'}],next_cursor:null,has_more:false},
        ports:{items:[],next_cursor:null,has_more:false},fit_aps:{items:[],next_cursor:null,has_more:false}}
      if(url.pathname.endsWith('/config-snapshot'))return {site_id:site,launch_id:launch,device_id:retired.device_id,address_id:query.get('address_id'),
        items:[{task_id:'31',session_id:'32',observed_at_ns:'1000000000000',outcome:'OBSERVED',fact_count:2}],has_more:false}
      if(url.pathname.endsWith('/config-snapshot/31'))return {site_id:site,launch_id:launch,device_id:retired.device_id,address_id:'11',task_id:'31',
        observed_at_ns:'1000000000000',running:'archived running',saved:'archived saved',comparison:null}
      throw new Error('unexpected '+path)
    })
    await wrapper.get('[data-testid="config-retired-history-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Retired switch')
    await choose(0)
    expect(wrapper.find('[data-testid="config-collect"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="config-batch"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('1 次采集')
    await wrapper.findAll('button').find(button=>button.text()==='查看')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('archived running')
  } finally { wrapper.unmount() }
})

it('replays original RAW_ONLY configuration evidence for a retired address after the IP is reused', async () => {
  const { wrapper, devices, choose } = open()
  try {
    await flushPromises()
    const retired = { ...devices[0]!, retired: true, name: 'Retired switch' }
    const replacement = { ...devices[1]!, name: 'Replacement switch', primary_address: retired.primary_address }
    const scope = { site_id: site, launch_id: launch }
    const empty = { items: [], next_cursor: null, has_more: false }
    const originalAddress = '9007199254740999', replacementAddress = '9007199254741001'
    const row = { task_id: '31', session_id: '32', observed_at_ns: '1000000000000', outcome: 'RAW_ONLY', fact_count: null }
    const receipt = 'c'.repeat(64), transcript = '{"commands":[{"output":"% Unrecognized command"}]}'
    const rawResponse = vi.fn(async (_url: string, _options: RequestInit) => new Response(transcript, { headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': receipt,
      'x-netconsole-raw-payload-sha256': createHash('sha256').update(transcript).digest('hex'),
    } }))
    vi.stubGlobal('crypto', webcrypto)
    vi.stubGlobal('fetch', rawResponse)
    m.download.mockResolvedValue({ status: 'saved' })
    m.api.mockImplementation(async (path: string) => {
      const url = new URL(path, 'http://localhost'), query = url.searchParams
      if (url.pathname.endsWith('/catalog/devices')) return { ...scope, ...empty, items: [retired, replacement] }
      const device = [retired, replacement].find(item => url.pathname.endsWith('/catalog/devices/' + item.device_id))
      if (device) return { ...scope, device, controller_id: null, controller_name: null, ports: empty, fit_aps: empty,
        addresses: { ...empty, items: [{ address_id: device.retired ? originalAddress : replacementAddress,
          role: 'PRIMARY', address: device.primary_address }] },
      }
      const deviceId = query.get('device_id'), addressId = query.get('address_id')
      if (url.pathname.endsWith('/config-snapshot')) return { ...scope, ...empty, device_id: deviceId, address_id: addressId,
        items: deviceId === retired.device_id && addressId === originalAddress ? [row] : [],
      }
      if (url.pathname.endsWith('/tasks/history')) {
        expect(Object.fromEntries(query)).toEqual({ site_id: site, requested_launch_id: launch, limit: '50',
          operation: 'CONFIG_SNAPSHOT', state: 'RAW_ONLY', before_session_id: '33', device_id: retired.device_id,
          address_id: originalAddress, role: 'PRIMARY',
        })
        return { ...scope, next_cursor: null, unknown_time_count: 0, items: [{
          task_id: 31, session_id: 32, operation: 'CONFIG_SNAPSHOT', state: 'RAW_ONLY', outcome: 'RAW_ONLY', fact_count: null,
          source_id: 1, generation_id: 1, device_id: retired.device_id, address_id: originalAddress, role: 'PRIMARY',
          admitted_at_ns: 900000000000, completed_at_ns: 1000000000000, raw_receipt_sha256: receipt,
          quick_ping_fact_evidence: null, first_probe_received_at: null, last_probe_received_at: null,
        }] }
      }
      throw new Error('unexpected ' + path)
    })
    const toggle = wrapper.get('[data-testid="config-retired-history-toggle"]')
    await toggle.trigger('click'); await flushPromises()
    await choose(0)
    expect(wrapper.text()).toContain('1 次采集')
    const buttons = wrapper.findAll('button')
    for (const label of ['查看', '下载 TXT', '设为左侧', '设为右侧']) {
      expect(buttons.find(button => button.text() === label)?.attributes('disabled')).toBeDefined()
    }
    const preview = wrapper.get('[data-testid="config-history-raw-preview"]')
    expect(preview.attributes('disabled')).toBeUndefined()
    await preview.trigger('click')
    await vi.waitFor(() => expect(wrapper.get('[data-testid="config-history-raw-text"]').text()).toBe(transcript))
    const apiPath = '/api/v2/integer/tasks/history/31/raw'
    const query = { site_id: site, requested_launch_id: launch, session_id: '32', receipt_sha256: receipt }
    expect(rawResponse).toHaveBeenCalledExactlyOnceWith('http://localhost' + apiPath + '?' + new URLSearchParams(query), expect.any(Object))
    await wrapper.get('[data-testid="config-history-raw-save"]').trigger('click'); await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith({ apiPath, query, suggestedName: 'NetConsole-V2-CONFIG_SNAPSHOT-31.raw' })
    await toggle.trigger('click'); await flushPromises()
    await choose(1)
    expect(wrapper.text()).toContain('0 次采集')
    expect(wrapper.find('[data-testid="config-history-raw-preview"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="config-history-raw-text"]').exists()).toBe(false)
    expect(m.exportFile).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

function open() {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: site, display_name: '身份隔离 TEST', revision: launch })
  const devices = [1, 2].map(index => ({ device_id: String(9007199254740992n + BigInt(index)),
    name: 'Same name', kind: 'switch', org_id: String(index), retired: false, primary_address: '192.0.2.1', backup_address: null }))
  const scope = { site_id: site, launch_id: launch }
  const empty = { items: [], has_more: false, next_cursor: null }
  const snapshot = (index: number) => ({ ...scope, device_id: devices[index]!.device_id, address_id: String(11 + index),
    task_id: String(21 + index), observed_at_ns: '1000000000000', running: 'running TEST ' + index, saved: 'saved TEST ' + index, comparison: null })
  let delay = false, mismatch = false, historyPages = false, repeatedHistory = false, firstHistoryHasMore = true, signal: AbortSignal | undefined, resolve: ((value: unknown) => void) | undefined
  m.collect.mockReset().mockResolvedValue({ status: 'observed' })
  m.start.mockReset().mockResolvedValue({ status: 'cancelled' })
  m.exportFile.mockReset().mockResolvedValue({ status: 'saved' })
  m.api.mockReset().mockImplementation(async (path: string, options?: { signal: AbortSignal }) => {
    const url = new URL(path, 'http://localhost'), query = url.searchParams
    if (url.pathname.endsWith('/catalog/devices')) return { ...scope, ...empty, items: devices }
    const detail = devices.findIndex(row => url.pathname.endsWith('/catalog/devices/' + row.device_id))
    if (detail >= 0) return { ...scope, device: devices[detail], controller_id: null, controller_name: null,
      addresses: { ...empty, items: [{ address_id: String(11 + detail), role: 'PRIMARY', address: '192.0.2.1' }] }, ports: empty, fit_aps: empty }
    if (url.pathname.endsWith('/config-snapshot/batch')) return { ...scope, batch_id: null, status: 'idle', items: [] }
    const index = devices.findIndex(row => row.device_id === query.get('device_id'))
    if (index < 0) throw new Error('unexpected target ' + path)
    expect(query.get('address_id')).toBe(String(11 + index))
    if (url.pathname.endsWith('/config-snapshot') && historyPages) {
      const before = query.get('before_task_id')
      if (before) {
        expect(before).toBe('101'); expect(query.get('before_observed_at_ns')).toBe('1000000000000')
        return { ...snapshot(index), items: [{ task_id: repeatedHistory ? '101' : '21', session_id: '31',
          observed_at_ns: '1000000000000', outcome: 'OBSERVED', fact_count: 2 }], has_more: false }
      }
      return { ...snapshot(index), items: Array.from({ length: 100 }, (_, row) => ({ task_id: String(200 - row),
        session_id: String(400 - row), observed_at_ns: '1000000000000', outcome: 'OBSERVED', fact_count: 2 })), has_more: firstHistoryHasMore }
    }
    if (url.pathname.endsWith('/config-snapshot')) return { ...snapshot(index), items: [{
      task_id: String(21 + index), session_id: String(31 + index), observed_at_ns: '1000000000000', outcome: 'OBSERVED', fact_count: 2 }] }
    if (url.pathname.endsWith('/config-snapshot/' + (21 + index))) {
      if (delay) { signal = options?.signal; return new Promise(done => { resolve = done }) }
      return snapshot(mismatch ? 1 - index : index)
    }
    throw new Error('unexpected ' + path)
  })
  const wrapper = mount(ConfigCollectionNativeWorkspace, { global: { directives: { loading: () => undefined }, stubs: {
    NcDataTable: { props: ['data'], emits: ['row-click'], template: '<div><div v-for="row in data" :key="row.device_id || row.task_id"><button v-if="row.device_id" :data-device="row.device_id" @click="$emit(\'row-click\', row)">{{row.name}}</button><slot v-else name="cell-actions" :row="row" /></div></div>' },
    ElButton: { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>' },
    ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>' },
    ElOption: { props: ['label', 'value'], template: '<option :value="value">{{label}}</option>' },
    ElInput: true, ElAlert: { props: ['title'], template: '<p>{{title}}</p>' }, RouterLink: true,
  } } })
  const click = (text: string) => wrapper.findAll('button').find(button => button.text() === text)!.trigger('click')
  const choose = async (index: number) => { await wrapper.get('[data-device="' + devices[index]!.device_id + '"]').trigger('click'); await flushPromises() }
  return { wrapper, devices, click, choose,
    setDelay: () => { delay = true },
    setMismatch: () => { mismatch = true },
    setHistoryPages: (repeat = false, hasMore = true) => { historyPages = true; repeatedHistory = repeat; firstHistoryHasMore = hasMore },
    finishOld: () => { delay = false; resolve!(snapshot(0)) },
    signal: () => signal,
  }
}

async function openPagedRetiredAddresses() {
  const workspace = open()
  const { wrapper, devices, choose } = workspace
  await flushPromises()
  const retired = devices.map(device => ({ ...device, retired: true }))
  const scope = { site_id: site, launch_id: launch }
  const empty = { items: [], next_cursor: null, has_more: false }
  const laterAddress = '9007199254741234'
  const firstAddresses = Array.from({ length: 100 }, (_, index) => ({
    address_id: index + 11, role: index === 0 ? 'PRIMARY' : 'BACKUP', address: '192.0.2.' + (index + 1),
  }))
  const nextPage = { ...empty, items: [{ address_id: laterAddress, role: 'BACKUP', address: '192.0.2.200' }] }
  const requestPage = vi.fn(async (_signal: AbortSignal | undefined) => nextPage)
  m.api.mockImplementation(async (path: string, options?: { signal?: AbortSignal }) => {
    const url = new URL(path, 'http://localhost'), query = url.searchParams
    if (url.pathname.endsWith('/catalog/devices')) return { ...scope, ...empty, items: retired }
    if (url.pathname.endsWith('/config-snapshot/batch')) return { ...scope, batch_id: null, status: 'idle', items: [] }
    const index = retired.findIndex(device => url.pathname.endsWith('/catalog/devices/' + device.device_id))
    if (index >= 0) {
      const cursor = query.get('after_address_id')
      if (cursor) expect(cursor).toBe('110')
      const addresses = cursor ? await requestPage(options?.signal)
        : index === 0 ? { items: firstAddresses, has_more: true, next_cursor: 110 }
          : { ...empty, items: [{ address_id: 333, role: 'PRIMARY', address: '192.0.2.1' }] }
      return { ...scope, device: retired[index], addresses, ports: empty, fit_aps: empty }
    }
    const binding = { ...scope, device_id: query.get('device_id'), address_id: query.get('address_id') }
    if (url.pathname.endsWith('/config-snapshot')) return { ...binding, has_more: false, items: binding.address_id === laterAddress ? [
      { task_id: '77', session_id: '88', observed_at_ns: '1000000000000', outcome: 'OBSERVED', fact_count: 2 },
    ] : [] }
    if (url.pathname.endsWith('/config-snapshot/77')) return { ...binding, task_id: '77', observed_at_ns: '1000000000000',
      running: 'archived later address', saved: 'saved later address', comparison: null }
    throw new Error('unexpected ' + path)
  })
  await wrapper.get('[data-testid="config-retired-history-toggle"]').trigger('click')
  await flushPromises()
  await choose(0)
  return { ...workspace, requestPage, nextPage, laterAddress }
}

it('replays and exports configuration from an exact retired address on a later page', async () => {
  const { wrapper, devices, click, laterAddress } = await openPagedRetiredAddresses()
  try {
    await wrapper.get('[data-testid="config-address-more"]').trigger('click'); await flushPromises()
    const address = wrapper.get('[data-testid="config-address"]')
    expect(address.element).toHaveProperty('value', '11')
    expect(address.findAll('option')).toHaveLength(101)
    expect(wrapper.find('[data-testid="config-address-more"]').exists()).toBe(false)
    await address.setValue(laterAddress); await flushPromises()
    await click('查看'); await flushPromises()
    expect(wrapper.get('[data-testid="config-result-source"]').text()).toContain('地址 ID ' + laterAddress + ' · Task 77')
    expect(wrapper.text()).toContain('archived later address')
    expect(wrapper.find('[data-testid="config-collect"]').exists()).toBe(false)
    await click('导出 TXT'); await flushPromises()
    expect(m.exportFile).toHaveBeenLastCalledWith({ kind: 'snapshot', format: 'txt', snapshot: {
      deviceId: devices[0]!.device_id, addressId: laterAddress, taskId: '77', configType: 'running',
    } })
  } finally { wrapper.unmount() }
})

it('discards a late address page after switching to another retired device with the same name and IP', async () => {
  const { wrapper, choose, requestPage, nextPage, laterAddress } = await openPagedRetiredAddresses()
  try {
    let complete!: (value: typeof nextPage) => void
    requestPage.mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
    await wrapper.get('[data-testid="config-address-more"]').trigger('click')
    const signal = requestPage.mock.calls[0]![0]
    await choose(1)
    expect(signal?.aborted).toBe(true)
    complete(nextPage); await flushPromises()
    expect(wrapper.get('[data-testid="config-address"]').element).toHaveProperty('value', '333')
    expect(wrapper.find('option[value="' + laterAddress + '"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="config-address-more"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('keeps the verified selection and cursor when an address page fails or repeats an old ID', async () => {
  const { wrapper, requestPage } = await openPagedRetiredAddresses()
  try {
    requestPage.mockRejectedValueOnce(new Error('catalog unavailable')).mockResolvedValueOnce({
      has_more: false, next_cursor: null, items: [{ address_id: '110', role: 'BACKUP', address: '192.0.2.100' }],
    })
    const more = wrapper.get('[data-testid="config-address-more"]')
    const address = wrapper.get('[data-testid="config-address"]')
    for (const _ of [0, 1]) {
      await more.trigger('click'); await flushPromises()
      expect(wrapper.text()).toContain('加载更多管理地址失败')
      expect(address.element).toHaveProperty('value', '11')
      expect(address.findAll('option')).toHaveLength(100)
    }
    await more.trigger('click'); await flushPromises()
    expect(address.findAll('option')).toHaveLength(101)
    expect(wrapper.text()).not.toContain('加载更多管理地址失败')
  } finally { wrapper.unmount() }
})

it('loads and opens a snapshot older than the first 100 on its exact target', async () => {
  const { wrapper, choose, setHistoryPages } = open()
  try {
    await flushPromises(); setHistoryPages(); await choose(0)
    expect(wrapper.text()).toContain('100 次采集')
    await wrapper.get('[data-testid="config-history-more"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('101 次采集')
    expect(wrapper.find('[data-testid="config-history-more"]').exists()).toBe(false)
    await wrapper.findAll('button').filter(button => button.text() === '查看').at(-1)!.trigger('click'); await flushPromises()
    expect(wrapper.get('[data-testid="config-result-source"]').text()).toContain('Task 21')
    expect(wrapper.text()).toContain('running TEST 0')
  } finally { wrapper.unmount() }
})

it('rejects a repeated history cursor without appending duplicate rows', async () => {
  const { wrapper, choose, setHistoryPages } = open()
  try {
    await flushPromises(); setHistoryPages(true); await choose(0)
    await wrapper.get('[data-testid="config-history-more"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('配置快照历史读取失败')
    expect(wrapper.text()).toContain('100 次采集')
    expect(wrapper.text()).not.toContain('101 次采集')
  } finally { wrapper.unmount() }
})

it('does not offer another history page when the complete history contains exactly 100 rows', async () => {
  const { wrapper, choose, setHistoryPages } = open()
  try {
    await flushPromises(); setHistoryPages(false, false); await choose(0)
    expect(wrapper.text()).toContain('100 次采集')
    expect(wrapper.find('[data-testid="config-history-more"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('keeps collection, batch targets, displayed history and export on precise IDs for same-name same-IP devices', async () => {
  const { wrapper, devices, click, choose } = open()
  try {
    await flushPromises()
    for (const index of [0, 1]) {
      await choose(index)
      await click('将当前设备地址加入批次')
      await wrapper.get('[data-testid="config-collect"]').trigger('click'); await flushPromises()
      expect(m.collect).toHaveBeenLastCalledWith({ operation: 'config-snapshot', deviceId: devices[index]!.device_id, addressId: String(11 + index) })
      await click('查看'); await flushPromises()
      expect(wrapper.get('[data-testid="config-result-source"]').text()).toBe('设备 ID ' + devices[index]!.device_id + ' · 地址 ID ' + (11 + index) + ' · Task ' + (21 + index))
      expect(wrapper.text()).toContain('running TEST ' + index)
      expect(wrapper.text()).not.toContain('running TEST ' + (1 - index))
      await click('导出 TXT'); await flushPromises()
      expect(m.exportFile).toHaveBeenLastCalledWith({ kind: 'snapshot', format: 'txt', snapshot: {
        deviceId: devices[index]!.device_id, addressId: String(11 + index), taskId: String(21 + index), configType: 'running' } })
    }
    await click('批量只读采集（2）'); await flushPromises()
    expect(m.start).toHaveBeenCalledExactlyOnceWith(devices.map((row, index) => ({ device_id: row.device_id,
      address_id: String(11 + index), role: 'PRIMARY', address: '192.0.2.1' })))
  } finally { wrapper.unmount() }
})

it('discards a late snapshot after switching between same-name devices and back', async () => {
  const { wrapper, click, choose, setDelay, finishOld, signal } = open()
  try {
    await flushPromises(); await choose(0)
    setDelay(); await click('查看'); await flushPromises()
    await choose(1); await choose(0)
    expect(signal()?.aborted).toBe(true)
    finishOld(); await flushPromises()
    expect(wrapper.find('[data-testid="config-result-source"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('running TEST 0')
    await click('查看'); await flushPromises()
    expect(wrapper.text()).toContain('running TEST 0')
  } finally { wrapper.unmount() }
})

it('rejects another same-name same-IP device returned in a snapshot response', async () => {
  const { wrapper, click, choose, setMismatch } = open()
  try {
    await flushPromises(); await choose(0); setMismatch()
    await click('查看'); await flushPromises()
    expect(wrapper.text()).toContain('快照完整性未确认，正文未显示')
    expect(wrapper.find('[data-testid="config-result-source"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('running TEST')
    expect(m.exportFile).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('discards a pending snapshot when its configuration type changes away and back', async () => {
  const { wrapper, click, choose, setDelay, finishOld, signal } = open()
  try {
    await flushPromises(); await choose(0)
    await click('设为左侧')
    setDelay(); await click('查看'); await flushPromises()
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('running')
    expect(signal()?.aborted).toBe(true)
    finishOld(); await flushPromises()
    expect(wrapper.find('[data-testid="config-result-source"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('running TEST 0')
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('运行配置')
    expect(wrapper.text()).toContain('1 次采集')
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    await click('查看'); await flushPromises()
    expect(wrapper.text()).toContain('saved TEST 0')
    expect(wrapper.text()).not.toContain('running TEST 0')
    await click('导出 TXT'); await flushPromises()
    expect(m.exportFile).toHaveBeenLastCalledWith({ kind: 'snapshot', format: 'txt', snapshot: {
      deviceId: '9007199254740993', addressId: '11', taskId: '21', configType: 'saved' } })
  } finally { wrapper.unmount() }
})

it('clears displayed content on configuration type changes without clearing history or manual comparison choices', async () => {
  const { wrapper, click, choose } = open()
  try {
    await flushPromises(); await choose(0)
    await click('设为左侧'); await click('查看'); await flushPromises()
    expect(wrapper.text()).toContain('running TEST 0')
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    expect(wrapper.find('[data-testid="config-result-source"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('running TEST 0')
    expect(wrapper.text()).toContain('1 次采集')
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('运行配置')
    await click('设为右侧')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('保存配置')
    await click('查看'); await flushPromises()
    expect(wrapper.text()).toContain('saved TEST 0')
  } finally { wrapper.unmount() }
})

it.each(['truncated', 'wrong-text', 'wrong-summary', 'false-equal'])('rejects %s native comparison details instead of reporting an incomplete replay as verified', async failure => {
  const { wrapper, click, choose } = open()
  const original = m.api.getMockImplementation()!
  m.api.mockImplementation((path: string, options?: { signal: AbortSignal }) => {
    const query = new URL(path, 'http://localhost').searchParams
    if (!path.includes('/config-snapshot/compare?')) return original(path, options)
    const lines = Array.from({ length: 1200 }, (_, index) => 'interface TEST-' + index)
    const right = [...lines.slice(0, -1), 'DIFFERENT TAIL']
    const rows = lines.map((text, index) => ({ left_line: index + 1, right_line: index + 1,
      left_text: text, right_text: right[index], status: index === 1199 ? '~' : '=' }))
    if (failure === 'wrong-text') rows[0]!.left_text = 'unrelated body'
    if (failure === 'false-equal') rows.at(-1)!.status = '='
    return { site_id: site, launch_id: launch,
      left: { device_id: query.get('device_id'), address_id: query.get('address_id'), task_id: query.get('task_id'),
        config_type: query.get('config_type'), observed_at_ns: '1000000000000', content: lines.join('\n') },
      right: { device_id: query.get('right_device_id'), address_id: query.get('right_address_id'), task_id: query.get('right_task_id'),
        config_type: query.get('right_config_type'), observed_at_ns: '1000000000000', content: right.join('\n') },
      comparison: { rows: failure === 'truncated' ? rows.slice(0, 1000) : rows,
        summary: { added: 0, removed: 0, modified: failure === 'wrong-text' ? 1 : 0 } } }
  })
  try {
    await flushPromises(); await choose(0); await click('设为左侧')
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    await click('设为右侧'); await click('比较左右快照'); await flushPromises()
    expect(wrapper.text()).toContain('两个快照的范围或完整性未确认，未显示差异')
    expect(wrapper.findComponent({ name: 'ConfigDiffViewer' }).exists()).toBe(false)
    expect(wrapper.findAll('button').some(button => button.text() === '导出 JSON')).toBe(false)
  } finally { wrapper.unmount() }
})

it.each(['truncated', 'wrong-line', 'missing-body'])('rejects %s snapshot replay before showing its saved/running difference', async failure => {
  const { wrapper, click, choose } = open()
  const original = m.api.getMockImplementation()!
  m.api.mockImplementation((path: string, options?: { signal: AbortSignal }) => {
    if (!path.includes('/config-snapshot/21?')) return original(path, options)
    const value = { site_id: site, launch_id: launch, device_id: '9007199254740993', address_id: '11',
      task_id: '21', observed_at_ns: '1000000000000', saved: 'first\nold tail', running: 'first\nnew tail',
      comparison: { rows: [{ left_line: 1, right_line: 1, left_text: 'first', right_text: 'first', status: '=' },
        { left_line: failure === 'wrong-line' ? 3 : 2, right_line: 2, left_text: 'old tail', right_text: 'new tail', status: '~' }],
        summary: { added: 0, removed: 0, modified: 1 } } }
    if (failure === 'truncated') { value.comparison.rows.pop(); value.comparison.summary.modified = 0 }
    if (failure === 'missing-body') return { ...value, saved: undefined }
    return value
  })
  try {
    await flushPromises(); await choose(0); await click('查看'); await flushPromises()
    expect(wrapper.text()).toContain('快照完整性未确认，正文未显示')
    expect(wrapper.find('[data-testid="config-result-source"]').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'ConfigDiffViewer' }).exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('retains complete backend replacement blocks, added/removed lines and line endings', async () => {
  const target = { siteId: site, launchId: launch, deviceId: '10', addressId: '11' }
  const value = { site_id: site, launch_id: launch, device_id: '10', address_id: '11', task_id: '21',
    observed_at_ns: '1000000000000', saved: 'old A\r\nold B\r\nstable\r\n', running: 'new A\r\nstable\r\nextra\r\n',
    comparison: { rows: [
      { left_line: 1, right_line: 1, left_text: 'old A', right_text: 'new A', status: '~' },
      { left_line: 2, right_line: null, left_text: 'old B', right_text: '', status: '-' },
      { left_line: 3, right_line: 2, left_text: 'stable', right_text: 'stable', status: '=' },
      { left_line: null, right_line: 3, left_text: '', right_text: 'extra', status: '+' },
    ], summary: { added: 1, removed: 1, modified: 1 } } }
  m.api.mockResolvedValueOnce(value)
  await expect(readNativeConfigContent(target, '21')).resolves.toEqual(value)
})

it('retains verified large snapshot bodies when the backend declines to calculate a diff', async () => {
  const target = { siteId: site, launchId: launch, deviceId: '10', addressId: '11' }
  const value = { site_id: site, launch_id: launch, device_id: '10', address_id: '11', task_id: '21',
    observed_at_ns: '1000000000000', saved: 'saved\n'.repeat(4000), running: 'running\n'.repeat(4000), comparison: null }
  m.api.mockResolvedValueOnce(value)
  await expect(readNativeConfigContent(target, '21')).resolves.toEqual(value)
})

it('distinguishes explicitly empty complete documents from missing snapshot bodies', async () => {
  const target = { siteId: site, launchId: launch, deviceId: '10', addressId: '11' }
  const value = { site_id: site, launch_id: launch, device_id: '10', address_id: '11', task_id: '21',
    observed_at_ns: '1000000000000', saved: '', running: '',
    comparison: { rows: [], summary: { added: 0, removed: 0, modified: 0 } } }
  m.api.mockResolvedValueOnce(value)
  await expect(readNativeConfigContent(target, '21')).resolves.toEqual(value)
})

it.each(['detail', 'history'])('ignores a late %s response from the previous same-name device', async delayed => {
  const { wrapper, devices, click, choose } = open()
  const original = m.api.getMockImplementation()!
  let finish!: () => void
  let pendingSignal: AbortSignal | undefined
  let held = false
  m.api.mockImplementation((path: string, options?: { signal: AbortSignal }) => {
    const url = new URL(path, 'http://localhost')
    const previous = delayed === 'detail'
      ? url.pathname.endsWith('/catalog/devices/' + devices[0]!.device_id)
      : url.pathname.endsWith('/config-snapshot') && url.searchParams.get('device_id') === devices[0]!.device_id
    if (previous && !held) {
      held = true; pendingSignal = options?.signal
      return new Promise(resolve => { finish = () => { void Promise.resolve(original(path, options)).then(resolve) } })
    }
    return original(path, options)
  })
  try {
    await flushPromises(); await choose(0); await choose(1)
    expect(pendingSignal?.aborted).toBe(true)
    finish(); await flushPromises()
    expect(wrapper.get('[data-testid="config-address"]').element).toHaveProperty('value', '12')
    await click('查看'); await flushPromises()
    expect(wrapper.get('[data-testid="config-result-source"]').text()).toBe('设备 ID ' + devices[1]!.device_id + ' · 地址 ID 12 · Task 22')
    expect(wrapper.text()).toContain('running TEST 1')
    expect(wrapper.text()).not.toContain('running TEST 0')
  } finally { wrapper.unmount() }
})
