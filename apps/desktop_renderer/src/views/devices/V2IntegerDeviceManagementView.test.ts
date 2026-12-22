// @vitest-environment happy-dom

import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '../../api/client'

const mocks = vi.hoisted(() => ({
  activeSiteContext: { value: { siteId: '1', displayName: 'Site A', revision: 'a' } as null | { siteId: string; displayName: string; revision: string } },
  getIntegerCatalogDevice: vi.fn(),
  getIntegerCatalogSiteProfile: vi.fn(),
  getIntegerQuickPingHistory: vi.fn(),
  getIntegerSyslogHistory: vi.fn(),
  getIntegerSyslogConfig: vi.fn(),
  getIntegerSyslogReadback: vi.fn(),
  getIntegerSyslogStatus: vi.fn(),
  listIntegerCatalogDevices: vi.fn(),
  listIntegerCatalogOrganizations: vi.fn(),
  startIntegerQuickPing: vi.fn(),
}))

vi.mock('../../api/v2IntegerCatalog', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerCatalogDevice: mocks.getIntegerCatalogDevice,
  getIntegerCatalogSiteProfile: mocks.getIntegerCatalogSiteProfile,
  getIntegerQuickPingHistory: mocks.getIntegerQuickPingHistory,
  listIntegerCatalogDevices: mocks.listIntegerCatalogDevices,
  listIntegerCatalogOrganizations: mocks.listIntegerCatalogOrganizations,
  startIntegerQuickPing: mocks.startIntegerQuickPing,
}))
vi.mock('../../stores/siteContext', () => ({
  activeSiteContext: mocks.activeSiteContext,
}))
vi.mock('../../api/v2IntegerSyslog', () => ({
  getIntegerSyslogHistory: mocks.getIntegerSyslogHistory,
  getIntegerSyslogConfig: mocks.getIntegerSyslogConfig,
  getIntegerSyslogReadback: mocks.getIntegerSyslogReadback,
  getIntegerSyslogStatus: mocks.getIntegerSyslogStatus,
  reopenIntegerSyslog: vi.fn(),
  stopIntegerSyslog: vi.fn(),
}))

import V2IntegerDeviceManagementView from './V2IntegerDeviceManagementView.vue'

const tableStub = defineComponent({
  name: 'NcDataTable',
  props: { data: { type: Array, default: () => [] } },
  setup(props, { slots }) {
    return () => h('div', { 'data-testid': 'catalog-rows' }, props.data.map((row) => h('span', { key: String((row as { device_id: string }).device_id) }, slots['cell-name']?.({ row }) ?? (row as { name: string }).name)))
  },
})

function pendingRequest(): { promise: Promise<unknown>; resolve: (value: unknown) => void } {
  let resolve!: (value: unknown) => void
  const promise = new Promise<unknown>((next) => { resolve = next })
  return { promise, resolve }
}

afterEach(() => {
  mocks.activeSiteContext.value = { siteId: '1', displayName: 'Site A', revision: 'a' }
  mocks.getIntegerCatalogDevice.mockReset()
  mocks.getIntegerCatalogSiteProfile.mockReset()
  mocks.getIntegerQuickPingHistory.mockReset()
  mocks.getIntegerSyslogHistory.mockReset()
  mocks.getIntegerSyslogConfig.mockReset()
  mocks.getIntegerSyslogReadback.mockReset()
  mocks.getIntegerSyslogStatus.mockReset()
  mocks.listIntegerCatalogDevices.mockReset()
  mocks.listIntegerCatalogOrganizations.mockReset()
  mocks.startIntegerQuickPing.mockReset()
})

describe('V2 integer device management route', () => {
  it('shows only a validated authoritative Product site profile', async () => {
    const siteId = '9007199254740993'
    const launchId = 'a'.repeat(32)
    mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
    mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
    mocks.getIntegerCatalogSiteProfile.mockResolvedValue({
      site_id: siteId, launch_id: launchId,
      site_profile: { site_id: siteId, display_name: 'Exact authoritative site', line_org_id: '7' },
    })
    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
      global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
    })
    await flushPromises()
    const profile = wrapper.get('[data-testid="integer-product-site-profile"]')
    expect(profile.text()).toContain('Exact authoritative site')
    expect(profile.text()).toContain(siteId)
    expect(profile.text()).not.toContain('Site A')
    expect(mocks.getIntegerCatalogSiteProfile).toHaveBeenCalledWith(siteId, { signal: expect.any(AbortSignal) })
    wrapper.unmount()
  })

  it('uses an explicit fallback for a missing or invalid authoritative profile', async () => {
    const siteId = '41'
    const launchId = 'a'.repeat(32)
    mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
    mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
    mocks.getIntegerCatalogSiteProfile.mockRejectedValue(new ApiRequestError('not found', 404))
    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
      global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="integer-product-site-profile"]').text()).toBe(`未找到权威局点资料 · ID ${siteId}`)
    wrapper.unmount()

    mocks.getIntegerCatalogSiteProfile.mockResolvedValue({
      site_id: siteId, launch_id: launchId,
      site_profile: { site_id: '42', display_name: 'Forged site', line_org_id: '7' },
    })
    const invalidWrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
      global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
    })
    await flushPromises()
    expect(invalidWrapper.get('[data-testid="integer-product-site-profile"]').text()).toBe(`权威局点资料不可用 · ID ${siteId}`)
    expect(invalidWrapper.text()).not.toContain('Forged site')
    invalidWrapper.unmount()
  })

  it('cancels stale site profile responses across A/B/A switches', async () => {
    const siteA = '41'
    const siteB = '42'
    const launchA = 'a'.repeat(32)
    const launchB = 'b'.repeat(32)
    const first = pendingRequest()
    const second = pendingRequest()
    const third = pendingRequest()
    mocks.listIntegerCatalogDevices.mockImplementation(async (site: string) => ({ site_id: site, launch_id: site === siteA ? launchA : launchB, items: [], next_cursor: null, has_more: false }))
    mocks.listIntegerCatalogOrganizations.mockImplementation(async (site: string) => ({ site_id: site, launch_id: site === siteA ? launchA : launchB, items: [], next_cursor: null, has_more: false }))
    mocks.getIntegerCatalogSiteProfile
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)
      .mockImplementationOnce(() => third.promise)
    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: siteA, expectedLaunchId: launchA, persistentReadOnly: true, productSurface: true },
      global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
    })
    await flushPromises()
    const firstSignal = mocks.getIntegerCatalogSiteProfile.mock.calls[0][1].signal as AbortSignal
    await wrapper.setProps({ expectedSiteId: siteB, expectedLaunchId: launchB })
    await flushPromises()
    const secondSignal = mocks.getIntegerCatalogSiteProfile.mock.calls[1][1].signal as AbortSignal
    await wrapper.setProps({ expectedSiteId: siteA, expectedLaunchId: launchA })
    await flushPromises()
    expect(firstSignal.aborted).toBe(true)
    expect(secondSignal.aborted).toBe(true)

    first.resolve({ site_id: siteA, launch_id: launchA, site_profile: { site_id: siteA, display_name: 'stale A', line_org_id: '7' } })
    second.resolve({ site_id: siteB, launch_id: launchB, site_profile: { site_id: siteB, display_name: 'stale B', line_org_id: '7' } })
    third.resolve({ site_id: siteA, launch_id: launchA, site_profile: { site_id: siteA, display_name: 'latest A', line_org_id: '7' } })
    await flushPromises()
    expect(wrapper.get('[data-testid="integer-product-site-profile"]').text()).toBe('latest A · 41')
    expect(wrapper.text()).not.toContain('stale A')
    expect(wrapper.text()).not.toContain('stale B')
    wrapper.unmount()
  })

  it('keeps a late site A catalog response from replacing site B with the same integer device ID', async () => {
    const first = pendingRequest()
    const second = pendingRequest()
    mocks.listIntegerCatalogDevices
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)

    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: '1', expectedLaunchId: 'a'.repeat(32) },
      global: {
        stubs: {
          NcDataTable: tableStub,
          'el-alert': true,
          'el-empty': true,
          'el-skeleton': true,
        },
      },
    })
    await flushPromises()

    mocks.activeSiteContext.value = { siteId: '2', displayName: 'Site B', revision: 'b' }
    await wrapper.setProps({ expectedSiteId: '2', expectedLaunchId: 'b'.repeat(32) })
    await flushPromises()

    second.resolve({
      site_id: 2, launch_id: 'b'.repeat(32),
      items: [{ device_id: 1, name: 'device-B', kind: 'switch', org_id: null, retired: false }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-B')

    first.resolve({
      site_id: 1, launch_id: 'a'.repeat(32),
      items: [{ device_id: 1, name: 'device-A', kind: 'switch', org_id: null, retired: false }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-B')
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).not.toContain('device-A')
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(1, '1', { limit: 100, signal: expect.any(AbortSignal) })
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, '2', { limit: 100, signal: expect.any(AbortSignal) })
    wrapper.unmount()
  })

  it('preserves adjacent unsafe integer IDs and forwards the exact pagination cursor', async () => {
    const launch_id = 'a'.repeat(32)
    const site_id = 1
    const entry = (device_id: string, name: string) => ({ device_id, name, kind: 'switch', org_id: null, retired: false })
    mocks.listIntegerCatalogDevices
      .mockResolvedValueOnce({
        site_id, launch_id, items: [entry('9007199254740992', 'device-first')],
        next_cursor: '9007199254740992', has_more: true,
      })
      .mockResolvedValueOnce({
        site_id, launch_id, items: [entry('9007199254740993', 'device-second')],
        next_cursor: null, has_more: false,
      })
    const wrapper = mount(V2IntegerDeviceManagementView, {
      props: { expectedSiteId: '1', expectedLaunchId: launch_id },
      global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-first')
    const next = wrapper.findAll('button').find((button) => button.text() === '下一页')
    expect(next).toBeDefined()
    await next!.trigger('click')
    await flushPromises()
    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, '1', {
      afterId: '9007199254740992', limit: 100, signal: expect.any(AbortSignal),
    })
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-second')
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).not.toContain('device-first')
    wrapper.unmount()
  })
})

it('shows organizations only through the existing persistent view and keeps exact scope IDs', async () => {
  const siteId = '9007199254740993'
  const launchId = 'f'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false,
  })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({
    site_id: siteId, launch_id: launchId, next_cursor: null, has_more: false,
    items: [{ org_id: '9007199254740994', parent_org_id: null, name: 'Synthetic organization', kind: 'station' }],
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.get('details').text()).toContain('Synthetic organization')
  expect(wrapper.get('details').text()).toContain('9007199254740994')
  expect(mocks.listIntegerCatalogOrganizations).toHaveBeenCalledWith(siteId, { signal: expect.any(AbortSignal) })
  wrapper.unmount()
})

it('keeps earlier organization rows when loading the next bounded page', async () => {
  const siteId = '1'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false,
  })
  mocks.listIntegerCatalogOrganizations
    .mockResolvedValueOnce({
      site_id: siteId, launch_id: launchId, next_cursor: '10', has_more: true,
      items: [{ org_id: '10', parent_org_id: null, name: 'Line', kind: 'line' }],
    })
    .mockResolvedValueOnce({
      site_id: siteId, launch_id: launchId, next_cursor: null, has_more: false,
      items: [{ org_id: '11', parent_org_id: '10', name: 'Station', kind: 'station' }],
    })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  const details = wrapper.get('details')
  expect(details.text()).toContain('Line')
  await details.get('button').trigger('click')
  await flushPromises()
  expect(details.text()).toContain('Line')
  expect(details.text()).toContain('Station')
  expect(mocks.listIntegerCatalogOrganizations).toHaveBeenNthCalledWith(2, siteId, {
    afterId: '10', signal: expect.any(AbortSignal),
  })
  wrapper.unmount()
})

it('identifies the Electron V2 product slice without changing the read-only data contract', async () => {
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: '1', launch_id: 'a'.repeat(32), items: [], next_cursor: null, has_more: false,
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: '1', expectedLaunchId: 'a'.repeat(32), persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.get('.site').text()).toContain('基础资料切片')
  wrapper.unmount()
})

it.each([[7, 8], ['9007199254740993', '9007199254740994']])('uses only trusted V2 Product Quick Ping History IDs %s/%s', async (taskId, sessionId) => {
  const siteId = '41'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.startIntegerQuickPing.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    status: 'completed', task_id: taskId, session_id: sessionId, facts: 2, completion_witness: 'PERSISTED',
  })
  mocks.getIntegerQuickPingHistory.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    task_id: taskId, session_id: sessionId,
    target: { device_id: 11, address_id: 21, role: "PRIMARY", approved_address: "127.0.0.1" },
    facts: [
      { probe_sequence: '1', received_at: '2026-12-22T00:00:00Z', outcome: 'NO_REPLY', rtt_ms: null },
      { probe_sequence: '2', received_at: '2026-12-22T00:00:01Z', outcome: 'REPLY', rtt_ms: 12 },
    ],
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[data-testid="integer-quick-ping-start"]').trigger('click')
  await flushPromises()
  expect(mocks.startIntegerQuickPing).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenCalledWith(
    siteId, launchId, String(taskId), String(sessionId), { signal: expect.any(AbortSignal) },
  )
  expect(wrapper.get('[data-testid="integer-quick-ping-state"]').text()).toContain('已完成')
  expect(wrapper.get('[data-testid="integer-quick-ping-history"]').text()).toContain('NO_REPLY')
  expect(wrapper.get('[data-testid="integer-quick-ping-history"]').text()).toContain('12 ms')
  expect(wrapper.get('[data-testid="integer-quick-ping-history"]').text()).toContain('主管理地址 PRIMARY · 设备 ID 11 · 地址 ID 21 · 127.0.0.1')
  expect(wrapper.get('[data-testid="quick-ping-loss-rate"]').text()).toBe('50%')
  expect(wrapper.find('[data-testid="integer-quick-ping-witness"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="Quick Ping correlation"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="V2 Quick Ping 已批准历史"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain(launchId)
  expect(wrapper.text()).not.toContain('Task ' + String(taskId))
  expect(wrapper.text()).not.toContain('RFC3339')
  wrapper.unmount()
})

it('does not expose retired prior-run controls or query history', async () => {
  const siteId = '41'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.find('[aria-label="prior history correlation"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="prior launch ID"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="prior task ID"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="prior session ID"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="prior history received from"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="prior history received before"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="integer-quick-ping-prior-history-state"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('prior-run History')
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  expect(mocks.getIntegerQuickPingHistory).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('keeps the product Quick Ping closed without Host approval and never reads history', async () => {
  const siteId = '41'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.startIntegerQuickPing.mockRejectedValue(new ApiRequestError('forbidden', 403))
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[data-testid="integer-quick-ping-start"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="integer-quick-ping-state"]').text()).toContain('未授权')
  expect(wrapper.get('[data-testid="integer-quick-ping-error"]').text()).toContain('未发送数据包')
  expect(mocks.getIntegerQuickPingHistory).not.toHaveBeenCalled()
  expect((wrapper.get('[data-testid="integer-quick-ping-start"]').element as HTMLButtonElement).disabled).toBe(true)
  wrapper.unmount()
})

it('shows a failed state when the approved Quick Ping start cannot complete', async () => {
  const siteId = '41'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.startIntegerQuickPing.mockRejectedValue(new ApiRequestError('Quick Ping execution failed', 503))
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[data-testid="integer-quick-ping-start"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="integer-quick-ping-state"]').text()).toContain('失败')
  expect(wrapper.get('[data-testid="integer-quick-ping-error"]').text()).toContain('Quick Ping execution failed')
  expect(mocks.getIntegerQuickPingHistory).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('opens the product Syslog view only through explicit navigation, keeps the active scope, and does not start or invent History', async () => {
  const siteId = '9007199254740993'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.getIntegerSyslogStatus.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    saved_listener: { address: '0.0.0.0', port: 514, tcp_enabled: true, udp_enabled: true, revision: 'c'.repeat(64) },
    state: 'RUNNING', address: null, tcp_address: { host: '0.0.0.0', port: 514 }, udp_address: null, loss: {},
  })
  mocks.getIntegerSyslogConfig.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    saved_listener: { address: '0.0.0.0', port: 514, tcp_enabled: true, udp_enabled: true, revision: 'c'.repeat(64) },
  })
  mocks.getIntegerSyslogReadback.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId, readback: [], count: 0,
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(mocks.getIntegerSyslogStatus).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="integer-product-catalog-tab"]').attributes('aria-selected')).toBe('true')

  await wrapper.get('[data-testid="integer-product-syslog-tab"]').trigger('click')
  await flushPromises()
  expect(mocks.getIntegerSyslogStatus).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
  expect(mocks.getIntegerSyslogReadback).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
  expect(mocks.getIntegerSyslogHistory).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="v2-integer-syslog"]').text()).toContain(`局点 ${siteId}`)
  expect(wrapper.get('[data-testid="v2-integer-syslog"]').text()).toContain(`launch ${launchId}`)
  wrapper.unmount()
})

it('opens Heartbeat only by explicit formal product navigation with the exact scope', async () => {
  const siteId = '9007199254740993'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const heartbeat = defineComponent({ props: { siteId: String, launchId: String }, setup(props) {
    return () => h('div', { 'data-testid': 'scoped-heartbeat' }, `${props.siteId}/${props.launchId}`)
  } })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, V2IntegerHeartbeatView: heartbeat, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.find('[data-testid="scoped-heartbeat"]').exists()).toBe(false)
  await wrapper.get('[data-testid="integer-product-heartbeat-tab"]').trigger('click')
  expect(wrapper.get('[data-testid="scoped-heartbeat"]').text()).toBe(`${siteId}/${launchId}`)
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  expect(mocks.getIntegerSyslogStatus).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('shows an unfinished state when start does not return a completed trusted task', async () => {
  const siteId = '41'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.startIntegerQuickPing.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId, status: 'pending',
  })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[data-testid="integer-quick-ping-start"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="integer-quick-ping-state"]').text()).toContain('未完成')
  expect(mocks.getIntegerQuickPingHistory).not.toHaveBeenCalled()
  wrapper.unmount()
})

const exactDevice = { device_id: '9007199254740994', name: 'Synthetic FIT-AP', kind: 'fit_ap', org_id: null, retired: false }
const relatedPage = <T,>(items: T[]) => ({ items, has_more: false, next_cursor: null })
const scopeA = { site_id: '9007199254740993', launch_id: 'a'.repeat(32) }
const scopeB = { site_id: '9007199254740995', launch_id: 'b'.repeat(32) }
const exactDetail = {
  ...scopeA, device: exactDevice, controller_id: '9007199254740996',
  addresses: relatedPage([{ address_id: 1, role: 'PRIMARY', address: '192.0.2.1' }]),
  ports: relatedPage([{ port_id: '9007199254740997', name: 'Synthetic port' }]),
}

function mountPersistent() {
  mocks.listIntegerCatalogDevices.mockImplementation(async (site: string) => ({
    ...(site === scopeA.site_id ? scopeA : scopeB), ...relatedPage([exactDevice]),
  }))
  mocks.listIntegerCatalogOrganizations.mockImplementation(async (site: string) => ({
    ...(site === scopeA.site_id ? scopeA : scopeB), ...relatedPage([]),
  }))
  return mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: scopeA.site_id, expectedLaunchId: scopeA.launch_id, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
}

it('opens the exact row, shows only available addresses, and paginates ports independently', async () => {
  mocks.getIntegerCatalogDevice
    .mockResolvedValueOnce({ ...exactDetail, ports: { ...exactDetail.ports, has_more: true, next_cursor: '9007199254740997' } })
    .mockResolvedValueOnce({ ...exactDetail, ports: relatedPage([{ port_id: '9007199254740998', name: 'Next synthetic port' }]) })
  const wrapper = mountPersistent()
  await flushPromises()
  await wrapper.get('button.detail-link').trigger('click')
  await flushPromises()
  const panel = wrapper.get('section[aria-label="设备详情（只读）"]')
  expect(panel.text()).toContain('主用（PRIMARY）：192.0.2.1')
  expect(panel.text()).not.toContain('BACKUP')
  expect(panel.text()).toContain('关联 AC ID：9007199254740996')
  expect(panel.text()).toContain('Synthetic port')
  expect(mocks.getIntegerCatalogDevice).toHaveBeenNthCalledWith(1, scopeA.site_id, exactDevice.device_id, { signal: expect.any(AbortSignal) })
  await panel.findAll('button').find(button => button.text() === '端口下一页')!.trigger('click')
  await flushPromises()
  expect(panel.text()).toContain('Next synthetic port')
  expect(panel.text()).toContain('192.0.2.1')
  expect(mocks.getIntegerCatalogDevice).toHaveBeenNthCalledWith(2, scopeA.site_id, exactDevice.device_id, { signal: expect.any(AbortSignal), afterPortId: '9007199254740997' })
  wrapper.unmount()
})

it('mounts the optical panel only for active FIT-AP Product detail', async () => {
  mocks.getIntegerCatalogDevice.mockResolvedValue(exactDetail)
  const wrapper = mountPersistent()
  await wrapper.setProps({ productSurface: true })
  await flushPromises()
  await wrapper.get('button.detail-link').trigger('click')
  await flushPromises()
  const optical = wrapper.get('section[aria-label="FIT-AP 当前光衰"]')
  expect(optical.text()).toContain('192.0.2.1')
  await wrapper.setProps({ productSurface: false })
  expect(wrapper.find('section[aria-label="FIT-AP 当前光衰"]').exists()).toBe(false)
  wrapper.unmount()
})

it('aborts a late wrong-site detail for the same device and rejects mismatched identities', async () => {
  const pending = pendingRequest()
  mocks.getIntegerCatalogDevice.mockImplementationOnce(() => pending.promise)
    .mockResolvedValueOnce({ ...exactDetail, ...scopeB, device: { ...exactDevice, device_id: 3 } })
  const wrapper = mountPersistent()
  await flushPromises()
  await wrapper.get('button.detail-link').trigger('click')
  const signal = mocks.getIntegerCatalogDevice.mock.calls[0][2].signal as AbortSignal
  await wrapper.setProps({ expectedSiteId: scopeB.site_id, expectedLaunchId: scopeB.launch_id })
  await flushPromises()
  expect(signal.aborted).toBe(true)
  await wrapper.get('button.detail-link').trigger('click')
  await flushPromises()
  pending.resolve(exactDetail)
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('不匹配')
  expect(wrapper.text()).not.toContain('192.0.2.1')
  wrapper.unmount()
})

it('submits and clears scoped backend search, aborting a stale prior query', async () => {
  const wrapper = mountPersistent()
  await flushPromises()
  const slow = pendingRequest()
  mocks.listIntegerCatalogDevices.mockImplementationOnce(() => slow.promise)
  const field = wrapper.get('select[aria-label="查询字段"]')
  const input = wrapper.get('input[aria-label="设备查询关键词"]')
  await field.setValue('device_id')
  await input.setValue(exactDevice.device_id)
  await wrapper.get('form').trigger('submit')
  expect(mocks.listIntegerCatalogDevices).toHaveBeenLastCalledWith(scopeA.site_id, {
    limit: 100, signal: expect.any(AbortSignal), search: { field: 'device_id', value: exactDevice.device_id },
  })
  const oldSignal = mocks.listIntegerCatalogDevices.mock.lastCall?.[1].signal as AbortSignal
  await wrapper.findAll('button').find(button => button.text() === '清除查询')!.trigger('click')
  await flushPromises()
  expect(oldSignal.aborted).toBe(true)
  expect(mocks.listIntegerCatalogDevices).toHaveBeenLastCalledWith(scopeA.site_id, {
    limit: 100, signal: expect.any(AbortSignal),
  })
  slow.resolve({ ...scopeA, ...relatedPage([{ ...exactDevice, name: 'stale result' }]) })
  await flushPromises()
  expect(wrapper.text()).toContain(exactDevice.name)
  expect(wrapper.text()).not.toContain('stale result')
  wrapper.unmount()
})


it('opens trackside AP and unattended only through explicit product tabs with exact scope', async () => {
  const siteId = '9007199254740993'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const scoped = (id: string) => defineComponent({ props: { siteId: String, launchId: String }, setup(props) {
    return () => h('div', { 'data-testid': id }, `${props.siteId}/${props.launchId}`)
  } })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, productSurface: true, persistentReadOnly: true },
    global: { stubs: { NcDataTable: tableStub, V2TracksideApBusinessPanel: scoped('scoped-trackside'), V2IntegerUnattendedPanel: scoped('scoped-unattended'), 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.find('[data-testid="scoped-trackside"]').exists()).toBe(false)
  await wrapper.get('[data-testid="integer-product-trackside-ap-tab"]').trigger('click')
  expect(wrapper.get('[data-testid="scoped-trackside"]').text()).toBe(`${siteId}/${launchId}`)
  await wrapper.get('[data-testid="integer-product-unattended-tab"]').trigger('click')
  expect(wrapper.get('[data-testid="scoped-unattended"]').text()).toBe(`${siteId}/${launchId}`)
  expect(wrapper.find('[data-testid="scoped-trackside"]').exists()).toBe(false)
  wrapper.unmount()
})
