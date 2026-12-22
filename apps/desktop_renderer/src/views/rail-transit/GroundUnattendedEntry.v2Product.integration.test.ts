// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  v2Product: false,
  getRuntimeConfig: vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
  getIntegerQuickPingApprovedTarget: vi.fn(),
  listIntegerCatalogDevices: vi.fn(),
  getIntegerCatalogDevice: vi.fn(),
  legacyList: vi.fn(),
  legacyGet: vi.fn(),
  legacySamples: vi.fn(),
  legacyStart: vi.fn(),
  legacyStop: vi.fn(),
  legacyStopTarget: vi.fn(),
  onPlatformRuntimeStatusChanged: vi.fn(() => () => undefined),
}))

vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => mocks.v2Product }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: mocks.getRuntimeConfig,
  onPlatformRuntimeStatusChanged: mocks.onPlatformRuntimeStatusChanged,
}))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true, isFeatureVisible: () => true }))
vi.mock('../../api/groundUnattended', () => ({
  listGroundQuickPing: mocks.legacyList,
  getGroundQuickPing: mocks.legacyGet,
  getGroundQuickPingSamples: mocks.legacySamples,
  startGroundQuickPing: mocks.legacyStart,
  stopGroundQuickPing: mocks.legacyStop,
  stopGroundQuickPingTarget: mocks.legacyStopTarget,
}))
vi.mock('../../api/v2IntegerCatalog', () => ({
  getIntegerRuntimeReady: mocks.getIntegerRuntimeReady,
  getIntegerQuickPingApprovedTarget: mocks.getIntegerQuickPingApprovedTarget,
  listIntegerCatalogDevices: mocks.listIntegerCatalogDevices,
  getIntegerCatalogDevice: mocks.getIntegerCatalogDevice,
  getIntegerQuickPingHistory: vi.fn(),
  startIntegerQuickPing: vi.fn(),
}))
vi.mock('./QuickPingPage.vue', () => ({
  __esModule: true,
  __isTeleport: false,
  __isKeepAlive: false,
  __v_isVNode: false,
  name: 'QuickPingPage',
  default: defineComponent({
    name: 'MatureQuickPingPage',
    props: { trains: { type: Array, required: true }, active: { type: Boolean, required: true } },
    template: '<div data-testid="v2-quick-ping" />',
  }),
}))
vi.mock('../V2ProductUnavailableView.vue', () => ({
  __esModule: true,
  __isTeleport: false,
  __isKeepAlive: false,
  __v_isVNode: false,
  name: 'V2ProductUnavailableView',
  default: defineComponent({
    name: 'V2ProductUnavailable',
    template: '<div data-testid="v2-unavailable" />',
  }),
}))
vi.mock('../../components/ground-unattended/QuickPingChart.vue', () => ({ default: { template: '<div />' } }))
vi.mock('./GroundExecutionModes.vue', () => ({ default: { template: '<div data-testid="execution" />' } }))
vi.mock('../devices/V2IntegerHeartbeatView.vue', () => ({
  __esModule: true,
  default: defineComponent({
    name: 'MatureIntegerHeartbeat',
    props: { siteId: { type: String, required: true }, launchId: { type: String, required: true } },
    template: '<div data-testid="v2-heartbeat" />',
  }),
}))
vi.mock('../devices/V2IntegerSyslogView.vue', () => ({
  __esModule: true,
  default: defineComponent({
    name: 'MatureIntegerSyslog',
    props: { expectedSiteId: { type: String, required: true }, expectedLaunchId: { type: String, required: true } },
    template: '<div data-testid="v2-syslog" />',
  }),
}))
vi.mock('./GroundUnattendedView.vue', () => ({
  __esModule: true,
  __isTeleport: false,
  __isKeepAlive: false,
  __v_isVNode: false,
  name: 'GroundUnattendedView',
  default: { __isTeleport: false, __isKeepAlive: false, template: '<div data-testid="legacy-ground" />' },
}))

import { setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import GroundUnattendedEntry from './GroundUnattendedEntry.vue'

const scope = { siteId: '41', launchId: 'a'.repeat(32) }

beforeEach(() => {
  vi.clearAllMocks()
  mocks.v2Product = true
  mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: scope })
  mocks.getIntegerRuntimeReady.mockResolvedValue({
    profile: 'persistent-readonly', model: 'netconsole-v2-integer', schema_version: 1,
    status: 'ready', site_id: scope.siteId, launch_id: scope.launchId,
  })
  mocks.getIntegerQuickPingApprovedTarget.mockResolvedValue({
    model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId,
    launch_id: scope.launchId, device_id: '7', address_id: '11', role: 'PRIMARY',
    address: '127.0.0.1', configuration: { packet_size: 64, probe_count: 3, interval_ms: 200, timeout_ms: 1000 },
  })
  mocks.listIntegerCatalogDevices.mockResolvedValue({
    site_id: scope.siteId, launch_id: scope.launchId, items: [{ device_id: '7', name: 'Loopback', kind: 'other', org_id: null, retired: false }],
    next_cursor: null, has_more: false,
  })
  mocks.getIntegerCatalogDevice.mockResolvedValue({
    site_id: scope.siteId, launch_id: scope.launchId,
    device: { device_id: '7', name: 'Loopback', kind: 'other', org_id: null, retired: false },
    controller_id: null,
    addresses: { items: [{ address_id: '11', role: 'PRIMARY', address: '127.0.0.1' }], next_cursor: null, has_more: false },
    ports: { items: [], next_cursor: null, has_more: false },
  })
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: scope.siteId, display_name: 'V2 局点', revision: scope.launchId })
})

describe('GroundUnattendedEntry V2 product integration', () => {
  it('mounts the existing mature Quick Ping page and makes zero legacy ground API calls', async () => {
    const wrapper = mount(GroundUnattendedEntry, { props: { initialTab: 'quick-ping' } })
    await vi.waitFor(() => expect(wrapper.find('[data-testid="v2-quick-ping"]').exists()).toBe(true))
    await flushPromises()

    const quick = wrapper.findComponent({ name: 'MatureQuickPingPage' })
    expect(quick.exists()).toBe(true)
    expect(quick.props('active')).toBe(true)
    expect(quick.props('trains')).toEqual([])
    expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(false)
    expect(mocks.legacyList).not.toHaveBeenCalled()
    expect(mocks.legacyGet).not.toHaveBeenCalled()
    expect(mocks.legacySamples).not.toHaveBeenCalled()
    expect(mocks.legacyStart).not.toHaveBeenCalled()
    expect(mocks.legacyStop).not.toHaveBeenCalled()
    expect(mocks.legacyStopTarget).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps the established legacy parent for non-V2 runtime', async () => {
    mocks.v2Product = false
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron' })
    setSiteContextMode('legacy')
    const wrapper = mount(GroundUnattendedEntry, { props: { initialTab: '' } })
    await vi.waitFor(() => expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(true))
    await flushPromises()

    expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(true)
    expect(wrapper.find('.native-quick-ping-page').exists()).toBe(false)
    wrapper.unmount()
  })

  it('does not mount the legacy parent for an unsupported V2 tab', async () => {
    const wrapper = mount(GroundUnattendedEntry, { props: { initialTab: 'history' } })
    await vi.waitFor(() => expect(wrapper.find('[data-testid="v2-unavailable"]').exists()).toBe(true))

    expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(false)
    expect(mocks.legacyList).not.toHaveBeenCalled()
    expect(mocks.legacyGet).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('mounts R2 Heartbeat and Syslog only with the trusted product scope', async () => {
    const heartbeat = mount(GroundUnattendedEntry, { props: { initialTab: 'heartbeat' } })
    await vi.waitFor(() => expect(heartbeat.find('[data-testid="v2-heartbeat"]').exists()).toBe(true))
    expect(heartbeat.findComponent({ name: 'MatureIntegerHeartbeat' }).props()).toMatchObject(scope)
    heartbeat.unmount()

    const syslog = mount(GroundUnattendedEntry, { props: { initialTab: 'syslog' } })
    await vi.waitFor(() => expect(syslog.find('[data-testid="v2-syslog"]').exists()).toBe(true))
    expect(syslog.findComponent({ name: 'MatureIntegerSyslog' }).props()).toMatchObject({
      expectedSiteId: scope.siteId, expectedLaunchId: scope.launchId,
    })
    syslog.unmount()
  })
})
