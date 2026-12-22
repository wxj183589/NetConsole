// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  v2Product: false,
  legacyList: vi.fn(),
  legacyGet: vi.fn(),
  legacySamples: vi.fn(),
  legacyStart: vi.fn(),
  legacyStop: vi.fn(),
  legacyStopTarget: vi.fn(),
  onPlatformRuntimeStatusChanged: vi.fn(() => () => undefined),
}))

vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => mocks.v2Product }))
vi.mock('../../platform/runtime', () => ({ onPlatformRuntimeStatusChanged: mocks.onPlatformRuntimeStatusChanged }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true, isFeatureVisible: () => true }))
vi.mock('../../api/groundUnattended', () => ({
  listGroundQuickPing: mocks.legacyList,
  getGroundQuickPing: mocks.legacyGet,
  getGroundQuickPingSamples: mocks.legacySamples,
  startGroundQuickPing: mocks.legacyStart,
  stopGroundQuickPing: mocks.legacyStop,
  stopGroundQuickPingTarget: mocks.legacyStopTarget,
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
vi.mock('./GroundUnattendedView.vue', () => ({
  __esModule: true,
  __isTeleport: false,
  __isKeepAlive: false,
  __v_isVNode: false,
  name: 'GroundUnattendedView',
  default: { __isTeleport: false, __isKeepAlive: false, template: '<div data-testid="legacy-ground" />' },
}))

import GroundUnattendedEntry from './GroundUnattendedEntry.vue'

beforeEach(() => {
  vi.clearAllMocks()
  mocks.v2Product = true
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

  it.each(['heartbeat', 'syslog'])('leaves the %s route explicitly unavailable until its mature page is ready', async (tab) => {
    const wrapper = mount(GroundUnattendedEntry, { props: { initialTab: tab } })
    await vi.waitFor(() => expect(wrapper.find('[data-testid="v2-unavailable"]').exists()).toBe(true))

    expect(wrapper.findComponent({ name: 'MatureQuickPingPage' }).exists()).toBe(false)
    expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(false)
    expect(mocks.legacyList).not.toHaveBeenCalled()
    expect(mocks.legacyGet).not.toHaveBeenCalled()
    expect(mocks.legacySamples).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
