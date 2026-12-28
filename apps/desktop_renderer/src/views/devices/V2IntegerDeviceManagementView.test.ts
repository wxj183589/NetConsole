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
  updateIntegerCatalogDevice: vi.fn(),
}))

vi.mock('../../api/v2IntegerCatalog', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerCatalogDevice: mocks.getIntegerCatalogDevice,
  getIntegerCatalogSiteProfile: mocks.getIntegerCatalogSiteProfile,
  getIntegerQuickPingHistory: mocks.getIntegerQuickPingHistory,
  listIntegerCatalogDevices: mocks.listIntegerCatalogDevices,
  listIntegerCatalogOrganizations: mocks.listIntegerCatalogOrganizations,
  startIntegerQuickPing: mocks.startIntegerQuickPing,
  updateIntegerCatalogDevice: mocks.updateIntegerCatalogDevice,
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
  mocks.updateIntegerCatalogDevice.mockReset()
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

    expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, '1', {
      afterId: '9007199254740992', limit: 100, signal: expect.any(AbortSignal),
    })
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-second')
    expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-first')
    wrapper.unmount()
  })
})

it('caps a filtered page and resumes from the last displayed device without skipping rows', async () => {
  const siteId = '1'
  const launchId = 'a'.repeat(32)
  const device = (deviceId: string) => ({ device_id: deviceId, name: 'device-' + deviceId, kind: 'switch', org_id: null, retired: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogDevices
    .mockResolvedValueOnce({ site_id: siteId, launch_id: launchId, items: Array.from({ length: 99 }, (_, index) => device(String(index + 1))), next_cursor: '99', has_more: true })
    .mockResolvedValueOnce({ site_id: siteId, launch_id: launchId, items: [device('100'), device('101'), device('102')], next_cursor: null, has_more: false })
    .mockResolvedValueOnce({ site_id: siteId, launch_id: launchId, items: [device('101'), device('102')], next_cursor: null, has_more: false })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  const rows = wrapper.get('[data-testid="catalog-rows"]')
  expect(rows.text().match(/device-/g)).toHaveLength(100)
  expect(rows.text()).toContain('device-100')
  expect(rows.text()).not.toContain('device-101')
  await wrapper.findAll('.catalog-pagination button')[1]!.trigger('click')
  await flushPromises()
  expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(3, siteId, {
    afterId: '100', limit: 100, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('device-101')
  wrapper.unmount()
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
      { probe_sequence: '1', received_at: '2026-12-22T00:00:00Z', outcome: 'NO_REPLY', rtt_ms: null, raw_receipt_sha256: 'a'.repeat(64) },
      { probe_sequence: '2', received_at: '2026-12-22T00:00:01Z', outcome: 'REPLY', rtt_ms: 12, raw_receipt_sha256: 'a'.repeat(64) },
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
  expect(wrapper.get('[data-testid="integer-quick-ping-witness"]').text()).toContain('已保存')
  expect(wrapper.text()).toContain(launchId)
  expect(wrapper.text()).toContain('Task ' + String(taskId) + ' · Session ' + String(sessionId) + '')
  const correlation = `nc-v2-quick-ping:v1:${launchId}:${taskId}:${sessionId}`
  const output = wrapper.get('[aria-label="Quick Ping correlation"]').element
  expect(output).toHaveProperty('value', correlation)
  expect(output).toHaveProperty('readOnly', true)
  const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard')
  const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('clipboard denied'))
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  try {
    expect(writeText).not.toHaveBeenCalled()
    const copy = wrapper.get('[data-testid="integer-quick-ping-copy-correlation"]')
    await copy.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(correlation)
    expect(wrapper.text()).toContain('已复制关联编号（不含授权）')
    await copy.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('请手工选择并复制关联编号')
  } finally {
    if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard)
    else Reflect.deleteProperty(navigator, 'clipboard')
    wrapper.unmount()
  }
})

it.each([[7, 8], ['9007199254740993', '9007199254740994']])('reads approved prior-run History IDs %s/%s without starting Quick Ping', async (wireTaskId, wireSessionId) => {
  const siteId = '41'
  const launchId = 'b'.repeat(32)
  const priorLaunchId = 'a'.repeat(32)
  const taskId = String(wireTaskId)
  const sessionId = String(wireSessionId)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.getIntegerQuickPingHistory
    .mockResolvedValueOnce({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
      prior_launch_id: priorLaunchId, task_id: wireTaskId, session_id: wireSessionId,
      target: { device_id: 11, address_id: 22, role: "BACKUP", approved_address: null },
      has_more: true, next_cursor: 0,
      facts: [{ probe_sequence: 0, received_at: '2026-12-22T00:00:00Z', outcome: 'REPLY', rtt_ms: 11, raw_receipt_sha256: 'a'.repeat(64) }],
    })
    .mockResolvedValueOnce({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
      prior_launch_id: priorLaunchId, task_id: wireTaskId, session_id: wireSessionId,
      target: { device_id: 11, address_id: 22, role: "BACKUP", approved_address: null },
      has_more: true, next_cursor: 1,
      facts: [{ probe_sequence: 1, received_at: '2026-12-22T00:00:01Z', outcome: 'NO_REPLY', rtt_ms: null, raw_receipt_sha256: 'a'.repeat(64) }],
    })
    .mockResolvedValueOnce({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
      prior_launch_id: priorLaunchId, task_id: wireTaskId, session_id: wireSessionId,
      target: { device_id: 11, address_id: 22, role: "BACKUP", approved_address: null },
      has_more: false, next_cursor: null,
      facts: [{ probe_sequence: 2, received_at: '2026-12-22T00:00:02Z', outcome: 'REPLY', rtt_ms: 13, raw_receipt_sha256: 'a'.repeat(64) }],
    })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[aria-label="prior launch ID"]').setValue(priorLaunchId)
  await wrapper.get('[aria-label="prior task ID"]').setValue(taskId)
  await wrapper.get('[aria-label="prior session ID"]').setValue(sessionId)
  await wrapper.get('form.quick-ping-history-query').trigger('submit')
  await flushPromises()
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenNthCalledWith(1, siteId, launchId, taskId, sessionId, {
    priorLaunchId, limit: 1, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-state"]').text()).toContain('已读取持久历史')
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('11 ms')
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('备用管理地址 BACKUP · 设备 ID 11 · 地址 ID 22 · 原始 IP 未保留')
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('仍有后续样本')

  await wrapper.get('form.quick-ping-history-query').findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenNthCalledWith(2, siteId, launchId, taskId, sessionId, {
    priorLaunchId, afterProbeSequence: 0, limit: 1, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('NO_REPLY')
  await wrapper.get('form.quick-ping-history-query').findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenNthCalledWith(3, siteId, launchId, taskId, sessionId, {
    priorLaunchId, afterProbeSequence: 1, limit: 1, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('13 ms')
  expect(wrapper.get('[data-testid="quick-ping-loss-rate"]').text()).toBe('33.33%')
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('完整已批准任务')
  wrapper.unmount()
})

it('pastes correlation IDs after relaunch without submitting or changing the range', async () => {
  const siteId = '41'
  const launchId = 'b'.repeat(32)
  const priorLaunchId = 'a'.repeat(32)
  const taskId = '9007199254740993'
  const sessionId = '9223372036854775807'
  const receivedFrom = '2026-12-21T00:00:00Z'
  const receivedBefore = '2026-12-21T00:00:01Z'
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.getIntegerQuickPingHistory.mockRejectedValue(new ApiRequestError('operator Quick Ping History approval required', 403))
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  const paste = wrapper.get('[aria-label="prior history correlation"]')
  const fill = wrapper.get('[data-testid="integer-quick-ping-fill-correlation"]')
  const taskField = wrapper.get('[aria-label="prior task ID"]')
  const sessionField = wrapper.get('[aria-label="prior session ID"]')
  const launchField = wrapper.get('[aria-label="prior launch ID"]')
  await taskField.setValue('7')
  await sessionField.setValue('8')
  await launchField.setValue('c'.repeat(32))
  await wrapper.get('[aria-label="prior history received from"]').setValue(receivedFrom)
  await wrapper.get('[aria-label="prior history received before"]').setValue(receivedBefore)
  const correlation = `nc-v2-quick-ping:v1:${priorLaunchId}:${taskId}:${sessionId}`
  await paste.setValue(correlation.replace(taskId, '0' + taskId))
  await fill.trigger('click')
  expect(wrapper.text()).toContain('原查询字段保持不变')
  expect(taskField.element).toHaveProperty('value', '7')
  expect(sessionField.element).toHaveProperty('value', '8')
  expect(launchField.element).toHaveProperty('value', 'c'.repeat(32))
  await paste.setValue(correlation)
  await fill.trigger('click')
  expect(wrapper.text()).toContain('请另行点击查询，仍需 Host 独立授权')
  expect(taskField.element).toHaveProperty('value', taskId)
  expect(sessionField.element).toHaveProperty('value', sessionId)
  expect(launchField.element).toHaveProperty('value', priorLaunchId)
  expect(wrapper.get('[aria-label="prior history received from"]').element).toHaveProperty('value', receivedFrom)
  expect(wrapper.get('[aria-label="prior history received before"]').element).toHaveProperty('value', receivedBefore)
  expect(mocks.getIntegerQuickPingHistory).not.toHaveBeenCalled()
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  await wrapper.get('form.quick-ping-history-query').trigger('submit')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenCalledWith(siteId, launchId, taskId, sessionId, {
    priorLaunchId, limit: 1, receivedFrom, receivedBefore, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-state"]').text()).toContain('授权不可用')
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  await wrapper.setProps({ expectedSiteId: '42', expectedLaunchId: 'd'.repeat(32) })
  await flushPromises()
  expect(paste.element).toHaveProperty('value', '')
  expect(taskField.element).toHaveProperty('value', '')
  expect(sessionField.element).toHaveProperty('value', '')
  expect(launchField.element).toHaveProperty('value', '')
  wrapper.unmount()
})

it('keeps loaded Quick Ping History and its cursor when a later page request fails', async () => {
  const siteId = '41'
  const launchId = 'b'.repeat(32)
  const priorLaunchId = 'a'.repeat(32)
  const taskId = '7'
  const sessionId = '8'
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const response = {
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    prior_launch_id: priorLaunchId, task_id: 7, session_id: 8,
    target: { device_id: 11, address_id: 22, role: 'BACKUP', approved_address: null },
  }
  mocks.getIntegerQuickPingHistory
    .mockResolvedValueOnce({ ...response, has_more: true, next_cursor: 0,
      facts: [{ probe_sequence: 0, received_at: '2026-12-22T00:00:00Z', outcome: 'REPLY', rtt_ms: 11, raw_receipt_sha256: 'a'.repeat(64) }] })
    .mockRejectedValueOnce(new ApiRequestError('temporary History read failure', 503))
    .mockResolvedValueOnce({ ...response, has_more: false, next_cursor: null,
      facts: [{ probe_sequence: 1, received_at: '2026-12-22T00:00:01Z', outcome: 'NO_REPLY', rtt_ms: null, raw_receipt_sha256: 'b'.repeat(64) }] })

  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[aria-label="prior launch ID"]').setValue(priorLaunchId)
  await wrapper.get('[aria-label="prior task ID"]').setValue(taskId)
  await wrapper.get('[aria-label="prior session ID"]').setValue(sessionId)
  await wrapper.get('form.quick-ping-history-query').trigger('submit')
  await flushPromises()
  const nextPage = () => wrapper.get('form.quick-ping-history-query').findAll('button')
    .at(1)!
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('11 ms')

  await nextPage().trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-error"]').text()).toContain('temporary History read failure')
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('11 ms')
  expect(nextPage().exists()).toBe(true)

  await nextPage().trigger('click')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenLastCalledWith(siteId, launchId, taskId, sessionId, {
    priorLaunchId, afterProbeSequence: 0, limit: 1, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('NO_REPLY')
  wrapper.unmount()
})

it('requires paired receive bounds and keeps the applied range pinned across prior-run pages', async () => {
  const siteId = '41'
  const launchId = 'b'.repeat(32)
  const priorLaunchId = 'a'.repeat(32)
  const receivedFrom = '2026-12-21T00:01:00.123000+08:00'
  const receivedBefore = '2026-12-20T16:01:00.123001Z'
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const response = {
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    prior_launch_id: priorLaunchId, task_id: 7, session_id: 8,
  }
  mocks.getIntegerQuickPingHistory
    .mockResolvedValueOnce({ ...response, has_more: true, next_cursor: 0,
      facts: [{ probe_sequence: 0, received_at: '2026-12-21T00:01:00.123+08:00', outcome: 'REPLY', rtt_ms: 11, raw_receipt_sha256: 'a'.repeat(64) }] })
    .mockResolvedValueOnce({ ...response, has_more: false, next_cursor: null,
      facts: [{ probe_sequence: 2, received_at: '2026-12-21T00:01:00.123+08:00', outcome: 'NO_REPLY', rtt_ms: null, raw_receipt_sha256: 'a'.repeat(64) }] })
    .mockResolvedValueOnce({ ...response, has_more: false, next_cursor: null, facts: [] })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  const form = wrapper.get('form.quick-ping-history-query')
  await wrapper.get('[aria-label="prior launch ID"]').setValue(priorLaunchId)
  await wrapper.get('[aria-label="prior task ID"]').setValue('7')
  await wrapper.get('[aria-label="prior session ID"]').setValue('8')
  await wrapper.get('[aria-label="prior history received from"]').setValue(receivedFrom)
  await form.trigger('submit')
  expect(mocks.getIntegerQuickPingHistory).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-error"]').text()).toContain('成对填写')

  await wrapper.get('[aria-label="prior history received before"]').setValue(receivedBefore)
  await form.trigger('submit')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenNthCalledWith(1, siteId, launchId, '7', '8', {
    priorLaunchId, limit: 1, receivedFrom, receivedBefore, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-range"]').text()).toContain(receivedBefore)

  // Editing the draft doesn't relabel existing results or alter the active page cursor's range.
  const newFrom = '2026-12-21T00:01:00.123001+08:00'
  const newBefore = '2026-12-21T00:01:00.124+08:00'
  await wrapper.get('[aria-label="prior history received from"]').setValue(newFrom)
  await wrapper.get('[aria-label="prior history received before"]').setValue(newBefore)
  await form.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenNthCalledWith(2, siteId, launchId, '7', '8', {
    priorLaunchId, afterProbeSequence: 0, limit: 1, receivedFrom, receivedBefore, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-range"]').text()).toContain(receivedBefore)
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-table"]').text()).toContain('NO_REPLY')

  // A new explicit query starts at the first page with the newly chosen range.
  await form.trigger('submit')
  await flushPromises()
  expect(mocks.getIntegerQuickPingHistory).toHaveBeenNthCalledWith(3, siteId, launchId, '7', '8', {
    priorLaunchId, limit: 1, receivedFrom: newFrom, receivedBefore: newBefore, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-range"]').text()).toContain(newBefore)
  expect(wrapper.find('[data-testid="integer-quick-ping-prior-history-table"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('已批准的持久历史中没有符合时间范围的样本')
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('keeps prior-run authorization unavailable distinct and rejects the old non-paged response', async () => {
  const siteId = '41'
  const launchId = 'b'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.getIntegerQuickPingHistory.mockRejectedValue(new ApiRequestError('operator Quick Ping History approval required', 403))
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[aria-label="prior launch ID"]').setValue('a'.repeat(32))
  await wrapper.get('[aria-label="prior task ID"]').setValue('9007199254740993')
  await wrapper.get('[aria-label="prior session ID"]').setValue('9007199254740994')
  await wrapper.get('form.quick-ping-history-query').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-state"]').text()).toContain('授权不可用')
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-error"]').text()).toContain('未批准或已撤销')
  expect(wrapper.find('[data-testid="integer-quick-ping-prior-history-table"]').exists()).toBe(false)
  wrapper.unmount()

  mocks.getIntegerQuickPingHistory.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteId, launch_id: launchId,
    task_id: '9007199254740993', session_id: '9007199254740994',
    facts: [{ probe_sequence: 0, received_at: '2026-12-22T00:00:00Z', outcome: 'REPLY', rtt_ms: 9, raw_receipt_sha256: 'a'.repeat(64) }],
  })
  const fallbackWrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await fallbackWrapper.get('[aria-label="prior launch ID"]').setValue('a'.repeat(32))
  await fallbackWrapper.get('[aria-label="prior task ID"]').setValue('9007199254740993')
  await fallbackWrapper.get('[aria-label="prior session ID"]').setValue('9007199254740994')
  await fallbackWrapper.get('form.quick-ping-history-query').trigger('submit')
  await flushPromises()
  expect(fallbackWrapper.find('[data-testid="integer-quick-ping-prior-history-table"]').exists()).toBe(false)
  expect(fallbackWrapper.get('[data-testid="integer-quick-ping-prior-history-error"]').text()).toContain('分页元数据不匹配')
  fallbackWrapper.unmount()
})

it('aborts prior-run History and drops a late page when the site changes', async () => {
  const first = pendingRequest()
  const siteA = '41'
  const siteB = '42'
  const launchA = 'a'.repeat(32)
  const launchB = 'b'.repeat(32)
  mocks.listIntegerCatalogDevices.mockImplementation(async (site: string) => ({
    site_id: site, launch_id: site === siteA ? launchA : launchB, items: [], next_cursor: null, has_more: false,
  }))
  mocks.listIntegerCatalogOrganizations.mockImplementation(async (site: string) => ({
    site_id: site, launch_id: site === siteA ? launchA : launchB, items: [], next_cursor: null, has_more: false,
  }))
  mocks.getIntegerQuickPingHistory.mockImplementationOnce(() => first.promise)
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteA, expectedLaunchId: launchA, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[aria-label="prior launch ID"]').setValue('c'.repeat(32))
  await wrapper.get('[aria-label="prior task ID"]').setValue('1')
  await wrapper.get('[aria-label="prior session ID"]').setValue('2')
  await wrapper.get('[aria-label="prior history received from"]').setValue('2026-12-22T00:00:00Z')
  await wrapper.get('[aria-label="prior history received before"]').setValue('2026-12-22T00:00:01Z')
  await wrapper.get('form.quick-ping-history-query').trigger('submit')
  const signal = mocks.getIntegerQuickPingHistory.mock.calls[0][4].signal as AbortSignal
  await wrapper.setProps({ expectedSiteId: siteB, expectedLaunchId: launchB })
  await flushPromises()
  expect(signal.aborted).toBe(true)
  first.resolve({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: siteA, launch_id: launchA,
    prior_launch_id: 'c'.repeat(32), task_id: '1', session_id: '2', has_more: false, next_cursor: null,
    facts: [{ probe_sequence: 0, received_at: '2026-12-22T00:00:00Z', outcome: 'REPLY', rtt_ms: 3, raw_receipt_sha256: 'a'.repeat(64) }],
  })
  await flushPromises()
  expect(wrapper.find('[data-testid="integer-quick-ping-prior-history-table"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-state"]').text()).toContain('未查询')
  expect(wrapper.get('[aria-label="prior history received from"]').element).toHaveProperty('value', '')
  expect(wrapper.get('[aria-label="prior history received before"]').element).toHaveProperty('value', '')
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
  const displayedSyslog = wrapper.get('[data-testid="v2-integer-syslog"]').text()
  expect(displayedSyslog).toContain('当前工作区 Syslog')
  expect(displayedSyslog).toContain('运行中')
  expect(displayedSyslog).not.toContain(siteId)
  expect(displayedSyslog).not.toContain(launchId)
  wrapper.unmount()
})

it('does not expose the temporary Heartbeat validation view from device management', async () => {
  const siteId = '9007199254740993'
  const launchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.find('[data-testid="integer-product-heartbeat-tab"]').exists()).toBe(false)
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

const exactDevice = { device_id: '9007199254740994', name: 'Synthetic switch', kind: 'switch', org_id: null, retired: false }
const relatedPage = <T,>(items: T[]) => ({ items, has_more: false, next_cursor: null })
const scopeA = { site_id: '9007199254740993', launch_id: 'a'.repeat(32) }
const scopeB = { site_id: '9007199254740995', launch_id: 'b'.repeat(32) }
const exactDetail = {
  ...scopeA, device: exactDevice, controller_id: null,
  addresses: relatedPage([{ address_id: 1, role: 'PRIMARY', address: '192.0.2.1' }]),
  ports: relatedPage([{ port_id: '9007199254740997', name: 'Synthetic port' }]),
}

it.each(['saved','stale'] as const)('keeps device organization edit open until exact readback is %s', async resultState => {
  const organization = { org_id: '88', parent_org_id: null, name: 'Target station', kind: 'station' }
  mocks.listIntegerCatalogDevices.mockResolvedValue({ ...scopeA, items: [exactDevice], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ ...scopeA, items: [organization, { ...organization, org_id: '89' }], next_cursor: null, has_more: false })
  mocks.updateIntegerCatalogDevice.mockResolvedValue({ ...scopeA, device_id: exactDevice.device_id })
  const changedDetail = { ...exactDetail, device: { ...exactDevice, org_id: '88' } }
  mocks.getIntegerCatalogDevice
    .mockResolvedValueOnce(exactDetail)
    .mockResolvedValueOnce(resultState === 'saved' ? changedDetail : exactDetail)
    .mockResolvedValueOnce(changedDetail)
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: scopeA.site_id, expectedLaunchId: scopeA.launch_id, persistentReadOnly: false },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('button.detail-link').trigger('click')
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '编辑设备')!.trigger('click')
  const editor = wrapper.get('section[aria-label="V2 设备编辑"]')
  expect(editor.get('option[value="88"]').text()).toBe('Target station · station (#88)')
  expect(editor.get('option[value="89"]').text()).toBe('Target station · station (#89)')
  await editor.findAll('select')[1]!.setValue('88')
  await editor.get('form').trigger('submit')
  await flushPromises()
  expect(mocks.updateIntegerCatalogDevice).toHaveBeenCalledWith(scopeA.site_id, exactDevice.device_id, expect.objectContaining({
    org_id: '88', expected_org_id: null,
  }))
  if (resultState === 'saved') {
    expect(wrapper.find('section[aria-label="V2 设备编辑"]').exists()).toBe(false)
    expect(mocks.getIntegerCatalogDevice).toHaveBeenCalledTimes(3)
  } else {
    expect(wrapper.find('section[aria-label="V2 设备编辑"]').exists()).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('设备组织关联读回与目标不一致')
    expect(editor.findAll('select')[1]!.element).toHaveProperty('value', '88')
    expect(mocks.getIntegerCatalogDevice).toHaveBeenCalledTimes(2)
  }
  wrapper.unmount()
})

function mountPersistent(persistentReadOnly = true) {
  mocks.listIntegerCatalogDevices.mockImplementation(async (site: string) => ({
    ...(site === scopeA.site_id ? scopeA : scopeB), ...relatedPage([exactDevice]),
  }))
  mocks.listIntegerCatalogOrganizations.mockImplementation(async (site: string) => ({
    ...(site === scopeA.site_id ? scopeA : scopeB), ...relatedPage([]),
  }))
  return mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: scopeA.site_id, expectedLaunchId: scopeA.launch_id, persistentReadOnly },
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
  expect(panel.text()).not.toContain('9007199254740996')
  expect(panel.text()).toContain('Synthetic port')
  expect(mocks.getIntegerCatalogDevice).toHaveBeenNthCalledWith(1, scopeA.site_id, exactDevice.device_id, { signal: expect.any(AbortSignal) })
  await panel.findAll('button').find(button => button.text() === '端口下一页')!.trigger('click')
  await flushPromises()
  expect(panel.text()).toContain('Next synthetic port')
  expect(panel.text()).toContain('192.0.2.1')
  expect(mocks.getIntegerCatalogDevice).toHaveBeenNthCalledWith(2, scopeA.site_id, exactDevice.device_id, { signal: expect.any(AbortSignal), afterPortId: '9007199254740997' })
  wrapper.unmount()
})

it('continues keyset paging past FIT-AP-only pages and hides FIT-AP creation from the top-level catalog', async () => {
  const fitApPage = { ...exactDevice, device_id: '99', name: 'AC child AP', kind: 'fit_ap' }
  const nextRows = [exactDevice, { ...exactDevice, device_id: '101', name: 'Synthetic AC', kind: 'ac' }]
  mocks.listIntegerCatalogDevices
    .mockResolvedValueOnce({ ...scopeA, items: Array.from({ length: 100 }, (_, index) => ({
      ...fitApPage, device_id: String(index + 1), name: 'AC child AP ' + String(index + 1),
    })), next_cursor: '100', has_more: true })
    .mockResolvedValueOnce({ ...scopeA, items: nextRows, next_cursor: null, has_more: false })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: scopeA.site_id, expectedLaunchId: scopeA.launch_id, persistentReadOnly: false },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('Synthetic switch')
  expect(wrapper.get('[data-testid="catalog-rows"]').text()).toContain('Synthetic AC')
  expect(wrapper.get('[data-testid="catalog-rows"]').text()).not.toContain('AC child AP')
  expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(1, scopeA.site_id, expect.objectContaining({ limit: 100 }))
  expect(mocks.listIntegerCatalogDevices).toHaveBeenNthCalledWith(2, scopeA.site_id, expect.objectContaining({ limit: 100, afterId: '100' }))
  await wrapper.get('button.device-create').trigger('click')
  const editor = wrapper.get('section[aria-label]')
  expect(editor.find('option[value="fit_ap"]').exists()).toBe(false)
  wrapper.unmount()
})

it('does not expose an FIT-AP detail entry or duplicate optical panel from the top-level catalog', async () => {
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ ...scopeA, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogDevices.mockResolvedValue({ ...scopeA, items: [
    { ...exactDevice, name: 'AC child AP', kind: 'fit_ap' },
  ], next_cursor: null, has_more: false })
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: scopeA.site_id, expectedLaunchId: scopeA.launch_id },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  expect(wrapper.get('.table-host').text()).not.toContain('AC child AP')
  expect(wrapper.find('button.detail-link').exists()).toBe(false)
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


it('refuses mixing historical address roles across pages and clears stale chart after revocation', async () => {
  const siteId = '41', launchId = 'b'.repeat(32), priorLaunchId = 'a'.repeat(32)
  mocks.listIntegerCatalogDevices.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  mocks.listIntegerCatalogOrganizations.mockResolvedValue({ site_id: siteId, launch_id: launchId, items: [], next_cursor: null, has_more: false })
  const base = { site_id: siteId, launch_id: launchId, prior_launch_id: priorLaunchId, task_id: 7, session_id: 8 }
  const first = { ...base, has_more: true, next_cursor: 0, target: { device_id: 11, address_id: 21, role: 'PRIMARY', approved_address: null },
    facts: [{ probe_sequence: 0, received_at: '2026-12-22T00:00:00Z', outcome: 'REPLY', rtt_ms: 0, raw_receipt_sha256: 'a'.repeat(64) }] }
  mocks.getIntegerQuickPingHistory.mockResolvedValueOnce(first)
    .mockResolvedValueOnce({ ...base, has_more: false, next_cursor: null, target: { device_id: 11, address_id: 22, role: 'BACKUP', approved_address: null },
      facts: [{ probe_sequence: 1, received_at: '2026-12-22T00:00:01Z', outcome: 'NO_REPLY', rtt_ms: null, raw_receipt_sha256: 'a'.repeat(64) }] })
    .mockResolvedValueOnce(first)
    .mockRejectedValueOnce(new ApiRequestError('revoked', 403))
  const wrapper = mount(V2IntegerDeviceManagementView, {
    props: { expectedSiteId: siteId, expectedLaunchId: launchId, persistentReadOnly: true, productSurface: true },
    global: { stubs: { NcDataTable: tableStub, 'el-alert': true, 'el-empty': true, 'el-skeleton': true } },
  })
  await flushPromises()
  await wrapper.get('[aria-label="prior launch ID"]').setValue(priorLaunchId)
  await wrapper.get('[aria-label="prior task ID"]').setValue('7')
  await wrapper.get('[aria-label="prior session ID"]').setValue('8')
  const form = wrapper.get('form.quick-ping-history-query')
  const next = () => form.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
  await form.trigger('submit')
  await flushPromises()
  expect(wrapper.get('[data-testid="quick-ping-rtt-range"]').text()).toBe('0 ms')
  await next()
  await flushPromises()
  expect(wrapper.find('[data-testid="integer-quick-ping-prior-history-table"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-error"]').text()).toContain('上一页不一致')
  await form.trigger('submit')
  await flushPromises()
  await next()
  await flushPromises()
  expect(wrapper.find('[data-testid="integer-quick-ping-prior-history-table"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="integer-quick-ping-prior-history-state"]').text()).toContain('授权不可用')
  expect(mocks.startIntegerQuickPing).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('leaves trackside AP and unattended to their mature routes, not the temporary Catalog tabs', async () => {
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
  expect(wrapper.find('[data-testid="integer-product-trackside-ap-tab"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="integer-product-unattended-tab"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="scoped-unattended"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="integer-product-catalog-tab"]').attributes('aria-selected')).toBe('true')
  expect(mocks.listIntegerCatalogDevices).toHaveBeenCalled()
  expect(mocks.listIntegerCatalogOrganizations).toHaveBeenCalled()
  wrapper.unmount()
})
