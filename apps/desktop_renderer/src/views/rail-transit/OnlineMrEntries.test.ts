// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { siteContextMode } from '../../stores/siteContext'
import OnlineMrAnalysisEntry from './OnlineMrAnalysisEntry.vue'
import OnlineMrRealtimeEntry from './OnlineMrRealtimeEntry.vue'

const runtime = vi.hoisted(() => ({ productBound: false }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({
    hostType: 'electron',
    integerPersistentReadOnly: runtime.productBound ? { siteId: '1', launchId: 'launch' } : undefined,
  }),
}))
vi.mock('../../stores/siteContext', async () => ({ siteContextMode: (await import('vue')).ref('legacy') }))
vi.mock('./NativeMrArchiveWorkspace.vue', () => ({ __esModule: true, default: { template: '<div data-view="native" />' } }))
vi.mock('./NativeMrRealtimeWorkspace.vue', () => ({ default: { template: '<div data-view="native" />' } }))
vi.mock('./OnlineMrAnalysisView.vue', () => ({ __esModule: true, default: { template: '<div data-view="legacy" />' } }))
vi.mock('./OnlineMrRealtimeView.vue', () => ({ __esModule: true, default: { template: '<div data-view="legacy" />' } }))

afterEach(() => {
  vi.unstubAllEnvs()
  runtime.productBound = false
  siteContextMode.value = 'legacy'
})

describe.each([
  ['archive', OnlineMrAnalysisEntry],
  ['realtime', OnlineMrRealtimeEntry],
] as const)('MR %s entry', (_name, entry) => {
  it('opens the native workspace in a Product build before the runtime binds', async () => {
    vi.stubEnv('MODE', 'v2-product')
    const wrapper = mount(entry)
    try {
      await vi.dynamicImportSettled()
      expect(wrapper.find('[data-view="native"]').exists()).toBe(true)
      expect(wrapper.find('[data-view="legacy"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it.each(['test', 'development'])('keeps the legacy route in unbound %s mode', async mode => {
    vi.stubEnv('MODE', mode)
    const wrapper = mount(entry)
    try {
      await vi.dynamicImportSettled()
      expect(wrapper.find('[data-view="legacy"]').exists()).toBe(true)
      expect(wrapper.find('[data-view="native"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('opens the native workspace when the runtime is Product-bound', async () => {
    runtime.productBound = true
    const wrapper = mount(entry)
    try {
      await vi.dynamicImportSettled()
      expect(wrapper.find('[data-view="native"]').exists()).toBe(true)
      expect(wrapper.find('[data-view="legacy"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('keeps the native route after the Product site context is cleared', async () => {
    const wrapper = mount(entry)
    try {
      await vi.dynamicImportSettled()
      expect(wrapper.find('[data-view="legacy"]').exists()).toBe(true)
      siteContextMode.value = 'v2-product'
      await vi.dynamicImportSettled()
      expect(wrapper.find('[data-view="native"]').exists()).toBe(true)
      siteContextMode.value = 'legacy'
      await flushPromises()
      expect(wrapper.find('[data-view="native"]').exists()).toBe(true)
      expect(wrapper.find('[data-view="legacy"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })
})
