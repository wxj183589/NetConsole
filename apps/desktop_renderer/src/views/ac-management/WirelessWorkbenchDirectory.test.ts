// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import WirelessWorkbenchView from './WirelessWorkbenchView.vue'
const mocks = vi.hoisted(() => ({ request: vi.fn(), runtime: { integerPersistentReadOnly: { siteId: '8', launchId: 'a'.repeat(32) } } as any, feature: false }))
vi.mock('../../api/client', () => ({ apiRequest: mocks.request }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => mocks.feature }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => mocks.runtime, onPlatformRuntimeStatusChanged: () => () => {} }))
vi.mock('../../stores/siteContext', () => ({ siteContextMode: ref('v2-product'), siteContextState: ref('ready'), activeSiteContext: ref({ siteId: '8', revision: 'a'.repeat(32) }) }))
vi.mock('./AcManagementView.vue', () => ({ default: { template: '<div data-testid="ordinary">ordinary</div>' } }))
vi.mock('./AcControllersView.vue', () => ({ default: { template: '<div data-testid="legacy">legacy</div>' } }))
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
const ready = { model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly', site_id: 8, launch_id: 'a'.repeat(32), site_schema: 4, write_enabled: false, metadata_edit_enabled: false }
const ap = { entity_kind: 'FIT_AP', fit_ap_id: 1, ac_id: 1, name: '独立 AP', retired: false }
const render = () => mount(WirelessWorkbenchView, { global: { stubs: {
  ElButton: { template: '<button><slot /></button>' },
  NcDataTable: { props: ['data'], template: '<div><div v-for="row in data"><slot name="cell-name" :row="row" /></div></div>' },
  NcFloatingWindow: { template: '<section><slot /></section>' },
} } })
async function settled() { await flushPromises(); await vi.dynamicImportSettled(); await flushPromises(); await nextTick() }
beforeEach(() => {
  mocks.request.mockReset(); mocks.feature = false
  mocks.runtime = { integerPersistentReadOnly: { siteId: '8', launchId: ready.launch_id } }
  siteContextMode.value = 'v2-product'; siteContextState.value = 'ready'; activeSiteContext.value = { siteId: '8', revision: ready.launch_id, displayName: '' }
  mocks.request.mockImplementation(async (url: string) => {
    if (url === '/api/v2/integer/ready') return ready
    if (url.includes('/catalog/devices?')) return { site_id: 8, launch_id: ready.launch_id, items: [{ device_id: 1, name: 'AC 一', kind: 'ac', org_id: null, retired: false }], has_more: false, next_cursor: null }
    if (url.includes('/acs/1/fit-aps/1?')) return { site_id: 8, launch_id: ready.launch_id, ...ap }
    if (url.includes('/acs/1/fit-aps?')) return { site_id: 8, launch_id: ready.launch_id, items: [ap], next_after_fit_ap_id: null }
    throw new Error('unexpected URL ' + url)
  })
})
it('uses the actual workbench entry to list AC then typed independent AP and detail, never ordinary detail or writes', async () => {
  const w = render(); await settled()
  expect(w.find('[data-testid="split-wireless-directory"]').exists()).toBe(true)
  await w.findAll('button').find(b => b.text().includes('AC 一'))!.trigger('click'); await settled()
  await w.findAll('button').find(b => b.text() === '独立 AP')!.trigger('click'); await settled()
  expect(w.get('[data-testid="fit-ap-entity-detail"]').text()).toContain('FIT_AP')
  expect(mocks.request.mock.calls.some(([url]) => url.includes('/catalog/devices/1'))).toBe(false)
  expect(mocks.request.mock.calls.every(([, options]) => !options?.method || options.method === 'GET')).toBe(true)
  w.unmount()
})
it.each([{ site_id: 9 }, { launch_id: 'b'.repeat(32) }, { site_schema: 5 }, { site_schema: 4, write_enabled: true }])('blocks unmatched or unsupported ready %j without ordinary fallback', async patch => {
  mocks.request.mockResolvedValue({ ...ready, ...patch })
  const w = render(); await settled()
  expect(w.find('[data-testid="ordinary"]').exists()).toBe(false)
  expect(w.find('[data-testid="split-wireless-directory"]').exists()).toBe(false)
  expect(mocks.request).toHaveBeenCalledTimes(1); w.unmount()
})
it.each([3, undefined])('keeps pre-split native behavior for ready schema %s', async schema => {
  mocks.request.mockResolvedValue({ ...ready, site_schema: schema })
  const w = render(); await settled(); expect(w.find('[data-testid="ordinary"]').exists()).toBe(true); w.unmount()
})
it('does not infer split capability from a failed ready call', async () => {
  mocks.request.mockRejectedValue(Object.assign(new Error('missing'), { status: 404 }))
  const w = render(); await settled(); expect(w.find('[data-testid="ordinary"]').exists()).toBe(false); expect(mocks.request).toHaveBeenCalledTimes(1); w.unmount()
})
it('rejects AC rows of ordinary same-number non-AC kind before exposing an AP selector', async () => {
  mocks.request.mockImplementation(async (url: string) => url.endsWith('/ready') ? ready : { site_id: 8, launch_id: ready.launch_id, items: [{ device_id: 1, kind: 'switch', name: 'wrong', retired: false }], has_more: false, next_cursor: null })
  const w = render(); await settled(); expect(w.text()).toContain('未知不代表'); expect(w.text()).not.toContain('wrong'); w.unmount()
})
it('unmounts old AP directory immediately on site switch', async () => {
  const w = render(); await settled(); await w.findAll('button').find(b => b.text().includes('AC 一'))!.trigger('click'); await settled()
  siteContextState.value = 'switching'; await settled()
  expect(w.find('[data-testid="fit-ap-entity-catalog"]').exists()).toBe(false); w.unmount()
})
it('preserves legacy entry without issuing integer requests', async () => {
  mocks.runtime = {}; siteContextMode.value = 'legacy'
  const w = render(); await settled(); expect(w.find('[data-testid="legacy"]').exists()).toBe(true); expect(mocks.request).not.toHaveBeenCalled(); w.unmount()
})
