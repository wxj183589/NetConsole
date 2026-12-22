// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import View from './RailTransitInfrastructureView.vue'

const m = vi.hoisted(() => ({
  runtime: vi.fn(), ready: vi.fn(), profile: vi.fn(), organizations: vi.fn(), list: vi.fn(), detail: vi.fn(),
  legacyRefresh: vi.fn(), legacyObserver: vi.fn(), observe: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: m.runtime, onPlatformRuntimeStatusChanged: m.observe }))
vi.mock('../../api/v2IntegerCatalog', () => ({
  getIntegerRuntimeReady: m.ready, getIntegerCatalogSiteProfile: m.profile, listIntegerCatalogOrganizations: m.organizations,
}))
vi.mock('../../api/v2DeviceInventory', () => ({ listIntegerInventory: m.list, getIntegerInventoryDetail: m.detail }))
vi.mock('../../stores/siteContext', async () => {
  const { ref } = await import('vue')
  return { activeSiteContext: ref(null), siteContextMode: ref('v2-product'), refreshSiteContext: m.legacyRefresh }
})
vi.mock('../../workspace/device-inventory-events', () => ({ observeDeviceInventoryChanged: m.legacyObserver }))
vi.mock('../../components/rail-transit/base-data/InfrastructureWorkbench.vue', () => ({
  default: { template: '<p data-testid="legacy">Legacy workspace</p>' },
}))
vi.mock('../../i18n/runtime', () => ({ t: (_key: string, fallback: string) => fallback }))

const launch = 'a'.repeat(32)
const site = '8'
const highId = '9007199254740993'
const orgRows = [
  { org_id: 1, parent_org_id: null, kind: 'line', name: 'Demo Line' },
  { org_id: highId, parent_org_id: 1, kind: 'station', name: 'Demo Station' },
]
const row = { device_id: '9007199254740994', name: 'Station Switch', kind: 'switch', org_id: highId, retired: false,
  primary_address: '192.0.2.1', backup_address: '198.51.100.8' }
const scope = { site_id: 8, launch_id: launch }
const ready = { ...scope, model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly' }
const profile = { ...scope, site_profile: { site_id: 8, display_name: 'Demo Site', line_org_id: 1 } }
const pages = (items: unknown[]) => ({ ...scope, items, next_cursor: null, has_more: false })
let onRuntime: (status: { state: string }) => void

beforeEach(() => {
  vi.clearAllMocks()
  m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: site, launchId: launch } })
  m.observe.mockImplementation(callback => { onRuntime = callback; return vi.fn() })
  m.ready.mockResolvedValue(ready); m.profile.mockResolvedValue(profile); m.organizations.mockResolvedValue(pages(orgRows)); m.list.mockResolvedValue(pages([row]))
  m.detail.mockResolvedValue({ ...scope, device: row, controller_id: null, controller_name: null,
    addresses: { items: [{ address_id: 3, role: 'PRIMARY', address: '192.0.2.1' }], next_cursor: null, has_more: false },
    ports: { items: [{ port_id: 4, name: 'GE1/0/1' }], next_cursor: null, has_more: false },
    fit_aps: { items: [], next_cursor: null, has_more: false },
  })
})

async function open() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/rail-transit/infrastructure', component: View }] })
  await router.push('/rail-transit/infrastructure'); await router.isReady()
  return mount(View, { global: { plugins: [router], directives: { loading: () => undefined }, stubs: {
    DeviceGroupPanel: { props: ['organizationTree'], emits: ['select'], template: '<aside><button data-testid="station" @click="$emit(\'select\',[organizationTree[0].children[0].id])">{{organizationTree[0]?.children[0]?.label}}</button></aside>' },
    NcDataTable: { props: ['data'], template: '<div v-for="row in data" :key="row.device_id">{{row.name}} · {{row.primary_address}}<slot name="cell-actions" :row="row"/></div>' },
    ContextPanel: { template: '<aside><slot/></aside>' },
    'el-button': { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
    'el-select': true, 'el-option': true, 'el-alert': { props: ['title'], template: '<div>{{title}}</div>' }, 'el-empty': true, 'el-skeleton': true, 'el-tag': true,
  } } })
}

describe('mature native organization workspace', () => {
  it('queries the real integer organization subtree, renders node information and navigates device detail without legacy APIs', async () => {
    const wrapper = await open()
    await flushPromises()
    expect(wrapper.find('.infrastructure-workbench').exists()).toBe(true)
    expect(wrapper.text()).toContain('Demo Site')
    expect(wrapper.text()).toContain('Station Switch')
    expect(wrapper.get('[data-testid="station"]').text()).toBe('Demo Station')
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    expect(m.list.mock.lastCall?.[1].organization).toBe(highId)
    const nodeTab = wrapper.findAll('button').find(button => button.text() === '节点信息')!
    await nodeTab.trigger('click')
    expect(wrapper.text()).toContain('上级组织')
    expect(wrapper.text()).toContain('Demo Line')
    const devicesTab = wrapper.findAll('button').find(button => button.text() === '设备列表')!
    await devicesTab.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '详情')!.trigger('click'); await flushPromises()
    expect(m.detail.mock.lastCall?.[1]).toBe(row.device_id)
    expect(wrapper.text()).toContain('GE1/0/1')
    expect(wrapper.text()).not.toContain(highId)
    expect(wrapper.find('[data-testid="legacy"]').exists()).toBe(false)
    expect(m.legacyRefresh).not.toHaveBeenCalled()
    expect(m.legacyObserver).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('clears a stopped or changed product binding, never mounting the legacy workspace', async () => {
    const wrapper = await open()
    await flushPromises()
    expect(wrapper.text()).toContain('Station Switch')
    onRuntime({ state: 'loading' }); await flushPromises()
    expect(wrapper.find('.infrastructure-workbench').exists()).toBe(false)
    m.runtime.mockReturnValue({ hostType: 'electron' })
    onRuntime({ state: 'ready' }); await flushPromises()
    expect(wrapper.text()).toContain('未获得受信局点范围')
    expect(wrapper.find('[data-testid="legacy"]').exists()).toBe(false)
    expect(m.legacyRefresh).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
