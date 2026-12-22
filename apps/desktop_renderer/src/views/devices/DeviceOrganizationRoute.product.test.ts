// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, expect, it, vi } from 'vitest'
import DeviceRoute from './DeviceManagementRouteView.vue'
import OrganizationRoute from '../rail-transit/RailTransitInfrastructureView.vue'
import { setSiteContextMode } from '../../stores/siteContext'

const m = vi.hoisted(() => ({
  runtime: vi.fn(), listen: vi.fn(), request: vi.fn(), observer: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: m.runtime, onPlatformRuntimeStatusChanged: m.listen }))
vi.mock('../../api/client', () => ({ apiRequest: m.request, apiErrorDetail: () => ({ status: 500 }) }))
vi.mock('../../workspace/device-inventory-events', () => ({ observeDeviceInventoryChanged: m.observer }))
vi.mock('./DeviceManagementView.vue', () => ({ default: { template: '<div data-testid="legacy-device" />' } }))
vi.mock('./V2IntegerDeviceManagementView.vue', () => ({ default: { template: '<div data-testid="test-device" />' } }))
vi.mock('../../components/rail-transit/base-data/InfrastructureWorkbench.vue', () => ({
  default: { template: '<div data-testid="legacy-organization" />' },
}))

const launchA = 'a'.repeat(32), launchB = 'b'.repeat(32), launchA2 = 'c'.repeat(32)
const targetA = '9007199254740993', otherA = '9007199254740994'
const siteA = '8', siteB = '9'
let boundSite = siteA, boundLaunch = launchA
const listeners = new Set<(value: { state: string }) => void>()
function bind(site: string, launch: string) {
  boundSite = site; boundLaunch = launch
  m.runtime.mockReturnValue({ hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: { siteId: site, launchId: launch } })
}
function emitState(state: string) {
  for (const listener of [...listeners]) listener({ state })
}
const rows = (site: string) => [
  { org_id: 1, parent_org_id: null, kind: 'line', name: site === siteA ? 'Line A' : 'Line B' },
  { org_id: targetA, parent_org_id: 1, kind: 'station', name: 'Same name' },
  { org_id: otherA, parent_org_id: 1, kind: 'station', name: 'Same name' },
]
let resolveWrite: ((result: unknown) => void) | undefined
beforeEach(() => {
  vi.clearAllMocks()
  listeners.clear()
  setSiteContextMode('v2-product')
  bind(siteA, launchA)
  resolveWrite = undefined
  m.listen.mockImplementation(listener => { listeners.add(listener); return () => listeners.delete(listener) })
  m.request.mockImplementation((path: string, options?: { method?: string }) => {
    const url = new URL(path, 'http://127.0.0.1:8123')
    const scope = { site_id: boundSite, launch_id: boundLaunch }
    const page = (items: unknown[]) => ({ ...scope, items, next_cursor: null, has_more: false })
    const device = { device_id: '11', name: boundSite === siteA ? 'Device A' : 'Device B',
      kind: 'switch', org_id: otherA, retired: false, primary_address: '192.0.2.1', backup_address: null }
    if (url.pathname === '/api/v2/integer/ready') return Promise.resolve({ ...scope,
      model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly', status: 'ready', write_enabled: true })
    if (url.searchParams.get('site_id') !== boundSite) return Promise.reject(new Error('wrong site'))
    if (url.pathname === '/api/v2/integer/catalog/organizations') {
      if (options?.method === 'POST') return new Promise(resolve => { resolveWrite = resolve })
      return Promise.resolve(page(rows(boundSite)))
    }
    if (url.pathname === '/api/v2/integer/catalog/site-profile') return Promise.resolve({ ...scope, site_profile: {
      site_id: boundSite, display_name: boundSite === siteA ? 'Site A' : 'Site B', line_org_id: 1 } })
    if (url.pathname === '/api/v2/integer/catalog/devices') return Promise.resolve(page(
      !url.searchParams.has('org_id') || url.searchParams.get('org_id') === otherA ? [device] : [],
    ))
    if (url.pathname === '/api/v2/integer/catalog/devices/11') return Promise.resolve({ ...scope, device,
      controller_id: null, controller_name: null, addresses: page([{address_id: 2, role:'PRIMARY', address:'192.0.2.1'}]),
      ports: page([]), fit_aps: page([]) })
    return Promise.reject(new Error('unexpected legacy API: ' + path))
  })
})

async function open() {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/network/devices', name: 'device-management', component: DeviceRoute },
    { path: '/rail-transit/infrastructure', name: 'rail-transit-infrastructure', component: OrganizationRoute },
  ] })
  await router.push('/network/devices'); await router.isReady()
  const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router],
    directives: { loading: () => undefined }, stubs: {
      DeviceGroupPanel: { props: ['organizationTree'], emits:['select'], template:
        '<aside v-if="organizationTree.length"><button v-for="(node,index) in organizationTree[0].children" :data-testid="\'org-\'+index" @click="$emit(\'select\',[node.id])">{{node.label}}</button></aside>' },
      DevicePaneDivider: true,
      NcDataTable: { props:['data'], template:'<div v-for="row in data" :key="row.device_id"><div>{{row.name}}</div><slot name="cell-actions" :row="row"/></div>' },
      ContextPanel: { template:'<aside><slot/></aside>' },
      'el-button': { props:['disabled'], emits:['click'], template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
      'el-select': true, 'el-option': true, 'el-dropdown': true, 'el-dropdown-menu': true, 'el-dropdown-item': true,
      'el-alert': {props:['title'], template:'<div>{{title}}</div>'}, 'el-empty': true, 'el-skeleton': true, 'el-tag': true,
      'el-dialog': {props:['modelValue'], template:'<section v-if="modelValue"><slot/><slot name="footer"/></section>'},
      'el-form': {template:'<form><slot/></form>'}, 'el-form-item': {template:'<div><slot/></div>'},
      'el-input': {props:['modelValue'], emits:['update:modelValue'], template:'<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
      'el-tree-select': true,
    } } })
  await flushPromises()
  return { wrapper, router }
}

it('navigates actual mature routes by integer identity and rejects old positioning and writes across A→B→A', async () => {
  const { wrapper, router } = await open()
  async function click(label: string) {
    const button = wrapper.findAll('button').find(item => item.text() === label)
    expect(button).toBeDefined()
    await button!.trigger('click'); await flushPromises()
  }
  expect(wrapper.text()).toContain('Device A')
  await click('详情')
  await click('查看所属组织')
  expect(router.currentRoute.value.name).toBe('rail-transit-infrastructure')
  expect(router.currentRoute.value.query.org_id).toBe(otherA)
  expect(wrapper.get('button[aria-pressed="true"]').text()).toBe('节点信息')
  expect(wrapper.text()).toContain('Same name')
  expect(wrapper.text()).not.toContain(otherA)
  expect(m.request.mock.calls.some(([path]) => String(path).includes('org_id=' + otherA))).toBe(true)
  await wrapper.get('[data-testid="org-0"]').trigger('click')
  await flushPromises()
  expect(m.request.mock.calls.some(([path]) => String(path).includes('org_id=' + targetA))).toBe(true)
  await click('新增节点')
  await wrapper.get('input[aria-label="组织名称"]').setValue('Pending A')
  await click('保存')
  const writes = () => m.request.mock.calls.filter(([, options]) => options?.method === 'POST')
  expect(writes()).toHaveLength(1)
  // Main starts safely rebinding. The pending old POST is not undone, but its
  // delayed receipt cannot show success, select a node, or dispatch again in B.
  emitState('starting'); await flushPromises()
  expect(wrapper.text()).not.toContain('Pending A')
  bind(siteB, launchB); emitState('ready'); await flushPromises()
  expect(wrapper.text()).toContain('Site B')
  expect(wrapper.text()).toContain('组织定位已过期')
  resolveWrite?.({ site_id: siteA, launch_id: launchA, org_id: '99' }); await flushPromises()
  expect(wrapper.text()).not.toContain('已新增组织并重新读取实际资料')
  expect(writes()).toHaveLength(1)
  emitState('starting'); bind(siteA, launchA2); emitState('ready'); await flushPromises()
  expect(wrapper.text()).toContain('Site A')
  expect(wrapper.text()).toContain('组织定位已过期')
  expect(wrapper.text()).not.toContain('Pending A')
  // Re-enter devices with a temporarily unavailable product binding. It must
  // show the unavailable state rather than fallback to any legacy or TEST page.
  await router.push('/network/devices'); await flushPromises()
  expect(wrapper.text()).toContain('Device A')
  emitState('starting')
  m.runtime.mockReturnValue({ hostType: 'electron', apiBaseUrl: '' })
  emitState('ready'); await flushPromises()
  expect(wrapper.find('.device-management-runtime-error').exists()).toBe(true)
  expect(wrapper.find('[data-testid="legacy-device"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="test-device"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="legacy-organization"]').exists()).toBe(false)
  expect(m.request.mock.calls.every(([path]) => String(path).startsWith('/api/v2/integer/'))).toBe(true)
  expect(m.observer).not.toHaveBeenCalled()
  wrapper.unmount()
})
