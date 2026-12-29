// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import SiteStorageView from '../settings/SiteStorageView.vue'
import NcConfirmDialog from '../../components/feedback/NcConfirmDialog.vue'
import DeviceRoute from './DeviceManagementRouteView.vue'
import OrganizationRoute from '../rail-transit/RailTransitInfrastructureView.vue'
import { setSiteContextMode } from '../../stores/siteContext'

const m = vi.hoisted(() => ({
  runtime: vi.fn(), listen: vi.fn(), request: vi.fn(), observer: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: m.runtime, onPlatformRuntimeStatusChanged: m.listen,
  getPlatformRuntimeStatus: () => ({ state: runtimeState }),
  getPlatformAdapter: () => ({ hostType: 'electron' }),
}))
vi.mock('../../api/client', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api/client')>()),
  apiRequest: m.request, apiErrorDetail: () => ({ status: 500 }),
}))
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
let runtimeState = 'ready'
const listeners = new Set<(value: { state: string }) => void>()
function bind(site: string, launch: string) {
  boundSite = site; boundLaunch = launch
  m.runtime.mockReturnValue({ hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: { siteId: site, launchId: launch } })
}
function emitState(state: string) {
  runtimeState = state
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
  runtimeState = 'ready'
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
    { path: '/rail-transit/trackside-ap-business', name: 'rail-trackside-ap-business', component: OrganizationRoute },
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


it('uses real mature table, tree, confirmation and site pages with same-IP address identities and revoked writer', async () => {
  let writeAllowed = true
  let resolveOldFacts: ((value: unknown) => void) | undefined
  const sameIp = '192.0.2.1'
  const deviceRows = () => [11, 12].map((id, i) => ({
    device_id: id, name: `Device ${boundSite === siteA ? 'A' : 'B'} ${i + 1}`,
    kind: 'switch', org_id: otherA, retired: false, primary_address: sameIp, backup_address: sameIp,
  }))
  m.request.mockImplementation((path: string, options?: { method?: string }) => {
    const url = new URL(path, 'http://127.0.0.1:8123')
    const scope = { site_id: boundSite, launch_id: boundLaunch }
    const page = (items: unknown[]) => ({ ...scope, items, next_cursor: null, has_more: false })
    if (url.pathname === '/api/v2/integer/ready') return Promise.resolve({ ...scope,
      model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly', status: 'ready',
      enrolled_history_read: true, ...(writeAllowed ? { write_enabled: true } : {}) })
    if (url.searchParams.get('site_id') !== boundSite) return Promise.reject(new Error('wrong site'))
    if (options?.method === 'DELETE') return Promise.reject(new Error('unexpected retired device'))
    if (url.pathname === '/api/v2/integer/catalog/organizations') return Promise.resolve(page(rows(boundSite)))
    if (url.pathname === '/api/v2/integer/catalog/site-profile') return Promise.resolve({ ...scope,
      site_profile: { site_id: boundSite, display_name: boundSite === siteA ? 'Site A' : 'Site B', line_org_id: 1 } })
    if (url.pathname === '/api/v2/integer/catalog/devices') {
      const allRows = !url.searchParams.has('org_id') || url.searchParams.get('org_id') === otherA ? deviceRows() : []
      const search = url.searchParams.get('search')
      if (search) return Promise.resolve(page(allRows.filter(row => row.name.includes(search))))
      if (url.searchParams.get('after_id') === '11') return Promise.resolve(page(allRows.slice(1)))
      return Promise.resolve({ ...page(allRows.slice(0, 1)), next_cursor: allRows.length > 1 ? '11' : null, has_more: allRows.length > 1 })
    }
    if (/^\/api\/v2\/integer\/catalog\/devices\/1[12]$/.test(url.pathname)) return Promise.resolve({ ...scope,
      device: deviceRows().find(row => url.pathname.endsWith('/' + row.device_id)),
      controller_id: null, controller_name: null, addresses: page([
        { address_id: 2, role:'PRIMARY', address:sameIp }, { address_id: 3, role:'BACKUP', address:sameIp },
      ]), ports: page([]), fit_aps: page([]) })
    if (url.pathname === '/api/v2/integer/catalog/switch-lldp') {
      if (url.searchParams.get('address_id') === '2') return new Promise(resolve => { resolveOldFacts = resolve })
      return Promise.resolve({ ...scope, device_id: '11', address_id: 3, status: 'observed',
        observed_at_ns: '1797916500000000000', evidence: 'a'.repeat(64), next_cursor: null, items: [] })
    }
    if (url.pathname === '/api/v2/integer/tasks/history') return Promise.resolve({ ...scope,
      items: [], next_cursor: null, unknown_time_count: 0 })
    return Promise.reject(new Error('unexpected legacy API: ' + path))
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/network/devices', name: 'device-management', component: DeviceRoute },
    { path: '/rail-transit/infrastructure', name: 'rail-transit-infrastructure', component: OrganizationRoute },
    { path: '/rail-transit/trackside-ap-business', name: 'rail-trackside-ap-business', component: OrganizationRoute },
    { path: '/storage-management', name: 'site-storage', component: SiteStorageView },
  ] })
  await router.push('/network/devices'); await router.isReady()
  const wrapper = mount({ components: { NcConfirmDialog }, template: '<div><RouterView/><NcConfirmDialog/></div>' }, {
    attachTo: document.body, global: { plugins: [router, createPinia()], directives: { loading: () => undefined },
      // Happy DOM cannot host Element Plus popper measurement; these unused
      // dropdowns are not involved in the real tree, selection or confirmation.
      stubs: { Teleport: true, transition: true, 'transition-group': true,
        ElDropdown: true, ElDropdownMenu: true, ElDropdownItem: true, ElSelect: true, ElOption: true },
    },
  })
  async function settle() { await flushPromises(); await wrapper.vm.$nextTick() }
  async function click(label: string) {
    const button = wrapper.findAll('button').find(item => item.text().trim() === label)
    expect(button, 'actual button ' + label).toBeDefined()
    await button!.trigger('click'); await settle()
  }
  await settle()
  expect(wrapper.text()).toContain('Device A 1')
  expect(wrapper.find('.nc-data-table').exists()).toBe(true)
  expect(wrapper.find('.el-tree').exists()).toBe(true)
  await click('详情')
  await click('主 · ' + sameIp)
  await click('备 · ' + sameIp)
  expect(wrapper.text()).toContain('已验证：0 个邻居。')
  await click('读取 Tasks / History')
  const historyRequest = m.request.mock.calls.find(([path]) => String(path).startsWith('/api/v2/integer/tasks/history?'))
  expect(historyRequest).toBeDefined()
  const historyTarget = new URL(String(historyRequest![0]), 'http://127.0.0.1:8123').searchParams
  expect(Object.fromEntries(historyTarget)).toMatchObject({
    site_id: siteA, requested_launch_id: launchA, operation: 'SWITCH_LLDP',
    device_id: '11', address_id: '3', role: 'BACKUP',
  })
  await click('读取全部地址 LLDP 历史')
  const allHistory = m.request.mock.calls.filter(([path]) => String(path).startsWith('/api/v2/integer/tasks/history?')).at(-1)
  expect(Object.fromEntries(new URL(String(allHistory?.[0]), 'http://127.0.0.1:8123').searchParams)).toEqual({
    site_id: siteA, requested_launch_id: launchA, operation: 'SWITCH_LLDP', device_id: '11', limit: '50',
  })
  expect(m.request.mock.calls.some(([path]) => String(path).includes('address_id=2'))).toBe(true)
  expect(m.request.mock.calls.some(([path]) => String(path).includes('address_id=3'))).toBe(true)
  resolveOldFacts?.({ site_id: siteA, launch_id: launchA, device_id: '11', address_id: 2,
    status: 'observed', observed_at_ns: '1797916500000000000', next_cursor: null, items: [{ local_interface:'stale primary result' }] })
  await settle()
  expect(wrapper.text()).not.toContain('stale primary result')
  await click('查看所属组织')
  expect(router.currentRoute.value.query.org_id).toBe(otherA)
  expect(wrapper.text()).toContain('Same name')
  const nodes = wrapper.findAll('.el-tree-node__content').filter(row => row.text().trim() === 'Same name')
  expect(nodes).toHaveLength(2)
  await nodes[0].trigger('click'); await settle()
  expect(m.request.mock.calls.some(([path]) => String(path).includes('org_id=' + targetA))).toBe(true)
  await router.push('/network/devices'); await settle()
  function currentCheckbox() {
    const checks = wrapper.findAll<HTMLInputElement>('.el-table__body input[type="checkbox"]')
    expect(checks).toHaveLength(1)
    return checks[0]
  }
  await currentCheckbox().setValue(true); await settle()
  expect(wrapper.text()).toContain('已选 1 台 · 本页 1 台')
  await click('下一页')
  expect(wrapper.text()).toContain('已选 1 台 · 本页 0 台')
  expect(currentCheckbox().element.checked).toBe(false)
  await currentCheckbox().setValue(true); await settle()
  expect(wrapper.text()).toContain('已选 2 台 · 本页 1 台')
  await click('上一页')
  expect(currentCheckbox().element.checked).toBe(true)
  await wrapper.get('input[aria-label="搜索名称或地址"]').setValue('Device A 2')
  await click('搜索')
  expect(wrapper.text()).toContain('Device A 2')
  expect(wrapper.text()).toContain('已选 2 台 · 本页 1 台')
  expect(currentCheckbox().element.checked).toBe(true)
  await click('逐项退役')
  expect(wrapper.text()).toContain('确定逐项退役所选 2 台设备')
  expect(wrapper.text()).toContain('Device A 1')
  expect(wrapper.text()).toContain('Device A 2')
  writeAllowed = false
  await click('确认逐项退役')
  expect(m.request.mock.calls.some(([, options]) => options?.method === 'DELETE')).toBe(false)
  expect(wrapper.text()).toContain('校验失败（未执行写入）')
  await router.push('/storage-management'); await settle()
  expect(wrapper.text()).toContain('Site A')
  emitState('starting'); await settle()
  expect(wrapper.text()).not.toContain('Site A')
  bind(siteB, launchB); emitState('ready'); await settle()
  expect(wrapper.text()).toContain('Site B')
  await router.push('/network/devices'); await settle()
  expect(wrapper.text()).toContain('Device B 1')
  expect(wrapper.text()).not.toContain('Device A 1')
  expect(wrapper.get('[data-testid="inventory-create"]').attributes('disabled')).toBeDefined()
  const readonlyChecks = wrapper.findAll<HTMLInputElement>('.el-table__body input[type="checkbox"]')
  expect(readonlyChecks).toHaveLength(1)
  expect(readonlyChecks[0].element.disabled).toBe(false)
  await readonlyChecks[0].setValue(true); await settle()
  expect(wrapper.text()).toContain('已选 1 台 · 本页 1 台')
  const selectedExport = wrapper.findAll('button').find(button => button.text().trim() === '导出勾选 CSV')
  expect(selectedExport).toBeDefined()
  expect(selectedExport!.attributes('disabled')).toBeUndefined()
  const writeButtons = wrapper.findAll('button').filter(button => ['编辑', '退役'].includes(button.text().trim()))
  expect(writeButtons.map(button => button.text().trim()).sort()).toEqual(['编辑', '编辑', '退役'])
  expect(writeButtons.every(button => button.attributes('disabled') !== undefined)).toBe(true)
  expect(m.request.mock.calls.every(([path]) => String(path).startsWith('/api/v2/integer/'))).toBe(true)
  wrapper.unmount()
}, 20_000)
