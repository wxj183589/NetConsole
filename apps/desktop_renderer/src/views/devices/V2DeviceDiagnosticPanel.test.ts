// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import V2DeviceDiagnosticPanel from './V2DeviceDiagnosticPanel.vue'
import type { InventoryDetail } from '../../api/v2DeviceInventory'
import type { PersistedTaskRow } from '../../api/v2PersistentTaskHistory'
import { getDeviceSoftwareVersionCurrent, getDeviceSoftwareVersionHistory } from '../../api/v2DeviceSoftwareVersion'

const m = vi.hoisted(() => ({
  canCollect: vi.fn(), collect: vi.fn(), batch: vi.fn(), readHistory: vi.fn(), replayRaw: vi.fn(), saveRaw: vi.fn(),
  scope: { siteId: '8', launchId: 'a'.repeat(32) },
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: m.scope }),
  downloadBackendResource: m.saveRaw,
}))
vi.mock('../../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../../api/client')>(), apiRequest: m.readHistory }))
vi.mock('../../api/v2CollectionHistory', () => ({ getV2PersistedTaskRawEvidence: m.replayRaw }))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: m.canCollect, requestV2NativeCollection: m.collect, requestV2DeviceDiagnosticBatch: m.batch,
}))
vi.mock('../../api/v2DeviceSoftwareVersion', () => ({ getDeviceSoftwareVersionCurrent: vi.fn(), getDeviceSoftwareVersionHistory: vi.fn() }))
const launch = 'a'.repeat(32)
const deviceId = '9007199254740993'
const receipt = 'c'.repeat(64)
const rawOnly = {
  task_id: '9007199254740994', session_id: '9007199254740995', operation: 'DEVICE_DIAGNOSTIC', state: 'RAW_ONLY',
  source_id: 11, generation_id: 12, device_id: deviceId, address_id: 42, role: 'BACKUP',
  device_name: 'Switch', current_address: '192.0.2.42', admitted_at_ns: '1735689600000000000',
  completed_at_ns: '1735689601000000000', outcome: 'RAW_ONLY', fact_count: null,
  raw_receipt_sha256: receipt, first_probe_received_at: null, last_probe_received_at: null, quick_ping_fact_evidence: null,
} satisfies PersistedTaskRow
function page(items: PersistedTaskRow[] = [], nextCursor: number | null = null) {
  return { site_id: m.scope.siteId, launch_id: m.scope.launchId, items, next_cursor: nextCursor, unknown_time_count: 0 }
}
const historySection = '[data-testid=device-diagnostic-task-history]'
const detail = {
  site_id: 8, launch_id: launch, device: { device_id: deviceId, kind: 'switch', name: 'Switch', retired: false, org_id: null },
  controller_id: null, controller_name: null,
  addresses: { items: [{ address_id: 41, role: 'PRIMARY', address: '192.0.2.41' },
    { address_id: 42, role: 'BACKUP', address: '192.0.2.42' }], has_more: false, next_cursor: null },
  ports: { items: [], has_more: false, next_cursor: null },
  fit_aps: { items: [], has_more: false, next_cursor: null },
} satisfies InventoryDetail
const wrappers: ReturnType<typeof mount>[] = []
function open(selectedDetail: InventoryDetail = detail) {
  const wrapper = mount(V2DeviceDiagnosticPanel, { props: { siteId: '8', launchId: launch, detail: selectedDetail }, global: { stubs: {
    'el-button': { props: ['disabled', 'loading'], emits: ['click'],
      template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
  } } })
  wrappers.push(wrapper)
  return wrapper
}
async function click(wrapper: ReturnType<typeof open>, label: string) {
  const button = wrapper.findAll('button').find(row => row.text() === label)
  expect(button, label).toBeDefined()
  await button!.trigger('click')
  await flushPromises()
}
beforeEach(() => {
  vi.resetAllMocks()
  m.scope.siteId = '8'
  m.scope.launchId = launch
  m.canCollect.mockReturnValue(true)
  m.readHistory.mockImplementation(async () => page())
  m.collect.mockResolvedValue({ status: 'raw_only', task_id: '61', session_id: '62', raw_receipt_sha256: 'b'.repeat(64) })
  m.batch.mockResolvedValue({ status: 'completed', items: [
    { device_id: deviceId, address_id: '42', status: 'raw_only', task_id: '73', session_id: '74', raw_receipt_sha256: 'd'.repeat(64) },
  ] })
  vi.mocked(getDeviceSoftwareVersionCurrent).mockResolvedValue({
    site_id: '8', launch_id: launch, device_id: deviceId, address_id: '42', status: 'observed',
    source_id: '11', generation_id: '12', role: 'BACKUP', observed_at_ns: '1735689600000000000',
    evidence: 'e'.repeat(64), software_version: 'Comware 7.1.070', software_major: '7', software_release: '7.1.070',
  })
  vi.mocked(getDeviceSoftwareVersionHistory).mockResolvedValue({
    site_id: '8', launch_id: launch, device_id: deviceId, address_id: '42', items: [], next_cursor: null,
  })
})
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()) })

describe('V2 device diagnostic entry', () => {
  it('keeps retired-device Tasks, Raw and software-version History separate from a replacement at the same IP', async () => {
    const retired = { ...detail, device: { ...detail.device, retired: true } }
    m.readHistory.mockImplementation(async (url: string) => {
      const query = new URLSearchParams(url.split('?')[1])
      return page(query.get('device_id') === deviceId && query.get('address_id') === '42'
        && query.get('role') === 'BACKUP' ? [rawOnly] : [])
    })
    m.replayRaw.mockResolvedValueOnce(new TextEncoder().encode('stored diagnostic output'))
    const wrapper = open(retired)
    await click(wrapper, '备 · 192.0.2.42')
    expect(wrapper.find('[data-testid=device-diagnostic-collect]').exists()).toBe(false)
    expect(wrapper.find('[data-testid=device-diagnostic-batch-collect]').exists()).toBe(false)
    expect(getDeviceSoftwareVersionCurrent).not.toHaveBeenCalled()
    expect(getDeviceSoftwareVersionHistory).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.anything())
    await wrapper.get('[data-testid=device-diagnostic-raw-replay-' + rawOnly.task_id + ']').trigger('click')
    await flushPromises()
    expect(m.replayRaw).toHaveBeenCalledExactlyOnceWith({ siteId: '8', launchId: launch }, rawOnly.task_id,
      rawOnly.session_id, receipt, expect.any(AbortSignal))

    const replacementId = '9007199254740996'
    await wrapper.setProps({ detail: { ...detail, device: { ...detail.device, device_id: replacementId },
      addresses: { ...detail.addresses, items: [{ ...detail.addresses.items[1]!, address_id: 43 }] } } })
    await click(wrapper, '备 · 192.0.2.42')
    expect(wrapper.get(historySection).text()).not.toContain(rawOnly.task_id)
    expect(getDeviceSoftwareVersionHistory).toHaveBeenLastCalledWith('8', launch, replacementId, '43', expect.anything())
    await click(wrapper, '采集诊断信息')
    expect(m.collect).toHaveBeenCalledExactlyOnceWith({ operation: 'device-diagnostic', deviceId: replacementId, addressId: '43' })
  })

  it('aborts in-flight software-version Current when a selected device retires', async () => {
    type Version = Awaited<ReturnType<typeof getDeviceSoftwareVersionCurrent>>
    let finish!: (value: Version) => void
    vi.mocked(getDeviceSoftwareVersionCurrent).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const signal = vi.mocked(getDeviceSoftwareVersionCurrent).mock.calls[0]![4]
    await wrapper.setProps({ detail: { ...detail, device: { ...detail.device, retired: true } } })
    expect(signal?.aborted).toBe(true)
    finish({ site_id: '8', launch_id: launch, device_id: deviceId, address_id: '42', status: 'observed',
      source_id: '11', generation_id: '12', role: 'BACKUP', observed_at_ns: '1735689600000000000',
      evidence: 'e'.repeat(64), software_version: 'Late Current', software_major: null, software_release: null })
    await flushPromises()
    expect(wrapper.text()).not.toContain('Late Current')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledTimes(1)
    expect(wrapper.get(historySection).text()).toContain('备用 192.0.2.42')
  })

  it('uses the exact selected management address and exposes Task History Raw saving', async () => {
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.any(AbortSignal))
    expect(getDeviceSoftwareVersionHistory).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.anything())
    expect(wrapper.find('[data-testid="device-software-version-history"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Comware 7.1.070')
    expect(m.canCollect).toHaveBeenLastCalledWith('device-diagnostic', deviceId, '42')
    await click(wrapper, '采集诊断信息')
    expect(m.collect).toHaveBeenCalledExactlyOnceWith({ operation: 'device-diagnostic', deviceId, addressId: '42' })
    expect(wrapper.text()).toContain('诊断输出已写入 V2 Raw')
    expect(wrapper.get(historySection).text()).toContain('备用 192.0.2.42')
    expect(m.readHistory).toHaveBeenCalledTimes(2)
  })

  it('replays and saves existing Raw-only evidence with an exact persisted task identity before collecting', async () => {
    m.canCollect.mockReturnValue(false)
    m.readHistory.mockResolvedValueOnce(page([rawOnly]))
    m.replayRaw.mockResolvedValueOnce(new TextEncoder().encode('stored diagnostic output'))
    m.saveRaw.mockResolvedValueOnce({ status: 'saved' })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    expect(m.collect).not.toHaveBeenCalled()
    expect(m.readHistory).toHaveBeenCalledExactlyOnceWith(
      '/api/v2/integer/tasks/history?site_id=8&requested_launch_id=' + launch +
        '&limit=50&operation=DEVICE_DIAGNOSTIC&device_id=' + deviceId + '&address_id=42&role=BACKUP',
      { signal: expect.any(AbortSignal), coalesce: false },
    )
    expect(wrapper.get(historySection).text()).toContain('仅原始数据')
    await wrapper.get('[data-testid=device-diagnostic-raw-replay-' + rawOnly.task_id + ']').trigger('click')
    await flushPromises()
    expect(m.replayRaw).toHaveBeenCalledExactlyOnceWith({ siteId: '8', launchId: launch }, rawOnly.task_id,
      rawOnly.session_id, receipt, expect.any(AbortSignal))
    expect(wrapper.get('[data-testid=device-diagnostic-raw-preview]').text()).toBe('stored diagnostic output')
    await wrapper.get('[data-testid=device-diagnostic-raw-save-' + rawOnly.task_id + ']').trigger('click')
    await flushPromises()
    expect(m.saveRaw).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/' + rawOnly.task_id + '/raw',
      query: { site_id: '8', requested_launch_id: launch, session_id: rawOnly.session_id, receipt_sha256: receipt },
    }))
    expect(wrapper.text()).toContain('Raw 已校验并保存')
  })

  it('keeps the verified Raw preview when replaying the same task fails', async () => {
    m.canCollect.mockReturnValue(false)
    m.readHistory.mockResolvedValueOnce(page([rawOnly]))
    m.replayRaw.mockResolvedValueOnce(new TextEncoder().encode('verified diagnostic output'))
      .mockRejectedValueOnce(new Error('temporary Raw failure'))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const history = wrapper.get(historySection)
    const replay = '[data-testid=device-diagnostic-raw-replay-' + rawOnly.task_id + ']'
    await history.get(replay).trigger('click')
    await flushPromises()
    expect(history.get('[data-testid=device-diagnostic-raw-preview]').text()).toBe('verified diagnostic output')

    await history.get(replay).trigger('click')
    await flushPromises()
    expect(history.get('[data-testid=device-diagnostic-raw-preview]').text()).toBe('verified diagnostic output')
    expect(history.text()).toContain('temporary Raw failure')
  })

  it('does not offer replay or save without a verified receipt', async () => {
    m.readHistory.mockResolvedValueOnce(page([{ ...rawOnly, raw_receipt_sha256: null }]))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const history = wrapper.get(historySection)
    expect(history.text()).toContain('无已核验收据')
    expect(history.find('[data-testid^=device-diagnostic-raw-replay-]').exists()).toBe(false)
    expect(history.find('[data-testid^=device-diagnostic-raw-save-]').exists()).toBe(false)
    expect(m.saveRaw).not.toHaveBeenCalled()
  })

  it('offers the next cursor after an empty filtered page', async () => {
    m.readHistory.mockResolvedValueOnce(page([], 100)).mockResolvedValueOnce(page([{ ...rawOnly, session_id: 99 }]))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    await wrapper.get('[data-testid=device-diagnostic-history-next]').trigger('click')
    await flushPromises()
    expect(m.readHistory).toHaveBeenLastCalledWith(expect.stringContaining('before_session_id=100'), expect.anything())
    expect(wrapper.get(historySection).text()).toContain(rawOnly.task_id)
  })

  it('clears diagnostic rows, cursor and Raw on refresh outside the active launch', async () => {
    m.readHistory.mockResolvedValueOnce(page([rawOnly], 100))
    m.replayRaw.mockResolvedValueOnce(new TextEncoder().encode('previous launch output'))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const history = wrapper.get(historySection)
    await history.get('[data-testid=device-diagnostic-raw-replay-' + rawOnly.task_id + ']').trigger('click')
    await flushPromises()
    expect(history.text()).toContain('previous launch output')
    expect(history.find('[data-testid=device-diagnostic-history-next]').exists()).toBe(true)

    m.scope.launchId = 'b'.repeat(32)
    await history.get('header button').trigger('click')
    await flushPromises()
    expect(history.text()).not.toContain(rawOnly.task_id)
    expect(history.text()).not.toContain('previous launch output')
    expect(history.find('[data-testid=device-diagnostic-history-next]').exists()).toBe(false)
    expect(m.readHistory).toHaveBeenCalledTimes(1)
  })

  it('keeps verified diagnostic History after a same-address refresh fails', async () => {
    m.readHistory.mockResolvedValueOnce(page([rawOnly])).mockRejectedValueOnce(new Error('temporary history failure'))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const history = wrapper.get(historySection)
    expect(history.text()).toContain(rawOnly.task_id)

    await history.get('header button').trigger('click')
    await flushPromises()

    expect(wrapper.get(historySection).text()).toContain(rawOnly.task_id)
    expect(wrapper.get(historySection).text()).toContain('temporary history failure')
  })

  it.each(['address', 'site', 'launch'] as const)('rejects a stale persisted History response after %s changes', async change => {
    let finish!: (value: ReturnType<typeof page>) => void
    const firstPage = page([rawOnly])
    m.readHistory.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const signal = m.readHistory.mock.calls[0]![1].signal as AbortSignal
    if (change === 'address') await click(wrapper, '主 · 192.0.2.41')
    else {
      m.scope.siteId = change === 'site' ? '9' : '8'
      m.scope.launchId = change === 'launch' ? 'b'.repeat(32) : launch
      await wrapper.setProps({ siteId: m.scope.siteId, launchId: m.scope.launchId,
        detail: { ...detail, site_id: Number(m.scope.siteId), launch_id: m.scope.launchId } })
      await click(wrapper, '备 · 192.0.2.42')
    }
    expect(signal.aborted).toBe(true)
    finish(firstPage)
    await flushPromises()
    expect(wrapper.get(historySection).text()).not.toContain(rawOnly.task_id)
    expect(wrapper.get(historySection).text()).toContain('暂无已持久化的诊断任务')
  })

  it('clears the selected Raw replay when the management address changes', async () => {
    let finish!: (value: Uint8Array) => void
    m.readHistory.mockResolvedValueOnce(page([rawOnly]))
    m.replayRaw.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    await wrapper.get('[data-testid=device-diagnostic-raw-replay-' + rawOnly.task_id + ']').trigger('click')
    const signal = m.replayRaw.mock.calls[0]![4] as AbortSignal
    await click(wrapper, '主 · 192.0.2.41')
    expect(signal.aborted).toBe(true)
    finish(new TextEncoder().encode('old address output'))
    await flushPromises()
    expect(wrapper.find('[data-testid=device-diagnostic-raw-preview]').exists()).toBe(false)
  })

  it('reports an uncollected version without borrowing another address current', async () => {
    vi.mocked(getDeviceSoftwareVersionCurrent).mockResolvedValue({
      site_id: '8', launch_id: launch, device_id: deviceId, address_id: '41', status: 'absent',
      observed_at_ns: null, evidence: null, software_version: null, software_major: null, software_release: null,
    })
    const wrapper = open()
    await click(wrapper, '主 · 192.0.2.41')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '41', expect.any(AbortSignal))
    expect(wrapper.text()).toContain('尚无已核验版本')
    expect(wrapper.text()).not.toContain('Comware 7.1.070')
  })

  it('exposes the existing exact-address diagnostic and version history chain for an MR', async () => {
    const mrDetail = { ...detail, device: { ...detail.device, kind: 'mr', name: 'MR' } } as InventoryDetail
    const wrapper = mount(V2DeviceDiagnosticPanel, {
      props: { siteId: '8', launchId: launch, detail: mrDetail },
      global: { stubs: {
        V2DeviceSoftwareVersionHistory: { props: ['deviceId', 'addressId'],
          template: '<div data-testid="device-software-version-history">{{ deviceId }} {{ addressId }}</div>' },
        'el-button': { props: ['disabled', 'loading'], emits: ['click'],
          template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
      } },
    })
    wrappers.push(wrapper)

    await click(wrapper, '备 · 192.0.2.42')

    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.any(AbortSignal))
    expect(wrapper.find('[data-testid="device-software-version-history"]').exists()).toBe(true)
    expect(m.canCollect).toHaveBeenLastCalledWith('device-diagnostic', deviceId, '42')
    await click(wrapper, '采集诊断信息')
    expect(m.collect).toHaveBeenCalledExactlyOnceWith({ operation: 'device-diagnostic', deviceId, addressId: '42' })
  })

  it('submits only the explicitly checked exact integer management addresses to the Host batch caller', async () => {
    const wrapper = open()
    const checkboxes = wrapper.findAll('input[type=checkbox]')
    expect(checkboxes).toHaveLength(2)
    await checkboxes[1]!.setValue(true)
    await click(wrapper, '采集所选地址')

    expect(m.batch).toHaveBeenCalledExactlyOnceWith([{ device_id: deviceId, address_id: '42' }])
    expect(m.collect).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('批量诊断完成')
    expect(wrapper.text()).toContain('1 / 1 个目标已返回可核验结果')
    expect(wrapper.findAll(historySection)).toHaveLength(1)
    expect(wrapper.get(historySection).text()).toContain('备用 192.0.2.42')
  })

  it('shows the confirmed batch result and History after paging unrelated device ports', async () => {
    m.readHistory.mockResolvedValueOnce(page([rawOnly]))
    let finish!: () => void
    m.batch.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ status: 'completed', items: [
        { device_id: deviceId, address_id: '42', status: 'raw_only', task_id: rawOnly.task_id,
          session_id: rawOnly.session_id, raw_receipt_sha256: receipt },
      ] })
    }))
    const wrapper = open()
    await wrapper.findAll('input[type=checkbox]')[1]!.setValue(true)
    await click(wrapper, '采集所选地址')
    await wrapper.setProps({ detail: { ...detail, ports: { ...detail.ports, items: [{ port_id: 55, name: 'GE1/0/1' }] } } })
    finish()
    await flushPromises()
    expect(wrapper.text()).toContain('1 / 1 个目标已返回可核验结果')
    expect(wrapper.get(historySection).text()).toContain('备用 192.0.2.42')
    expect(wrapper.get(historySection).text()).toContain(rawOnly.task_id)
  })

  it('rejects the late result if the submitted address changes and then returns to its old value', async () => {
    let finish!: () => void
    m.batch.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ status: 'completed', items: [
        { device_id: deviceId, address_id: '42', status: 'raw_only', task_id: rawOnly.task_id,
          session_id: rawOnly.session_id, raw_receipt_sha256: receipt },
      ] })
    }))
    const wrapper = open()
    await wrapper.findAll('input[type=checkbox]')[1]!.setValue(true)
    await click(wrapper, '采集所选地址')
    await wrapper.setProps({ detail: { ...detail, addresses: { ...detail.addresses, items: [
      detail.addresses.items[0]!, { ...detail.addresses.items[1]!, address: '192.0.2.99' },
    ] } } })
    await wrapper.setProps({ detail })
    finish()
    await flushPromises()
    expect(wrapper.text()).not.toContain('批量诊断完成')
    expect(wrapper.find(historySection).exists()).toBe(false)
    expect(m.readHistory).not.toHaveBeenCalled()
  })

  it('discards a late single result after switching A → B → A and keeps the in-flight collection locked', async () => {
    let finish!: () => void
    m.collect.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve({ status: 'raw_only' }) }))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    await click(wrapper, '采集诊断信息')
    await click(wrapper, '主 · 192.0.2.41')
    await click(wrapper, '备 · 192.0.2.42')
    expect(wrapper.get('[data-testid=device-diagnostic-collect]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid=device-diagnostic-batch-collect]').attributes('disabled')).toBeDefined()
    finish()
    await flushPromises()
    expect(m.collect).toHaveBeenCalledTimes(1)
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledTimes(3)
    expect(wrapper.get(historySection).text()).toContain('暂无已持久化的诊断任务')
    expect(wrapper.text()).not.toContain('诊断输出已写入 V2 Raw')
    expect(wrapper.get('[data-testid=device-diagnostic-collect]').attributes('disabled')).toBeUndefined()
  })

  it.each(['site', 'launch'] as const)('discards an old collection rejection after a %s change with the same IDs', async changed => {
    let fail!: () => void
    m.collect.mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = () => reject(new Error('old launch')) }))
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    await click(wrapper, '采集诊断信息')
    m.scope.siteId = changed === 'site' ? '9' : '8'
    m.scope.launchId = changed === 'launch' ? 'b'.repeat(32) : launch
    await wrapper.setProps({ siteId: m.scope.siteId, launchId: m.scope.launchId,
      detail: { ...detail, site_id: Number(m.scope.siteId), launch_id: m.scope.launchId } })
    await click(wrapper, '备 · 192.0.2.42')
    fail()
    await flushPromises()
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
    expect(wrapper.get(historySection).text()).toContain('暂无已持久化的诊断任务')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith(m.scope.siteId, m.scope.launchId, deviceId, '42', expect.any(AbortSignal))
  })

  it.each(['raw_only', 'failed'])('keeps verified Current on a %s diagnostic result', async status => {
    m.collect.mockResolvedValueOnce({ status })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const version = wrapper.get('.device-software-version').text()
    vi.mocked(getDeviceSoftwareVersionCurrent).mockRejectedValueOnce(new Error('Current read unavailable'))
    await click(wrapper, '采集诊断信息')
    expect(wrapper.get('.device-software-version').text()).toBe(version)
    expect(wrapper.get(historySection).text()).toContain('备用 192.0.2.42')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledExactlyOnceWith('8', launch, deviceId, '42', expect.any(AbortSignal))
  })

  it('retains the last verified version and shows a refresh error if observed Current cannot be reread', async () => {
    m.collect.mockResolvedValueOnce({ status: 'observed' })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    vi.mocked(getDeviceSoftwareVersionCurrent).mockRejectedValueOnce(new Error('Current read unavailable'))
    await click(wrapper, '采集诊断信息')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledTimes(2)
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.any(AbortSignal))
    expect(wrapper.get('.device-software-version').text()).toContain('Comware 7.1.070')
    expect(wrapper.get('.device-software-version').text()).toContain('刷新失败')
  })

  it.each(['observed', 'raw_only', 'failed', 'other-address'] as const)('refreshes selected Current only for a matching published batch result (%s)', async result => {
    const addressId = result === 'other-address' ? '41' : '42'
    m.batch.mockResolvedValueOnce({ status: 'completed', items: [
      { device_id: deviceId, address_id: addressId, status: result === 'other-address' ? 'observed' : result },
    ] })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const current = await vi.mocked(getDeviceSoftwareVersionCurrent).mock.results[0]!.value
    vi.mocked(getDeviceSoftwareVersionCurrent).mockResolvedValueOnce({ ...current, software_version: 'Comware 7.1.080' })
    await wrapper.findAll('input[type=checkbox]')[addressId === '41' ? 0 : 1]!.setValue(true)
    await click(wrapper, '采集所选地址')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledTimes(result === 'observed' ? 2 : 1)
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.any(AbortSignal))
    expect(wrapper.get('.device-software-version').text()).toContain(result === 'observed' ? 'Comware 7.1.080' : 'Comware 7.1.070')
  })
})
