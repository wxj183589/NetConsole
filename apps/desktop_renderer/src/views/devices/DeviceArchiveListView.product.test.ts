// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiRequestError } from '../../api/client'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import DeviceArchiveListView from './DeviceArchiveListView.vue'
import DeviceDetailView from './DeviceDetailView.vue'
it('blocks stale export until the draft search is applied to native inventory', async () => {
  const wrapper = await render()
  await wrapper.get('input[aria-label="搜索设备名称或管理 IP"]').setValue('  edge  ')
  for (const format of ['CSV','XLSX']) {
    expect(button(wrapper, '导出筛选范围 ' + format).attributes('disabled')).toBeDefined()
  }
  await wrapper.get('form.archive-filter-row').trigger('submit')
  await flushPromises()
  expect(m.inventory.mock.lastCall?.[1].search).toBe('edge')
  m.download.mockResolvedValue({ status:'saved' })
  await button(wrapper,'导出筛选范围 CSV').trigger('click')
  expect(m.download.mock.lastCall?.[0].query).toEqual({site_id:site, requested_launch_id:launch, search:'edge'})
  assertNoLegacy()
  wrapper.unmount()
})
const m = vi.hoisted(() => ({
  config: vi.fn(), observe: vi.fn(), ready: vi.fn(), profile: vi.fn(), organizations: vi.fn(),
  archiveRead:vi.fn(), archiveWrite:vi.fn(), download: vi.fn(), inventory: vi.fn(), detail: vi.fn(), history: vi.fn(), raw: vi.fn(),
  taskRequest: vi.fn(), persistedRaw: vi.fn(), taskStatus: vi.fn(),
  legacyGet: vi.fn(), legacyList: vi.fn(), legacyGroups: vi.fn(), legacyTotals: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: m.config, onPlatformRuntimeStatusChanged: m.observe, downloadBackendResource: m.download }))
vi.mock('../../platform/uiPreferences', () => ({ readUiPreference: () => ({}) }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))
vi.mock('../../composables/useDeviceConsoleTab', () => ({ useDeviceConsoleTab: () => ({ openDeviceConsoleTab: vi.fn() }) }))
vi.mock('../../api/deviceManagement', () => ({
  getDevice: m.legacyGet, listDevices: m.legacyList, listDeviceGroups: m.legacyGroups, getDeviceGroupTotals: m.legacyTotals,
  getDeviceEditProfile: vi.fn(), getDeviceOverview: vi.fn(), getDeviceMaintenanceOptions: vi.fn(), previewDeviceMaintenance: vi.fn(),
  executeDeviceMaintenance: vi.fn(), retryDeviceMaintenance: vi.fn(), patchDeviceMaintenance: vi.fn(),
}))
vi.mock('../../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/client')>(), apiRequest: m.taskRequest,
}))
vi.mock('../../api/v2IntegerCatalog', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerRuntimeReady: m.ready, getIntegerCatalogSiteProfile: m.profile, listIntegerCatalogOrganizations: m.organizations,
}))
vi.mock('../../api/v2DeviceArchiveMetadata',()=>({getArchiveMetadata:m.archiveRead,putArchiveMetadata:m.archiveWrite}))
vi.mock('../../api/v2DeviceInventory', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2DeviceInventory')>(),
  listIntegerInventory: m.inventory, getIntegerInventoryDetail: m.detail,
}))
vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistory: m.history, getV2CollectionHistoryRawEvidence: m.raw,
  getV2PersistedTaskRawEvidence: m.persistedRaw, readPersistedCollectionTaskStatus: m.taskStatus,
}))
vi.mock('./DeviceArchiveMaintenanceDialog.vue', () => ({ default: { template: '<div data-testid="legacy-maintenance"/>' } }))

const site = '9007199254740993', launch = 'a'.repeat(32), device = '9007199254740995'
const backup = '9007199254740997', primary = '9007199254740996', task = '9007199254740998'
const digest = 'a'.repeat(64)
const scope = { site_id: site, launch_id: launch }
const row = { device_id: device, name: '真实轨旁交换机', kind: 'switch', org_id: 2, retired: false,
  primary_address: '192.0.2.11', backup_address: '192.0.2.12' }
const addresses = [{ address_id: primary, role: 'PRIMARY', address: row.primary_address },
  { address_id: backup, role: 'BACKUP', address: row.backup_address }]
const item = { task_id: task, session_id: '9', site_id: site, operation: 'HEARTBEAT', source_id: '1', generation_id: '1',
  device_id: device, address_id: backup, role: 'BACKUP', observed_at_ns: '1797990123456789012', outcome: 'OBSERVED',
  fact_count: 2, raw_receipt_sha256: digest, raw_file_id: 'a'.repeat(32), receipt_file_id: 'b'.repeat(32), raw_locator: 'heartbeat/run-9/1.raw' }
let runtimeStatus: (value: { state: string }) => void

beforeEach(() => {
  vi.resetAllMocks()
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: site, revision: launch })
  m.config.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: site, launchId: launch } })
  m.observe.mockImplementation(callback => { runtimeStatus = callback; return vi.fn() })
  m.ready.mockResolvedValue({ ...scope, model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly', status: 'ready' })
  m.profile.mockResolvedValue({ ...scope, site_profile: { site_id: site, display_name: '真实局点', line_org_id: 1 } })
  m.organizations.mockResolvedValue({ ...scope, items: [
    { org_id: 1, parent_org_id: null, name: '线路', kind: 'line' },
    { org_id: 2, parent_org_id: 1, name: '车站A', kind: 'station' },
  ], next_cursor: null, has_more: false })
  m.inventory.mockResolvedValue({ ...scope, items: [row], next_cursor: null, has_more: false })
  m.detail.mockResolvedValue({ ...scope, device: row, controller_id: null, controller_name: null,
    addresses: { items: addresses, next_cursor: null, has_more: false },
    ports: { items: [{ port_id: 5, name: 'GE1/0/1' }], next_cursor: null, has_more: false },
    fit_aps: { items: [], next_cursor: null, has_more: false },
  })
  m.history.mockResolvedValue({ ...scope, operation: 'HEARTBEAT', device_id: device, address_id: backup,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [item] })
  m.raw.mockResolvedValue(new TextEncoder().encode('独立核验的原始心跳'))
  m.taskRequest.mockResolvedValue({ ...scope, items: [persistedPorts], unknown_time_count: 0, next_cursor: null })
  m.archiveRead.mockResolvedValue(null)
})
afterEach(() => { clearSiteContext(); setSiteContextMode('legacy') })

async function render(focusedSite?:string) {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/devices/archive', name: 'device-archives', component: DeviceArchiveListView },
    { path: '/devices/:deviceId', name: 'device-detail', component: DeviceDetailView },
    { path: '/network/devices', name: 'device-management', component: { template: '<div />' } },
  ] })
  await router.push(focusedSite ? {name:'device-detail',params:{deviceId:device},query:{site_id:focusedSite}} : '/devices/archive')
  await router.isReady()
  const wrapper = mount(focusedSite ? DeviceDetailView : DeviceArchiveListView, { global: { plugins: [router], directives: { loading: () => undefined }, stubs: {
    DeviceGroupPanel: { props: ['organizationTree'], emits: ['select'], template: '<button @click="$emit(\'select\',[organizationTree[0].children[0].id])">选择车站</button>' },
    NcDataTable: { props: ['data'], template: '<div v-for="row in data" :key="row.device_id">{{ row.name }}<slot name="cell-actions" :row="row"/></div>' },
    ContextPanel: { template: '<aside><slot /></aside>' },
    ElButton: { props: ['disabled','loading'], emits: ['click'], template: '<button :disabled="disabled || loading" @click="$emit(\'click\')"><slot/></button>' },
    ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><option value="">选择</option><slot/></select>' },
    ElOption: { props: ['value','label'], template: '<option :value="value">{{label}}</option>' },
    ElInput: { props: ['modelValue'], emits: ['update:modelValue'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)" />' },
    ElAlert: { props: ['title'], template: '<p>{{title}}</p>' }, ElTag: true, ElSkeleton: true,
    ElDialog: { template: '<section><slot /></section>' },
  } } })
  await flushPromises()
  return wrapper
}
function button(wrapper: Awaited<ReturnType<typeof render>>, label: string) {
  return wrapper.findAll('button').find(item => item.text() === label)!
}
function assertNoLegacy() {
  expect(m.legacyGet).not.toHaveBeenCalled(); expect(m.legacyList).not.toHaveBeenCalled()
  expect(m.legacyGroups).not.toHaveBeenCalled(); expect(m.legacyTotals).not.toHaveBeenCalled()
}

it('reads witnessed station assignments in the exact retired device archive', async () => {
  const original = await m.detail(site, device)
  m.detail.mockResolvedValue({ ...original, device: { ...row, retired: true } })
  const period = {
    period_id: 1, org_id: 2, org_name: '旧站机房', station_org_id: 3, station_name: '旧站',
    effective_from_ns: '1797990123456789012', effective_until_ns: '1797990123456789013',
  }
  const page = { ...scope, model: 'netconsole-v2-integer', schema_version: 1, device_id: device, next_cursor: null }
  m.taskRequest.mockResolvedValueOnce({ ...page, device_id: '43', items: [period] }).mockResolvedValueOnce({
    ...page, items: [
      { ...period, period_id: 2, org_id: 4, org_name: '新站', station_org_id: 4, station_name: '新站',
        effective_from_ns: period.effective_until_ns, effective_until_ns: '1797990123456789014' }, period,
    ],
  })
  const wrapper = await render(site)
  try {
    await button(wrapper, '查看站点归属记录').trigger('click'); await flushPromises()
    const section = wrapper.get('[aria-label="站点归属记录"]')
    expect(section.get('[role="alert"]').text()).toContain('读取失败')
    expect(section.text()).not.toContain('旧站')
    await button(wrapper, '重试').trigger('click'); await flushPromises()
    expect(section.findAll('li').map(item => item.text())).toEqual([
      expect.stringContaining('新站 #4'), expect.stringMatching(/旧站 #3 +· 旧站机房 #2/),
    ])
    expect(section.text()).not.toContain('当前')
    for (const [path, options] of m.taskRequest.mock.calls) {
      const url = new URL(path, 'http://localhost')
      expect(url.pathname).toBe('/api/v2/integer/catalog/devices/' + device + '/station-assignments')
      expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: site, requested_launch_id: launch })
      expect(options).toMatchObject({ signal: expect.any(AbortSignal), coalesce: false })
    }
    expect(m.taskRequest).toHaveBeenCalledTimes(2)
    assertNoLegacy()
  } finally { wrapper.unmount() }
})

it('links the exact prior and succeeding ACs from a retired FIT-AP archive', async () => {
  const original = await m.detail(site, device)
  m.detail.mockResolvedValue({ ...original, device: { ...row, kind: 'fit_ap', retired: true } })
  const oldAc = '9007199254740994'
  const newAc = '9007199254740995'
  const changed = '1797990123456789013'
  const observed = '1797990123456789012'
  m.taskRequest.mockResolvedValueOnce({
    ...scope, model: 'netconsole-v2-integer', schema_version: 1, device_id: device, next_cursor: null,
    unwitnessed_assignment: null,
    items: [
      { assignment_period: '1', previous_ac_id: oldAc, previous_ac_name: '旧 AC', ac_id: newAc, ac_name: '新 AC',
        effective_from_ns: changed, effective_until_ns: null },
      { assignment_period: '0', previous_ac_id: null, previous_ac_name: null, ac_id: oldAc, ac_name: '旧 AC',
        effective_from_ns: observed, effective_until_ns: changed },
    ],
  }).mockImplementationOnce(async request => {
    const url = new URL(request, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/catalog/ac-fit-ap-resources/assignment-connection-history')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      site_id: site, requested_launch_id: launch, ac_id: oldAc, fit_ap_id: device, assignment_period: '0',
      from_ns: String(BigInt(changed) - 86_400_000_000_000n), before_ns: changed, limit: '16',
    })
    return { ...scope, model: 'netconsole-v2-fit-ap-assignment-connection-history', schema_version: 1,
      ac_id: oldAc, fit_ap_id: device, fit_ap_assignment_period: '0', before_ns: changed,
      from_ns: url.searchParams.get('from_ns'), time_basis: 'VERIFIED_AC_OBSERVATION_NS_BEFORE_EXCLUSIVE',
      scanned_snapshots: 1, next_cursor: null,
      observations: [{ ac_id: oldAc, fit_ap_id: device, fit_ap_assignment_period: '0', ap_mac: '001122334455',
        address_id: backup, address: '192.0.2.56', role: 'BACKUP', source_id: 1, generation_id: 1,
        task_id: task, session_id: '9', observed_at_ns: observed, reason: null, fact_count: 1,
        raw_receipt_sha256: digest, raw_sha256: 'b'.repeat(64),
        record: { ap_name: '原接入点', apid: '8', state: 'Run', ip: '192.0.2.61', device_time: '12-24 10:00:00' } }],
    }
  })
  m.taskStatus.mockResolvedValue({ ...scope, operation: 'AC_FIT_AP_RESOURCES', task_id: task, session_id: '9',
    completed_at_ns: observed, state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1 })
  m.download.mockResolvedValue({ status: 'saved' })
  const wrapper = await render(site)
  try {
    await button(wrapper, '查看 AC 归属历史').trigger('click'); await flushPromises()
    const section = wrapper.get('[aria-label="AC 归属历史"]')
    expect(section.findAll('li').map(item => item.text())).toEqual([
      expect.stringContaining('从 旧 AC #' + oldAc + ' 改派至 新 AC #' + newAc),
      expect.stringContaining('首次登记至'),
    ])
    const links = section.findAll('a').map(item => new URL(item.element.href))
    expect(links.map(url => url.pathname.split('/').at(-1))).toEqual([oldAc, newAc, oldAc])
    expect(links.map(url => url.searchParams.get('site_id'))).toEqual([site, site, site])
    const [[path, options]] = m.taskRequest.mock.calls
    const url = new URL(path, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/catalog/devices/' + device + '/fit-ap-controller-history')
    expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: site, requested_launch_id: launch })
    expect(options).toMatchObject({ signal: expect.any(AbortSignal), coalesce: false })
    await section.findAll('li')[1]!.get('button').trigger('click'); await flushPromises()
    expect(section.get('[data-testid="ac-fit-ap-connection-history"]').text()).toContain('备用 192.0.2.56 #' + backup)
    expect(section.text()).toContain('原接入点 / 8')
    await button(wrapper, '另存当次 AC Raw').trigger('click'); await flushPromises()
    expect(m.taskStatus).toHaveBeenCalledWith({ siteId: site, launchId: launch }, task, expect.any(AbortSignal))
    expect(m.download).toHaveBeenCalledWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/' + task + '/raw',
      query: { site_id: site, requested_launch_id: launch, session_id: '9', receipt_sha256: digest },
    }))
    assertNoLegacy()
  } finally { wrapper.unmount() }
})

it('replays exact AC evidence for an existing FIT-AP without a witnessed assignment start', async () => {
  const original = await m.detail(site, device)
  m.detail.mockResolvedValue({ ...original, device: { ...row, kind: 'fit_ap' } })
  const ac = '9007199254740994'
  m.taskRequest.mockResolvedValueOnce({
    ...scope, model: 'netconsole-v2-integer', schema_version: 1, device_id: device, next_cursor: null, items: [],
    unwitnessed_assignment: { assignment_period: '0', ac_id: ac, ac_name: '既有 AC' },
  }).mockImplementationOnce(async request => {
    const url = new URL(request, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/catalog/ac-fit-ap-resources/assignment-connection-history')
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      site_id: site, requested_launch_id: launch, ac_id: ac, fit_ap_id: device, assignment_period: '0', limit: '16',
    })
    const before = url.searchParams.get('before_ns')!
    const observed = String(BigInt(before) - 1n)
    return { ...scope, model: 'netconsole-v2-fit-ap-assignment-connection-history', schema_version: 1,
      ac_id: ac, fit_ap_id: device, fit_ap_assignment_period: '0', before_ns: before,
      from_ns: url.searchParams.get('from_ns'), time_basis: 'VERIFIED_AC_OBSERVATION_NS_BEFORE_EXCLUSIVE',
      scanned_snapshots: 1, next_cursor: null,
      observations: [{ ac_id: ac, fit_ap_id: device, fit_ap_assignment_period: '0', ap_mac: '001122334455',
        address_id: backup, address: '192.0.2.56', role: 'BACKUP', source_id: 1, generation_id: 1,
        task_id: task, session_id: '9', observed_at_ns: observed, reason: null, fact_count: 1,
        raw_receipt_sha256: digest, raw_sha256: 'b'.repeat(64),
        record: { ap_name: '原接入点', apid: '8', state: 'Run', ip: '192.0.2.61', device_time: '12-24 10:00:00' } }],
    }
  })
  const wrapper = await render(site)
  try {
    await button(wrapper, '查看 AC 归属历史').trigger('click'); await flushPromises()
    const section = wrapper.get('[aria-label="AC 归属历史"]')
    expect(section.get(`a[href="/devices/${ac}?site_id=${site}"]`).text()).toContain('既有 AC #' + ac)
    expect(section.text()).toContain('起始时间未知')
    expect(section.text()).not.toContain('首次登记')
    await button(wrapper, '查看接入记录').trigger('click'); await flushPromises()
    expect(section.get('[data-testid="ac-fit-ap-connection-history"]').text()).toContain('原接入点 / 8')
    assertNoLegacy()
  } finally { wrapper.unmount() }
})

const persistedLldp = {
  task_id: task, session_id: 9, operation: 'SWITCH_LLDP', state: 'COMPLETED', outcome: 'OBSERVED',
  source_id: 1, generation_id: 1, device_id: device, address_id: backup, role: 'BACKUP',
  admitted_at_ns: item.observed_at_ns, completed_at_ns: '1797990123456789013',
  fact_count: 2, raw_receipt_sha256: digest, quick_ping_fact_evidence: null,
  first_probe_received_at: null, last_probe_received_at: null,
}
const persistedPorts = { ...persistedLldp, operation: 'SWITCH_PORT_INVENTORY' }

async function openSwitchArchive(operation: 'SWITCH_LLDP' | 'SWITCH_PORT_INVENTORY' = 'SWITCH_LLDP') {
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
  await wrapper.get('select[aria-label="档案观测类型"]').setValue(operation)
  return wrapper
}

it('links to the exact previous device archive and uses its own address when reading history', async () => {
  const predecessorId = '9007199254740994'
  const predecessorAddress = '9007199254740992'
  const getDetail = m.detail.getMockImplementation()!
  const inventoryApi = await vi.importActual<typeof import('../../api/v2DeviceInventory')>('../../api/v2DeviceInventory')
  m.detail.mockImplementation(inventoryApi.getIntegerInventoryDetail)
  m.taskRequest.mockImplementation(async path => {
    const url = new URL(path, 'http://localhost')
    if (url.pathname === '/api/v2/integer/tasks/history') return { ...scope, items: [], unknown_time_count: 0, next_cursor: null }
    expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: site, inventory: 'true', include_replacements: 'true' })
    const result = await getDetail()
    if (url.pathname === '/api/v2/integer/catalog/devices/' + predecessorId) {
      return {
        ...result, device: { ...row, device_id: predecessorId, retired: true },
        addresses: { ...result.addresses, items: [{ ...addresses[0], address_id: predecessorAddress }] },
        replacements: { predecessor_id: null, successor_id: device },
      }
    }
    expect(url.pathname).toBe('/api/v2/integer/catalog/devices/' + device)
    return { ...result, replacements: { predecessor_id: predecessorId, successor_id: null } }
  })
  const wrapper = await render(site)
  try {
    expect(m.detail).toHaveBeenCalledWith(site, device, expect.objectContaining({ includeReplacements: true }))
    const predecessor = wrapper.get(`a[href="/devices/${predecessorId}?site_id=${site}"]`)
    expect(predecessor.text()).toContain(predecessorId)
    await predecessor.trigger('click'); await flushPromises()
    expect(m.detail).toHaveBeenCalledWith(site, predecessorId, expect.objectContaining({ includeReplacements: true }))
    expect(wrapper.get(`a[href="/devices/${device}?site_id=${site}"]`).text()).toContain(device)
    await wrapper.get('select[aria-label="档案观测类型"]').setValue('SWITCH_LLDP')
    await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
    const url = new URL(m.taskRequest.mock.lastCall?.[0], 'http://localhost')
    expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: site, requested_launch_id: launch,
      device_id: predecessorId, address_id: predecessorAddress, role: 'PRIMARY', operation: 'SWITCH_LLDP' })
    assertNoLegacy()
  } finally {
    wrapper.unmount()
  }
})

it('replays the closed address from the retired switch product archive', async () => {
  const closedId = '9007199254740994'
  const replacementId = '9007199254741001'
  const closedAddress = { address_id: closedId, role: 'PRIMARY', address: '192.0.2.10',
    opened_at_ns: null, closed_at_ns: '1797990123456789014' }
  const newAddresses = [{ ...addresses[0], address_id: '9007199254741002' }, { ...addresses[1], address_id: '9007199254741003' }]
  const original = await m.detail(site, device)
  m.ready.mockResolvedValue({ ...scope, model: 'netconsole-v2-integer', schema_version: 1,
    profile: 'persistent-readonly', status: 'ready', enrolled_history_read: true })
  m.detail.mockImplementation(async (_site, id) => id === device ? {
    ...original, device: { ...row, retired: true }, replacements: { predecessor_id: null, successor_id: replacementId },
  } : {
    ...original, device: { ...row, device_id: replacementId }, addresses: { ...original.addresses, items: newAddresses },
    replacements: { predecessor_id: device, successor_id: null },
  })
  const addressPage = { ...scope, model: 'netconsole-v2-integer', schema_version: 1, device_id: device,
    items: [closedAddress], next_cursor: null }
  m.taskRequest.mockResolvedValueOnce(addressPage).mockResolvedValueOnce({ ...scope,
    items: [{ ...persistedLldp, address_id: closedId, role: 'PRIMARY' }], next_cursor: null, unknown_time_count: 0,
  }).mockResolvedValueOnce({ ...addressPage, device_id: replacementId, items: [] })
  m.persistedRaw.mockResolvedValueOnce(new TextEncoder().encode('旧管理地址原始回显'))

  const wrapper = await render(site)
  try {
    const toggle = '[data-testid="switch-address-history-toggle"]'
    const closed = '[data-testid="switch-closed-address-' + closedId + '"]'
    await wrapper.get(toggle).trigger('click'); await flushPromises()
    const [addressPath] = m.taskRequest.mock.lastCall!
    const addressUrl = new URL(addressPath, 'http://localhost')
    expect(addressUrl.pathname).toBe('/api/v2/integer/catalog/devices/' + device + '/management-address-history')
    expect(Object.fromEntries(addressUrl.searchParams)).toEqual({ site_id: site, requested_launch_id: launch })
    expect(wrapper.get('select[aria-label="档案管理地址"]').find('option[value="' + closedId + '"]').exists()).toBe(false)
    await wrapper.get(closed).trigger('click')
    await button(wrapper, '读取 Tasks / History').trigger('click'); await flushPromises()
    const [taskPath] = m.taskRequest.mock.lastCall!
    const taskUrl = new URL(taskPath, 'http://localhost')
    expect(taskUrl.pathname).toBe('/api/v2/integer/tasks/history')
    expect(Object.fromEntries(taskUrl.searchParams)).toMatchObject({ site_id: site, requested_launch_id: launch,
      device_id: device, address_id: closedId, role: 'PRIMARY', operation: 'SWITCH_LLDP' })
    await button(wrapper, '回放 Raw').trigger('click'); await flushPromises()
    expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: site, launchId: launch }, task, '9', digest, expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('旧管理地址原始回显')

    await wrapper.get('a[href="/devices/' + replacementId + '?site_id=' + site + '"]').trigger('click'); await flushPromises()
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    await wrapper.get(toggle).trigger('click'); await flushPromises()
    expect(m.taskRequest.mock.lastCall?.[0]).toContain('/devices/' + replacementId + '/management-address-history?')
    expect(wrapper.find(closed).exists()).toBe(false)
    expect(wrapper.text()).toContain('暂无已关闭的管理地址。')
    assertNoLegacy()
  } finally {
    wrapper.unmount()
  }
})

it('opens AC resource and Mesh-Link history at the closed management address', async () => {
  const closedId = '9007199254740994'
  const original = await m.detail(site, device)
  m.detail.mockResolvedValue({ ...original, device: { ...row, kind: 'ac' } })
  m.ready.mockResolvedValue({ ...scope, model: 'netconsole-v2-integer', schema_version: 1,
    profile: 'persistent-readonly', status: 'ready', enrolled_history_read: true })
  m.taskRequest.mockResolvedValueOnce({ ...scope, model: 'netconsole-v2-integer', schema_version: 1, device_id: device,
    items: [{ address_id: closedId, role: 'BACKUP', address: '192.0.2.10', opened_at_ns: null,
      closed_at_ns: '1797990123456789014' }], next_cursor: null })
  m.history.mockImplementation(async target => ({ ...scope, operation: target.operation, device_id: device,
    address_id: closedId, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [], next_cursor: null }))

  const wrapper = await render(site)
  try {
    const history = wrapper.get('.closed-address-history')
    await history.get('[data-testid="switch-address-history-toggle"]').trigger('click'); await flushPromises()
    await history.get('[data-testid="switch-closed-address-' + closedId + '"]').trigger('click')
    const reads = history.findAll('button').filter(item => item.text() === '读取 Tasks / History')
    expect(reads).toHaveLength(2)
    for (const [index, operation] of ['AC_FIT_AP_RESOURCES', 'AC_MESH_LINK'].entries()) {
      await reads[index]!.trigger('click'); await flushPromises()
      expect(m.history).toHaveBeenLastCalledWith({ siteId: site, launchId: launch,
        deviceId: device, addressId: closedId, role: 'BACKUP', operation }, { limit: 20 })
    }
  } finally {
    wrapper.unmount()
  }
})

it('reads older LLDP tasks and verified Raw in the archive with no live collection owner', async () => {
  m.history.mockResolvedValueOnce({ ...scope, operation: 'SWITCH_LLDP', device_id: device, address_id: backup,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [], next_cursor: null })
  m.taskRequest.mockResolvedValueOnce({ ...scope, items: [persistedLldp], unknown_time_count: 0, next_cursor: 9 })
    .mockRejectedValueOnce(new Error('page unavailable'))
    .mockResolvedValueOnce({ ...scope, items: [{ ...persistedLldp, task_id: 5, session_id: 8, state: 'CANCELLED',
      outcome: 'CANCELLED', fact_count: null, raw_receipt_sha256: null }], unknown_time_count: 0, next_cursor: null })
  m.persistedRaw.mockResolvedValueOnce(new TextEncoder().encode('独立核验的原始 LLDP'))
  const wrapper = await openSwitchArchive()
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('已发布 · 事实 2 条')
  const [path, options] = m.taskRequest.mock.lastCall!
  const url = new URL(path, 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/tasks/history')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: site, requested_launch_id: launch,
    device_id: device, address_id: backup, role: 'BACKUP', operation: 'SWITCH_LLDP' })
  expect(options.signal).toBeInstanceOf(AbortSignal)
  await button(wrapper, '查看原始证据').trigger('click'); await flushPromises()
  expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: site, launchId: launch }, task, '9', digest, expect.any(AbortSignal))
  expect(wrapper.text()).toContain('独立核验的原始 LLDP')
  m.download.mockResolvedValueOnce({ status: 'saved' })
  await button(wrapper, '保存完整 Raw').trigger('click'); await flushPromises()
  expect(m.download.mock.lastCall?.[0]).toMatchObject({ apiPath: '/api/v2/integer/tasks/history/' + task + '/raw',
    query: { site_id: site, requested_launch_id: launch, session_id: '9', receipt_sha256: digest } })
  await button(wrapper, '下一页历史').trigger('click'); await flushPromises()
  const failedPage = m.taskRequest.mock.lastCall?.[0]
  expect(wrapper.text()).toContain('独立核验的原始 LLDP')
  expect(wrapper.get('[data-testid="archive-history-records"]').findAll('li')).toHaveLength(1)
  expect(button(wrapper, '下一页历史').attributes('disabled')).toBeUndefined()
  await button(wrapper, '下一页历史').trigger('click'); await flushPromises()
  expect(m.taskRequest.mock.lastCall?.[0]).toBe(failedPage)
  expect(new URLSearchParams(m.taskRequest.mock.lastCall?.[0].split('?')[1]).get('before_session_id')).toBe('9')
  expect(wrapper.text()).toContain('取消 · 事实 未确认 条')
  expect(wrapper.get('[data-testid="archive-history-records"]').findAll('li')).toHaveLength(2)
  expect(wrapper.findAll('button').filter(item => item.text() === '查看原始证据')).toHaveLength(1)
  expect(button(wrapper, '下一页历史').attributes('disabled')).toBeDefined()
  expect(m.history).not.toHaveBeenCalled()
  expect(m.raw).not.toHaveBeenCalled()
  assertNoLegacy()
  wrapper.unmount()
})

it.each(['SWITCH_PORT_INVENTORY', 'SWITCH_LLDP'] as const)(
  'continues an empty exact-address page to persisted %s Raw after a restart', async operation => {
    m.history.mockResolvedValueOnce({ ...scope, operation, device_id: device, address_id: backup,
      evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [], next_cursor: null })
    m.taskRequest.mockResolvedValueOnce({ ...scope, items: [], unknown_time_count: 0, next_cursor: 10 })
      .mockResolvedValueOnce({ ...scope, items: [{ ...persistedLldp, operation }], unknown_time_count: 0, next_cursor: null })
    m.persistedRaw.mockResolvedValueOnce(new TextEncoder().encode('冷启后核验的交换机原始证据'))
    const wrapper = await openSwitchArchive(operation)
    try {
      await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
      expect(wrapper.text()).toContain('本页暂无匹配的采集档案，可继续下一页。')
      const next = button(wrapper, '下一页历史')
      expect(next.attributes('disabled')).toBeUndefined()
      await next.trigger('click'); await flushPromises()
      expect(m.taskRequest).toHaveBeenCalledTimes(2)
      const [path] = m.taskRequest.mock.lastCall!
      const url = new URL(path, 'http://localhost')
      expect(url.pathname).toBe('/api/v2/integer/tasks/history')
      expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: site, requested_launch_id: launch,
        device_id: device, address_id: backup, role: 'BACKUP', operation, before_session_id: '10' })
      expect(wrapper.text()).toContain('已发布 · 事实 2 条')
      await button(wrapper, '查看原始证据').trigger('click'); await flushPromises()
      expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: site, launchId: launch }, task, '9', digest, expect.any(AbortSignal))
      expect(wrapper.text()).toContain('冷启后核验的交换机原始证据')
      expect(m.history).not.toHaveBeenCalled()
      expect(m.raw).not.toHaveBeenCalled()
      assertNoLegacy()
    } finally { wrapper.unmount() }
  },
)

it.each([
  ['retired device with the same IP', { device_id: '41', current_address: row.backup_address }],
  ['wrong address role', { role: 'PRIMARY' }],
  ['wrong launch', {}],
  ['wrong site', {}],
] as const)('rejects LLDP History from %s and clears previous evidence', async (scenario, adjustment) => {
  m.taskRequest.mockResolvedValueOnce({ ...scope, items: [persistedLldp], unknown_time_count: 0, next_cursor: null })
    .mockResolvedValueOnce({ ...scope, site_id: scenario === 'wrong site' ? '8' : site,
      launch_id: scenario === 'wrong launch' ? 'b'.repeat(32) : launch,
      items: [{ ...persistedLldp, ...adjustment }], unknown_time_count: 0, next_cursor: null })
  const wrapper = await openSwitchArchive()
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('已发布 · 事实 2 条')
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('采集档案不可读取或无法核实')
  expect(button(wrapper, '查看原始证据')).toBeUndefined()
  expect(button(wrapper, '保存完整 Raw')).toBeUndefined()
  expect(m.history).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('cancels LLDP archive reads when the address changes and accepts an empty page in the new scope', async () => {
  const numericDevice = { ...row, device_id: 15 }
  const numericAddresses = addresses.map((address, index) => ({ ...address, address_id: 16 + index }))
  m.inventory.mockResolvedValue({ ...scope, items: [numericDevice], next_cursor: null, has_more: false })
  m.detail.mockResolvedValue({ ...scope, device: numericDevice, controller_id: null, controller_name: null,
    addresses: { items: numericAddresses, next_cursor: null, has_more: false },
    ports: { items: [], next_cursor: null, has_more: false }, fit_aps: { items: [], next_cursor: null, has_more: false },
  })
  let finish!: (value: unknown) => void
  m.taskRequest.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce({ ...scope, items: [], unknown_time_count: 0, next_cursor: null })
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue('17')
  await wrapper.get('select[aria-label="档案观测类型"]').setValue('SWITCH_LLDP')
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue('16')
  expect(m.taskRequest.mock.lastCall?.[1].signal.aborted).toBe(true)
  finish({ ...scope, items: [persistedLldp], unknown_time_count: 0, next_cursor: null })
  await flushPromises()
  expect(wrapper.find('[data-testid="archive-history-records"]').exists()).toBe(false)
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(Object.fromEntries(new URL(m.taskRequest.mock.lastCall?.[0], 'http://localhost').searchParams))
    .toMatchObject({ device_id: '15', address_id: '16', role: 'PRIMARY' })
  expect(wrapper.text()).toContain('此范围暂无已索引采集档案。')
  expect(button(wrapper, '下一页历史').attributes('disabled')).toBeDefined()
  expect(m.history).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('opens exact Heartbeat history and verified Raw on the product archive route', async () => {
  const operation = 'HEARTBEAT'
  m.history.mockResolvedValueOnce({ ...scope, operation, device_id: device, address_id: backup,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ ...item, operation }] })
  const wrapper = await render()
  expect(wrapper.get('[aria-label="V2 原生设备档案"]').text()).toContain('真实局点')
  expect(wrapper.text()).toContain(row.name)
  await button(wrapper, '选择车站').trigger('click')
  await flushPromises()
  expect(m.inventory.mock.lastCall?.[1].organization).toBe('2')
  await button(wrapper, '查看').trigger('click')
  await flushPromises()
  expect(m.detail.mock.lastCall?.slice(0, 2)).toEqual([site, device])
  expect(wrapper.text()).toContain('GE1/0/1')
  expect(wrapper.text()).toContain(row.backup_address)
  expect(wrapper.text()).not.toContain(device)
  expect(wrapper.findAll('a').find(a=>a.text()==='独立打开设备档案')?.attributes('href')).toContain('/devices/'+device+'?site_id='+site)
  await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
  await wrapper.get('select[aria-label="档案观测类型"]').setValue(operation)
  await button(wrapper, '读取采集档案').trigger('click')
  await flushPromises()
  expect(m.history.mock.lastCall?.[0]).toMatchObject({ siteId: site, launchId: launch, deviceId: device, addressId: backup, operation, role: 'BACKUP' })
  expect(wrapper.text()).toContain('已发布 · 事实 2 条')
  expect(wrapper.text()).not.toContain(task)
  await button(wrapper, '查看原始证据').trigger('click')
  await flushPromises()
  expect(m.raw.mock.lastCall?.slice(1, 3)).toEqual([task, digest])
  expect(wrapper.text()).toContain('独立核验的原始心跳')
  assertNoLegacy()
  wrapper.unmount()
})

it.each([
  { operation: 'DEVICE_DIAGNOSTIC', kind: 'switch', state: 'COMPLETED', outcome: 'OBSERVED', factCount: 2, label: '已发布 · 事实 2 条' },
  { operation: 'DEVICE_DIAGNOSTIC', kind: 'switch', state: 'RAW_ONLY', outcome: 'RAW_ONLY', factCount: null, label: '原始数据已保存 · 事实 未确认 条' },
  { operation: 'CONFIG_SNAPSHOT', kind: 'switch', state: 'COMPLETED', outcome: 'OBSERVED', factCount: 2, label: '已发布 · 事实 2 条' },
  { operation: 'CONFIG_SNAPSHOT', kind: 'ac', state: 'RAW_ONLY', outcome: 'RAW_ONLY', factCount: null, label: '原始数据已保存 · 事实 未确认 条' },
])('reopens retired $kind $operation $outcome evidence after restart without exposing it on a same-IP replacement', async ({ operation, kind, state, outcome, factCount, label }) => {
  if (operation === 'CONFIG_SNAPSHOT') {
    m.ready.mockResolvedValue({ ...scope, model: 'netconsole-v2-integer', schema_version: 1,
      profile: 'persistent-readonly', status: 'ready', enrolled_history_read: true })
  }
  const retired = { ...row, kind, retired: true }
  const replacement = { ...row, kind, device_id: '9007199254741001', name: '替换设备' }
  const newBackup = '9007199254741003'
  const replacementAddresses = [{ ...addresses[0]!, address_id: '9007199254741002' },
    { ...addresses[1]!, address_id: newBackup }]
  m.detail.mockImplementation(async (_site: string, deviceId: string) => ({
    ...scope, device: deviceId === device ? retired : replacement, controller_id: null, controller_name: null,
    addresses: { items: deviceId === device ? addresses : replacementAddresses, next_cursor: null, has_more: false },
    ports: { items: [], next_cursor: null, has_more: false }, fit_aps: { items: [], next_cursor: null, has_more: false },
  }))
  m.inventory.mockResolvedValue({ ...scope, items: [retired, replacement], next_cursor: null, has_more: false })
  const page = { ...scope, unknown_time_count: 0, next_cursor: null }
  m.taskRequest.mockResolvedValueOnce({ ...page, items: [], next_cursor: 10 })
    .mockResolvedValueOnce({ ...page,
      items: [{ ...persistedLldp, operation, state, outcome, fact_count: factCount }],
    })
    .mockResolvedValueOnce({ ...page, items: [] })
  m.persistedRaw.mockResolvedValueOnce(new TextEncoder().encode('原设备采集证据'))
  m.download.mockResolvedValue({ status: 'saved' })
  const wrapper = await render()
  try {
    const archiveActions = () => wrapper.findAll('button').filter(element => element.text() === '查看')
    const selectHistory = async (address: string) => {
      await wrapper.get('select[aria-label="档案管理地址"]').setValue(address)
      const operationSelect = wrapper.get('select[aria-label="档案观测类型"]')
      expect(operationSelect.findAll('option').some(option => option.attributes('value') === operation)).toBe(true)
      if (operation === 'DEVICE_DIAGNOSTIC') {
        expect(operationSelect.find('option[value="CONFIG_SNAPSHOT"]').exists()).toBe(false)
      }
      await operationSelect.setValue(operation)
      await button(wrapper, '读取采集档案').trigger('click')
      await flushPromises()
    }
    const verifyRequest = (deviceId: string, addressId: string, cursor: string | null) => {
      const [path, options] = m.taskRequest.mock.lastCall!
      const url = new URL(path, 'http://localhost')
      expect(url.pathname).toBe('/api/v2/integer/tasks/history')
      expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: site, requested_launch_id: launch,
        device_id: deviceId, address_id: addressId, operation, role: 'BACKUP' })
      expect(url.searchParams.get('before_session_id')).toBe(cursor)
      expect(options.signal).toBeInstanceOf(AbortSignal)
    }
    await archiveActions()[0]!.trigger('click'); await flushPromises()
    expect(m.detail.mock.lastCall?.slice(0, 2)).toEqual([site, device])
    await selectHistory(backup)
    verifyRequest(device, backup, null)
    expect(wrapper.text()).toContain('本页暂无匹配的采集档案，可继续下一页。')
    await button(wrapper, '下一页历史').trigger('click'); await flushPromises()
    verifyRequest(device, backup, '10')
    expect(wrapper.get('[data-testid="archive-history-records"]').text()).toContain(label)
    await button(wrapper, '查看原始证据').trigger('click'); await flushPromises()
    expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: site, launchId: launch }, task,
      String(persistedLldp.session_id), digest, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('原设备采集证据')
    await button(wrapper, '保存完整 Raw').trigger('click'); await flushPromises()
    expect(m.download).toHaveBeenCalledWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/' + task + '/raw',
      query: { site_id: site, requested_launch_id: launch, session_id: String(persistedLldp.session_id), receipt_sha256: digest },
    }))
    await archiveActions()[1]!.trigger('click'); await flushPromises()
    await selectHistory(newBackup)
    verifyRequest(replacement.device_id, newBackup, null)
    expect(m.taskRequest).toHaveBeenCalledTimes(3)
    expect(wrapper.find('[data-testid="archive-history-records"]').exists()).toBe(false)
    expect(button(wrapper, '保存完整 Raw')).toBeUndefined()
    expect(wrapper.text()).not.toContain('原设备采集证据')
    expect(m.history).not.toHaveBeenCalled()
    expect(m.raw).not.toHaveBeenCalled()
    assertNoLegacy()
  } finally { wrapper.unmount() }
})

it.each([
  ['ac', 'AC_FIT_AP_RESOURCES'], ['ac', 'AC_MESH_LINK'], ['mr', 'MR_MESH_LINK'], ['fit_ap', 'FIT_AP_OPTICAL'],
])('reads retained %s %s archive evidence from the admitted runtime', async (kind, operation) => {
  const archived = { ...row, kind, retired: true }
  m.ready.mockResolvedValue({ ...scope, model: 'netconsole-v2-integer', schema_version: 1,
    profile: 'persistent-readonly', status: 'ready', enrolled_history_read: true })
  m.inventory.mockResolvedValue({ ...scope, items: [archived], next_cursor: null, has_more: false })
  m.detail.mockResolvedValue({ ...scope, device: archived, controller_id: null, controller_name: null,
    addresses: { items: addresses, next_cursor: null, has_more: false },
    ports: { items: [], next_cursor: null, has_more: false }, fit_aps: { items: [], next_cursor: null, has_more: false },
  })
  m.taskRequest.mockResolvedValue({ ...scope, unknown_time_count: 0, next_cursor: null, items: [
    { ...persistedLldp, task_id: '9007199254740999', session_id: 10, operation,
      state: 'ADMITTED', outcome: null, completed_at_ns: null, fact_count: null, raw_receipt_sha256: null },
    { ...persistedLldp, operation },
  ] })
  m.persistedRaw.mockResolvedValue(new TextEncoder().encode('经核验的历史采集原文'))
  m.download.mockResolvedValue({ status: 'saved' })
  const wrapper = await render()
  try {
    await button(wrapper, '查看').trigger('click')
    await flushPromises()
    await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
    await wrapper.get('select[aria-label="档案观测类型"]').setValue(operation)
    await button(wrapper, '读取采集档案').trigger('click')
    await flushPromises()

    expect(m.taskRequest).toHaveBeenCalledOnce()
    const [path, options] = m.taskRequest.mock.lastCall!
    const url = new URL(path, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/tasks/history')
    expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: site, requested_launch_id: launch,
      device_id: device, address_id: backup, operation, role: 'BACKUP' })
    expect(options.signal).toBeInstanceOf(AbortSignal)
    const [unknown, observed] = wrapper.get('[data-testid="archive-history-records"]').findAll('li')
    expect(unknown!.text()).toContain('已接纳')
    expect(unknown!.find('button').exists()).toBe(false)
    expect(observed!.text()).toContain('已发布 · 事实 2 条')

    await button(wrapper, '查看原始证据').trigger('click')
    await flushPromises()
    expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: site, launchId: launch }, task,
      String(persistedLldp.session_id), digest, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('经核验的历史采集原文')
    await button(wrapper, '保存完整 Raw').trigger('click')
    await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/' + task + '/raw',
      query: { site_id: site, requested_launch_id: launch, session_id: String(persistedLldp.session_id), receipt_sha256: digest },
    }))
    expect(m.history).not.toHaveBeenCalled()
    expect(m.raw).not.toHaveBeenCalled()
    assertNoLegacy()
  } finally { wrapper.unmount() }
})

it('reads AC collection evidence when the archive is opened through a read-only catalog', async () => {
  const ac = { ...row, kind: 'ac' }
  const operation = 'AC_FIT_AP_RESOURCES'
  m.inventory.mockResolvedValue({ ...scope, items: [ac], next_cursor: null, has_more: false })
  m.detail.mockResolvedValue({ ...scope, device: ac, controller_id: null, controller_name: null,
    addresses: { items: addresses, next_cursor: null, has_more: false },
    ports: { items: [], next_cursor: null, has_more: false }, fit_aps: { items: [], next_cursor: null, has_more: false },
  })
  m.history.mockResolvedValue({ ...scope, device_id: device, address_id: backup, operation,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ ...item, operation }] })
  const wrapper = await render()
  try {
    await button(wrapper, '查看').trigger('click')
    await flushPromises()
    await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
    await wrapper.get('select[aria-label="档案观测类型"]').setValue(operation)
    await button(wrapper, '读取采集档案').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="archive-history-records"]').text()).toContain('已发布 · 事实 2 条')
    await button(wrapper, '查看原始证据').trigger('click')
    await flushPromises()
    expect(m.raw).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ siteId: site, launchId: launch }),
      task, digest, expect.any(AbortSignal))
    expect(m.taskRequest).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it('opens and verifies History with numeric IDs from the product backend', async () => {
  const numericDevice = { ...row, device_id: 15 }
  const numericAddresses = addresses.map((address, index) => ({ ...address, address_id: 16 + index }))
  m.inventory.mockResolvedValue({ ...scope, items: [numericDevice], next_cursor: null, has_more: false })
  m.detail.mockResolvedValue({ ...scope, device: numericDevice, controller_id: null, controller_name: null,
    addresses: { items: numericAddresses, next_cursor: null, has_more: false },
    ports: { items: [], next_cursor: null, has_more: false }, fit_aps: { items: [], next_cursor: null, has_more: false },
  })
  const page = { ...scope, unknown_time_count: 0, next_cursor: null }
  const numericItem = { ...persistedPorts, device_id: 15, address_id: 17, task_id: 18 }
  m.taskRequest.mockResolvedValueOnce({ ...page, items: [numericItem] })
  m.persistedRaw.mockResolvedValueOnce(new TextEncoder().encode('独立核验的原始端口'))
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue('17')
  await wrapper.get('select[aria-label="档案观测类型"]').setValue('SWITCH_PORT_INVENTORY')
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(Object.fromEntries(new URL(m.taskRequest.mock.lastCall?.[0], 'http://localhost').searchParams))
    .toMatchObject({ device_id: '15', address_id: '17', operation: 'SWITCH_PORT_INVENTORY', role: 'BACKUP' })
  expect(wrapper.text()).toContain('已发布 · 事实 2 条')
  await button(wrapper, '查看原始证据').trigger('click'); await flushPromises()
  expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: site, launchId: launch }, '18', '9', digest, expect.any(AbortSignal))
  expect(wrapper.text()).toContain('独立核验的原始端口')

  m.taskRequest.mockResolvedValueOnce({ ...page, items: [{ ...numericItem, address_id: 16 }] })
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('采集档案不可读取或无法核实')
  expect(button(wrapper, '查看原始证据')).toBeUndefined()
  expect(button(wrapper, '保存完整 Raw')).toBeUndefined()
  assertNoLegacy()
  wrapper.unmount()
})

it.each([
  ['saved', '已核验并保存完整原始证据。'],
  ['started', '浏览器已开始下载原始证据。'],
  ['failed', '原始证据保存未确认，请重试。'],
  ['cancelled', ''],
])('saves the selected archive Raw with the exact receipt and handles %s', async (status, message) => {
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click')
  await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
  await wrapper.get('select[aria-label="档案观测类型"]').setValue('SWITCH_PORT_INVENTORY')
  await button(wrapper, '读取采集档案').trigger('click')
  await flushPromises()
  expect(m.download).not.toHaveBeenCalled()

  m.download.mockResolvedValueOnce({ status })
  await button(wrapper, '保存完整 Raw').trigger('click')
  await flushPromises()
  expect(m.download).toHaveBeenCalledExactlyOnceWith({
    apiPath: '/api/v2/integer/tasks/history/' + task + '/raw',
    query: { site_id: site, requested_launch_id: launch, session_id: String(persistedPorts.session_id), receipt_sha256: digest },
    suggestedName: 'NetConsole-V2-SWITCH_PORT_INVENTORY-' + task + '.raw',
  })
  expect(m.persistedRaw).not.toHaveBeenCalled()
  if (message) expect(wrapper.text()).toContain(message)
  if (status !== 'saved') expect(wrapper.text()).not.toContain('已核验并保存完整原始证据。')
  assertNoLegacy()
  wrapper.unmount()
})

it('suppresses an earlier Raw save result after selecting another management address', async () => {
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click')
  await flushPromises()
  const address = wrapper.get('select[aria-label="档案管理地址"]')
  await address.setValue(backup)
  await wrapper.get('select[aria-label="档案观测类型"]').setValue('SWITCH_PORT_INVENTORY')
  await button(wrapper, '读取采集档案').trigger('click')
  await flushPromises()

  let finish!: (result: { status: string }) => void
  m.download.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await button(wrapper, '保存完整 Raw').trigger('click')
  await address.setValue(primary)
  finish({ status: 'saved' })
  await flushPromises()
  expect(wrapper.text()).not.toContain('已核验并保存完整原始证据。')
  expect(button(wrapper, '保存完整 Raw')).toBeUndefined()
  wrapper.unmount()
})

it('rejects mis-scoped history and clears old evidence after target change or runtime loss', async () => {
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
  await wrapper.get('select[aria-label="档案观测类型"]').setValue('SWITCH_PORT_INVENTORY')
  m.taskRequest.mockResolvedValueOnce({ ...scope, unknown_time_count: 0, next_cursor: null,
    items: [{ ...persistedPorts, address_id: primary }] })
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('采集档案不可读取或无法核实')
  expect(button(wrapper, '查看原始证据')).toBeUndefined()
  let finish!: (value: unknown) => void
  m.taskRequest.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue(primary)
  expect(m.taskRequest.mock.lastCall?.[1].signal.aborted).toBe(true)
  finish({ ...scope, unknown_time_count: 0, next_cursor: null, items: [persistedPorts] })
  await flushPromises()
  expect(wrapper.text()).not.toContain('事实 2 条')
  markSiteContextSwitching()
  await flushPromises()
  expect(wrapper.find('[aria-label="V2 原生设备档案"]').exists()).toBe(false)
  runtimeStatus({ state: 'failed' })
  m.config.mockReturnValue({ hostType: 'electron' })
  await flushPromises()
  expect(wrapper.find('[aria-label="V2 原生设备档案"]').exists()).toBe(false)
  assertNoLegacy()
  wrapper.unmount()
})

it('uses the backend history cursor instead of treating a full terminal page as another page', async () => {
  const terminalItems = Array.from({ length: 20 }, (_, index) => ({
    ...item, task_id: String(BigInt(task) + BigInt(index)), observed_at_ns: String(BigInt(item.observed_at_ns) + BigInt(index)),
    raw_receipt_sha256: null,
  }))
  m.history.mockResolvedValueOnce({ ...scope, operation: 'HEARTBEAT', device_id: device, address_id: backup,
    evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: terminalItems, next_cursor: terminalItems.at(-1)!.task_id })
    .mockResolvedValueOnce({ ...scope, operation: 'HEARTBEAT', device_id: device, address_id: backup,
      evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ ...item, task_id: String(BigInt(task) + 20n), observed_at_ns: String(BigInt(item.observed_at_ns) + 20n), raw_receipt_sha256: null }], next_cursor: null })
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click'); await flushPromises()
  await wrapper.get('select[aria-label="档案管理地址"]').setValue(backup)
  await wrapper.get('select[aria-label="档案观测类型"]').setValue('HEARTBEAT')
  await button(wrapper, '读取采集档案').trigger('click'); await flushPromises()
  expect(m.history).toHaveBeenCalledOnce()
  expect(wrapper.get('[data-testid="archive-history-records"]').findAll('li')).toHaveLength(20)
  const nextPage = wrapper.findAll('button').at(-1)!
  expect(nextPage.attributes('disabled')).toBeUndefined()
  await nextPage.trigger('click'); await flushPromises()
  expect(m.history).toHaveBeenCalledTimes(2)
  expect(wrapper.get('[data-testid="archive-history-records"]').findAll('li')).toHaveLength(21)
  expect(wrapper.findAll('button').at(-1)!.attributes('disabled')).toBeDefined()
  wrapper.unmount()
})


it('exports only the visible applied native organization scope via a user-selected backend download', async () => {
  const wrapper = await render()
  await button(wrapper, '选择车站').trigger('click')
  await flushPromises()
  await wrapper.get('select[aria-label="档案设备类型"]').setValue('switch')
  await flushPromises()
  m.download.mockResolvedValue({ status: 'saved' })
  await button(wrapper, '导出筛选范围 CSV').trigger('click')
  await flushPromises()
  expect(m.download).toHaveBeenCalledWith({ apiPath:'/api/v2/integer/catalog/device-archive/export',
    query:{ site_id:site, requested_launch_id:launch, org_id:'2', kind:'switch' },
    suggestedName:'NetConsole-V2-设备档案.csv',filters:[{name:'CSV 文件',extensions:['csv']}] })
  expect(wrapper.text()).toContain('已保存当前筛选范围的基础档案')
  await button(wrapper, '导出筛选范围 XLSX').trigger('click')
  await flushPromises()
  expect(m.download).toHaveBeenLastCalledWith({ apiPath:'/api/v2/integer/catalog/device-archive/export',
    query:{ site_id:site, requested_launch_id:launch, org_id:'2', kind:'switch', format:'xlsx' },
    suggestedName:'NetConsole-V2-设备档案.xlsx',filters:[{name:'Excel 工作簿',extensions:['xlsx']}] })
  assertNoLegacy()
  wrapper.unmount()
})

it.each(['cancelled', 'started', 'failed'] as const)('does not report the standalone archive %s response as saved', async status => {
  const wrapper = await render()
  m.download.mockResolvedValue({ status })
  await button(wrapper, '导出筛选范围 XLSX').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('已保存当前筛选范围的基础档案 XLSX')
  if (status === 'failed') expect(wrapper.text()).toContain('档案 XLSX 导出失败')
  else expect(wrapper.text()).not.toContain('档案 XLSX 导出失败')
  wrapper.unmount()
})

it('shows only confirmed archive fields, updates exact current revision and independently rereads values', async () => {
  m.ready.mockResolvedValue({ ...scope, model:'netconsole-v2-integer', schema_version:1, profile:'persistent-readonly', status:'ready',device_archive_metadata_edit_enabled:true })
  const old={vendor:'H3C',model:null,serial:null,source:'USER_CONFIRMED',updated_at_ns:'1797990123456789012'}
  const fresh={...old,model:'S-data',updated_at_ns:'1797990123456789013'}
  m.archiveRead.mockResolvedValueOnce(old).mockResolvedValueOnce(fresh)
  m.archiveWrite.mockResolvedValueOnce(fresh)
  const wrapper=await render()
  await button(wrapper,'查看').trigger('click');await flushPromises()
  const region=wrapper.get('[aria-label="设备档案基础资料"]')
  expect(region.text()).toContain('H3C')
  expect(region.text()).toContain('未登记')
  expect(region.text()).toContain('用户确认')
  await button(wrapper,'维护基础档案').trigger('click')
  await region.get('input[aria-label="档案型号"]').setValue('S-data')
  await region.get('form').trigger('submit')
  await flushPromises()
  expect(m.archiveWrite).toHaveBeenCalledExactlyOnceWith({siteId:site,launchId:launch,deviceId:device},
    {vendor:'H3C',model:'S-data',serial:null,expected_updated_at_ns:old.updated_at_ns})
  expect(m.archiveRead).toHaveBeenCalledTimes(2)
  expect(region.text()).toContain('S-data')
  expect(region.find('form').exists()).toBe(false)
  assertNoLegacy()
  wrapper.unmount()
})

it('keeps the archive draft and its committed revision when Static refuses the save at capacity', async () => {
  m.ready.mockResolvedValue({ ...scope, model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly',
    status: 'ready', device_archive_metadata_edit_enabled: true })
  const old = { vendor: 'H3C', model: 'Original', serial: null, source: 'USER_CONFIRMED', updated_at_ns: '1797990123456789012' }
  const fresh = { ...old, model: 'Confirmed', updated_at_ns: '1797990123456789013' }
  m.archiveRead.mockResolvedValueOnce(old).mockResolvedValueOnce(fresh)
  m.archiveWrite.mockRejectedValueOnce(new ApiRequestError('snapshot at capacity', 409, 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
    .mockResolvedValueOnce(fresh)
  const wrapper = await render()
  await button(wrapper, '查看').trigger('click')
  await flushPromises()
  const region = wrapper.get('[aria-label="设备档案基础资料"]')
  await button(wrapper, '维护基础档案').trigger('click')
  const form = region.get('form')
  const model = form.get<HTMLInputElement>('input[aria-label="档案型号"]')
  await model.setValue('Longer draft')
  await form.trigger('submit')
  await flushPromises()
  expect(region.text()).toContain('基础资料超过快照容量上限，档案变更未保存。')
  expect(region.text()).toContain('Original')
  expect(model.element.value).toBe('Longer draft')
  expect(m.archiveRead).toHaveBeenCalledTimes(1)

  await model.setValue('Confirmed')
  await form.trigger('submit')
  await flushPromises()
  expect(m.archiveWrite).toHaveBeenLastCalledWith({ siteId: site, launchId: launch, deviceId: device },
    { vendor: 'H3C', model: 'Confirmed', serial: null, expected_updated_at_ns: old.updated_at_ns })
  expect(m.archiveRead).toHaveBeenCalledTimes(2)
  expect(region.text()).toContain('Confirmed')
  expect(region.find('form').exists()).toBe(false)
  wrapper.unmount()
})

it('opens exact independent integer device archive through original detail route, without loading unrelated inventory or V1', async()=>{
  const wrapper=await render(site)
  expect(m.detail).toHaveBeenCalledWith(site,device,expect.objectContaining({signal:expect.any(AbortSignal)}))
  expect(m.inventory).not.toHaveBeenCalled()
  expect(m.archiveRead).toHaveBeenCalledWith({siteId:site,launchId:launch,deviceId:device},expect.any(AbortSignal))
  expect(wrapper.text()).toContain(row.name)
  expect(wrapper.text()).toContain('返回档案列表')
  expect(wrapper.text()).toContain(row.backup_address)
  assertNoLegacy()
  markSiteContextSwitching()
  await flushPromises()
  expect(wrapper.text()).not.toContain(row.name)
  wrapper.unmount()
})
it('rejects a same-integer archive from another site before any device API',async()=>{
  const wrapper=await render('123')
  expect(wrapper.text()).toContain('设备档案所属局点与当前局点不一致')
  expect(m.detail).not.toHaveBeenCalled()
  expect(m.inventory).not.toHaveBeenCalled()
  assertNoLegacy()
  wrapper.unmount()
})
