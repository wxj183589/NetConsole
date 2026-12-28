// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import V2DeviceDiagnosticPanel from './V2DeviceDiagnosticPanel.vue'
import type { InventoryDetail } from '../../api/v2DeviceInventory'
import { getDeviceSoftwareVersionCurrent, getDeviceSoftwareVersionHistory } from '../../api/v2DeviceSoftwareVersion'

const m = vi.hoisted(() => ({ canCollect: vi.fn(), collect: vi.fn(), batch: vi.fn(), scope: { siteId: '8', launchId: 'a'.repeat(32) } }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: m.scope }),
}))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: m.canCollect, requestV2NativeCollection: m.collect, requestV2DeviceDiagnosticBatch: m.batch,
}))
vi.mock('../../api/v2DeviceSoftwareVersion', () => ({ getDeviceSoftwareVersionCurrent: vi.fn(), getDeviceSoftwareVersionHistory: vi.fn() }))
const launch = 'a'.repeat(32)
const deviceId = '9007199254740993'
const detail = {
  site_id: 8, launch_id: launch, device: { device_id: deviceId, kind: 'switch', name: 'Switch', retired: false, org_id: null },
  controller_id: null, controller_name: null,
  addresses: { items: [{ address_id: 41, role: 'PRIMARY', address: '192.0.2.41' },
    { address_id: 42, role: 'BACKUP', address: '192.0.2.42' }], has_more: false, next_cursor: null },
  ports: { items: [], has_more: false, next_cursor: null },
  fit_aps: { items: [], has_more: false, next_cursor: null },
} satisfies InventoryDetail
const wrappers: ReturnType<typeof mount>[] = []
function open() {
  const wrapper = mount(V2DeviceDiagnosticPanel, { props: { siteId: '8', launchId: launch, detail }, global: { stubs: {
    V2CollectionHistoryPanel: { props: ['operation', 'deviceId', 'addressId', 'autoLoad'],
      template: '<div data-testid="diagnostic-history">{{ operation }} {{ deviceId }} {{ addressId }} {{ autoLoad }}</div>' },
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
  it('uses the exact selected management address and exposes Task History Raw saving', async () => {
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42')
    expect(getDeviceSoftwareVersionHistory).toHaveBeenLastCalledWith('8', launch, deviceId, '42', expect.anything())
    expect(wrapper.find('[data-testid="device-software-version-history"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Comware 7.1.070')
    expect(m.canCollect).toHaveBeenLastCalledWith('device-diagnostic', deviceId, '42')
    await click(wrapper, '采集诊断信息')
    expect(m.collect).toHaveBeenCalledExactlyOnceWith({ operation: 'device-diagnostic', deviceId, addressId: '42' })
    expect(wrapper.text()).toContain('诊断输出已写入 V2 Raw')
    expect(wrapper.get('[data-testid="diagnostic-history"]').text()).toContain('DEVICE_DIAGNOSTIC')
    expect(wrapper.get('[data-testid="diagnostic-history"]').text()).toContain('42 true')
  })

  it('reports an uncollected version without borrowing another address current', async () => {
    vi.mocked(getDeviceSoftwareVersionCurrent).mockResolvedValue({
      site_id: '8', launch_id: launch, device_id: deviceId, address_id: '41', status: 'absent',
      observed_at_ns: null, evidence: null, software_version: null, software_major: null, software_release: null,
    })
    const wrapper = open()
    await click(wrapper, '主 · 192.0.2.41')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '41')
    expect(wrapper.text()).toContain('尚无已核验版本')
    expect(wrapper.text()).not.toContain('Comware 7.1.070')
  })

  it('exposes the existing exact-address diagnostic and version history chain for an MR', async () => {
    const mrDetail = { ...detail, device: { ...detail.device, kind: 'mr', name: 'MR' } } as InventoryDetail
    const wrapper = mount(V2DeviceDiagnosticPanel, {
      props: { siteId: '8', launchId: launch, detail: mrDetail },
      global: { stubs: {
        V2CollectionHistoryPanel: { props: ['operation', 'deviceId', 'addressId', 'autoLoad'],
          template: '<div data-testid="diagnostic-history">{{ operation }} {{ deviceId }} {{ addressId }} {{ autoLoad }}</div>' },
        V2DeviceSoftwareVersionHistory: { props: ['deviceId', 'addressId'],
          template: '<div data-testid="device-software-version-history">{{ deviceId }} {{ addressId }}</div>' },
        'el-button': { props: ['disabled', 'loading'], emits: ['click'],
          template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
      } },
    })
    wrappers.push(wrapper)

    await click(wrapper, '备 · 192.0.2.42')

    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42')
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
    expect(wrapper.findAll('[data-testid=diagnostic-history]')).toHaveLength(1)
    expect(wrapper.get('[data-testid=diagnostic-history]').text()).toContain('42 true')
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
    expect(wrapper.find('[data-testid=diagnostic-history]').exists()).toBe(false)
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
    expect(wrapper.find('[data-testid=diagnostic-history]').exists()).toBe(false)
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith(m.scope.siteId, m.scope.launchId, deviceId, '42')
  })

  it.each(['raw_only', 'failed'])('keeps verified Current on a %s diagnostic result', async status => {
    m.collect.mockResolvedValueOnce({ status })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    const version = wrapper.get('.device-software-version').text()
    vi.mocked(getDeviceSoftwareVersionCurrent).mockRejectedValueOnce(new Error('Current read unavailable'))
    await click(wrapper, '采集诊断信息')
    expect(wrapper.get('.device-software-version').text()).toBe(version)
    expect(wrapper.get('[data-testid=diagnostic-history]').text()).toContain('42 true')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledExactlyOnceWith('8', launch, deviceId, '42')
  })

  it('retains the last verified version and shows a refresh error if observed Current cannot be reread', async () => {
    m.collect.mockResolvedValueOnce({ status: 'observed' })
    const wrapper = open()
    await click(wrapper, '备 · 192.0.2.42')
    vi.mocked(getDeviceSoftwareVersionCurrent).mockRejectedValueOnce(new Error('Current read unavailable'))
    await click(wrapper, '采集诊断信息')
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenCalledTimes(2)
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42')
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
    expect(getDeviceSoftwareVersionCurrent).toHaveBeenLastCalledWith('8', launch, deviceId, '42')
    expect(wrapper.get('.device-software-version').text()).toContain(result === 'observed' ? 'Comware 7.1.080' : 'Comware 7.1.070')
  })
})
