// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import View from './RailTransitInfrastructureView.vue'

const m = vi.hoisted(() => ({
  runtime: vi.fn(), ready: vi.fn(), profile: vi.fn(), organizations: vi.fn(), list: vi.fn(), detail: vi.fn(),
  legacyRefresh: vi.fn(), legacyObserver: vi.fn(), observe: vi.fn(), create: vi.fn(), update: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: m.runtime, onPlatformRuntimeStatusChanged: m.observe }))
vi.mock('../../api/v2IntegerCatalog', () => ({
  getIntegerRuntimeReady: m.ready, getIntegerCatalogSiteProfile: m.profile, listIntegerCatalogOrganizations: m.organizations,
  updateIntegerCatalogDevice: m.update,
}))
vi.mock('../../api/v2OrganizationInventory', () => ({ createIntegerCatalogOrganization: m.create }))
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

async function open(query = "") {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/rail-transit/infrastructure', component: View }] })
  await router.push('/rail-transit/infrastructure' + query); await router.isReady()
  return mount(View, { global: { plugins: [router], directives: { loading: () => undefined }, stubs: {
    DeviceGroupPanel: { props: ['organizationTree'], emits: ['select'], template: '<aside><button data-testid="station" @click="$emit(\'select\',[organizationTree[0].children[0].id])">{{organizationTree[0]?.children[0]?.label}}</button></aside>' },
    NcDataTable: { props: ['data'], template: '<div v-for="row in data" :key="row.device_id">{{row.name}} · {{row.primary_address}}<slot name="cell-actions" :row="row"/></div>' },
    ContextPanel: { template: '<aside><slot/></aside>' },
    'el-button': { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
    'el-select': true, 'el-option': true, 'el-alert': { props: ['title'], template: '<div>{{title}}</div>' }, 'el-empty': true, 'el-skeleton': true, 'el-tag': true,
    'el-dialog': { props: ['modelValue'], template: '<section v-if="modelValue"><slot/><slot name="footer"/></section>' },
    'el-form': { template: '<form><slot/></form>' }, 'el-form-item': { template: '<div><slot/></div>' },
    'el-tree-select': { props: ['modelValue','data'], emits:['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><option value="">未分组</option><template v-for="root in data"><option :value="root.id">{{root.label}}</option><option v-for="child in root.children" :value="child.id">{{child.label}}</option></template></select>' },
    'el-input': { props: ['modelValue'], emits: ['update:modelValue'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>' },
  } } })
}

function button(wrapper: Awaited<ReturnType<typeof open>>, label: string) {
  return wrapper.findAll('button').find(item => item.text() === label)!
}
async function enterCreate(wrapper: Awaited<ReturnType<typeof open>>) {
  await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
  await button(wrapper, '新增节点').trigger('click')
  await wrapper.get('input[aria-label="组织名称"]').setValue('New Station')
}

describe('mature native organization workspace', () => {
  it('resolves the scoped organization deep link only after trusted organization GET, by actual name not an ID field', async () => {
    const wrapper = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    expect(m.list.mock.lastCall?.[1].organization).toBe(highId)
    expect(wrapper.get('button[aria-pressed="true"]').text()).toBe('节点信息')
    expect(wrapper.text()).toContain('Demo Station')
    expect(wrapper.text()).not.toContain(highId)
    wrapper.unmount()
  })
  it('rejects another launch and nonexistent organization rather than silently selecting a numeric collision', async () => {
    const stale = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + 'b'.repeat(32))
    await flushPromises()
    expect(stale.text()).toContain('组织定位已过期')
    expect(m.list.mock.calls.every(call => call[1].organization === '')).toBe(true)
    stale.unmount()
    m.list.mockClear()
    const missing = await open('?org_id=999&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    expect(missing.text()).toContain('当前局点未找到所选组织')
    expect(m.list.mock.calls.every(call => call[1].organization === '')).toBe(true)
    missing.unmount()
  })
  it('requires actual write readiness and confirms a new real integer organization by scoped paginated GET', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    const id = '9007199254740996'
    m.create.mockImplementation(async () => {
      m.organizations.mockResolvedValue(pages([...orgRows, { org_id: id, parent_org_id: highId, kind: 'station', name: 'New Station' }]))
      return { ...scope, org_id: id }
    })
    const wrapper = await open(); await flushPromises()
    await enterCreate(wrapper)
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(1)
    expect(m.create).toHaveBeenCalledWith(site, { name: 'New Station', kind: 'station', parent_id: highId })
    expect(m.organizations.mock.calls.length).toBeGreaterThan(1)
    expect(m.list.mock.lastCall?.[1].organization).toBe(id)
    expect(wrapper.text()).toContain('已新增组织并重新读取实际资料')
    expect(wrapper.text()).toContain('New Station')
    expect(wrapper.text()).not.toContain(id)
    wrapper.unmount()
  })
  it('disables organization creation when runtime lacks explicit write permission and refuses stale approval before dispatch', async () => {
    const noWriter = await open(); await flushPromises()
    expect(button(noWriter, '新增节点').attributes('disabled')).toBeDefined()
    expect(m.create).not.toHaveBeenCalled()
    noWriter.unmount()
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    const wrapper = await open(); await flushPromises()
    await enterCreate(wrapper)
    m.ready.mockResolvedValue({ ...ready, write_enabled: true, launch_id: 'b'.repeat(32) })
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('没有组织写入授权')
    wrapper.unmount()
  })
  it('moves only a real device organization using the shared native writer, preserving identity and address readback', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    const wrapper = await open(); await flushPromises()
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    await button(wrapper, '调整归属').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('Demo Line / Demo Station')
    const oldDetail = await m.detail.mock.results[0].value
    m.update.mockImplementationOnce(async () => {
      m.detail.mockResolvedValue({ ...oldDetail, device: { ...row, org_id: 1 } })
      m.list.mockResolvedValue(pages([]))
      return { ...scope, device_id: row.device_id }
    })
    await wrapper.get('select[aria-label="目标组织"]').setValue('1')
    await button(wrapper, '保存归属').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledTimes(1)
    expect(m.update).toHaveBeenCalledWith(site, row.device_id, { name: row.name, kind: row.kind, org_id: 1 })
    expect(m.detail.mock.calls.length).toBeGreaterThanOrEqual(3)
    expect(m.list.mock.lastCall?.[1].organization).toBe(highId)
    expect(wrapper.find('select[aria-label="目标组织"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain(row.device_id)
    wrapper.unmount()
  })
  it('does not move a stale device or write with revoked native readiness', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    const wrapper = await open(); await flushPromises()
    await button(wrapper, '调整归属').trigger('click'); await flushPromises()
    await wrapper.get('select[aria-label="目标组织"]').setValue('1')
    const oldDetail = await m.detail.mock.results[0].value
    m.detail.mockResolvedValueOnce({ ...oldDetail, device: { ...row, name: 'Concurrently changed' } })
    await button(wrapper, '保存归属').trigger('click'); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('设备或组织资料已变化')
    m.ready.mockResolvedValue({ ...ready, write_enabled: false })
    await button(wrapper, '保存归属').trigger('click'); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('当前运行范围未授权写入')
    wrapper.unmount()
  })
  it('keeps move unavailable when the current persistent owner is read-only', async () => {
    const wrapper = await open(); await flushPromises()
    expect(button(wrapper, '调整归属').attributes('disabled')).toBeDefined()
    expect(m.update).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('never repeats an unconfirmed write or reports creation without matching fresh organization data', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    m.create.mockResolvedValue({ ...scope, org_id: '9007199254740996' })
    const wrapper = await open(); await flushPromises()
    await enterCreate(wrapper)
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('组织新增结果未确认')
    expect(wrapper.text()).not.toContain('已新增组织并重新读取实际资料')
    expect(wrapper.find('input[aria-label="组织名称"]').exists()).toBe(false)
    wrapper.unmount()
  })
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
