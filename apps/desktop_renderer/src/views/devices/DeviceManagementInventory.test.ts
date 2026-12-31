// @vitest-environment happy-dom
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DeviceManagementInventory from './DeviceManagementInventory.vue'
import DeviceArchiveNativeWorkspace from './DeviceArchiveNativeWorkspace.vue'
import DeviceInventoryFacts from './DeviceInventoryFacts.vue'
import V2CollectionHistoryPanel from './V2CollectionHistoryPanel.vue'
import { organizationTree } from './useDeviceInventory'
import { routerKey } from 'vue-router'
import { ApiRequestError } from '../../api/client'
import { resetRendererFeaturesForTest, setRendererFeaturesForTest } from '../../features'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'

const m = vi.hoisted(() => ({ list: vi.fn(), detail: vi.fn(), organizations: vi.fn(), renameOrganization: vi.fn(), createOrganization: vi.fn(),
  openConsoleWorkspace: vi.fn(), setReturnTarget: vi.fn(), replaceDevice: vi.fn(), changePrimaryAddress: vi.fn(), changeBackupAddress: vi.fn(), addressHistory: vi.fn(), registerPort: vi.fn(),
  addressRoles: vi.fn(), swapAddressRoles: vi.fn(),
  download: vi.fn(), lldp: vi.fn(), lldpStatus: vi.fn(), lldpCollect: vi.fn(), optical: vi.fn(), history: vi.fn(), rawEvidence: vi.fn(), persistedHistory: vi.fn(), persistedRaw: vi.fn(), switchFacts: vi.fn(), softwareHistory: vi.fn(), nativeCollect: vi.fn(), configureSsh: vi.fn(), ready: vi.fn(), create: vi.fn(), update: vi.fn(), retire: vi.fn(),moveBatch:vi.fn(),retireSelection:vi.fn(), routePush: vi.fn(), runtime: vi.fn(), confirm: vi.fn(), success: vi.fn(), warning: vi.fn() }))
vi.mock('../../api/v2SwitchLldp', () => ({ getSwitchLldpPage: m.lldp, getSwitchLldpCollectionStatus: m.lldpStatus, collectSwitchLldp: m.lldpCollect }))
vi.mock('../../api/v2FitApOptical', () => ({ getFitApOpticalPage: m.optical }))
vi.mock('../../api/v2CollectionHistory', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api/v2CollectionHistory')>()),
  getV2CollectionHistory: m.history, getV2CollectionHistoryRawEvidence: m.rawEvidence,
  getV2PersistedTaskRawEvidence: m.persistedRaw,
}))
vi.mock('../../api/v2PersistentTaskHistory', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api/v2PersistentTaskHistory')>()), readPersistedTaskHistory: m.persistedHistory, readExactSwitchHistory: m.switchFacts,
}))
vi.mock('../../api/v2DeviceSoftwareVersion', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api/v2DeviceSoftwareVersion')>()),
  getDeviceSoftwareVersionHistory: m.softwareHistory,
}))
vi.mock('../../api/v2DeviceInventory', () => ({ listIntegerInventory: m.list, getIntegerInventoryDetail: m.detail,moveDeviceOrganizations:m.moveBatch,retireDeviceSelection:m.retireSelection,registerDeviceReplacement:m.replaceDevice, changeDevicePrimaryAddress: m.changePrimaryAddress, changeDeviceBackupAddress: m.changeBackupAddress, getSwitchManagementAddressHistory: m.addressHistory, addRegisteredDevicePort: m.registerPort,
  getDeviceManagementAddressRoles: m.addressRoles, swapDeviceManagementAddressRoles: m.swapAddressRoles }))
vi.mock('../../api/v2IntegerCatalog', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api/v2IntegerCatalog')>()),
  listIntegerCatalogOrganizations: m.organizations, getIntegerRuntimeReady: m.ready,
  createIntegerCatalogDevice: m.create, updateIntegerCatalogDevice: m.update, retireIntegerCatalogDevice: m.retire,
}))
vi.mock('../../stores/workspace', () => ({ useWorkspaceStore: () => ({
  activeTabId: 'device-inventory', openOrActivateRoute: m.openConsoleWorkspace, setTabReturnTarget: m.setReturnTarget,
}) }))
vi.mock('../../api/v2DeviceArchiveMetadata', () => ({ getArchiveMetadata: async () => null, putArchiveMetadata: vi.fn() }))
vi.mock('../../api/v2OrganizationInventory', () => ({ renameIntegerCatalogOrganization: m.renameOrganization, createIntegerCatalogOrganization: m.createOrganization }))
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: m.download, getRuntimeConfig: m.runtime, resolveApiUrl: (path: string) => path, getPlatformAdapter: () => ({ requestV2NativeCollection: m.nativeCollect, configureV2Ssh: m.configureSsh }) }))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: m.confirm }) }))
vi.mock('element-plus', async importOriginal => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: { success: m.success, warning: m.warning },
}))

const highId = '9007199254740993'
const launch = 'a'.repeat(32)
const params = { expectedSiteId: '8', expectedLaunchId: launch }
const device = { device_id: highId, name: 'Station switch', kind: 'switch', org_id: 2, retired: false,
  primary_address: '192.0.2.1', backup_address: '198.51.100.8' }
const page = (items = [device], cursor: string | null = highId) => ({
  site_id: 8, launch_id: launch, items, has_more: cursor !== null, next_cursor: cursor,
})
const orgPage = { site_id: 8, launch_id: launch, has_more: false, next_cursor: null,
  items: [{ org_id: 1, parent_org_id: null, kind: 'line', name: 'Line' }, { org_id: 2, parent_org_id: 1, kind: 'station', name: 'Station' }] }

const inventoryButton = { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' }
const inventoryInput = { props: ['modelValue'], emits: ['update:modelValue'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>' }

function open(copyMenu = false, organizationRenameEnabled = false, organizationCreateEnabled = false, enrolledHistoryRead = false) {
  return mount(DeviceManagementInventory, { props: { ...params, organizationRenameEnabled, organizationCreateEnabled, enrolledHistoryRead }, global: {
    provide: { [routerKey]: { push: m.routePush } },
    directives: { loading: () => undefined },
    stubs: {
      DeviceGroupPanel: { props: ['organizationTree'], emits: ['select'], template: '<aside><button data-testid="station" @click="$emit(\'select\',[\'2\'])">{{ organizationTree[0]?.children[0]?.label }}</button><slot/></aside>' },
      DevicePaneDivider: true,
      ContextPanel: { template: '<section><slot/></section>' },
      NcDataTable: { props: ['data', 'columns'], emits: ['selection-change'], template: '<div><button data-testid="select-current-page" @click="$emit(\'selection-change\',data)">选择当前页</button><div v-for="row in data" :key="row.device_id"><span>{{row.name}}</span><span>{{row.primary_address}}</span><span>{{row.backup_address}}</span><slot name="cell-actions" :row="row"/></div></div>' },
      'el-button': inventoryButton, 'el-input': inventoryInput,
      'el-select': true, 'el-option': true,
      'el-dropdown': copyMenu ? {template:'<div><slot/><slot name="dropdown"/></div>'} : true,
      'el-dropdown-menu': copyMenu ? {template:'<div><slot/></div>'} : true,
      'el-dropdown-item': copyMenu ? {props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'} : true,
      'el-dialog': { props: ['modelValue'], template: '<section v-if="modelValue"><slot/><slot name="footer"/></section>' },
      'el-form': { template: '<form><slot/></form>' }, 'el-form-item': { template: '<div><slot/></div>' },
      'el-tree-select': true,
      'el-empty': { props: ['description'], template: '<p>{{description}}</p>' }, 'el-alert': { props: ['title'], template: '<p>{{title}}</p>' }, 'el-skeleton': true,
    },
  } })
}
function clickText(wrapper: VueWrapper, text: string) {
  const button = wrapper.findAll('button').find(item => item.text() === text)
  if (!button) throw new Error('button not found: ' + text)
  return button.trigger('click')
}

describe('mature persistent inventory', () => {
  beforeEach(() => {
    m.runtime.mockReset().mockReturnValue({ hostType:'electron', integerPersistentReadOnly:{ siteId:'8', launchId:launch } })
    m.lldpStatus.mockReset().mockResolvedValue({ site_id: 8, launch_id: launch, device_id: highId, address_id: 3, collection_available: false })
    m.lldpCollect.mockReset()
    m.history.mockReset()
    m.history.mockResolvedValue({ site_id: '8', launch_id: launch, operation: 'SWITCH_LLDP',
      device_id: highId, address_id: '3', evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', next_cursor: null, items: [] })
    m.rawEvidence.mockReset()
    m.persistedHistory.mockReset().mockResolvedValue({ site_id: '8', launch_id: launch, items: [], next_cursor: null, unknown_time_count: 0 })
    m.persistedRaw.mockReset()
    m.switchFacts.mockReset()
    m.softwareHistory.mockReset().mockResolvedValue({ items: [], next_cursor: null })
    m.ready.mockReset().mockResolvedValue({ model:'netconsole-v2-integer', schema_version:1, site_id:8, launch_id:launch,
      status:'ready', profile:'persistent-readonly', write_enabled:false })
    m.create.mockReset(); m.update.mockReset(); m.retire.mockReset(); m.renameOrganization.mockReset(); m.createOrganization.mockReset(); m.routePush.mockReset().mockResolvedValue(undefined)
    m.confirm.mockReset().mockResolvedValue(true); m.success.mockReset(); m.warning.mockReset()
    m.list.mockReset().mockResolvedValue(page())
    m.download.mockReset().mockResolvedValue({ status: 'saved' })
    m.organizations.mockReset().mockResolvedValue(orgPage)
    m.detail.mockReset().mockResolvedValue({ site_id: 8, launch_id: launch, device,
      controller_id: null, controller_name: null,
      addresses: { items: [{ address_id: 3, role: 'PRIMARY', address: '192.0.2.1' },
        { address_id: 4, role: 'BACKUP', address: '198.51.100.8' }], has_more: false, next_cursor: null },
      ports: { items: [{ port_id: 5, name: 'GE1/0/1' }], has_more: false, next_cursor: null },
      fit_aps: { items: [], has_more: false, next_cursor: null },
    })
  })

  it('reuses mature workspace, organization selection, name/address search and keyset page controls', async () => {
    const wrapper = open()
    await flushPromises()
    expect(wrapper.find('.device-workspace').exists()).toBe(true)
    expect(wrapper.text()).toContain('Station switch')
    expect(wrapper.text()).toContain('192.0.2.1')
    expect(wrapper.text()).not.toContain(highId)
    expect(wrapper.get('[data-testid="station"]').text()).toBe('Station')
    await wrapper.get('[data-testid="station"]').trigger('click')
    await flushPromises()
    expect(m.list.mock.lastCall?.[1]).toEqual({ search: '', organization: '2', kind: '' })
    await wrapper.get('input').setValue('198.51.100')
    await clickText(wrapper, '搜索'); await flushPromises()
    expect(m.list.mock.lastCall?.[1]).toEqual({ search: '198.51.100', organization: '2', kind: '' })
    m.list.mockResolvedValueOnce(page([], null))
    await clickText(wrapper, '下一页'); await flushPromises()
    expect(m.list.mock.lastCall?.[2].afterId).toBe(highId)
    await clickText(wrapper, '上一页'); await flushPromises()
    expect(m.list.mock.lastCall?.[2].afterId).toBeUndefined()
    await clickText(wrapper, '详情'); await flushPromises()
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(wrapper.text()).toContain('GE1/0/1')
    expect(wrapper.text()).toContain('备用管理地址')
    expect(wrapper.findAll('button').find(item => item.text() === '新建设备')?.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).not.toContain(highId)
    wrapper.unmount()
  })

  // Known current-product gaps, not acceptance PASS. Keep these as explicit
  // expected failures until the coordinated typed backend replaces the feed.
  it.fails('FIT-AP split gap: ordinary list must reject a mixed AP entity feed', async () => {
    const ap = { ...device, device_id: '9007199254740994', name: 'AP must stay wireless', kind: 'fit_ap' }
    m.list.mockResolvedValue(page([device, ap], null))
    const wrapper = open(); await flushPromises()
    const leaked = wrapper.text().includes(ap.name)
    wrapper.unmount()
    expect(leaked).toBe(false)
  })

  it.fails('FIT-AP split gap: ordinary current-page count must not count AP rows', async () => {
    m.list.mockResolvedValue(page([device, { ...device, device_id: '9007199254740994', kind: 'fit_ap' }], null))
    const wrapper = open(); await flushPromises()
    const count = wrapper.find('.inventory-pagination').text()
    wrapper.unmount()
    expect(count).not.toContain('当前 2 台')
  })

  it.fails('FIT-AP split gap: ordinary batch selection must not select AP entities', async () => {
    m.list.mockResolvedValue(page([device, { ...device, device_id: '9007199254740994', kind: 'fit_ap' }], null))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid=select-current-page]').trigger('click'); await flushPromises()
    const selected = wrapper.text()
    wrapper.unmount()
    expect(selected).not.toContain('已选 2 台')
  })

  it('FIT-AP split evidence: full export is a backend-wide request, not proof from the visible ordinary page', async () => {
    m.list.mockResolvedValue(page([device], null))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '导出 CSV'); await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      apiPath: '/api/v2/integer/catalog/device-archive/export',
      query: { site_id: '8', requested_launch_id: launch },
    }))
    expect(m.list).toHaveBeenCalledTimes(1)
    // The native-save stub supplies no file bytes or typed row contract.
    // Backend full CSV/XLSX exclusion therefore remains NOT VERIFIED here.
    wrapper.unmount()
  })

  it('keeps the last verified device page and detail when the next page fails', async () => {
    const wrapper = open()
    await flushPromises()
    await clickText(wrapper, '详情')
    await flushPromises()
    expect(wrapper.text()).toContain('GE1/0/1')

    m.list.mockRejectedValueOnce(new Error('下一页读取失败'))
    await clickText(wrapper, '下一页')
    await flushPromises()

    expect(m.list.mock.lastCall?.[2].afterId).toBe(highId)
    expect(wrapper.text()).toContain('下一页读取失败')
    expect(wrapper.text()).toContain('保留上次读取结果')
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.text()).toContain('Station switch')
    expect(wrapper.text()).toContain('GE1/0/1')

    m.list.mockResolvedValueOnce(page([], null))
    await clickText(wrapper, '下一页')
    await flushPromises()
    expect(wrapper.text()).toContain('第 2 页')
    expect(wrapper.text()).not.toContain('Station switch')
    wrapper.unmount()
  })

  it('opens the original organization workspace from a trusted device readback, never an editable identifier', async () => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '查看所属组织')
    expect(m.routePush).toHaveBeenCalledWith({ name: 'rail-transit-infrastructure', query: {
      org_id: '2', org_site: '8', org_launch: launch,
    } })
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: 'b'.repeat(32) } })
    await clickText(wrapper, '查看所属组织')
    expect(m.routePush).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  function useRegisteredPortFixture(portCount: number) {
    const ports = Array.from({ length: portCount }, (_, index) => ({ port_id: index + 1, name: 'GE1/0/' + (index + 1) }))
    const newPort = { port_id: portCount + 1, name: 'GE1/0/' + (portCount + 1) }
    const original = m.detail.getMockImplementation()!
    m.detail.mockImplementation(async (site: string, id: string, options: { afterPortId?: number }) => {
      const fixture = await original(site, id, options)
      const start = Number(options.afterPortId ?? 0)
      const items = ports.slice(start, start + 100)
      const hasMore = start + items.length < ports.length
      return { ...fixture, ports: { items, has_more: hasMore, next_cursor: hasMore ? items.at(-1)!.port_id : null } }
    })
    const ready = m.ready.getMockImplementation()!
    m.ready.mockImplementation(async () => ({ ...await ready(), device_port_create_enabled: true }))
    m.registerPort.mockReset().mockImplementation(async () => {
      ports.push(newPort)
      return { site_id: 8, launch_id: launch, device_id: highId, ...newPort }
    })
    return { ports, newPort }
  }

  async function registerPort(wrapper: VueWrapper, name: string) {
    await wrapper.get('[data-testid="device-port-open"]').trigger('click')
    await wrapper.get('[data-testid="device-port-name"]').setValue(name)
    await wrapper.get('[data-testid="device-port-register"]').trigger('click')
    await flushPromises()
    expect(m.registerPort).toHaveBeenCalledTimes(1)
  }

  function displayedPorts(wrapper: VueWrapper) {
    const registration = wrapper.get('[data-testid="device-port-open"]')
    return Array.from(registration.element.parentElement!.parentElement!.querySelectorAll('ul > li'), item => item.textContent)
  }

  it.each([0, 5, 101, 220])('refreshes registered ports in the current switch detail with %i existing ports', async portCount => {
    const { ports, newPort } = useRegisteredPortFixture(portCount)
    const wrapper = open()
    try {
      await flushPromises()
      await clickText(wrapper, '详情'); await flushPromises()
      if (portCount === 101) {
        await clickText(wrapper, '加载更多端口'); await flushPromises()
      }
      const visibleBeforeRegistration = portCount === 220 ? 100 : portCount
      expect(displayedPorts(wrapper)).toEqual(ports.slice(0, visibleBeforeRegistration).map(port => port.name))
      const readsBeforeRegistration = m.detail.mock.calls.length
      await registerPort(wrapper, newPort.name)
      expect(m.detail).toHaveBeenCalledTimes(readsBeforeRegistration + 1)
      expect(m.detail.mock.lastCall?.[2].afterPortId).toBe(visibleBeforeRegistration || undefined)
      expect(displayedPorts(wrapper)).toEqual(ports.slice(0, visibleBeforeRegistration + 100).map(port => port.name))
      if (portCount === 220) {
        await clickText(wrapper, '加载更多端口'); await flushPromises()
        expect(displayedPorts(wrapper)).toEqual(ports.map(port => port.name))
      }
    } finally {
      wrapper.unmount()
    }
  })

  it('keeps loaded pages and the registration confirmation when the port follow-up request fails', async () => {
    const { ports, newPort } = useRegisteredPortFixture(101)
    const wrapper = open()
    try {
      await flushPromises()
      await clickText(wrapper, '详情'); await flushPromises()
      await clickText(wrapper, '加载更多端口'); await flushPromises()
      m.detail.mockRejectedValueOnce(new Error('读取后续端口失败'))
      await registerPort(wrapper, newPort.name)
      expect(displayedPorts(wrapper)).toEqual(ports.slice(0, -1).map(port => port.name))
      expect(wrapper.text()).toContain('读取后续端口失败')
      expect(wrapper.text()).toContain('已登记并独立读回端口 ' + newPort.name)
    } finally {
      wrapper.unmount()
    }
  })

  it('drops a pending registration refresh when the selected switch changes', async () => {
    const { newPort } = useRegisteredPortFixture(1)
    const tail = m.detail.getMockImplementation()!
    const previous = await tail('8', highId, {})
    const second = { ...device, device_id: '9007199254740994', name: 'Second switch' }
    m.list.mockResolvedValue(page([device, second], null))
    m.detail.mockClear().mockImplementation((site, id, options) => id === highId ? tail(site, id, options) : Promise.resolve({
      ...previous, device: second, ports: { items: [{ port_id: 99, name: 'Second switch port' }], has_more: false, next_cursor: null },
    }))
    const wrapper = open()
    let finish!: (value: typeof previous) => void
    try {
      await flushPromises()
      await clickText(wrapper, '详情'); await flushPromises()
      m.detail.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      await registerPort(wrapper, newPort.name)
      const signal = m.detail.mock.lastCall?.[2].signal
      await wrapper.findAll('button').filter(button => button.text() === '详情')[1]!.trigger('click')
      await flushPromises()
      expect(signal.aborted).toBe(true)
      finish({ ...previous, ports: { items: [newPort], has_more: false, next_cursor: null } })
      await flushPromises()
      expect(displayedPorts(wrapper)).toEqual(['Second switch port'])
    } finally {
      wrapper.unmount()
    }
  })

  it('refreshes only the registered port page in the device archive detail', async () => {
    const { ports, newPort } = useRegisteredPortFixture(101)
    const wrapper = mount(DeviceArchiveNativeWorkspace, {
      props: { ...params, siteName: 'Station', focusedDeviceId: highId, portCreateEnabled: true },
      global: {
        provide: { [routerKey]: { push: m.routePush } },
        stubs: { RouterLink: true, DeviceGroupPanel: true, 'el-tag': true, 'el-button': inventoryButton, 'el-input': inventoryInput },
      },
    })
    try {
      await flushPromises()
      await clickText(wrapper, '读取更多端口'); await flushPromises()
      expect(displayedPorts(wrapper)).toEqual(ports.map(port => port.name))
      await registerPort(wrapper, newPort.name)
      expect(m.detail.mock.lastCall?.[2].afterPortId).toBe(101)
      expect(displayedPorts(wrapper)).toEqual(ports.map(port => port.name))
    } finally {
      wrapper.unmount()
    }
  })

  it('opens the native terminal for the exact detail address and refuses a stale site or launch', async () => {
    const runtime = { hostType: 'electron', v2RuntimeTerminal: true, integerPersistentReadOnly: { siteId: '8', launchId: launch } }
    m.runtime.mockReturnValue(runtime)
    m.openConsoleWorkspace.mockReset().mockResolvedValue({ id: 'native-console' })
    m.setReturnTarget.mockReset()
    const record = await m.detail('8', highId)
    const backupId = '9223372036854775807'
    record.addresses.items[1].address_id = backupId
    setRendererFeaturesForTest({ 'module.console': { enabled: true, visible: true } })
    setActiveSiteContext({ site_id: '8', revision: launch })
    const wrapper = open()
    try {
      await flushPromises()
      await clickText(wrapper, '详情'); await flushPromises()
      const primary = wrapper.get('button[aria-label="打开控制台 192.0.2.1"]')
      const backup = wrapper.get('button[aria-label="打开控制台 198.51.100.8"]')
      await primary.trigger('click')
      await backup.trigger('click')
      await flushPromises()
      expect(m.openConsoleWorkspace.mock.calls).toEqual([
        ['/console?site_id=8&terminal_launch=' + launch + '&terminal_device=' + highId + '&terminal_address=3&terminal_role=PRIMARY'],
        ['/console?site_id=8&terminal_launch=' + launch + '&terminal_device=' + highId + '&terminal_address=' + backupId + '&terminal_role=BACKUP'],
      ])
      expect(m.setReturnTarget).toHaveBeenLastCalledWith('native-console', 'device-inventory')

      for (const binding of [{ siteId: '9', launchId: launch }, { siteId: '8', launchId: 'b'.repeat(32) }]) {
        m.runtime.mockReturnValue({ ...runtime, integerPersistentReadOnly: binding })
        await backup.trigger('click')
      }
      expect(m.openConsoleWorkspace).toHaveBeenCalledTimes(2)

      m.runtime.mockReturnValue(runtime)
      setRendererFeaturesForTest({ 'module.console': { enabled: false, visible: false } })
      await flushPromises()
      expect(wrapper.findAll('button[aria-label^="打开控制台"]')).toHaveLength(0)
    } finally {
      wrapper.unmount()
      clearSiteContext()
      resetRendererFeaturesForTest()
    }
  })

  it('renames an organization only with the runtime capability and verifies exact persistent readback', async () => {
    const renamed = { ...orgPage, items: orgPage.items.map(row => row.org_id === 1 ? { ...row, name: 'Line North' } : row) }
    m.renameOrganization.mockResolvedValue({ site_id: 8, launch_id: launch, org_id: 1 })
    m.organizations.mockResolvedValueOnce(orgPage).mockResolvedValueOnce(renamed)
    const wrapper = open(false, true)
    await flushPromises()
    await clickText(wrapper, '管理组织名称')
    await flushPromises()
    await wrapper.get('[data-testid="organization-rename-name"]').setValue('Line North')
    await wrapper.get('[data-testid="organization-rename-save"]').trigger('click')
    await flushPromises()
    expect(m.renameOrganization).toHaveBeenCalledExactlyOnceWith('8', '1', {
      name: 'Line North', expected_name: 'Line', expected_kind: 'line', expected_parent_id: null,
    })
    expect(m.organizations).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="organization-rename-save"]').exists()).toBe(false)
    wrapper.unmount()
  })
  it('creates a native organization under an exact parent and verifies persistent readback', async () => {
    const created = { ...orgPage, items: [...orgPage.items, { org_id: 3, parent_org_id: 1, kind: 'station', name: 'New Station' }] }
    m.createOrganization.mockResolvedValue({ site_id: 8, launch_id: launch, org_id: 3 })
    m.organizations.mockResolvedValueOnce(orgPage).mockResolvedValueOnce(created)
    const wrapper = open(false, false, true)
    await flushPromises()
    await clickText(wrapper, '新建组织')
    await wrapper.get('[data-testid="organization-create-name"]').setValue('New Station')
    await wrapper.get('[data-testid="organization-create-save"]').trigger('click')
    await flushPromises()
    expect(m.createOrganization).toHaveBeenCalledExactlyOnceWith('8', launch, {
      name: 'New Station', kind: 'station', parent_id: '1', expected_parent: { name: 'Line', kind: 'line', parent_id: null },
    })
    expect(m.organizations).toHaveBeenCalledTimes(3)
    expect(wrapper.find('[data-testid="organization-create-save"]').exists()).toBe(false)
    wrapper.unmount()
  })
  it('requires explicit parent reselection after refreshing a changed parent', async () => {
    const refreshed = { ...orgPage, items: [{ ...orgPage.items[0], name: 'Renamed Line' }, orgPage.items[1]] }
    m.createOrganization.mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(refreshed)
      throw new ApiRequestError('parent changed', 409, 'ORGANIZATION_PARENT_CHANGED')
    }).mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue({ ...refreshed, items: [...refreshed.items, { org_id: 3, parent_org_id: 1, kind: 'depot', name: 'New Depot' }] })
      return { site_id: 8, launch_id: launch, org_id: 3 }
    })
    const wrapper = open(false, false, true)
    await flushPromises()
    await clickText(wrapper, '新建组织')
    const name = wrapper.get<HTMLInputElement>('[data-testid="organization-create-name"]')
    const kind = wrapper.getComponent('el-select-stub[data-testid="organization-create-kind"]') as VueWrapper
    const parent = wrapper.getComponent('el-select-stub[data-testid="organization-create-parent"]') as VueWrapper
    const save = wrapper.get<HTMLButtonElement>('[data-testid="organization-create-save"]')
    await name.setValue('New Depot')
    kind.vm.$emit('update:modelValue', 'depot')
    await save.trigger('click')
    await flushPromises()
    expect(m.createOrganization).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('上级组织已变化，请刷新后重新选择。')
    expect(name.element.value).toBe('New Depot')
    expect(kind.attributes('modelvalue')).toBe('depot')
    expect(parent.attributes('modelvalue')).toBe('')
    expect(save.element.disabled).toBe(true)
    await save.trigger('click')
    await flushPromises()
    expect(m.createOrganization).toHaveBeenCalledTimes(1)

    parent.vm.$emit('update:modelValue', '1')
    await flushPromises()
    await save.trigger('click')
    await flushPromises()
    expect(m.createOrganization).toHaveBeenCalledTimes(2)
    expect(m.createOrganization).toHaveBeenLastCalledWith('8', launch, {
      name: 'New Depot', kind: 'depot', parent_id: '1', expected_parent: { name: 'Renamed Line', kind: 'line', parent_id: null },
    })
    expect(wrapper.find('[data-testid="organization-create-save"]').exists()).toBe(false)
    wrapper.unmount()
  })
  it('ignores stale A response after scope changes to B and back', async () => {
    let resolveA: (value: ReturnType<typeof page>) => void = () => undefined
    m.list.mockImplementationOnce(() => new Promise(resolve => { resolveA = resolve }))
    const wrapper = open()
    const first = m.list.mock.calls[0][2].signal as AbortSignal
    const launchB = 'b'.repeat(32)
    m.list.mockResolvedValueOnce({ ...page([], null), site_id: 9, launch_id: launchB })
    m.organizations.mockResolvedValueOnce({ ...orgPage, site_id: 9, launch_id: launchB })
    await wrapper.setProps({ expectedSiteId: '9', expectedLaunchId: launchB })
    await flushPromises()
    expect(first.aborted).toBe(true)
    m.list.mockResolvedValueOnce(page([{...device, name:'Current A'}], null))
    await wrapper.setProps(params)
    await flushPromises()
    resolveA(page([{...device, name:'Stale A'}], null))
    await flushPromises()
    expect(wrapper.text()).toContain('Current A')
    expect(wrapper.text()).not.toContain('Stale A')
    wrapper.unmount()
  })

  it('reads current LLDP by explicit primary/backup address, distinguishes empty observation from missing, and ignores stale response', async () => {
    m.lldp.mockReset()
    const primary = { site_id: 8, launch_id: launch, device_id: highId, address_id: 3,
      status: 'observed', observed_at_ns: '1797916500000000000', next_cursor: null, items: [] }
    let resolvePrimary!: (value: typeof primary) => void
    m.lldp.mockImplementationOnce(() => new Promise(resolve => { resolvePrimary = resolve }))
    m.lldp.mockResolvedValueOnce({ ...primary, address_id: 4, status: 'absent', observed_at_ns: null })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    expect(m.lldp).not.toHaveBeenCalled()
    await clickText(wrapper, '主 · 192.0.2.1')
    const stale = m.lldp.mock.lastCall?.[1].signal as AbortSignal
    await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises()
    expect(stale.aborted).toBe(true)
    expect(m.lldp.mock.lastCall?.[0]).toEqual({ siteId: '8', launchId: launch, deviceId: highId, addressId: '4' })
    expect(wrapper.text()).toContain('无当前 LLDP 观测记录')
    resolvePrimary(primary); await flushPromises()
    expect(wrapper.text()).not.toContain('已验证：0 个邻居')
    m.lldp.mockResolvedValueOnce(primary)
    await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
    expect(wrapper.text()).toContain('已验证：0 个邻居')
    expect(wrapper.text()).toContain('观测时间 (Unix ns)：' + primary.observed_at_ns)
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: 'b'.repeat(32) } })
    await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises()
    expect(m.lldp).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).not.toContain('已验证：0 个邻居')
    wrapper.unmount()
  })

  it.each([
    { kind: 'switch', role: 'BACKUP', address: '192.0.2.1' },
    { kind: 'switch', role: 'PRIMARY', address: '192.0.2.99' },
    { kind: 'fit_ap', role: 'BACKUP', address: '192.0.2.1' },
    { kind: 'fit_ap', role: 'PRIMARY', address: '192.0.2.99' },
  ])('invalidates displayed and pending $kind facts when the same address ID becomes $role $address', async ({ kind, role, address }) => {
    const original = { address_id: 3, role: 'PRIMARY', address: '192.0.2.1' }
    m.detail.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device: { ...device, kind },
      controller_id: kind === 'fit_ap' ? 7 : null, controller_name: null,
      addresses: { items: [original], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null } })
    const response = { site_id: 8, launch_id: launch, device_id: highId, fit_ap_id: highId, address_id: 3,
      status: 'observed', observed_at_ns: '1797916500000000000', next_cursor: null,
      items: [{ local_interface: 'Previous-Evidence', interface: 'Previous-Evidence', ac_id: 7, rx_dbm: -3, tx_dbm: null,
        observed_at_ns: '1797916500000000000' }] }
    const read = kind === 'switch' ? m.lldp : m.optical
    read.mockReset().mockResolvedValueOnce(response)
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
    const facts = wrapper.getComponent(DeviceInventoryFacts)
    expect(facts.text()).toContain('Previous-Evidence')
    const detail = facts.props('detail')
    detail.addresses.items = [{ ...original }]
    await flushPromises()
    expect(facts.text()).toContain('Previous-Evidence')
    detail.addresses.items = [{ address_id: 3, role, address }]
    await flushPromises()
    expect(facts.text()).not.toContain('Previous-Evidence')
    expect(facts.find('[aria-pressed="true"]').exists()).toBe(false)
    let finish!: (value: typeof response) => void
    read.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await clickText(wrapper, `${role === 'PRIMARY' ? '主' : '备'} · ${address}`)
    const signal = read.mock.lastCall?.[1].signal as AbortSignal
    detail.addresses.items = [{ ...original }]
    await flushPromises()
    expect(signal.aborted).toBe(true)
    finish(response); await flushPromises()
    expect(facts.text()).not.toContain('Previous-Evidence')
    expect(facts.find('[data-testid="switch-port-history-selected"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('opens the exact raw-only switch-port task from the formal detail without relabeling old Current', async () => {
    const taskId = '9007199254740995'
    m.lldp.mockResolvedValue({ site_id: 8, launch_id: launch, device_id: highId, address_id: 3,
      status: 'observed', observed_at_ns: '1797916500000000000', next_cursor: null,
      items: [{ local_interface: 'GE1/0/1', neighbor_sysname: 'Previous-LLDP' }] })
    m.persistedHistory.mockResolvedValue({ site_id: '8', launch_id: launch, next_cursor: null, unknown_time_count: 0,
      items: [{ task_id: taskId, session_id: '14', operation: 'SWITCH_PORT_INVENTORY', state: 'RAW_ONLY',
        source_id: '1', generation_id: '1', device_id: highId, address_id: '3', role: 'PRIMARY',
        completed_at_ns: '1797916600000000000', outcome: 'RAW_ONLY', fact_count: null,
        raw_receipt_sha256: 'a'.repeat(64) }],
    })
    m.persistedRaw.mockResolvedValue(new TextEncoder().encode('this-task-port-raw ---- More ----'))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
    const history = wrapper.findAllComponents({ name: 'V2CollectionHistoryPanel' })
      .find(panel => panel.props('operation') === 'SWITCH_PORT_INVENTORY')
    expect(history, 'formal device detail must expose switch-port task evidence').toBeDefined()
    await history!.get('[data-testid="switch-port-history-selected"]').trigger('click'); await flushPromises()
    expect(m.persistedHistory).toHaveBeenCalledWith({ siteId: '8', launchId: launch }, expect.objectContaining({
      operation: 'SWITCH_PORT_INVENTORY', target: { deviceId: highId, addressId: '3', role: 'PRIMARY' }, cursor: null,
    }))
    expect(wrapper.text()).toContain('RAW_ONLY')
    expect(wrapper.text()).toContain('Previous-LLDP')
    expect(wrapper.text()).not.toContain('本次 LLDP 已发布')
    await history!.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click')
    await flushPromises()
    expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith(
      { siteId: '8', launchId: launch }, taskId, '14', 'a'.repeat(64), expect.any(AbortSignal),
    )
    expect(history!.find('[data-testid="collection-history-switch-port-facts"]').exists()).toBe(false)
    expect(history!.get('[data-testid="collection-history-raw"]').text()).toContain(`Task ${taskId}`)
    expect(history!.text()).toContain('this-task-port-raw ---- More ----')
    await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises()
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    wrapper.unmount()
  })

  const addressHistoryToggle = '[data-testid="switch-address-history-toggle"]'
  const oldAddressId = '9007199254741011'
  const oldAddressEntry = { address_id: oldAddressId, role: 'PRIMARY', address: '2001:db8::2',
    opened_at_ns: null, closed_at_ns: '1797916500000000000' }
  const oldAddressPage = { model: 'netconsole-v2-integer', schema_version: 1, site_id: 8, launch_id: launch,
    device_id: highId, items: [oldAddressEntry], next_cursor: null }

  it.each(['switch', 'other'])('reads diagnostic Raw and software Facts for the closed backup on a retired %s device', async kind => {
    const closedBackup = { ...oldAddressEntry, role: 'BACKUP', address: '198.51.100.8' }
    const retired = { ...device, kind, retired: true }
    m.list.mockResolvedValue(page([retired], null))
    const fixture = await m.detail()
    m.detail.mockResolvedValue({ ...fixture, device: retired, addresses: { ...fixture.addresses,
      items: fixture.addresses.items.filter((row: { role: string }) => row.role !== 'BACKUP'),
    } })
    m.addressHistory.mockReset().mockResolvedValue({ ...oldAddressPage, items: [closedBackup] })
    const task = { task_id: '32', session_id: '42', operation: 'DEVICE_DIAGNOSTIC', state: 'COMPLETED',
      device_id: highId, address_id: oldAddressId, role: 'BACKUP', completed_at_ns: '1797916300000000000',
      outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }
    m.persistedHistory.mockResolvedValue({ items: [task], next_cursor: null })
    m.persistedRaw.mockResolvedValue(new TextEncoder().encode('original backup diagnostic'))
    m.softwareHistory.mockResolvedValue({ items: [{ ...task, observed_at_ns: task.completed_at_ns,
      evidence: 'b'.repeat(64), software_version: 'Version 7.1.070' }], next_cursor: null })
    m.lldp.mockClear()
    const wrapper = open(false, false, false, true)
    try {
      await flushPromises()
      await clickText(wrapper, '详情'); await flushPromises()
      await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
      const history = wrapper.get('.closed-address-history')
      await history.get(`[data-testid="switch-closed-address-${oldAddressId}"]`).trigger('click')
      expect(m.persistedHistory).not.toHaveBeenCalled()
      await clickText(wrapper, '查看诊断与软件版本历史')
      await flushPromises()
      expect(m.persistedHistory).toHaveBeenCalledExactlyOnceWith({ siteId: '8', launchId: launch }, expect.objectContaining({
        operation: 'DEVICE_DIAGNOSTIC', target: { deviceId: highId, addressId: oldAddressId, role: 'BACKUP' },
      }))
      expect(m.softwareHistory).toHaveBeenCalledExactlyOnceWith('8', launch, highId, oldAddressId, expect.any(Object))
      expect(history.get('[data-testid="device-software-version-history"]').text()).toContain('Version 7.1.070')
      await history.get('[data-testid="device-diagnostic-raw-replay-32"]').trigger('click'); await flushPromises()
      expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: '8', launchId: launch }, '32', '42',
        task.raw_receipt_sha256, expect.any(AbortSignal))
      expect(history.get('[data-testid="device-diagnostic-raw-preview"]').text()).toBe('original backup diagnostic')
      await wrapper.get('.device-detail-drawer').trigger('keydown.esc'); await flushPromises()
      expect(wrapper.find('[data-testid="device-diagnostic-raw-preview"]').exists()).toBe(false)
      expect(m.lldp).not.toHaveBeenCalled()
      expect(m.nativeCollect).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('opens MR history actions against the closed address from the same device detail', async () => {
    const mr = { ...device, kind: 'mr' }
    m.list.mockResolvedValue(page([mr]))
    m.detail.mockResolvedValue({ ...(await m.detail()), device: mr })
    m.addressHistory.mockReset().mockResolvedValue(oldAddressPage)
    const wrapper = open(false, false, false, true); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
    const history = wrapper.get('.closed-address-history')
    await history.get('[data-testid="switch-closed-address-' + oldAddressId + '"]').trigger('click'); await flushPromises()
    expect(history.findAll('[data-testid="native-mr-archive-history"]')).toHaveLength(3)
    expect(history.findAll('[data-testid="native-mr-archive-export"]')).toHaveLength(3)
    expect(history.find('[data-testid="switch-port-history-selected"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('opens history and exact Raw for the old endpoint from the same switch detail', async () => {
    m.addressHistory.mockReset().mockResolvedValue(oldAddressPage)
    m.persistedHistory.mockResolvedValue({ site_id: '8', launch_id: launch, next_cursor: null, unknown_time_count: 0,
      items: [{ task_id: 32, session_id: 42, operation: 'SWITCH_PORT_INVENTORY', state: 'RAW_ONLY',
        source_id: 1, generation_id: 1, device_id: highId, address_id: oldAddressId, role: 'PRIMARY',
        completed_at_ns: '1797916300000000000', outcome: 'RAW_ONLY', fact_count: null, raw_receipt_sha256: 'a'.repeat(64) }],
    })
    m.persistedRaw.mockResolvedValue(new TextEncoder().encode('previous-address raw'))
    const wrapper = open(false, false, false, true); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    const currentReads = m.lldp.mock.calls.length
    expect(m.addressHistory).not.toHaveBeenCalled()
    await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
    const history = wrapper.get('.closed-address-history')
    expect(history.text()).toContain('关闭于')
    expect(m.addressHistory).toHaveBeenCalledExactlyOnceWith('8', launch, highId, null, expect.any(AbortSignal))
    await history.get('[data-testid="switch-closed-address-' + oldAddressId + '"]').trigger('click'); await flushPromises()
    expect(history.text()).toContain('启用时间 未记录')
    await history.get('[data-testid="switch-port-history-selected"]').trigger('click'); await flushPromises()
    expect(m.persistedHistory).toHaveBeenCalledExactlyOnceWith({ siteId: '8', launchId: launch }, expect.objectContaining({
      operation: 'SWITCH_PORT_INVENTORY', target: { deviceId: highId, addressId: oldAddressId, role: 'PRIMARY' }, cursor: null,
    }))
    expect(history.find('[data-testid="switch-port-history-all"]').exists()).toBe(false)
    expect(history.find('[data-testid="switch-lldp-history-all"]').exists()).toBe(false)
    await history.findAll('button').find(button => button.text() === '回放 Raw')!.trigger('click'); await flushPromises()
    expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith({ siteId: '8', launchId: launch }, '32', '42', 'a'.repeat(64), expect.any(AbortSignal))
    expect(history.get('[data-testid="collection-history-raw"]').text()).toContain('previous-address raw')
    m.persistedHistory.mockResolvedValueOnce({ ...oldAddressPage, items: [], unknown_time_count: 0 })
    await history.findAll('button').find(button => button.text() === '读取 Tasks / History')!.trigger('click'); await flushPromises()
    expect(m.persistedHistory).toHaveBeenLastCalledWith({ siteId: '8', launchId: launch }, expect.objectContaining({
      operation: 'SWITCH_LLDP', target: { deviceId: highId, addressId: oldAddressId, role: 'PRIMARY' }, cursor: null,
    }))
    expect(m.lldp).toHaveBeenCalledTimes(currentReads)
    await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
    expect(wrapper.find('[data-testid="collection-history-raw"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows optical Facts for a closed backup address from its original port capture', async () => {
    const closedBackup = { ...oldAddressEntry, role: 'BACKUP', address: '192.0.2.82' }
    const task = { task_id: '32', session_id: '42', operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED',
      device_id: highId, address_id: oldAddressId, role: 'BACKUP', current_address: null,
      completed_at_ns: '1797916300000000000', outcome: 'OBSERVED', fact_count: 2, raw_receipt_sha256: 'a'.repeat(64) }
    m.addressHistory.mockReset().mockResolvedValue({ ...oldAddressPage, items: [closedBackup] })
    m.persistedHistory.mockResolvedValueOnce({ site_id: '8', launch_id: launch, next_cursor: null,
      unknown_time_count: 0, items: [task] })
    m.switchFacts.mockResolvedValueOnce({ ...task, site_id: '8', launch_id: launch,
      vendor: 'H3C', captured_address: closedBackup.address, observed_at_ns: task.completed_at_ns,
      receipt_sha256: task.raw_receipt_sha256, evidence: 'NATIVE_RAW_REPARSED_COMMITTED_FACTS',
      items: [{ interface_name: 'GE1/0/1', rx_power: '-10.10 dBm', tx_power: '0' },
        { interface_name: 'GE1/0/2', rx_power: null, tx_power: 'N/A' }],
    })
    const wrapper = open(false, false, false, true)
    try {
      await flushPromises()
      await clickText(wrapper, '详情'); await flushPromises()
      const currentReads = m.lldp.mock.calls.length
      await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
      const history = wrapper.get('.closed-address-history')
      await history.get('[data-testid="switch-closed-address-' + oldAddressId + '"]').trigger('click')
      await history.get('[data-testid="switch-port-history-selected"]').trigger('click'); await flushPromises()
      const scope = { siteId: '8', launchId: launch }
      expect(m.persistedHistory).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining({
        operation: 'SWITCH_PORT_INVENTORY', target: { deviceId: highId, addressId: oldAddressId, role: 'BACKUP' },
      }))
      await history.get('[data-testid="collection-history-switch-port-facts"]').trigger('click'); await flushPromises()
      expect(m.switchFacts).toHaveBeenCalledExactlyOnceWith(scope, task, expect.any(AbortSignal))
      expect(m.lldp).toHaveBeenCalledTimes(currentReads)
      const facts = history.get('[data-testid="collection-history-switch-port-facts-panel"]')
      expect(facts.text()).toContain(closedBackup.address)
      expect(facts.get('thead').text()).toContain('收光 (dBm)')
      expect(facts.get('thead').text()).toContain('发光 (dBm)')
      const [first, second] = facts.findAll('tbody tr')
      expect(first!.findAll('td').map(cell => cell.text())).toEqual(['GE1/0/1', '未报告', '未报告', '未报告', '-10.10', '0', '未报告', '未报告'])
      expect(second!.findAll('td').map(cell => cell.text())).toEqual(['GE1/0/2', '未报告', '未报告', '未报告', '未报告', '未报告', '未报告', '未报告'])
    } finally { wrapper.unmount() }
  })

  it('rejects mismatched old address history and clears an in-flight read when the detail closes', async () => {
    m.addressHistory.mockReset().mockResolvedValueOnce({ ...oldAddressPage, device_id: '9007199254740994' })
    const wrapper = open(false, false, false, true); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
    expect(wrapper.get('.closed-address-history').text()).toContain('历史管理地址读取失败')
    expect(wrapper.text()).not.toContain(oldAddressEntry.address)
    let finish!: (page: typeof oldAddressPage) => void
    m.addressHistory.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await clickText(wrapper, '重试'); await flushPromises()
    const signal: AbortSignal = m.addressHistory.mock.lastCall?.[4]
    await wrapper.get('.device-detail-drawer').trigger('keydown.esc'); await flushPromises()
    expect(signal.aborted).toBe(true)
    finish(oldAddressPage); await flushPromises()
    expect(wrapper.text()).not.toContain(oldAddressEntry.address)
    wrapper.unmount()
  })

  it('uses the exact old-address cursor when retrying a failed older page', async () => {
    const firstPage = Array.from({ length: 20 }, (_, index) => ({ ...oldAddressEntry,
      address_id: String(BigInt(oldAddressId) + 20n - BigInt(index)), address: '192.0.2.' + (30 + index),
    }))
    const next = firstPage.at(-1)!.address_id
    m.addressHistory.mockReset().mockResolvedValueOnce({ ...oldAddressPage, items: firstPage, next_cursor: next })
      .mockRejectedValueOnce(new Error('history unavailable')).mockResolvedValueOnce(oldAddressPage)
    const wrapper = open(false, false, false, true); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await wrapper.get(addressHistoryToggle).trigger('click'); await flushPromises()
    await clickText(wrapper, '下一页历史地址'); await flushPromises()
    await clickText(wrapper, '重试'); await flushPromises()
    expect(m.addressHistory.mock.calls.map(call => call[3])).toEqual([null, next, next])
    expect(wrapper.get('.closed-address-history').text()).toContain(oldAddressEntry.address)
    expect(wrapper.get('.closed-address-history').text()).not.toContain(firstPage[0]!.address)
    wrapper.unmount()
  })

  it('finds a removed backup address in retired switch history without reading Current', async () => {
    const retired = { ...device, retired: true }
    const fixture = await m.detail('8', highId, {})
    m.detail.mockReset().mockResolvedValue({ ...fixture, device: retired, addresses: { ...fixture.addresses, items: [] } })
    m.list.mockResolvedValue(page([retired], null))
    m.lldp.mockClear()
    m.persistedHistory.mockResolvedValueOnce({ site_id: '8', launch_id: launch, next_cursor: null, unknown_time_count: 0,
      items: [{ task_id: '42', session_id: '43', operation: 'SWITCH_PORT_INVENTORY', state: 'COMPLETED',
        device_id: highId, address_id: '4', role: 'BACKUP', current_address: null,
        completed_at_ns: '1797916600000000000', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }],
    })
    const wrapper = open(); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      await wrapper.get('[data-testid="switch-port-history-all"]').trigger('click'); await flushPromises()
      expect(m.persistedHistory).toHaveBeenCalledWith({ siteId: '8', launchId: launch }, expect.objectContaining({
        operation: 'SWITCH_PORT_INVENTORY', target: { deviceId: highId }, cursor: null,
      }))
      expect(wrapper.get('[data-testid="switch-port-history-captured-target"]').text()).toBe('4 · 备用')
      expect(wrapper.find('[data-testid="switch-port-history-selected"]').exists()).toBe(false)
      expect(wrapper.find('[aria-label="SWITCH_PORT_INVENTORY 当前端口"]').exists()).toBe(false)
      expect(m.lldp).not.toHaveBeenCalled()
      expect(m.history).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it.each([false, true])('reads LLDP Facts and Raw for a removed backup address when retired is %s', async retired => {
    const record = { ...device, retired, backup_address: '198.51.100.8' }
    const detail = await m.detail('8', highId, {})
    m.detail.mockReset().mockResolvedValue({ ...detail, device: record, addresses: { ...detail.addresses,
      items: retired ? [] : [{ address_id: 9, role: 'BACKUP', address: record.backup_address }],
    } })
    m.list.mockResolvedValue(page([record], null))
    m.lldp.mockReset().mockResolvedValue({ site_id: 8, launch_id: launch, device_id: highId, address_id: 9,
      status: 'absent', observed_at_ns: null, next_cursor: null, items: [] })
    const history = { site_id: '8', launch_id: launch, unknown_time_count: 0 }
    const task = { task_id: '42', session_id: '43', operation: 'SWITCH_LLDP', state: 'COMPLETED',
      device_id: highId, address_id: '4', role: 'BACKUP', current_address: null, captured_address: record.backup_address,
      completed_at_ns: '1797916600000000000', outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }
    m.persistedHistory.mockResolvedValueOnce({ ...history, items: [], next_cursor: '44' })
      .mockResolvedValueOnce({ ...history, items: [task], next_cursor: null })
    m.switchFacts.mockResolvedValue({ ...task, vendor: 'H3C', observed_at_ns: task.completed_at_ns,
      items: [{ local_interface: 'GE1/0/1', neighbor_sysname: 'Original LLDP neighbor' }] })
    m.persistedRaw.mockResolvedValue(new TextEncoder().encode('Original LLDP Raw'))
    const wrapper = open(); await wrapper.setProps({ enrolledHistoryRead: true }); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      if (!retired) { await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises() }
      await wrapper.get('[data-testid="switch-lldp-history-all"]').trigger('click'); await flushPromises()
      const scope = { siteId: '8', launchId: launch }
      expect(m.persistedHistory).toHaveBeenNthCalledWith(1, scope, expect.objectContaining({
        operation: 'SWITCH_LLDP', target: { deviceId: highId }, cursor: null,
      }))
      await wrapper.get('[data-testid="collection-history-next"]').trigger('click'); await flushPromises()
      expect(m.persistedHistory).toHaveBeenNthCalledWith(2, scope, expect.objectContaining({
        operation: 'SWITCH_LLDP', target: { deviceId: highId }, cursor: '44',
      }))
      expect(wrapper.get('[data-testid="switch-lldp-history-captured-target"]').text()).toBe('4 · 备用')
      await wrapper.get('[data-testid="collection-history-switch-lldp"]').trigger('click'); await flushPromises()
      expect(m.switchFacts).toHaveBeenCalledExactlyOnceWith(scope, task, expect.any(AbortSignal))
      expect(wrapper.get('[data-testid="collection-history-switch-lldp-facts"]').text()).toContain('Original LLDP neighbor')
      await clickText(wrapper, '回放 Raw'); await flushPromises()
      expect(m.persistedRaw).toHaveBeenCalledExactlyOnceWith(scope, '42', '43', task.raw_receipt_sha256, expect.any(AbortSignal))
      expect(wrapper.get('[data-testid="collection-history-raw"]').text()).toContain('Original LLDP Raw')
      await clickText(wrapper, '保存 Raw'); await flushPromises()
      expect(m.download).toHaveBeenCalledWith(expect.objectContaining({ apiPath: '/api/v2/integer/tasks/history/42/raw',
        query: { site_id: '8', requested_launch_id: launch, session_id: '43', receipt_sha256: task.raw_receipt_sha256 } }))
      expect(m.lldp).toHaveBeenCalledTimes(retired ? 0 : 1)
      expect(m.lldpCollect).not.toHaveBeenCalled()
      expect(m.history).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('offers approved LLDP collection from the mature device detail and refreshes the saved fact', async () => {
    const previous = { site_id: 8, launch_id: launch, device_id: highId, address_id: 3,
      status: 'observed', observed_at_ns: '1797916500000000000', next_cursor: null, items: [] }
    const observed = { ...previous, observed_at_ns: '1797916500000000001' }
    m.lldp.mockReset().mockResolvedValueOnce(previous).mockResolvedValue(observed)
    m.lldpStatus.mockResolvedValue({ ...observed, collection_available: true })
    m.lldpCollect.mockResolvedValue({ ...observed, status: 'observed', count: 0 })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
    await clickText(wrapper, '采集一次 LLDP'); await flushPromises()
    expect(m.lldpCollect).toHaveBeenCalledWith(
      { siteId: '8', launchId: launch, deviceId: highId, addressId: '3' },
      expect.any(AbortSignal),
    )
    expect(m.lldp.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(wrapper.text()).toContain('本次采集已发布：0 个邻居。')
    wrapper.unmount()
  })

  it('does not attach an old LLDP collection receipt after leaving and reselecting its address during refresh', async () => {
    const observed = { site_id: 8, launch_id: launch, device_id: highId, address_id: 3,
      status: 'observed', observed_at_ns: '1797916500000000000', next_cursor: null, items: [] }
    let finish!: (value: typeof observed) => void
    m.lldp.mockReset().mockResolvedValue(observed)
      .mockResolvedValueOnce(observed).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    m.lldpStatus.mockResolvedValue({ ...observed, collection_available: true })
    m.lldpCollect.mockResolvedValue({ ...observed, status: 'observed', count: 7 })
    const wrapper = open()
    try {
      await flushPromises(); await clickText(wrapper, '详情'); await flushPromises()
      await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
      await clickText(wrapper, '采集一次 LLDP'); await flushPromises()
      const stale = m.lldp.mock.lastCall?.[1].signal as AbortSignal
      await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises()
      await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
      expect(stale.aborted).toBe(true)
      expect(wrapper.text()).toContain('已验证：0 个邻居')
      finish(observed); await flushPromises()
      expect(wrapper.text()).not.toContain('本次 LLDP 已发布：7 个邻居')
      expect(wrapper.text()).toContain('已验证：0 个邻居')
    } finally { finish?.(observed); wrapper.unmount() }
  })

  it('reads true AP optical values in mature detail (including zero versus unrecorded) without starting collection', async () => {
    m.optical.mockReset().mockResolvedValue({ site_id: '8', launch_id: launch, fit_ap_id: highId, address_id: '3', next_cursor: null,
      items: [{ interface: 'GE1', ac_id: 7, source_id: 2, generation_id: 3, observed_at_ns: '1797916500000000000',
        rx_dbm: null, tx_dbm: 0 }] })
    const fixture = await m.detail('8', highId, {})
    m.detail.mockClear().mockResolvedValue({ ...fixture, device: { ...device, kind: 'fit_ap' }, controller_id: 7, controller_name: 'Verified AC' })
    m.list.mockResolvedValue(page([{ ...device, kind: 'fit_ap' }], null))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    expect(m.optical).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Verified AC')
    await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
    expect(m.optical.mock.lastCall?.[0]).toEqual({ siteId:'8', launchId:launch, fitApId:highId, addressId:'3' })
    const facts = wrapper.get('[aria-label="当前 AP 光功率"]')
    expect(facts.text()).toContain('GE1')
    expect(facts.text()).toContain('接收 (dBm)未记录')
    expect(facts.text()).toContain('发送 (dBm)0')
    expect(facts.text()).not.toContain(highId)
    wrapper.unmount()
  })

  it('passes the displayed AC, assignment period and endpoint to ordinary FIT-AP collection', async () => {
    m.runtime.mockReturnValue({ hostType:'electron', integerPersistentReadOnly:{ siteId:'8', launchId:launch },
      v2RuntimeCollectionOperations: ['fit-ap'] })
    const observed = { site_id: '8', launch_id: launch, fit_ap_id: highId, address_id: '3', next_cursor: null,
      items: [{ interface: 'GE1', ac_id: 7, source_id: 2, generation_id: 3, observed_at_ns: '1797916500000000000', rx_dbm: -3, tx_dbm: -2 }] }
    m.optical.mockResolvedValue(observed)
    m.nativeCollect.mockResolvedValue({ status: 'observed' })
    const fixture = await m.detail('8', highId, {})
    m.detail.mockClear().mockResolvedValue({ ...fixture, device: { ...device, kind: 'fit_ap' },
      controller_id: 7, controller_assignment_period: '4', controller_name: 'Verified AC' })
    m.list.mockResolvedValue(page([{ ...device, kind: 'fit_ap' }], null))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
    await clickText(wrapper, '采集一次光衰'); await flushPromises()
    expect(m.nativeCollect).toHaveBeenCalledWith({ operation: 'fit-ap', deviceId: highId, addressId: '3',
      opticalSelection: { ac_id: '7', assignment_period: '4', role: 'PRIMARY', address: '192.0.2.1' } })
    expect(wrapper.text()).toContain('本次光衰已发布')
    wrapper.unmount()
  })

  it('passes the selected FIT-AP address role to the optical history consumer', async () => {
    const fixture = await m.detail('8', highId, {})
    m.detail.mockClear().mockResolvedValue({ ...fixture, device: { ...device, kind: 'fit_ap' }, controller_id: 7, controller_name: 'Verified AC' })
    m.list.mockResolvedValue(page([{ ...device, kind: 'fit_ap' }], null))
    m.optical.mockImplementation(({ addressId }: { addressId: string }) => Promise.resolve({
      site_id: '8', launch_id: launch, fit_ap_id: highId, address_id: addressId, next_cursor: null, items: [],
    }))
    const wrapper = open(); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises()
      expect(wrapper.findComponent(V2CollectionHistoryPanel).props('addressRole')).toBe('BACKUP')
    } finally { wrapper.unmount() }
  })

  it('keeps the new address collection busy when the previous address response arrives late', async () => {
    m.runtime.mockReturnValue({ hostType:'electron', integerPersistentReadOnly:{ siteId:'8', launchId:launch },
      v2NativeCollectionScopes: [
        { operation: 'fit-ap', deviceId: highId, addressId: '3' },
        { operation: 'fit-ap', deviceId: highId, addressId: '4' },
      ] })
    m.nativeCollect.mockReset()
    m.optical.mockResolvedValue({ site_id: '8', launch_id: launch, fit_ap_id: highId, address_id: '3', next_cursor: null, items: [] })
    let finishPrimary!: (value: { status: 'observed' }) => void
    let finishBackup!: (value: { status: 'observed' }) => void
    m.nativeCollect.mockImplementation(({ addressId }: { addressId: string }) => new Promise(resolve => {
      if (addressId === '3') finishPrimary = resolve
      else finishBackup = resolve
    }))
    const fixture = await m.detail('8', highId, {})
    m.detail.mockClear().mockResolvedValue({ ...fixture, device: { ...device, kind: 'fit_ap' }, controller_id: 7, controller_name: 'Verified AC' })
    m.list.mockResolvedValue(page([{ ...device, kind: 'fit_ap' }], null))
    const wrapper = open(); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      await clickText(wrapper, '主 · 192.0.2.1'); await flushPromises()
      await clickText(wrapper, '采集一次光衰'); await flushPromises()
      expect(m.nativeCollect).toHaveBeenCalledExactlyOnceWith({ operation: 'fit-ap', deviceId: highId, addressId: '3' })

      await clickText(wrapper, '备 · 198.51.100.8'); await flushPromises()
      await clickText(wrapper, '采集一次光衰'); await flushPromises()
      expect(m.nativeCollect).toHaveBeenCalledTimes(2)
      expect(m.nativeCollect.mock.lastCall?.[0]).toEqual({ operation: 'fit-ap', deviceId: highId, addressId: '4' })

      finishPrimary({ status: 'observed' }); await flushPromises()
      expect(wrapper.get('[aria-label="当前 AP 光功率"]').text()).toContain('正在执行已批准的光衰采集')
      expect(wrapper.findAll('button').some(button => button.text() === '采集一次光衰')).toBe(false)

      finishBackup({ status: 'observed' }); await flushPromises()
      expect(wrapper.get('[aria-label="当前 AP 光功率"]').text()).toContain('本次光衰已发布')
    } finally {
      finishPrimary?.({ status: 'observed' }); finishBackup?.({ status: 'observed' }); wrapper.unmount()
    }
  })

  it('opens exact linked FIT-AP and AC details outside the current inventory page, then returns without guessing identities', async () => {
    const ac = { ...device, name: 'Controller', kind: 'ac' }
    const apId = '9007199254740995'
    const ap = { device_id: apId, name: 'Retired AP', kind: 'fit_ap', org_id: 2, retired: true }
    const fixture = await m.detail('8', highId, {})
    m.detail.mockClear().mockImplementation(async (_site: string, id: string, options: { afterPortId?: number }) => {
      if (id === highId) return { ...fixture, device: ac, controller_id: null, controller_name: null,
        fit_aps: { items: [ap], has_more: false, next_cursor: null } }
      if (id === apId) return { ...fixture, device: ap, controller_id: highId, controller_name: ac.name,
        ports: options.afterPortId
          ? { items: [{ port_id: 7, name: 'AP uplink 2' }], has_more: false, next_cursor: null }
          : { items: [{ port_id: 6, name: 'AP uplink 1' }], has_more: true, next_cursor: 6 } }
      throw new Error('unknown device')
    })
    m.list.mockResolvedValue(page([ac], null))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, 'Retired AP'); await flushPromises()
    expect(m.detail.mock.lastCall?.[1]).toBe(apId)
    expect(wrapper.text()).toContain('AP uplink 1')
    expect(wrapper.text()).toContain('已退役')
    // Linked detail is not a row of the current page, so detail pagination must
    // use the actual verified returned device identity rather than list index.
    await clickText(wrapper, '加载更多端口'); await flushPromises()
    expect(m.detail.mock.lastCall?.[1]).toBe(apId)
    expect(m.detail.mock.lastCall?.[2].afterPortId).toBe(6)
    expect(wrapper.text()).toContain('AP uplink 2')
    await clickText(wrapper, 'Controller'); await flushPromises()
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    await clickText(wrapper, '返回上一级设备'); await flushPromises()
    expect(m.detail.mock.lastCall?.[1]).toBe(apId)
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: 'b'.repeat(32) } })
    const count = m.detail.mock.calls.length
    await clickText(wrapper, 'Controller'); await flushPromises()
    await clickText(wrapper, '返回上一级设备'); await flushPromises()
    expect(m.detail.mock.calls).toHaveLength(count)
    expect(wrapper.text()).not.toContain(apId)
    wrapper.unmount()
  })

  it('restores more than 500 linked APs from fresh Static pages before continuing pagination', async () => {
    const fixture = await m.detail('8', highId, {})
    const ac = { ...device, name: 'Large AC', kind: 'ac' }
    const aps = Array.from({ length: 601 }, (_, index) => ({ ...device, device_id: String(index + 1),
      name: `AP ${index + 1}`, kind: 'fit_ap' }))
    m.list.mockResolvedValue(page([ac], null))
    m.detail.mockClear().mockImplementation(async (_site: string, id: string, options: { afterFitApId?: string }) => {
      if (id !== highId) return { ...fixture, device: aps[Number(id) - 1], controller_id: highId, controller_name: ac.name }
      const start = Number(options.afterFitApId ?? 0)
      const items = aps.slice(start, start + 100)
      return { ...fixture, device: ac, fit_aps: { items, has_more: start + items.length < aps.length,
        next_cursor: start + items.length < aps.length ? items.at(-1)!.device_id : null } }
    })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    for (let index = 0; index < 5; index++) { await clickText(wrapper, '加载更多 FIT-AP'); await flushPromises() }
    expect(wrapper.findAll('.inventory-related-list li').filter(item => item.text().startsWith('AP '))).toHaveLength(600)
    await clickText(wrapper, 'AP 550'); await flushPromises()
    aps[549] = { ...aps[549], name: 'AP 550 updated' }
    await clickText(wrapper, '返回上一级设备'); await flushPromises()
    expect(wrapper.text()).toContain('AP 550 updated')
    expect(wrapper.findAll('.inventory-related-list li').filter(item => item.text().startsWith('AP '))).toHaveLength(600)
    await clickText(wrapper, '加载更多 FIT-AP'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2].afterFitApId).toBe('600')
    expect(wrapper.text()).toContain('AP 601')
    wrapper.unmount()
  })

  it('searches all linked APs on the server and preserves the AC search after a detail round trip', async () => {
    const fixture = await m.detail('8', highId, {})
    const ac = { ...device, name: 'Search AC', kind: 'ac' }
    const ap = { ...device, device_id: '601', name: 'Hidden AP 601', kind: 'fit_ap' }
    m.list.mockResolvedValue(page([ac], null))
    m.detail.mockClear().mockImplementation(async (_site: string, id: string, options: { fitApSearch?: string }) => ({
      ...fixture, device: id === highId ? ac : ap, controller_id: id === highId ? null : highId,
      fit_aps: { items: id === highId && options.fitApSearch === 'Hidden' ? [ap] : [], has_more: false, next_cursor: null },
    }))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await wrapper.get('[data-testid=fit-ap-search]').setValue(' Hidden ')
    await clickText(wrapper, '查找 FIT-AP'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2].fitApSearch).toBe('Hidden')
    await clickText(wrapper, 'Hidden AP 601'); await flushPromises()
    await clickText(wrapper, '返回上一级设备'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2].fitApSearch).toBe('Hidden')
    expect((wrapper.get('[data-testid=fit-ap-search]').element as HTMLInputElement).value).toBe('Hidden')
    expect(wrapper.text()).toContain('Hidden AP 601')
    wrapper.unmount()
  })

  it('keeps server search on later AP pages and clears its cursor for a new search', async () => {
    const fixture = await m.detail('8', highId, {})
    const ac = { ...device, kind: 'ac' }
    const ap = { ...device, device_id: '501', name: 'Matched AP 501', kind: 'fit_ap' }
    m.list.mockResolvedValue(page([ac], null))
    m.detail.mockClear().mockImplementation(async (_site: string, _id: string, options: { fitApSearch?: string; afterFitApId?: string }) => ({
      ...fixture, device: ac, fit_aps: options.fitApSearch === 'Matched'
        ? { items: [{ ...ap, ...(options.afterFitApId ? { device_id: '601', name: 'Matched AP 601' } : {}) }],
          has_more: !options.afterFitApId, next_cursor: options.afterFitApId ? null : '501' }
        : { items: [], has_more: false, next_cursor: null },
    }))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await wrapper.get('[data-testid=fit-ap-search]').setValue('Matched')
    await clickText(wrapper, '查找 FIT-AP'); await flushPromises()
    await clickText(wrapper, '加载更多 FIT-AP'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2]).toMatchObject({ fitApSearch: 'Matched', afterFitApId: '501' })
    expect(wrapper.text()).toContain('Matched AP 501')
    expect(wrapper.text()).toContain('Matched AP 601')
    await wrapper.get('[data-testid=fit-ap-search]').setValue('Missing')
    await clickText(wrapper, '查找 FIT-AP'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2].afterFitApId).toBeUndefined()
    expect(wrapper.text()).toContain('没有匹配的 FIT-AP')
    expect(wrapper.text()).not.toContain('Matched AP 601')
    await wrapper.get('[data-testid=fit-ap-search]').setValue('')
    await clickText(wrapper, '查找 FIT-AP'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2].fitApSearch).toBe('')
    expect(wrapper.text()).toContain('暂无关联 FIT-AP')
    wrapper.unmount()
  })

  it.each([
    { items: [{ device_id: '100', name: 'Repeated AP' }], has_more: true, next_cursor: '100' },
    { items: [], has_more: true, next_cursor: '101' },
    { items: [{ device_id: '101', name: 'Wrong cursor AP' }], has_more: true, next_cursor: '102' },
  ])('rejects invalid linked AP continuation without losing the verified page %#', async invalid => {
    const fixture = await m.detail('8', highId, {})
    const ac = { ...device, kind: 'ac' }
    m.list.mockResolvedValue(page([ac], null))
    m.detail.mockClear().mockResolvedValueOnce({ ...fixture, device: ac,
      fit_aps: { items: [{ ...device, device_id: '100', name: 'Original AP' }], has_more: true, next_cursor: '100' } })
      .mockResolvedValueOnce({ ...fixture, device: ac, fit_aps: invalid })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '加载更多 FIT-AP'); await flushPromises()
    expect(wrapper.text()).toContain('关联 FIT-AP 分页状态无效')
    expect(wrapper.text()).toContain('Original AP')
    expect(wrapper.text()).not.toContain('Repeated AP')
    expect(wrapper.text()).not.toContain('Wrong cursor AP')
    wrapper.unmount()
  })

  it('aborts restored AC pages when the active site changes', async () => {
    const fixture = await m.detail('8', highId, {})
    const ac = { ...device, kind: 'ac' }
    const ap = { ...device, device_id: '100', name: 'Original AP', kind: 'fit_ap' }
    const first = { ...fixture, device: ac, fit_aps: { items: [ap], has_more: true, next_cursor: '100' } }
    const second = { ...first, fit_aps: { items: [{ ...ap, device_id: '200', name: 'Later AP' }], has_more: false, next_cursor: null } }
    let resolveRestore!: (value: typeof second) => void
    m.list.mockResolvedValue(page([ac], null))
    m.detail.mockClear().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
      .mockResolvedValueOnce({ ...fixture, device: ap }).mockResolvedValueOnce(first)
      .mockImplementationOnce(() => new Promise(resolve => { resolveRestore = resolve }))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '加载更多 FIT-AP'); await flushPromises()
    await clickText(wrapper, 'Later AP'); await flushPromises()
    await clickText(wrapper, '返回上一级设备'); await flushPromises()
    const signal = m.detail.mock.lastCall?.[2].signal as AbortSignal
    m.list.mockResolvedValue({ ...page([], null), site_id: 9, launch_id: 'b'.repeat(32) })
    m.organizations.mockResolvedValue({ ...orgPage, site_id: 9, launch_id: 'b'.repeat(32) })
    await wrapper.setProps({ expectedSiteId: '9', expectedLaunchId: 'b'.repeat(32) })
    expect(signal.aborted).toBe(true)
    resolveRestore(second); await flushPromises()
    expect(wrapper.find('.device-detail-drawer').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Later AP')
    wrapper.unmount()
  })

  it('allows readonly cross-page selection and exact CSV export while all device writes remain disabled', async () => {
    const other = { ...device, device_id: '9007199254740994', name: 'Readonly second' }
    m.list.mockResolvedValueOnce(page([device], highId)).mockResolvedValueOnce(page([other], null))
    const wrapper = open(); await flushPromises()
    const table = wrapper.findComponent('[table-id="device-inventory-v2"]') as VueWrapper
    expect(table.props()).toEqual(expect.objectContaining({columns:expect.arrayContaining([expect.objectContaining({type:'selection'})])}))
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    await clickText(wrapper, '下一页'); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('已选 2 台 · 本页 1 台')
    await clickText(wrapper, '导出勾选 CSV'); await flushPromises()
    expect(m.download.mock.lastCall?.[0].query).toEqual({site_id:'8',requested_launch_id:launch,mode:'selected',selected_ids:highId+',9007199254740994'})
    for (const name of ['编辑', '逐项退役']) {
      const buttons = wrapper.findAll('button').filter(button => button.text() === name)
      expect(buttons.length).toBeGreaterThan(0)
      for (const button of buttons) { expect(button.attributes('disabled')).toBeDefined(); await button.trigger('click') }
    }
    expect(wrapper.find('[data-testid="inventory-batch-organization"]').exists()).toBe(false)
    expect(m.create).not.toHaveBeenCalled();expect(m.update).not.toHaveBeenCalled();expect(m.retire).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps readonly selection bounded and drops changed metadata and a previous site selection', async () => {
    const many = Array.from({length:101},(_,i)=>({...device,device_id:(BigInt(highId)+BigInt(i)).toString()}))
    m.list.mockResolvedValueOnce(page(many,null))
    const wrapper=open();await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('最多选择 100 台')
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    m.list.mockResolvedValueOnce(page([device],null))
    await clickText(wrapper,'刷新');await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台')
    const changed={...device,name:'Changed device'}
    m.list.mockResolvedValueOnce(page([changed],null))
    await clickText(wrapper,'刷新');await flushPromises()
    expect(wrapper.text()).toContain('部分所选设备资料已变化')
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:launch}})
    m.list.mockResolvedValue({...page([changed],null),site_id:9})
    m.organizations.mockResolvedValue({...orgPage,site_id:9})
    await wrapper.setProps({expectedSiteId:'9'});await flushPromises()
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    expect(m.download).not.toHaveBeenCalled();wrapper.unmount()
  })

  it('clears readonly selection if reloading the visible inventory fails', async () => {
    const wrapper=open();await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台')
    m.list.mockRejectedValueOnce(new Error('inventory read failed'))
    await clickText(wrapper,'刷新');await flushPromises()
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    expect(m.download).not.toHaveBeenCalled();wrapper.unmount()
  })

  it('does not expose readonly selection when the runtime does not own the visible site', async () => {
    m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:launch}})
    const wrapper=open();await flushPromises()
    const table = wrapper.findComponent('[table-id="device-inventory-v2"]') as VueWrapper
    expect(table.props()).not.toEqual(expect.objectContaining({columns:expect.arrayContaining([expect.objectContaining({type:'selection'})])}))
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    expect(m.download).not.toHaveBeenCalled();wrapper.unmount()
  })

  it('exports the applied device filter through the existing native CSV download without paging or draft search', async () => {
    const wrapper = open(); await flushPromises()
    expect(m.download).not.toHaveBeenCalled()
    await wrapper.get('[data-testid=station]').trigger('click'); await flushPromises()
    await wrapper.get('input').setValue('applied search')
    await clickText(wrapper, '搜索'); await flushPromises()
    await wrapper.get('input').setValue('unapplied draft')
    await clickText(wrapper, '导出 CSV'); await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith({ apiPath: '/api/v2/integer/catalog/device-archive/export',
      query: { site_id: '8', requested_launch_id: launch, org_id: '2', search: 'applied search' },
      suggestedName: 'NetConsole-V2-设备档案.csv', filters: [{ name: 'CSV 文件', extensions: ['csv'] }] })
    expect(wrapper.text()).toContain('已保存当前筛选范围的设备档案 CSV')
    wrapper.unmount()
  })

  it('exports current and selected device scopes as native XLSX through the approved file-save bridge', async () => {
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid=station]').trigger('click'); await flushPromises()
    await wrapper.get('input').setValue('applied search')
    await clickText(wrapper, '搜索'); await flushPromises()
    await clickText(wrapper, '导出 XLSX'); await flushPromises()
    expect(m.download.mock.lastCall?.[0]).toEqual({ apiPath: '/api/v2/integer/catalog/device-archive/export',
      query: { site_id: '8', requested_launch_id: launch, format: 'xlsx', org_id: '2', search: 'applied search' },
      suggestedName: 'NetConsole-V2-设备档案.xlsx', filters: [{ name: 'Excel 工作簿', extensions: ['xlsx'] }] })
    expect(wrapper.text()).toContain('已保存当前筛选范围的设备档案 XLSX')
    await wrapper.get('[data-testid=select-current-page]').trigger('click'); await flushPromises()
    await clickText(wrapper, '导出勾选 XLSX'); await flushPromises()
    expect(m.download.mock.lastCall?.[0].query).toEqual({ site_id: '8', requested_launch_id: launch,
      format: 'xlsx', mode: 'selected', selected_ids: highId })
    expect(wrapper.text()).toContain('已保存勾选设备的档案 XLSX')
    wrapper.unmount()
  })

  it.each(['cancelled', 'started', 'failed'])('reports native CSV %s without claiming a saved file', async status => {
    m.download.mockResolvedValue({ status })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '导出 CSV'); await flushPromises()
    expect(wrapper.text()).not.toContain('已保存当前筛选范围的设备档案 CSV')
    if (status === 'started') expect(wrapper.text()).toContain('浏览器已开始下载')
    if (status === 'failed') expect(wrapper.text()).toContain('CSV 导出未确认')
    if (status === 'cancelled') expect(wrapper.text()).not.toContain('CSV 导出未确认')
    wrapper.unmount()
  })

  it('prevents duplicate downloads and discards feedback after an applied filter changes away and back', async () => {
    let resolveDownload!: (value: { status: string }) => void
    m.download.mockImplementation(() => new Promise(resolve => { resolveDownload = resolve }))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '导出 CSV')
    await clickText(wrapper, '导出 CSV')
    expect(m.download).toHaveBeenCalledTimes(1)
    await wrapper.get('input').setValue('other')
    await clickText(wrapper, '搜索'); await flushPromises()
    await wrapper.get('input').setValue('')
    await clickText(wrapper, '搜索'); await flushPromises()
    resolveDownload({ status: 'saved' }); await flushPromises()
    expect(wrapper.text()).not.toContain('已保存当前筛选范围的设备档案 CSV')
    wrapper.unmount()
  })

  it('refuses CSV download when the runtime binding no longer matches the visible site', async () => {
    const wrapper = open(); await flushPromises()
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: launch } })
    await clickText(wrapper, '导出 CSV'); await flushPromises()
    expect(m.download).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('exports exact unassigned and type filters without an organization ID', async () => {
    const wrapper = open(); await flushPromises()
    const group = wrapper.getComponent('#device-group-pane') as VueWrapper
    const deviceKind = wrapper.getComponent('el-select-stub[placeholder="全部类型"]') as VueWrapper
    group.vm.$emit('select', ['__ungrouped__'])
    deviceKind.vm.$emit('update:modelValue', 'ac')
    await flushPromises()
    await clickText(wrapper, '导出 CSV'); await flushPromises()
    expect(m.download.mock.lastCall?.[0].query).toEqual({ site_id: '8', requested_launch_id: launch, unassigned: 'true', kind: 'ac' })
    wrapper.unmount()
  })

  it('ignores completed CSV feedback when the runtime changes before component props', async () => {
    let resolveDownload!: (value: { status: string }) => void
    m.download.mockImplementation(() => new Promise(resolve => { resolveDownload = resolve }))
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '导出 CSV')
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: launch } })
    resolveDownload({ status: 'saved' }); await flushPromises()
    expect(wrapper.text()).not.toContain('已保存当前筛选范围的设备档案 CSV')
    wrapper.unmount()
  })

  it.each(['empty', 'failed'])('keeps export unavailable for an %s inventory', async state => {
    if (state === 'empty') m.list.mockResolvedValue(page([], null))
    else m.list.mockRejectedValue(new Error('inventory unavailable'))
    const wrapper = open(); await flushPromises()
    expect(wrapper.text()).toContain(state === 'empty' ? '当前局点暂无设备' : '设备数量未知')
    if (state === 'failed') expect(wrapper.text()).not.toContain('当前 0 台')
    const button = wrapper.findAll('button').find(item => item.text() === '导出 CSV')!
    expect(button.attributes('disabled')).toBeDefined()
    await button.trigger('click'); await flushPromises()
    expect(m.download).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps precise organization IDs and refuses missing or cyclic parents', () => {
    const large = { org_id: highId, parent_org_id: null, name: 'Large', kind: 'line' }
    expect(organizationTree([large])[0].id).toBe(highId)
    expect(() => organizationTree([{ ...large, parent_org_id: 2 }])).toThrow()
    expect(() => organizationTree([{ ...large, parent_org_id: highId }])).toThrow()
  })
})

describe('mature inventory write authorization', () => {
  const ready = { model:'netconsole-v2-integer', schema_version:1, site_id:8, launch_id:launch,
    status:'ready', profile:'persistent-readonly', write_enabled:true }
  beforeEach(() => {
    m.runtime.mockReset().mockReturnValue({ hostType:'electron', integerPersistentReadOnly:{ siteId:'8', launchId:launch } })
    m.ready.mockReset().mockResolvedValue(ready)
    m.list.mockReset().mockResolvedValue(page())
    m.organizations.mockReset().mockResolvedValue(orgPage)
    m.create.mockReset(); m.update.mockReset(); m.retire.mockReset(); m.renameOrganization.mockReset(); m.routePush.mockReset().mockResolvedValue(undefined)
    m.confirm.mockReset().mockResolvedValue(true); m.success.mockReset(); m.warning.mockReset()
    m.detail.mockReset().mockResolvedValue({ site_id:8, launch_id:launch, device,
      controller_id:null, controller_name:null,
      addresses:{items:[{address_id: 3, role:'PRIMARY',address:'192.0.2.1'}],has_more:false,next_cursor:null},
      ports:{items:[],has_more:false,next_cursor:null},fit_aps:{items:[],has_more:false,next_cursor:null},
    })
  })
  it('copies only type and organization into an empty new-device draft and cancellation writes nothing', async () => {
    m.ready.mockResolvedValue({...ready,write_enabled:false,metadata_edit_enabled:true,device_create_enabled:true})
    const wrapper=open(true);await flushPromises()
    await clickText(wrapper,'复制为新建');await flushPromises()
    expect(wrapper.get('[data-testid="inventory-device-name"]').element).toHaveProperty('value','')
    expect(wrapper.get('[data-testid="inventory-primary-address"]').element).toHaveProperty('value','')
    expect(wrapper.get('[data-testid="inventory-backup-address"]').element).toHaveProperty('value','')
    const draft=wrapper.get('form.device-write-form')
    expect(draft.get('el-tree-select-stub').attributes('modelvalue')).toBe('2')
    expect(draft.get('el-select-stub').attributes('modelvalue')).toBe('switch')
    expect(m.detail).not.toHaveBeenCalled();expect(m.create).not.toHaveBeenCalled()
    await clickText(wrapper,'取消');await flushPromises()
    expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(false)
    expect(m.create).not.toHaveBeenCalled();expect(m.update).not.toHaveBeenCalled();wrapper.unmount()
  })
  it('requires new identity fields and submits a copied draft through the existing ordinary creation contract', async () => {
    m.ready.mockResolvedValue({...ready,write_enabled:false,metadata_edit_enabled:true,device_create_enabled:true})
    const wrapper=open(true);await flushPromises()
    await clickText(wrapper,'复制为新建');await flushPromises()
    await wrapper.get('[data-testid="inventory-save"]').trigger('click');await flushPromises()
    expect(m.create).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Fresh switch')
    await wrapper.get('[data-testid="inventory-save"]').trigger('click');await flushPromises()
    expect(m.create).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.55')
    const freshId='9007199254741000'
    m.create.mockResolvedValueOnce({site_id:8,launch_id:launch,device_id:freshId})
    m.detail.mockResolvedValueOnce({site_id:8,launch_id:launch,device:{...device,device_id:freshId,name:'Fresh switch',backup_address:null,primary_address:'192.0.2.55'},
      controller_id:null,controller_name:null,addresses:{items:[{address_id:'101',role:'PRIMARY',address:'192.0.2.55'}],has_more:false,next_cursor:null},
      ports:{items:[],has_more:false,next_cursor:null},fit_aps:{items:[],has_more:false,next_cursor:null}})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click');await flushPromises()
    expect(m.create).toHaveBeenCalledExactlyOnceWith('8',{name:'Fresh switch',kind:'switch',org_id:2,primary_address:'192.0.2.55',backup_address:null})
    expect(m.detail.mock.calls[0]![1]).toBe(freshId);expect(m.update).not.toHaveBeenCalled()
    expect(m.success).toHaveBeenCalledWith('设备已创建');wrapper.unmount()
  })
  it.each(['readonly','catalog','retired','runtime','organization'] as const)('refuses copy-as-new in %s scope',async invalid=>{
    m.ready.mockResolvedValue({...ready,write_enabled:false,metadata_edit_enabled:true,device_create_enabled:true})
    if(invalid==='readonly')m.ready.mockResolvedValue({...ready,write_enabled:false})
    if(invalid==='catalog')m.ready.mockResolvedValue(ready)
    if(invalid==='retired')m.list.mockResolvedValue(page([{...device,retired:true}],null))
    if(invalid==='organization')m.list.mockResolvedValue(page([{...device,org_id:999}],null))
    const wrapper=open(true);await flushPromises()
    if(invalid==='runtime')m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:launch}})
    await clickText(wrapper,'复制为新建');await flushPromises()
    expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(false)
    expect(m.create).not.toHaveBeenCalled();expect(m.detail).not.toHaveBeenCalled();wrapper.unmount()
  })
  it('closes a copied draft on launch changes and rechecks create authority on explicit save',async()=>{
    const allowed={...ready,write_enabled:false,metadata_edit_enabled:true,device_create_enabled:true}
    m.ready.mockResolvedValue(allowed)
    const wrapper=open(true);await flushPromises()
    await clickText(wrapper,'复制为新建');await flushPromises()
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Fresh switch')
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.55')
    m.ready.mockResolvedValue({...ready,write_enabled:false})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click');await flushPromises()
    expect(m.create).not.toHaveBeenCalled()
    await wrapper.setProps({expectedLaunchId:'b'.repeat(32)});await flushPromises()
    expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(false);wrapper.unmount()
  })
  it('opens private local SSH configuration from exact mature device address, without returning credentials', async () => {
    m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'8',launchId:launch},v2LocalSshConfiguration:true})
    m.configureSsh.mockResolvedValue({status:'accepted'})
    const wrapper=open(); await flushPromises()
    await clickText(wrapper,'详情'); await flushPromises()
    await clickText(wrapper,'SSH 配置'); await flushPromises()
    expect(m.configureSsh).toHaveBeenCalledWith({deviceId:highId,addressId:'3'})
    expect(wrapper.text()).toContain('本机凭据配置已确认')
    wrapper.unmount()
  })
  it('keeps the current device SSH action available while a previous device IPC result is pending', async () => {
    m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'8',launchId:launch},v2LocalSshConfiguration:true})
    const second = { ...device, device_id: '9007199254740994', name: 'Second switch' }
    m.list.mockResolvedValue(page([device, second], null))
    const original = await m.detail('8', highId)
    m.detail.mockImplementation(async (_site: string, id: string) => ({ ...original, device: id === highId ? device : second }))
    const finishes: Array<(value: {status:'accepted'}) => void> = []
    m.configureSsh.mockReset().mockImplementation(() => new Promise(resolve => { finishes.push(resolve) }))
    const wrapper = open(); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      await clickText(wrapper, 'SSH 配置'); await flushPromises()
      expect(m.configureSsh).toHaveBeenCalledTimes(1)

      await wrapper.findAll('button').filter(item => item.text() === '详情')[1]!.trigger('click'); await flushPromises()
      const currentAction = wrapper.findAll('button').find(item => item.text() === 'SSH 配置')!
      expect(currentAction.attributes('disabled')).toBeUndefined()
      await currentAction.trigger('click'); await flushPromises()
      expect(m.configureSsh).toHaveBeenCalledTimes(2)
      expect(m.configureSsh.mock.lastCall?.[0]).toEqual({deviceId:second.device_id,addressId:'3'})

      finishes[0]!({status:'accepted'}); await flushPromises()
      expect(wrapper.text()).not.toContain('本机凭据配置已确认')
      expect(wrapper.findAll('button').find(item => item.text() === 'SSH 配置')?.attributes('disabled')).toBeDefined()

      finishes[1]!({status:'accepted'}); await flushPromises()
      expect(wrapper.text()).toContain('本机凭据配置已确认')
    } finally {
      finishes.forEach(finish => finish({status:'accepted'}))
      wrapper.unmount()
    }
  })
  it.each(['accepted', 'failed', 'rejected'].flatMap(outcome => ['device', 'scope'].map(change => ({outcome, change}))))('ignores a late SSH $outcome result after a $change change and return', async ({outcome, change}) => {
    m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'8',launchId:launch},v2LocalSshConfiguration:true})
    const second = { ...device, device_id: '9007199254740994' }
    m.list.mockResolvedValue(page([device, second], null))
    const original = await m.detail('8', highId)
    m.detail.mockImplementation(async (_site: string, id: string) => ({ ...original, device: id === highId ? device : second }))
    let finish!: (value: { status: string }) => void
    let fail!: (cause: Error) => void
    m.configureSsh.mockReset().mockReturnValueOnce(new Promise((resolve, reject) => { finish = resolve; fail = reject }))
    const wrapper = open(); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      await clickText(wrapper, 'SSH 配置'); await flushPromises()
      if (change === 'device') {
        await wrapper.findAll('button').filter(item => item.text() === '详情')[1]!.trigger('click'); await flushPromises()
      } else {
        m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:'b'.repeat(32)},v2LocalSshConfiguration:true})
        await wrapper.setProps({expectedSiteId:'9',expectedLaunchId:'b'.repeat(32)}); await flushPromises()
        m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'8',launchId:launch},v2LocalSshConfiguration:true})
        await wrapper.setProps(params); await flushPromises()
      }
      await clickText(wrapper, '详情'); await flushPromises()
      if (outcome === 'rejected') fail(new Error('late IPC failure'))
      else finish({ status: outcome })
      await flushPromises()
      expect(wrapper.text()).not.toContain('本机凭据配置已确认')
      expect(wrapper.text()).not.toContain('凭据配置未确认')
      expect(wrapper.text()).not.toContain('设备连接配置不可用')
      expect(m.configureSsh).toHaveBeenCalledExactlyOnceWith({deviceId:highId,addressId:'3'})
      m.configureSsh.mockResolvedValueOnce({ status: 'accepted' })
      await clickText(wrapper, 'SSH 配置'); await flushPromises()
      expect(wrapper.text()).toContain('本机凭据配置已确认')
    } finally { wrapper.unmount() }
  })

  it('enables only exact backend write readiness and edits by precise persistent ID, not row index', async () => {
    const wrapper = open(); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-create"]').attributes('disabled')).toBeUndefined()
    await clickText(wrapper, '编辑'); await flushPromises()
    const name = wrapper.get('[data-testid="inventory-device-name"]')
    await name.setValue('Renamed switch')
    const previous = await m.detail.mock.results[0].value
    m.update.mockResolvedValueOnce({site_id:8,launch_id:launch,device_id:highId})
    m.detail.mockResolvedValueOnce({...previous,device:{...device,name:'Renamed switch'}})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click')
    await flushPromises()
    expect(m.update).toHaveBeenCalledWith('8',highId,{name:'Renamed switch',kind:'switch',org_id:2,
      expected_name:device.name,expected_kind:device.kind,expected_org_id:'2'})
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    expect(m.list.mock.calls.length).toBeGreaterThan(1)
    wrapper.unmount()
  })

  it('preserves the verified created device when the post-write inventory refresh fails', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled:false, metadata_edit_enabled:true, device_create_enabled:true })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Created switch')
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.55')
    m.create.mockResolvedValueOnce({ site_id:8, launch_id:launch, device_id:'9007199254741000' })
    m.detail.mockResolvedValueOnce({ site_id:8, launch_id:launch, device:{ ...device, device_id:'9007199254741000', name:'Created switch', kind:'other', primary_address:'192.0.2.55' },
      addresses:{ items:[{ address_id:'101', role:'PRIMARY', address:'192.0.2.55' }], has_more:false, next_cursor:null },
      ports:{ items:[], has_more:false, next_cursor:null }, fit_aps:{ items:[], has_more:false, next_cursor:null } })
    m.list.mockRejectedValueOnce(new Error('inventory refresh failed'))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.warning).toHaveBeenCalledWith('设备写入已回读确认，但列表刷新失败，请手动刷新核对。')
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.find('.device-detail-summary').exists()).toBe(true)
    expect(wrapper.find('.device-detail-summary').text()).toContain('Created switch')
    expect(wrapper.text()).not.toContain('写入结果或真实读回未确认')
    wrapper.unmount()
  })

  it('preserves the verified edited device when the post-write inventory refresh fails', async () => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Renamed switch')
    const previous = await m.detail.mock.results[0].value
    m.update.mockResolvedValueOnce({ site_id:8, launch_id:launch, device_id:highId })
    m.detail.mockResolvedValueOnce({ ...previous, device:{ ...device, name:'Renamed switch' } })
    m.list.mockRejectedValueOnce(new Error('inventory refresh failed'))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.warning).toHaveBeenCalledWith('设备写入已回读确认，但列表刷新失败，请手动刷新核对。')
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.find('.device-detail-summary').exists()).toBe(true)
    expect(wrapper.find('.device-detail-summary').text()).toContain('Renamed switch')
    expect(wrapper.text()).not.toContain('写入结果或真实读回未确认')
    wrapper.unmount()
  })

  it.each([['switch', false], ['switch', true], ['ac', false], ['ac', true]] as const)('requires historical config access confirmation before changing %s type, accepted %s', async (kind, accepted) => {
    const detail = await m.detail('8', highId, {})
    m.detail.mockResolvedValue({ ...detail, device:{ ...device, kind } })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'}).at(-1)!.vm.$emit('update:modelValue', 'other'); await flushPromises()
    m.confirm.mockResolvedValueOnce(accepted)
    const previous = await m.detail.mock.results[0].value
    m.update.mockResolvedValueOnce({ site_id:8, launch_id:launch, device_id:highId })
    m.detail.mockResolvedValueOnce({ ...previous, device:{ ...device, kind:'other' } })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    expect(m.confirm.mock.lastCall?.[0].message).toContain('快照数据保留')
    expect(m.confirm.mock.lastCall?.[0].message).toContain('历史查看、对比和导出入口将不可用')
    expect(m.confirm.mock.lastCall?.[0].message).toContain(device.name)
    expect(m.confirm.mock.lastCall?.[0].message).toContain(highId)
    if (accepted) expect(m.update).toHaveBeenCalledWith('8',highId,expect.objectContaining({kind:'other',expected_kind:kind}))
    else expect(m.update).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('does not apply an old type confirmation after the site changes', async () => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'}).at(-1)!.vm.$emit('update:modelValue', 'other'); await flushPromises()
    let finish!:(value:boolean)=>void
    m.confirm.mockImplementationOnce(()=>new Promise<boolean>(resolve=>{finish=resolve}))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    const nextLaunch='b'.repeat(32)
    m.runtime.mockReturnValue({ hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:nextLaunch} })
    await wrapper.setProps({expectedSiteId:'9',expectedLaunchId:nextLaunch}); await flushPromises()
    finish(true); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['authorization', 'metadata-only authorization', 'draft'])('does not apply a type confirmation after %s changes', async change => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'}).at(-1)!.vm.$emit('update:modelValue', 'other'); await flushPromises()
    let finish!:(value:boolean)=>void
    m.confirm.mockImplementationOnce(()=>new Promise<boolean>(resolve=>{finish=resolve}))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    if (change === 'authorization') m.ready.mockResolvedValue({ ...ready, write_enabled:false })
    else if (change === 'metadata-only authorization') m.ready.mockResolvedValue({ ...ready, write_enabled:false, metadata_edit_enabled:true })
    else await wrapper.get('[data-testid="inventory-device-name"]').setValue('Changed while confirming')
    finish(true); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain(change === 'draft' ? '设备资料已变化' : '当前运行范围未授权设备类型修改')
    wrapper.unmount()
  })

  it('keeps configuration history eligible for switch to AC without an extra type confirmation', async () => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    wrapper.findAllComponents({name:'ElSelect'}).at(-1)!.vm.$emit('update:modelValue', 'ac'); await flushPromises()
    const previous = await m.detail.mock.results[0].value
    m.update.mockResolvedValueOnce({ site_id:8, launch_id:launch, device_id:highId })
    m.detail.mockResolvedValueOnce({ ...previous, device:{ ...device, kind:'ac' } })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.confirm).not.toHaveBeenCalled()
    expect(m.update).toHaveBeenCalledWith('8',highId,expect.objectContaining({kind:'ac',expected_kind:'switch'}))
    wrapper.unmount()
  })

  it('shows every loaded address for repeated roles and preserves them in metadata-only saves', async () => {
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const base = await m.detail('8', highId, {})
    const addresses = { items: [
      { address_id: 3, role: 'PRIMARY', address: '192.0.2.1' },
      { address_id: 4, role: 'PRIMARY', address: '2001:db8::4' },
      { address_id: 5, role: 'BACKUP', address: '192.0.2.1' },
      { address_id: 6, role: 'BACKUP', address: '198.51.100.6' },
    ], has_more: false, next_cursor: null }
    m.detail.mockResolvedValue({ ...base, addresses })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    const list = wrapper.get('[data-testid="inventory-editor-addresses"]')
    expect(list.findAll('dd').map(row => row.text())).toEqual(addresses.items.map(row => row.address))
    expect(list.findAll('dt').map(row => row.text())).toEqual(['主管理地址', '主管理地址', '备用管理地址', '备用管理地址'])
    expect(wrapper.find('[data-testid="inventory-primary-address"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('同一角色有多个地址')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Multiple addresses renamed')
    m.update.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device_id: highId })
    m.detail.mockResolvedValueOnce({ ...base, addresses, device: { ...device, name: 'Multiple addresses renamed' } })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledExactlyOnceWith('8', highId, { name: 'Multiple addresses renamed', kind: 'switch', org_id: 2,
      expected_name: device.name, expected_kind: device.kind, expected_org_id: '2' })
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    wrapper.unmount()
  })

  it('shows loaded addresses with a detail-page continuation when the editor address page is incomplete', async () => {
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const base = await m.detail('8', highId, {})
    m.detail.mockResolvedValue({ ...base, addresses: { ...base.addresses, has_more: true, next_cursor: 3 } })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-editor-addresses"]').text()).toContain('192.0.2.1')
    expect(wrapper.text()).toContain('请在设备详情加载更多地址')
    expect(wrapper.find('[data-testid="inventory-primary-address"]').exists()).toBe(false)
    expect(m.update).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('rejects a non-advancing integer detail page without appending duplicate addresses', async () => {
    const base = await m.detail('8', highId, {})
    m.detail.mockReset()
      .mockResolvedValueOnce({ ...base, addresses: { items: [
        { address_id: '3', role: 'PRIMARY', address: '192.0.2.1' },
      ], has_more: true, next_cursor: '3' } })
      .mockResolvedValueOnce({ ...base, addresses: { items: [
        { address_id: '3', role: 'BACKUP', address: '198.51.100.8' },
      ], has_more: false, next_cursor: null } })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    expect(wrapper.text()).toContain('192.0.2.1')
    await clickText(wrapper, '加载更多地址'); await flushPromises()
    expect(m.detail.mock.lastCall?.[2].afterAddressId).toBe('3')
    expect(wrapper.text()).toContain('设备详情分页状态无效')
    expect(wrapper.findAll('.device-context-body dd').map(item => item.text())).not.toContain('198.51.100.8')
    wrapper.unmount()
  })

  it('ordinary enrolled metadata edit allows rename without create, retire or address correction', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true })
    const wrapper = open(); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-create"]').attributes("disabled")).toBeDefined()
    await clickText(wrapper, '编辑'); await flushPromises()
    const name = wrapper.get('[data-testid="inventory-device-name"]')
    await name.setValue('Normal metadata edit')
    const previous = await m.detail.mock.results[0].value
    m.update.mockResolvedValueOnce({site_id:8,launch_id:launch,device_id:highId})
    m.detail.mockResolvedValueOnce({...previous,device:{...device,name:'Normal metadata edit'}})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click')
    await flushPromises()
    expect(m.update).toHaveBeenCalledWith('8',highId,{name:'Normal metadata edit',kind:'switch',org_id:2,
      expected_name:device.name,expected_kind:device.kind,expected_org_id:'2'})
    expect(m.create).not.toHaveBeenCalled()
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    wrapper.unmount()
  })

  it.each(['create', 'rename', 'backup'] as const)('keeps the %s draft after confirmed capacity rollback and permits retry', async operation => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true,
      device_create_enabled: true, device_backup_add_enabled: true })
    const fixture = await m.detail('8', highId, {})
    const original = { ...fixture, device: { ...fixture.device, backup_address: null } }
    m.detail.mockClear().mockResolvedValue(original)
    const wrapper = open(); await flushPromises()
    try {
      const creating = operation === 'create'
      const newPrimary = '192.0.2.55'
      if (creating) {
        await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
        await wrapper.get('[data-testid="inventory-create"]').trigger('click')
        await wrapper.get('[data-testid="inventory-primary-address"]').setValue(newPrimary)
      } else {
        await clickText(wrapper, '编辑'); await flushPromises()
      }
      const editingBackup = operation === 'backup'
      const draftField = editingBackup ? 'inventory-backup-address' : 'inventory-device-name'
      const draft = wrapper.get(`[data-testid="${draftField}"]`)
      const value = editingBackup ? device.backup_address : 'Capacity retry switch'
      await draft.setValue(value)
      const write = creating ? m.create : m.update
      write.mockRejectedValueOnce(new ApiRequestError('snapshot at capacity', 409, 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
      const listCalls = m.list.mock.calls.length
      await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
      expect(write).toHaveBeenCalledTimes(1)
      expect(wrapper.text()).toContain('基础资料超过快照容量上限，变更未写入。')
      expect(wrapper.get(`[data-testid="${draftField}"]`).element).toHaveProperty('value', value)
      expect(m.list).toHaveBeenCalledTimes(listCalls)
      expect(m.success).not.toHaveBeenCalled()

      const savedId = creating ? '9007199254741000' : highId
      write.mockImplementationOnce(async () => {
        const addresses = creating ? [{ address_id: 101, role: 'PRIMARY', address: newPrimary }]
          : editingBackup ? [...original.addresses.items, { address_id: 4, role: 'BACKUP', address: value }]
          : original.addresses.items
        m.detail.mockResolvedValue({ ...original,
          device: { ...original.device, device_id: savedId, name: editingBackup ? device.name : value,
            kind: creating ? 'other' : device.kind, primary_address: creating ? newPrimary : device.primary_address,
            backup_address: editingBackup ? value : null },
          addresses: { ...original.addresses, items: addresses },
        })
        return { site_id: 8, launch_id: launch, device_id: savedId }
      })
      await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
      expect(write).toHaveBeenCalledTimes(2)
      expect(write.mock.calls[1]).toEqual(write.mock.calls[0])
      expect(m.detail.mock.lastCall?.[1]).toBe(savedId)
      expect(m.success).toHaveBeenCalledWith(creating ? '设备已创建' : '设备已保存')
      expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('corrects exactly one existing same-IP role through explicit native capability, preserving both address IDs', async () => {
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const base = await m.detail('8', highId, {})
    const old = { ...base, addresses: { ...base.addresses, items: [
      { address_id: 3, role: 'PRIMARY', address: '192.0.2.1' },
      { address_id: 4, role: 'BACKUP', address: '192.0.2.1' },
    ] } }
    m.detail.mockClear().mockResolvedValue(old)
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-primary-address"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="inventory-backup-address"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.2')
    m.update.mockImplementationOnce(async () => {
      m.detail.mockResolvedValue({ ...old, addresses: { ...old.addresses, items: [
        { address_id: 3, role: 'PRIMARY', address: '192.0.2.2' },
        old.addresses.items[1],
      ] } })
      return { site_id:8, launch_id:launch, device_id:highId }
    })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledTimes(1)
    expect(m.update).toHaveBeenCalledWith('8', highId, { name: device.name, kind: device.kind, org_id: 2,
      primary_address:'192.0.2.2', backup_address:'192.0.2.1',
      expected_name:device.name,expected_kind:device.kind,expected_org_id:'2',
      expected_primary_address:'192.0.2.1',expected_backup_address:'192.0.2.1' })
    expect(m.detail).toHaveBeenCalledTimes(3)
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    expect(wrapper.get('.device-context-body').text()).toContain('192.0.2.2')
    expect(wrapper.get('.device-context-body').text()).toContain('192.0.2.1')
    wrapper.unmount()
  })
  it('keeps address edits disabled without the separate native capability or for absent roles', async () => {
    const noCorrection = open(); await flushPromises()
    await clickText(noCorrection, '编辑'); await flushPromises()
    expect(noCorrection.get('[data-testid="inventory-primary-address"]').attributes('disabled')).toBeDefined()
    noCorrection.unmount()
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-primary-address"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="inventory-backup-address"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('')
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('不得新增、删除或混淆主备地址')
    wrapper.unmount()
  })
  it('rejects a used address through native evidence proof without claiming success or resubmitting', async () => {
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.2')
    m.update.mockRejectedValueOnce(new ApiRequestError('management address correction requires a site with no collection evidence', 400))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('不能直接校正已使用的地址')
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it.each(['PRIMARY', 'BACKUP', 'METADATA'] as const)('keeps a definitively rejected %s identity conflict editable and retries the corrected draft', async role => {
    m.ready.mockResolvedValue({ ...ready, write_enabled:false, metadata_edit_enabled:true,
      device_primary_add_enabled:true, device_backup_add_enabled:true })
    const fixture = await m.detail('8', highId, {})
    const base = { ...fixture, addresses:{ ...fixture.addresses, items:role === 'PRIMARY'
      ? [{address_id:4,role:'BACKUP',address:device.backup_address}]
      : fixture.addresses.items } }
    m.detail.mockClear().mockResolvedValue(base)
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    const address = role === 'PRIMARY' ? '192.0.2.2' : '198.51.100.8'
    const addressSelector = '[data-testid="inventory-' + role.toLowerCase() + '-address"]'
    if (role !== 'METADATA') await wrapper.get(addressSelector).setValue(address)
    else await wrapper.get('[data-testid="inventory-device-name"]').setValue('Conflicting name')
    m.update.mockRejectedValueOnce(new ApiRequestError('请求失败',409,'HTTP_ERROR',
      {original_message:'device identity already exists; reconcile before editing'}))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('相同名称、类型、组织及主管理地址')
    expect(wrapper.text()).toContain('本次未写入')
    expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(true)
    expect(m.warning).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    expect(m.list).toHaveBeenCalledTimes(1)
    if (role !== 'METADATA') expect((wrapper.get(addressSelector).element as HTMLInputElement).value).toBe(address)
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Corrected target')
    m.update.mockImplementationOnce(async () => {
      m.detail.mockResolvedValue({ ...base, device:{ ...device,name:'Corrected target' },
        addresses:{ ...base.addresses,items:role === 'METADATA' ? base.addresses.items
          : [...base.addresses.items,{address_id:role === 'PRIMARY' ? 5 : 4,role,address}] } })
      return {site_id:8,launch_id:launch,device_id:highId}
    })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledTimes(2)
    expect(m.update).toHaveBeenLastCalledWith('8',highId,expect.objectContaining({
      name:'Corrected target',expected_name:device.name,expected_org_id:'2' }))
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    wrapper.unmount()
  })

  it.each([
    {status:409,code:'HTTP_ERROR',message:'persistent V2 Catalog write could not be committed',readback:false},
    {status:500,code:'HTTP_ERROR',message:'device identity already exists; reconcile before editing',readback:false},
    {status:409,code:'INVALID_JSON_RESPONSE',message:'device identity already exists; reconcile before editing',readback:false},
    {status:409,code:'HTTP_ERROR',message:'device identity already exists; reconcile before editing',readback:true},
  ])('keeps an uncertain address write distinct from a proven identity rejection %#', async failure => {
    m.ready.mockResolvedValue({ ...ready, write_enabled:false, metadata_edit_enabled:true,device_backup_add_enabled:true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    await wrapper.get('[data-testid="inventory-backup-address"]').setValue('198.51.100.8')
    const error = new ApiRequestError('请求失败',failure.status,failure.code,{original_message:failure.message})
    if (failure.readback) m.update.mockImplementationOnce(async () => {
      m.detail.mockRejectedValueOnce(error)
      return {site_id:8,launch_id:launch,device_id:highId}
    })
    else m.update.mockRejectedValueOnce(error)
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.warning).toHaveBeenCalledWith('写入结果或真实读回未确认；请刷新核对，不要重复提交。')
    expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('本次未写入')
    expect(m.update).toHaveBeenCalledTimes(1)
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('reports an ordinary create identity rejection and retries only the corrected draft', async () => {
    m.ready.mockResolvedValue({ ...ready,write_enabled:false,metadata_edit_enabled:true,device_create_enabled:true })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Conflicting new device')
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.9')
    m.create.mockRejectedValueOnce(new ApiRequestError('请求失败',400,'HTTP_ERROR',
      {original_message:'ordinary device identity already exists; reconcile before new allocation'}))
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('本次未写入')
    expect(m.warning).not.toHaveBeenCalled()
    expect(m.detail).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Corrected new device')
    m.create.mockResolvedValueOnce({site_id:8,launch_id:launch,device_id:highId})
    m.detail.mockResolvedValueOnce({site_id:8,launch_id:launch,device:{...device,name:'Corrected new device',kind:'other'},
      addresses:{items:[{address_id:9,role:'PRIMARY',address:'192.0.2.9'}],has_more:false,next_cursor:null},
      ports:{items:[],has_more:false,next_cursor:null},fit_aps:{items:[],has_more:false,next_cursor:null},controller_id:null,controller_name:null})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(2)
    expect(m.create).toHaveBeenLastCalledWith('8',{name:'Corrected new device',kind:'other',org_id:2,primary_address:'192.0.2.9',backup_address:null})
    expect(m.success).toHaveBeenCalledWith('设备已创建')
    wrapper.unmount()
  })

  it('ordinary enrolled operator supplies missing primary and keeps the original backup integer address', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled:false, metadata_edit_enabled:true, device_primary_add_enabled:true })
    m.detail.mockResolvedValue({site_id:8,launch_id:launch,device:{...device,primary_address:null},
      controller_id:null,controller_name:null,addresses:{items:[{address_id:4,role:'BACKUP',address:device.backup_address}],has_more:false,next_cursor:null},
      ports:{items:[],has_more:false,next_cursor:null},fit_aps:{items:[],has_more:false,next_cursor:null}})
    const wrapper=open(); await flushPromises()
    await clickText(wrapper,'编辑'); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-primary-address"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="inventory-backup-address"]').attributes('disabled')).toBeDefined()
    const base=await m.detail.mock.results[0].value
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.2')
    m.update.mockImplementationOnce(async()=>{
      m.detail.mockResolvedValue({...base,addresses:{...base.addresses,items:[...base.addresses.items,{address_id:5,role:'PRIMARY',address:'192.0.2.2'}]}})
      return {site_id:8,launch_id:launch,device_id:highId}
    })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledWith('8',highId,{name:device.name,kind:device.kind,org_id:2,primary_address:'192.0.2.2',backup_address:device.backup_address,
      expected_name:device.name,expected_kind:device.kind,expected_org_id:'2',
      expected_primary_address:null,expected_backup_address:device.backup_address})
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    wrapper.unmount()
  })

  it('ordinary enrolled operator can add absent backup, retaining exact primary address identity', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_backup_add_enabled: true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-primary-address"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="inventory-backup-address"]').attributes('disabled')).toBeUndefined()
    const base = await m.detail.mock.results[0].value
    await wrapper.get('[data-testid="inventory-backup-address"]').setValue('198.51.100.8')
    m.update.mockImplementationOnce(async () => {
      m.detail.mockResolvedValue({...base, addresses:{...base.addresses,items:[
        ...base.addresses.items,{address_id:4,role:'BACKUP',address:'198.51.100.8'},
      ]}})
      return {site_id:8,launch_id:launch,device_id:highId}
    })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledWith('8',highId,{name:device.name,kind:device.kind,org_id:2,primary_address:'192.0.2.1',backup_address:'198.51.100.8',
      expected_name:device.name,expected_kind:device.kind,expected_org_id:'2',
      expected_primary_address:'192.0.2.1',expected_backup_address:null})
    expect(m.success).toHaveBeenCalledWith('设备已保存')
    wrapper.unmount()
  })

  it.each([
    ['quasi-static rename', { name: 'Renamed after opening' }],
    ['organization move', { org_id: 9 }],
    ['type change', { kind: 'other' }],
  ])('does not overwrite an archive after a concurrent %s when adding BACKUP', async (_, change) => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_backup_add_enabled: true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    const base = await m.detail.mock.results[0].value
    await wrapper.get('[data-testid="inventory-backup-address"]').setValue('198.51.100.8')
    m.detail.mockResolvedValue({ ...base, device: { ...base.device, ...change } })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('设备档案已变化，未提交管理地址')
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('does not send an address correction after the native capability is revoked', async () => {
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.2')
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: false })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="inventory-primary-address"]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('未获管理地址校正授权')
    wrapper.unmount()
  })
  it('does not present an address correction with changed integer address identity as successful', async () => {
    m.ready.mockResolvedValue({ ...ready, address_correction_enabled: true })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '编辑'); await flushPromises()
    const base = await m.detail.mock.results[0].value
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.2')
    m.update.mockImplementationOnce(async () => {
      m.detail.mockResolvedValue({ ...base, addresses: { ...base.addresses, items: [
        { address_id: 9, role: 'PRIMARY', address:'192.0.2.2' },
      ] } })
      return { site_id:8, launch_id:launch, device_id:highId }
    })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.update).toHaveBeenCalledTimes(1)
    expect(m.warning).toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.find('.device-detail-summary').exists()).toBe(false)
    wrapper.unmount()
  })

  it('creates in the selected real organization, then confirms a persistent ID by GET', async () => {
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('New device')
    m.create.mockResolvedValueOnce({site_id:8,launch_id:launch,device_id:highId})
    m.detail.mockResolvedValueOnce({site_id:8,launch_id:launch,device:{...device,name:'New device',kind:'other'},
      addresses:{items:[],has_more:false,next_cursor:null}, ports:{items:[],has_more:false,next_cursor:null},
      fit_aps:{items:[],has_more:false,next_cursor:null},controller_id:null,controller_name:null})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledWith('8',{name:'New device',kind:'other',org_id:2,primary_address:null,backup_address:null})
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(m.success).toHaveBeenCalledWith('设备已创建')
    wrapper.unmount()
  })

  it('ordinary product allocates a device with primary required and backup optional, no manual ID', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_create_enabled: true })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Managed new')
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.create).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请输入主管理地址')
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.5')
    m.create.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device_id: highId })
    m.detail.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device: { ...device, name:'Managed new', kind:'other' },
      addresses:{ items:[{ address_id: 55, role:'PRIMARY', address:'192.0.2.5' }], has_more:false, next_cursor:null },
      ports:{ items:[], has_more:false, next_cursor:null }, fit_aps:{ items:[], has_more:false, next_cursor:null },
      controller_id:null, controller_name:null })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledWith('8',{name:'Managed new',kind:'other',org_id:2,primary_address:'192.0.2.5',backup_address:null})
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(m.success).toHaveBeenCalledWith('设备已创建')
    expect(m.retire).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('ordinary create accepts shared address roles only when independently read back IDs differ', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_create_enabled: true })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Dual-role device')
    await wrapper.get('[data-testid="inventory-primary-address"]').setValue('192.0.2.5')
    await wrapper.get('[data-testid="inventory-backup-address"]').setValue('192.0.2.5')
    m.create.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device_id: highId })
    m.detail.mockResolvedValueOnce({ site_id: 8, launch_id: launch,
      device: { ...device, org_id:null, name:'Dual-role device', kind:'other' },
      addresses:{ items:[{ address_id: 55, role:'PRIMARY', address:'192.0.2.5' },
        { address_id:55, role:'BACKUP', address:'192.0.2.5' }], has_more:false, next_cursor:null },
      ports:{ items:[], has_more:false, next_cursor:null }, fit_aps:{ items:[], has_more:false, next_cursor:null },
      controller_id:null, controller_name:null })
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(1)
    expect(m.warning).toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['edit','runtime','launch','refresh','create-only'] as const)('shows and safely manages exact persisted device outside the current search: %s', async change => {
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
    await wrapper.get('input').setValue('Old search')
    m.list.mockResolvedValue(page([], null))
    await clickText(wrapper, '搜索'); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('New device outside search')
    m.create.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device_id: highId })
    m.detail.mockResolvedValueOnce({ site_id: 8, launch_id: launch,
      device: { ...device, name: 'New device outside search', kind: 'other' },
      controller_id: null, controller_name: null,
      addresses: { items: [], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null } })
    if(change==='create-only')m.ready.mockResolvedValueOnce(ready).mockResolvedValue({...ready,write_enabled:false,metadata_edit_enabled:false,device_create_enabled:true})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.detail).toHaveBeenCalledTimes(1)
    expect(m.list.mock.lastCall?.[1]).toEqual({ search: 'Old search', organization: '2', kind: '' })
    expect(wrapper.text()).toContain('New device outside search')
    expect(wrapper.text()).toContain('不在当前筛选结果或本页中')
    const savedEdit=wrapper.get('.device-detail-actions').findAll('button').find(button=>button.text()==='编辑')!
    if(change==='create-only'){
      expect(savedEdit.attributes('disabled')).toBe('')
      const savedRetire=wrapper.get('.device-detail-actions').findAll('button').find(button=>button.text()==='退役')!
      expect(savedRetire.attributes('disabled')).toBe('')
      await savedEdit.trigger('click');await savedRetire.trigger('click');await flushPromises()
      expect(m.detail).toHaveBeenCalledTimes(1);expect(m.update).not.toHaveBeenCalled();expect(m.retire).not.toHaveBeenCalled()
      wrapper.unmount();return
    }
    expect(savedEdit.attributes('disabled')).toBeUndefined()
    if(change==='runtime'){
      m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:launch}})
      await savedEdit.trigger('click');await flushPromises()
      expect(m.detail).toHaveBeenCalledTimes(1);expect(wrapper.find('[data-testid="inventory-save"]').exists()).toBe(false)
      expect(m.update).not.toHaveBeenCalled();expect(m.retire).not.toHaveBeenCalled();wrapper.unmount();return
    }
    if(change==='launch'||change==='refresh'){
      if(change==='launch')await wrapper.setProps({expectedLaunchId:'b'.repeat(32)})
      else await clickText(wrapper,'刷新')
      await flushPromises();expect(wrapper.find('.device-detail-actions').exists()).toBe(false)
      expect(m.update).not.toHaveBeenCalled();expect(m.retire).not.toHaveBeenCalled();wrapper.unmount();return
    }
    const savedRetire=wrapper.get('.device-detail-actions').findAll('button').find(button=>button.text()==='退役')!
    expect(savedRetire.attributes('disabled')).toBeUndefined()
    m.confirm.mockResolvedValueOnce(false)
    await savedRetire.trigger('click');await flushPromises()
    expect(m.confirm.mock.lastCall?.[0].message).toContain('New device outside search')
    expect(m.retire).not.toHaveBeenCalled()
    const persisted = await m.detail.mock.results[0]!.value
    m.detail.mockResolvedValueOnce(persisted)
    await savedEdit.trigger('click'); await flushPromises()
    expect(m.detail).toHaveBeenCalledTimes(2)
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(wrapper.get('[data-testid="inventory-device-name"]').element).toHaveProperty('value','New device outside search')
    expect(m.update).not.toHaveBeenCalled()
    await clickText(wrapper,'取消'); await flushPromises()
    await clickText(wrapper, '查看所属组织')
    expect(m.routePush.mock.lastCall?.[0].query.org_id).toBe('2')
    expect(wrapper.text()).not.toContain(highId)
    wrapper.unmount()
  })

  it('does not present an unconfirmed save as a verified device detail', async () => {
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('Unconfirmed synthetic device')
    m.create.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device_id: highId })
    // Existing mocked detail returns a different name/address, so the write
    // result is explicitly unconfirmed and must not open a detail drawer.
    await wrapper.get('[data-testid="inventory-save"]').trigger('click'); await flushPromises()
    expect(m.warning).toHaveBeenCalled()
    expect(wrapper.find('.device-detail-summary').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('设备已保存并核对实际资料')
    wrapper.unmount()
  })

  it('retirement needs explicit mature confirmation, exact same persistent ID and readback', async () => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    const previous = await m.detail.mock.results[0].value
    m.confirm.mockResolvedValueOnce(false)
    await clickText(wrapper, '退役'); await flushPromises()
    expect(m.retire).not.toHaveBeenCalled()
    m.retire.mockResolvedValueOnce({site_id:8,launch_id:launch,device_id:highId,retired:true})
    m.detail.mockResolvedValueOnce({...previous,addresses:{...previous.addresses,items:[...previous.addresses.items, {address_id:4,role:"BACKUP",address:device.backup_address}]}}).mockResolvedValueOnce({...previous,device:{...device,retired:true}})
    await clickText(wrapper, '退役'); await flushPromises()
    expect(m.retire).toHaveBeenCalledWith('8',highId)
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(m.success).toHaveBeenCalledWith('设备已退役，历史身份保留')
    wrapper.unmount()
  })

  it('preserves the verified retired device outcome when the post-write inventory refresh fails', async () => {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    m.retire.mockResolvedValueOnce({ site_id:8, launch_id:launch, device_id:highId, retired:true })
    const previous = { site_id:8, launch_id:launch, device, controller_id:null, controller_name:null,
      addresses:{ items:[{ address_id:3, role:'PRIMARY', address:device.primary_address },
        { address_id:4, role:'BACKUP', address:device.backup_address }], has_more:false, next_cursor:null },
      ports:{ items:[], has_more:false, next_cursor:null }, fit_aps:{ items:[], has_more:false, next_cursor:null } }
    let detailReads = 0
    m.detail.mockReset().mockImplementation(async () => ({ ...previous,
      device:{ ...device, retired:++detailReads >= 2 } }))
    m.list.mockRejectedValueOnce(new Error('inventory refresh failed'))
    await clickText(wrapper, '退役'); await flushPromises()
    expect(m.retire).toHaveBeenCalledExactlyOnceWith('8', highId)
    expect(m.warning).toHaveBeenCalledWith('设备退役已回读确认，历史身份保留，但列表刷新失败，请手动刷新核对。')
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('退役结果或真实读回未确认')
    wrapper.unmount()
  })


  it('refuses ordinary retirement when the runtime does not grant the exact transaction', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_retire_enabled: true })
    m.retireSelection.mockReset()
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '退役'); await flushPromises()
    expect(m.confirm).toHaveBeenCalled()
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.retireSelection).not.toHaveBeenCalled()
    expect(m.warning).toHaveBeenCalledWith('当前运行范围未授权退役')
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('uses the exact ordinary transaction for a single selected device and confirms readback', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_retire_enabled: true,
      device_batch_retire_enabled: true })
    m.list.mockResolvedValue(page([device], null))
    m.retireSelection.mockReset().mockResolvedValue({ site_id: 8, launch_id: launch, device_ids: [highId], retired: true })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    const previous = await m.detail('8', highId)
    m.detail.mockResolvedValueOnce({ ...previous, addresses: { ...previous.addresses, items: [
      ...previous.addresses.items, { address_id: 4, role: 'BACKUP', address: device.backup_address },
    ] } }).mockResolvedValueOnce({ ...previous, device: { ...device, retired: true } })

    await clickText(wrapper, '退役'); await flushPromises()

    expect(m.retireSelection).toHaveBeenCalledExactlyOnceWith('8', launch, [{
      device_id: highId, name: device.name, kind: device.kind, org_id: '2',
      primary_address: device.primary_address, backup_address: device.backup_address,
    }])
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.detail.mock.lastCall?.[1]).toBe(highId)
    expect(m.success).toHaveBeenCalledWith('设备已退役，历史身份保留')
    wrapper.unmount()
  })

  it.each([
    ['selected device metadata changed or retired', '所选设备资料已变化，未退役。请刷新后核对。'],
    ['current FIT-AP dependents must be explicitly selected', '所选 AC 仍有在役 FIT-AP，未退役。'],
  ])('keeps selection after an exact retirement conflict (%s)', async (message, warning) => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true, device_retire_enabled: true,
      device_batch_retire_enabled: true })
    const selected = { ...device, kind: message.startsWith('current FIT-AP') ? 'ac' : 'switch', backup_address: null }
    m.list.mockResolvedValue({ ...page([], null), items: [selected] })
    const previous = await m.detail('8', highId)
    m.detail.mockReset().mockResolvedValue({ ...previous, device: selected })
    m.retireSelection.mockReset().mockRejectedValue(new ApiRequestError(message, 409))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()

    await clickText(wrapper, '退役'); await flushPromises()

    expect(m.retireSelection).toHaveBeenCalledTimes(1)
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.detail).toHaveBeenCalledTimes(1)
    expect(m.warning).toHaveBeenCalledWith(warning)
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('已选 1 台')
    wrapper.unmount()
  })

  it.each([1, 2])('shows the vehicle assignment retirement conflict for %i selected devices', async count => {
    const message = '退役未执行。车辆「Train-42」的 MR 关联尚未结束。请在「车辆 MR 地址关联」中核对失效时间。'
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true,
      device_retire_enabled: true, device_batch_retire_enabled: true })
    const selected = { ...device, kind: 'mr', backup_address: null }
    const second = { ...selected, device_id: '9007199254740994', name: 'Second MR' }
    m.list.mockResolvedValue({ ...page([], null), items: count === 1 ? [selected] : [selected, second] })
    const previous = await m.detail('8', highId)
    m.detail.mockReset().mockResolvedValue({ ...previous, device: selected })
    m.retireSelection.mockReset().mockRejectedValue(new ApiRequestError(message, 409, 'VEHICLE_MR_ASSIGNMENT_BLOCKS_RETIREMENT'))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    const listCalls = m.list.mock.calls.length

    await clickText(wrapper, count === 1 ? '退役' : '批量退役'); await flushPromises()

    expect(m.retireSelection).toHaveBeenCalledTimes(1)
    expect(m.warning).toHaveBeenCalledWith(message)
    expect(m.success).not.toHaveBeenCalled()
    expect(m.list).toHaveBeenCalledTimes(listCalls)
    expect(wrapper.text()).toContain(`已选 ${count} 台`)
    wrapper.unmount()
  })

  it('does not dispatch an ID-only retirement after exact permission is revoked during confirmation', async () => {
    const enrollment = { ...ready, write_enabled: false, metadata_edit_enabled: true, device_retire_enabled: true }
    m.ready.mockResolvedValue({ ...enrollment, device_batch_retire_enabled: true })
    m.list.mockResolvedValue({ ...page([], null), items: [{ ...device, backup_address: null }] })
    m.retireSelection.mockReset()
    m.confirm.mockImplementationOnce(async () => {
      m.ready.mockResolvedValue(enrollment)
      return true
    })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()

    for (let attempt = 0; attempt < 2; attempt++) {
      await clickText(wrapper, '退役'); await flushPromises()
    }

    expect(m.confirm).toHaveBeenCalledTimes(2)
    expect(m.retireSelection).not.toHaveBeenCalled()
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('已选 1 台')
    wrapper.unmount()
  })

  it.each([
    ['verified', highId, '9007199254740994'],
    ['missing predecessor', null, '9007199254740994'],
    ['wrong successor', highId, '9007199254740995'],
  ])('registers a replacement only after confirmation and checks the persisted link (%s)', async (link, predecessor, successor) => {
    m.replaceDevice.mockReset()
    const retired = { ...device, retired: true }
    const newId = '9007199254740994'
    const existing = await m.detail('8', highId)
    const original = { ...existing, addresses: { ...existing.addresses, items: [ ...existing.addresses.items,
      { address_id: 4, role: 'BACKUP', address: device.backup_address },
    ] } }
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true, device_replacement_enabled: true })
    m.list.mockResolvedValue(page([retired], null))
    m.detail.mockImplementation(async (_site, id) => id === highId ? {
      ...original, device: retired, replacements: { predecessor_id: null, successor_id: successor },
    } : {
      ...original, device: { ...device, device_id: newId },
      addresses: { ...original.addresses, items: original.addresses.items.map((row: { address_id: number }) => ({ ...row, address_id: row.address_id + 10 })) },
      replacements: { predecessor_id: predecessor, successor_id: null },
    })
    m.replaceDevice.mockResolvedValue({ site_id: 8, launch_id: launch, old_device_id: highId, device_id: newId })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    m.confirm.mockResolvedValueOnce(false)
    await clickText(wrapper, '登记替换设备'); await flushPromises()
    expect(m.replaceDevice).not.toHaveBeenCalled()
    await clickText(wrapper, '登记替换设备'); await flushPromises()
    expect(m.replaceDevice).toHaveBeenCalledExactlyOnceWith('8', launch, highId, {
      name: device.name, kind: 'switch', org_id: 2, primary_address: device.primary_address,
      backup_address: device.backup_address, expected_primary_address_id: 3, expected_backup_address_id: 4,
    })
    const readback = { includeReplacements: true, signal: expect.any(AbortSignal) }
    expect(m.detail).toHaveBeenCalledWith('8', highId, readback)
    expect(m.detail).toHaveBeenCalledWith('8', newId, readback)
    if (link === 'verified') {
      expect(m.success).toHaveBeenCalledWith('替换设备已登记，新设备 ID ' + newId)
    } else {
      expect(m.success).not.toHaveBeenCalled()
      expect(m.warning).toHaveBeenCalledWith('登记结果或设备读回未确认，请刷新核对。')
    }
    wrapper.unmount()
  })

  it('retries a backup-only replacement after a confirmed snapshot capacity refusal', async () => {
    m.replaceDevice.mockReset()
    const retired = { ...device, primary_address: null, retired: true }
    const newId = '9007199254740994'
    const oldAddressId = '9007199254741011'
    const backup = { address_id: oldAddressId, role: 'BACKUP', address: retired.backup_address }
    const detail = await m.detail('8', highId)
    const original = { ...detail, device: retired, addresses: { ...detail.addresses, items: [backup] },
      replacements: { predecessor_id: null, successor_id: newId } }
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true, device_replacement_enabled: true })
    m.list.mockResolvedValue({ ...page([], null), items: [retired] })
    m.detail.mockImplementation(async (_site, id) => id === highId ? original : {
      ...original, device: { ...retired, device_id: newId, retired: false },
      addresses: { ...detail.addresses, items: [{ ...backup, address_id: '9007199254741012' }] },
      replacements: { predecessor_id: highId, successor_id: null },
    })
    m.replaceDevice
      .mockRejectedValueOnce(new ApiRequestError('snapshot at capacity', 409, 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
      .mockResolvedValue({ site_id: 8, launch_id: launch, old_device_id: highId, device_id: newId })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await clickText(wrapper, '登记替换设备'); await flushPromises()
    expect(m.warning).toHaveBeenCalledWith('基础资料超过快照容量上限，变更未写入。')
    expect(m.success).not.toHaveBeenCalled()
    expect(m.detail).not.toHaveBeenCalledWith('8', newId, expect.anything())

    await clickText(wrapper, '登记替换设备'); await flushPromises()
    expect(m.replaceDevice).toHaveBeenCalledTimes(2)
    expect(m.replaceDevice).toHaveBeenLastCalledWith('8', launch, highId, {
      name: device.name, kind: 'switch', org_id: 2, primary_address: null, backup_address: retired.backup_address,
      expected_primary_address_id: null, expected_backup_address_id: oldAddressId,
    })
    expect(m.confirm).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining('备用管理地址') }))
    expect(m.success).toHaveBeenCalledWith('替换设备已登记，新设备 ID ' + newId)
    wrapper.unmount()
  })

  const primaryAddressCapability = { ...ready, write_enabled: false, device_primary_address_change_enabled: true }
  const originalPrimaryId = '9007199254741011'
  const successorPrimaryId = '9007199254741012'
  const newPrimary = '2001:db8::8'
  const changePrimaryButton = '[data-testid="inventory-change-primary-address"]'
  const changePrimaryInput = '[data-testid="inventory-new-primary-address"]'
  const submitPrimaryButton = '[data-testid="inventory-submit-primary-address"]'

  function primaryAddressFixture() {
    m.changePrimaryAddress.mockReset()
    m.ready.mockResolvedValue(primaryAddressCapability)
    const addresses = (address_id: string, address: string) => ({
      items: [{ address_id: '4', role: 'BACKUP', address: device.backup_address }, { address_id, role: 'PRIMARY', address }],
      has_more: false, next_cursor: null,
    })
    const original = { site_id: 8, launch_id: launch, device,
      controller_id: null, controller_name: null, addresses: addresses(originalPrimaryId, device.primary_address),
      ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null },
    }
    const successor = { ...original, device: { ...device, primary_address: newPrimary }, addresses: addresses(successorPrimaryId, newPrimary) }
    const receipt = { model: ready.model, schema_version: 1, site_id: 8, launch_id: launch, device_id: highId,
      address_id: successorPrimaryId, old_address_id: originalPrimaryId, primary_address: newPrimary }
    m.detail.mockResolvedValue(original)
    m.changePrimaryAddress.mockResolvedValue(receipt)
    return { original, successor, receipt }
  }

  async function openPrimaryAddressChange() {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    await wrapper.get(changePrimaryButton).trigger('click')
    await wrapper.get(changePrimaryInput).setValue('2001:0DB8:0:0:0:0:0:8')
    return wrapper
  }

  it.each(['missing permission', 'different launch', 'retired switch', 'FIT-AP', 'missing primary'])('hides primary address change for %s', async reason => {
    const { original } = primaryAddressFixture()
    if (reason === 'missing permission') m.ready.mockResolvedValue(ready)
    if (reason === 'different launch') m.ready.mockResolvedValue({ ...primaryAddressCapability, launch_id: 'b'.repeat(32) })
    if (reason === 'retired switch') m.detail.mockResolvedValue({ ...original, device: { ...device, retired: true } })
    if (reason === 'FIT-AP') m.detail.mockResolvedValue({ ...original, device: { ...device, kind: 'fit_ap' } })
    if (reason === 'missing primary') m.detail.mockResolvedValue({ ...original, addresses: { ...original.addresses, items: [] } })
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    expect(wrapper.find(changePrimaryButton).exists()).toBe(false)
    expect(m.changePrimaryAddress).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['switch', 'mr', 'ac', 'other'])('changes the selected %s primary only after confirmation and exact independent readback', async kind => {
    const { original, successor } = primaryAddressFixture()
    m.detail.mockResolvedValue({ ...original, device: { ...original.device, kind } })
    const wrapper = await openPrimaryAddressChange()
    expect(wrapper.get('.primary-address-current').text()).toBe(device.primary_address)
    m.confirm.mockResolvedValueOnce(false)
    await wrapper.get(submitPrimaryButton).trigger('click'); await flushPromises()
    expect(m.changePrimaryAddress).not.toHaveBeenCalled()
    expect(m.confirm.mock.lastCall?.[0].message).toContain(device.primary_address)
    expect(m.confirm.mock.lastCall?.[0].message).toContain(newPrimary)
    m.detail.mockResolvedValueOnce({ ...successor, device: { ...successor.device, kind } })
    m.list.mockResolvedValueOnce(page([{ ...successor.device, kind }]))
    await wrapper.get(submitPrimaryButton).trigger('click'); await flushPromises()
    expect(m.changePrimaryAddress).toHaveBeenCalledExactlyOnceWith('8', launch, highId, {
      expected_primary_address_id: originalPrimaryId,
      expected_primary_address: device.primary_address,
      replacement_primary_address: newPrimary,
    })
    expect(m.detail).toHaveBeenLastCalledWith('8', highId, { signal: expect.any(AbortSignal) })
    expect(m.detail.mock.invocationCallOrder[1]).toBeGreaterThan(m.changePrimaryAddress.mock.invocationCallOrder[0]!)
    expect(m.list.mock.invocationCallOrder[1]).toBeGreaterThan(m.detail.mock.invocationCallOrder[1]!)
    expect(m.success).toHaveBeenCalledWith('主管理地址已变更为 ' + newPrimary)
    expect(wrapper.get('.device-context-body').text()).toContain(newPrimary)
    expect(wrapper.get('.device-context-body').text()).not.toContain(device.primary_address)
    expect(wrapper.find(changePrimaryInput).exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([
    { kind: 'switch', primaryChanged: false },
    { kind: 'switch', primaryChanged: true },
    { kind: 'other', primaryChanged: false },
  ])('changes only the $kind backup (primary changed: $primaryChanged)', async ({ kind, primaryChanged }) => {
    const { original } = primaryAddressFixture()
    const selected = { ...device, kind }
    m.detail.mockResolvedValue({ ...original, device: selected })
    const newBackupId = '9007199254741013'
    const newBackup = '192.0.2.49'
    m.changeBackupAddress.mockReset().mockResolvedValue({ model: ready.model, schema_version: 1, site_id: 8,
      launch_id: launch, device_id: highId, address_id: newBackupId, old_address_id: 4, backup_address: newBackup })
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, device_backup_address_change_enabled: true })
    const wrapper = open(); await flushPromises()
    try {
      await clickText(wrapper, '详情'); await flushPromises()
      expect(wrapper.find(changePrimaryButton).exists()).toBe(false)
      await wrapper.get('[data-testid="inventory-change-backup-address"]').trigger('click')
      expect(wrapper.get('.primary-address-current').text()).toBe(device.backup_address)
      await wrapper.get('[data-testid="inventory-new-backup-address"]').setValue(newBackup)
      const successor = { ...original, device: { ...selected, backup_address: newBackup }, addresses: { ...original.addresses,
        items: original.addresses.items.map(item => item.role === 'BACKUP' ? { ...item, address_id: newBackupId, address: newBackup }
          : { ...item, address_id: primaryChanged ? successorPrimaryId : item.address_id }),
      } }
      m.detail.mockResolvedValueOnce(successor)
      m.list.mockResolvedValueOnce(page([successor.device]))
      await wrapper.get('[data-testid="inventory-submit-backup-address"]').trigger('click'); await flushPromises()
      expect(m.changeBackupAddress).toHaveBeenCalledExactlyOnceWith('8', launch, highId, {
        expected_backup_address_id: '4', expected_backup_address: device.backup_address, replacement_backup_address: newBackup,
      })
      expect(m.changePrimaryAddress).not.toHaveBeenCalled()
      if (primaryChanged) {
        expect(m.success).not.toHaveBeenCalled()
        expect(m.warning).toHaveBeenCalledWith('备用管理地址变更结果未确认，请重新打开详情核对。')
      } else {
        expect(m.success).toHaveBeenCalledWith('备用管理地址已变更为 ' + newBackup)
        expect(wrapper.get('.device-context-body').text()).toContain(device.primary_address)
        expect(wrapper.get('.device-context-body').text()).toContain(newBackup)
        expect(wrapper.get('.device-context-body').text()).not.toContain(device.backup_address)
      }
    } finally {
      wrapper.unmount()
    }
  })

  it.each(['invalid address', 'revoked permission', 'scope change', 'closed detail'])('does not dispatch primary address change after %s', async reason => {
    primaryAddressFixture()
    const wrapper = await openPrimaryAddressChange()
    if (reason === 'invalid address') await wrapper.get(changePrimaryInput).setValue('192.0.2002.5')
    else m.confirm.mockImplementationOnce(async () => {
      if (reason === 'revoked permission') m.ready.mockResolvedValue(ready)
      if (reason === 'scope change') await wrapper.setProps({ expectedLaunchId: 'b'.repeat(32) })
      if (reason === 'closed detail') await wrapper.get('.device-detail-drawer').trigger('keydown.esc')
      return true
    })
    await wrapper.get(submitPrimaryButton).trigger('click'); await flushPromises()
    expect(m.changePrimaryAddress).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['receipt', 'readback', 'readback unavailable'])('refreshes inventory without showing success when the %s is unconfirmed', async failure => {
    const { successor, receipt } = primaryAddressFixture()
    const wrapper = await openPrimaryAddressChange()
    if (failure === 'receipt') m.changePrimaryAddress.mockResolvedValueOnce({ ...receipt, old_address_id: successorPrimaryId })
    if (failure === 'readback') m.detail.mockResolvedValueOnce({ ...successor, addresses: { ...successor.addresses,
      items: successor.addresses.items.map(item => item.role === 'PRIMARY' ? { ...item, address_id: '9007199254741013' } : item),
    } })
    if (failure === 'readback unavailable') m.detail.mockRejectedValueOnce(new Error('not available'))
    await wrapper.get(submitPrimaryButton).trigger('click'); await flushPromises()
    expect(m.changePrimaryAddress).toHaveBeenCalledTimes(1)
    expect(m.detail).toHaveBeenCalledTimes(failure === 'receipt' ? 1 : 2)
    expect(m.success).not.toHaveBeenCalled()
    expect(m.warning).toHaveBeenCalledWith('主管理地址变更结果未确认，请重新打开详情核对。')
    expect(m.list).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.device-context-body').exists()).toBe(false)
    wrapper.unmount()
  })

  const swapButton = '[data-testid="inventory-swap-address-roles"]'
  const swapReady = { ...ready, write_enabled: false, metadata_edit_enabled: true, device_management_address_role_swap_enabled: true }
  const roleState = { site_id: 8, launch_id: launch, device_id: highId, role_revision: null,
    primary_address: device.primary_address, primary_address_id: '9007199254741011',
    backup_address: device.backup_address, backup_address_id: '9007199254741012' }
  const swappedRoleState = { ...roleState, role_revision: '9007199254741100',
    primary_address: roleState.backup_address, primary_address_id: roleState.backup_address_id,
    backup_address: roleState.primary_address, backup_address_id: roleState.primary_address_id }

  function roleSwapDetail(roles: typeof roleState | typeof swappedRoleState) {
    const rows = [
      { address_id: roles.primary_address_id, address: roles.primary_address, role: 'PRIMARY' },
      { address_id: roles.backup_address_id, address: roles.backup_address, role: 'BACKUP' },
    ].sort((a, b) => a.address_id.localeCompare(b.address_id))
    return { site_id: 8, launch_id: launch, device: { ...device, primary_address: roles.primary_address, backup_address: roles.backup_address },
      controller_id: null, controller_name: null, addresses: { items: rows, has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null } }
  }

  function roleSwapFixture() {
    m.ready.mockResolvedValue(swapReady)
    m.detail.mockResolvedValue(roleSwapDetail(roleState))
    m.addressRoles.mockReset().mockResolvedValue(roleState)
    m.swapAddressRoles.mockReset().mockResolvedValue(swappedRoleState)
  }

  async function openSwapDeviceDetail() {
    const wrapper = open(); await flushPromises()
    await clickText(wrapper, '详情'); await flushPromises()
    return wrapper
  }

  it.each(['missing capability', 'read-only', 'wrong launch', 'single address'])('hides role swap with %s', async reason => {
    roleSwapFixture()
    if (reason === 'missing capability') m.ready.mockResolvedValue(ready)
    if (reason === 'read-only') m.ready.mockResolvedValue({ ...swapReady, metadata_edit_enabled: false })
    if (reason === 'wrong launch') m.ready.mockResolvedValue({ ...swapReady, launch_id: 'b'.repeat(32) })
    if (reason === 'single address') {
      const detail = roleSwapDetail(roleState)
      detail.addresses.items.pop()
      m.detail.mockResolvedValue(detail)
    }
    const wrapper = await openSwapDeviceDetail()
    expect(wrapper.find(swapButton).exists()).toBe(false)
    expect(m.addressRoles).not.toHaveBeenCalled()
    expect(m.swapAddressRoles).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('confirms exact current and next roles, guards duplicate clicks, and independently reads back the same address IDs', async () => {
    roleSwapFixture()
    const wrapper = await openSwapDeviceDetail()
    const swap = wrapper.get(swapButton)
    let finishConfirmation!: (confirmed: boolean) => void
    m.confirm.mockReturnValueOnce(new Promise(resolve => { finishConfirmation = resolve }))
    await swap.trigger('click'); await flushPromises()
    expect(m.addressRoles).toHaveBeenCalledExactlyOnceWith('8', launch, highId, expect.any(AbortSignal))
    expect(m.confirm).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      message: expect.stringContaining('当前：主用 192.0.2.1，备用 198.51.100.8\n互换后：主用 198.51.100.8，备用 192.0.2.1'),
    }))
    expect(swap.element).toHaveProperty('disabled', true)
    await swap.trigger('click'); await flushPromises()
    expect(m.addressRoles).toHaveBeenCalledTimes(1)
    expect(m.swapAddressRoles).not.toHaveBeenCalled()

    const successor = roleSwapDetail(swappedRoleState)
    m.detail.mockResolvedValue(successor)
    m.list.mockResolvedValueOnce(page([successor.device]))
    finishConfirmation(true); await flushPromises()
    expect(m.swapAddressRoles).toHaveBeenCalledExactlyOnceWith('8', launch, highId, {
      expected_role_revision: null, expected_primary_address_id: roleState.primary_address_id, expected_primary_address: roleState.primary_address,
      expected_backup_address_id: roleState.backup_address_id, expected_backup_address: roleState.backup_address,
    })
    expect(m.detail.mock.invocationCallOrder[1]).toBeGreaterThan(m.swapAddressRoles.mock.invocationCallOrder[0]!)
    expect(m.list.mock.invocationCallOrder[1]).toBeGreaterThan(m.detail.mock.invocationCallOrder[1]!)
    expect(wrapper.get('.device-address').text()).toContain('192.0.2.1')
    const labels = wrapper.findAll('.device-address').map(el => el.element.previousElementSibling?.textContent)
    expect(labels).toEqual(['备用管理地址', '主管理地址'])
    expect(m.success).toHaveBeenCalledWith('主备管理地址已互换。')
    wrapper.unmount()
  })

  it.each(['cancelled', 'permission revoked', 'selection replaced', 'scope rebound'])('blocks a role swap when confirmation is %s', async reason => {
    roleSwapFixture()
    const wrapper = await openSwapDeviceDetail()
    m.confirm.mockImplementationOnce(async () => {
      if (reason === 'permission revoked') m.ready.mockResolvedValue(ready)
      if (reason === 'selection replaced') {
        await wrapper.get('.device-detail-drawer').trigger('keydown.esc')
        await clickText(wrapper, '详情'); await flushPromises()
      }
      if (reason === 'scope rebound') await wrapper.setProps({ expectedLaunchId: 'b'.repeat(32) })
      return reason !== 'cancelled'
    })
    await wrapper.get(swapButton).trigger('click'); await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    expect(m.swapAddressRoles).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('refreshes both views after a conflict and only posts again with a fresh confirmation', async () => {
    roleSwapFixture()
    const wrapper = await openSwapDeviceDetail()
    const latest = roleSwapDetail(swappedRoleState)
    m.list.mockResolvedValue(page([latest.device]))
    m.detail.mockResolvedValue(latest)
    m.swapAddressRoles.mockRejectedValueOnce(new ApiRequestError('management address roles changed', 409))
    await wrapper.get(swapButton).trigger('click'); await flushPromises()
    expect(m.list).toHaveBeenCalledTimes(2)
    expect(m.detail).toHaveBeenCalledTimes(2)
    expect(m.confirm).toHaveBeenCalledTimes(1)
    expect(m.swapAddressRoles).toHaveBeenCalledTimes(1)
    expect(m.success).not.toHaveBeenCalled()
    expect(m.warning).toHaveBeenCalledWith(expect.stringContaining('重新核对并确认'))

    m.addressRoles.mockResolvedValueOnce(swappedRoleState)
    m.swapAddressRoles.mockRejectedValueOnce(new ApiRequestError('stop and drain the resident plan', 409))
    await wrapper.get(swapButton).trigger('click'); await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(2)
    expect(m.swapAddressRoles).toHaveBeenCalledTimes(2)
    expect(m.swapAddressRoles).toHaveBeenLastCalledWith('8', launch, highId, {
      expected_role_revision: swappedRoleState.role_revision,
      expected_primary_address_id: swappedRoleState.primary_address_id, expected_primary_address: swappedRoleState.primary_address,
      expected_backup_address_id: swappedRoleState.backup_address_id, expected_backup_address: swappedRoleState.backup_address,
    })
    expect(m.warning).toHaveBeenLastCalledWith(expect.stringContaining('等待任务排空'))
    wrapper.unmount()
  })

  it('reports no success when independent detail still contains the original roles', async () => {
    roleSwapFixture()
    const wrapper = await openSwapDeviceDetail()
    await wrapper.get(swapButton).trigger('click'); await flushPromises()
    expect(m.swapAddressRoles).toHaveBeenCalledTimes(1)
    expect(m.detail).toHaveBeenCalledTimes(3)
    expect(m.success).not.toHaveBeenCalled()
    expect(m.warning).toHaveBeenCalledWith(expect.stringContaining('结果未确认'))
    wrapper.unmount()
  })

  const second = { ...device, device_id: '9007199254740994', name: 'Second switch' }
  function batchFixture() {
    m.list.mockResolvedValue(page([device, second], null))
    const retired = new Set<string>()
    m.detail.mockImplementation(async (_site: string, id: string) => ({
      site_id: 8, launch_id: launch,
      device: { ...(id === device.device_id ? device : second), retired: retired.has(id) },
      controller_id: null, controller_name: null,
      addresses: { items: [{ address_id: 3, role: 'PRIMARY', address: device.primary_address },
        { address_id: 4, role: 'BACKUP', address: device.backup_address }], has_more: false, next_cursor: null },
      ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null },
    }))
    m.retire.mockImplementation(async (_site: string, id: string) => {
      retired.add(id); return { site_id: 8, launch_id: launch, device_id: id, retired: true }
    })
  }
  async function chooseBatch(wrapper: ReturnType<typeof open>) {
    await wrapper.get('[data-testid="select-current-page"]').trigger('click')
    await clickText(wrapper, '逐项退役'); await flushPromises()
  }
  it('confirms selected names, then retires each with independent truthful readback', async () => {
    batchFixture()
    const wrapper = open(); await flushPromises()
    await chooseBatch(wrapper)
    expect(m.confirm.mock.lastCall?.[0].message).toContain('Station switch')
    expect(m.confirm.mock.lastCall?.[0].message).toContain('Second switch')
    expect(m.retire.mock.calls).toEqual([['8', highId], ['8', second.device_id]])
    expect(m.detail.mock.calls.map(call => call[1])).toEqual([highId, highId, second.device_id, second.device_id])
    expect(m.detail.mock.invocationCallOrder[1]).toBeLessThan(m.retire.mock.invocationCallOrder[1])
    expect(wrapper.text()).toContain('已核验退役 2/2 台')
    wrapper.unmount()
  })
  it('stops after unconfirmed retirement; never retries or proceeds to next device', async () => {
    batchFixture()
    m.retire.mockResolvedValueOnce({ site_id: 8, launch_id: launch, device_id: highId, retired: false })
    const wrapper = open(); await flushPromises()
    await chooseBatch(wrapper)
    expect(m.retire.mock.calls).toEqual([['8', highId]])
    expect(wrapper.text()).toContain('已核验退役 0 台')
    expect(wrapper.text()).toContain('结果未确认')
    expect(wrapper.text()).toContain('未执行后续 1 台')
    wrapper.unmount()
  })
  it('reports partial result and refuses further writes when permission is revoked', async () => {
    batchFixture()
    m.ready.mockResolvedValueOnce(ready).mockResolvedValueOnce(ready).mockResolvedValue({ ...ready, write_enabled: false })
    const wrapper = open(); await flushPromises()
    await chooseBatch(wrapper)
    expect(m.retire.mock.calls).toEqual([['8', highId]])
    expect(wrapper.text()).toContain('已核验退役 1 台')
    expect(wrapper.text()).toContain('未执行写入')
    wrapper.unmount()
  })
  it.each([0, 1])('stops ID-only retirement when exact authorization takes over after %i writes', async completed => {
    batchFixture()
    m.retireSelection.mockReset()
    const wrapper = open(); await flushPromises()
    try {
      if (completed) m.ready.mockResolvedValueOnce(ready)
      m.ready.mockResolvedValue({ ...ready, write_enabled: false, metadata_edit_enabled: true,
        device_retire_enabled: true, device_batch_retire_enabled: true })
      await chooseBatch(wrapper)
      expect(m.retire.mock.calls).toEqual(completed ? [['8', highId]] : [])
      expect(m.retireSelection).not.toHaveBeenCalled()
      expect(wrapper.get('[aria-label="已选设备操作"]').text()).toContain(`已选 ${2 - completed} 台`)
      expect(wrapper.text()).toContain(`已核验退役 ${completed} 台`)
      expect(wrapper.text()).toContain('退役权限已变化，请刷新后按当前权限重新确认。')
      expect(m.success).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })
  it.each(['success', 'write-failure', 'readback-failure'])('removes only confirmed cross-page retirements, outcome=%s', async outcome => {
    batchFixture()
    const partial = outcome !== 'success'
    const third = { ...device, device_id: '9007199254740995', name: 'Third switch' }
    const fourth = { ...device, device_id: '9007199254740996', name: 'Fourth switch' }
    const rows = partial ? [device, second, third, fourth] : [device, second]
    const retired = new Set<string>()
    const readDetail = m.detail.getMockImplementation()!
    m.detail.mockImplementation(async (site: string, id: string) => ({ ...await readDetail(site, id),
      device: { ...rows.find(row => row.device_id === id)!, retired: retired.has(id) && !(outcome === 'readback-failure' && id === third.device_id) } }))
    m.list.mockImplementation(async (_site: string, _filters: unknown, options: { afterId?: string }) => {
      const index = options.afterId ? rows.findIndex(row => row.device_id === options.afterId) + 1 : 0
      const row = rows[index]!
      return page([{ ...row, retired: retired.has(row.device_id) }], index < rows.length - 1 ? row.device_id : null)
    })
    m.retire.mockImplementation(async (_site: string, id: string) => {
      if (outcome === 'write-failure' && id === third.device_id) throw new Error('retirement unavailable')
      retired.add(id)
      return { site_id: 8, launch_id: launch, device_id: id, retired: true }
    })
    const wrapper = open()
    try {
      await flushPromises()
      for (let index = 0; index < rows.length; index++) {
        await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
        if (index < rows.length - 1) { await clickText(wrapper, '下一页'); await flushPromises() }
      }
      await clickText(wrapper, '逐项退役'); await flushPromises()
      expect(m.retire.mock.calls.map(call => call[1])).toEqual(rows.slice(0, partial ? 3 : 2).map(row => row.device_id))
      if (partial) {
        expect(wrapper.get('[aria-label="已选设备操作"]').text()).toContain('已选 2 台')
        expect(wrapper.text()).toContain('已核验退役 2 台')
        expect(wrapper.text()).toContain('结果未确认')
        expect(wrapper.text()).toContain('未执行后续 1 台')
        expect(m.success).not.toHaveBeenCalled()
      } else expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })
  it('preserves readonly selection after write permission loss and keeps retirement disabled', async () => {
    batchFixture()
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click')
    let resolveReady!: (value: typeof ready) => void
    m.ready.mockImplementationOnce(() => new Promise(resolve => { resolveReady = resolve }))
    await clickText(wrapper, '逐项退役'); await flushPromises()
    expect(wrapper.text()).toContain('已选 2 台')
    expect(m.retire).not.toHaveBeenCalled()
    m.ready.mockResolvedValue({ ...ready, write_enabled: false })
    resolveReady({ ...ready, write_enabled: false }); await flushPromises()
    expect(wrapper.get('[aria-label="已选设备操作"]').text()).toContain('已选 2 台')
    expect(wrapper.findAll('button').find(button=>button.text()==='逐项退役')!.attributes('disabled')).toBeDefined()
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('keeps sequential retirement cancellation silent and preserves selection', async () => {
    batchFixture()
    const wrapper = open(); await flushPromises()
    m.confirm.mockResolvedValueOnce(false)
    await chooseBatch(wrapper)
    expect(wrapper.text()).toContain('已选 2 台')
    expect(m.retire).not.toHaveBeenCalled()
    expect(m.warning).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('ignores a previous site retirement receipt and preserves the new site selection', async () => {
    batchFixture()
    let finish!: (value: unknown) => void
    m.retire.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = open(); await flushPromises()
    await chooseBatch(wrapper)
    const launchB = 'b'.repeat(32)
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: launchB } })
    m.ready.mockResolvedValue({ ...ready, site_id: 9, launch_id: launchB })
    m.list.mockResolvedValue({ ...page([device], null), site_id: 9, launch_id: launchB })
    m.organizations.mockResolvedValue({ ...orgPage, site_id: 9, launch_id: launchB })
    await wrapper.setProps({ expectedSiteId: '9', expectedLaunchId: launchB }); await flushPromises()
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    finish({ site_id: 8, launch_id: launch, device_id: highId, retired: true }); await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台')
    expect(wrapper.text()).not.toContain('已核验退役')
    expect(m.retire).toHaveBeenCalledExactlyOnceWith('8', highId)
    expect(m.success).not.toHaveBeenCalled()
    expect(m.warning).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('fails before writing when the selected device readback has a different identity', async () => {
    batchFixture()
    const actualDetail = await m.detail('8', highId)
    m.detail.mockClear()
    m.detail.mockResolvedValueOnce({ ...actualDetail, device: { ...actualDetail.device, device_id: second.device_id } })
    const wrapper = open(); await flushPromises()
    await chooseBatch(wrapper)
    expect(m.retire).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('校验失败（未执行写入）')
    wrapper.unmount()
  })

  it.each([1, 2])('preserves %i selected devices when retirement confirmation is cancelled', async count => {
    batchFixture()
    if (count === 1) m.list.mockResolvedValue(page([device], null))
    m.confirm.mockResolvedValue(false)
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    const readinessCalls = m.ready.mock.calls.length
    const listCalls = m.list.mock.calls.length
    for (let attempt = 0; attempt < 2; attempt++) {
      await clickText(wrapper, count === 1 ? '退役' : '逐项退役'); await flushPromises()
      expect(m.retire).not.toHaveBeenCalled()
      expect(m.detail).not.toHaveBeenCalled()
      expect(m.ready).toHaveBeenCalledTimes(readinessCalls)
      expect(m.list).toHaveBeenCalledTimes(listCalls)
      expect(wrapper.text()).toContain(`已选 ${count} 台`)
    }
    expect(m.confirm).toHaveBeenCalledTimes(2)
    expect(m.warning).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('uses precise ordinary atomic batch organization and retirement UI',async()=>{
    const second={...device,device_id:'9007199254740994',name:'Second switch'}
    m.ready.mockResolvedValue({...ready,metadata_edit_enabled:true,device_retire_enabled:true,device_batch_retire_enabled:true,device_batch_organization_enabled:true})
    m.list.mockResolvedValue(page([device,second],null))
    m.moveBatch.mockReset().mockResolvedValue({site_id:8,launch_id:launch,device_ids:[highId,second.device_id],changed_ids:[highId,second.device_id],org_id:1})
    const wrapper=open();await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    const destination=wrapper.findComponent('[data-testid="inventory-batch-destination"]')
    if (!("vm" in destination)) throw new Error("expected selected organization Vue component")
    ;(destination as VueWrapper).vm.$emit('update:modelValue','1');await flushPromises()
    await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click');await flushPromises()
    expect(m.moveBatch).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('已独立读回 2 台')
    m.retireSelection.mockReset().mockResolvedValue({site_id:8,launch_id:launch,device_ids:[highId,second.device_id],retired:true})
    await wrapper.get('[data-testid="select-current-page"]').trigger('click');await flushPromises()
    await clickText(wrapper,'批量退役');await flushPromises()
    expect(m.retireSelection).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('已独立读回 2 台退役')
    wrapper.unmount()
  })

  it('does not report atomic batch success when the post-write inventory refresh fails', async () => {
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true, device_batch_organization_enabled: true })
    m.moveBatch.mockReset().mockResolvedValue({ site_id: 8, launch_id: launch,
      device_ids: [highId], changed_ids: [highId], org_id: 1 })
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
    ;(destination as VueWrapper).vm.$emit('update:modelValue', '1'); await flushPromises()
    m.list.mockRejectedValueOnce(new Error('inventory refresh failed'))
    await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click'); await flushPromises()
    expect(m.moveBatch).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('批量写入已回读确认，但列表刷新失败，请手动刷新核对。')
    expect(m.warning).toHaveBeenCalledWith('批量写入已回读确认，但列表刷新失败，请手动刷新核对。')
    expect(wrapper.find('[aria-label="已选设备操作"]').exists()).toBe(false)
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['organization', 'retirement'] as const)('reports %s preflight failure without dispatching a write', async action => {
    const enabled = { ...ready, metadata_edit_enabled: true, device_retire_enabled: true,
      device_batch_organization_enabled: true, device_batch_retire_enabled: true }
    m.ready.mockResolvedValue(enabled)
    m.moveBatch.mockReset(); m.retireSelection.mockReset()
    m.list.mockResolvedValue(page([device, second], null))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    if (action === 'organization') {
      const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
      ;(destination as VueWrapper).vm.$emit('update:modelValue', '1'); await flushPromises()
    }
    m.ready.mockRejectedValueOnce(new Error('readiness connection lost'))
    if (action === 'organization') await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click')
    else await clickText(wrapper, '批量退役')
    await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    expect(m.moveBatch).not.toHaveBeenCalled()
    expect(m.retireSelection).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('当前运行状态或批量操作权限未确认，未执行写入。请刷新后重新选择设备。')
    expect(m.warning).toHaveBeenCalledTimes(1)
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['organization', 'retirement'] as const)('reports revoked %s permission after confirmation without writing', async action => {
    const enabled = { ...ready, metadata_edit_enabled: true, device_retire_enabled: true,
      device_batch_organization_enabled: true, device_batch_retire_enabled: true }
    m.ready.mockResolvedValue(enabled)
    m.moveBatch.mockReset(); m.retireSelection.mockReset()
    m.list.mockResolvedValue(page([device, second], null))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    if (action === 'organization') {
      const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
      ;(destination as VueWrapper).vm.$emit('update:modelValue', '1'); await flushPromises()
    }
    m.ready.mockResolvedValueOnce({ ...enabled, device_batch_organization_enabled: false, device_batch_retire_enabled: false })
    if (action === 'organization') await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click')
    else await clickText(wrapper, '批量退役')
    await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    expect(m.moveBatch).not.toHaveBeenCalled()
    expect(m.retireSelection).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('当前运行状态或批量操作权限未确认，未执行写入。请刷新后重新选择设备。')
    expect(m.warning).toHaveBeenCalledTimes(1)
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['organization', 'retirement'] as const)('keeps cancellation of atomic %s silent without preflight or writes', async action => {
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true, device_retire_enabled: true,
      device_batch_organization_enabled: true, device_batch_retire_enabled: true })
    m.moveBatch.mockReset(); m.retireSelection.mockReset()
    m.list.mockResolvedValue(page([device, second], null))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    if (action === 'organization') {
      const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
      ;(destination as VueWrapper).vm.$emit('update:modelValue', '1'); await flushPromises()
    }
    m.confirm.mockResolvedValueOnce(false)
    const readinessCalls = m.ready.mock.calls.length
    if (action === 'organization') await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click')
    else await clickText(wrapper, '批量退役')
    await flushPromises()
    expect(m.moveBatch).not.toHaveBeenCalled()
    expect(m.retireSelection).not.toHaveBeenCalled()
    expect(m.warning).not.toHaveBeenCalled()
    expect(m.success).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('未执行写入')
    expect(m.ready).toHaveBeenCalledTimes(readinessCalls)
    expect(wrapper.text()).toContain('已选 2 台')
    wrapper.unmount()
  })

  it('ignores a failed batch preflight from the previous site', async () => {
    const enabled = { ...ready, metadata_edit_enabled: true, device_batch_organization_enabled: true }
    m.ready.mockResolvedValue(enabled)
    m.moveBatch.mockReset(); m.retireSelection.mockReset()
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
    ;(destination as VueWrapper).vm.$emit('update:modelValue', '1'); await flushPromises()
    let rejectPreflight!: (reason: Error) => void
    m.ready.mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectPreflight = reject }))
    await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click'); await flushPromises()
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: '9', launchId: 'b'.repeat(32) } })
    await wrapper.setProps({ expectedSiteId: '9', expectedLaunchId: 'b'.repeat(32) }); await flushPromises()
    rejectPreflight(new Error('late readiness failure')); await flushPromises()
    expect(m.moveBatch).not.toHaveBeenCalled()
    expect(m.retireSelection).not.toHaveBeenCalled()
    expect(m.warning).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('未执行写入')
    wrapper.unmount()
  })

  it('reports a definitive rejection when a batch move would duplicate device identity', async () => {
    m.ready.mockResolvedValue({...ready, metadata_edit_enabled:true, device_batch_organization_enabled:true})
    m.moveBatch.mockReset().mockRejectedValue(new ApiRequestError('batch destination device identity conflict', 409))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
    if (!("vm" in destination)) throw new Error("expected selected organization Vue component")
    ;(destination as VueWrapper).vm.$emit('update:modelValue', '1'); await flushPromises()
    await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click'); await flushPromises()
    expect(m.moveBatch).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('整批未写入')
    expect(wrapper.text()).not.toContain('批量结果未确认')
    expect(m.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['destination organization changed', 'destination organization retired', 'destination organization path changed',
    'batch organization readback mismatch', 'unrecognized write conflict'])(
    'distinguishes target rejection from uncertainty across group and page selections for %s', async reason => {
      const other = { ...device, device_id: '9007199254740994', org_id: 1 }
      m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true, device_batch_organization_enabled: true })
      m.list.mockResolvedValueOnce(page([device], null)).mockResolvedValueOnce(page([device], null))
        .mockResolvedValueOnce(page([other], other.device_id))
        .mockResolvedValueOnce(page([], null)).mockResolvedValue(page([other], null))
      m.moveBatch.mockReset().mockRejectedValueOnce(new ApiRequestError(reason, 409))
      const wrapper = open(); await flushPromises()
      await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
      await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
      const groups = wrapper.getComponent('#device-group-pane') as VueWrapper
      groups.vm.$emit('select', ['1']); await flushPromises()
      await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
      await clickText(wrapper, '下一页'); await flushPromises()
      expect(wrapper.text()).toContain('已选 2 台 · 本页 0 台')
      const destination = wrapper.findComponent('[data-testid="inventory-batch-destination"]')
      ;(destination as VueWrapper).vm.$emit('update:modelValue', '2'); await flushPromises()
      await wrapper.get('[data-testid="inventory-batch-organization"]').trigger('click'); await flushPromises()
      expect(m.moveBatch).toHaveBeenCalledExactlyOnceWith('8', launch, [device, other].map(row => ({
        device_id: row.device_id, name: row.name, kind: row.kind, org_id: String(row.org_id),
        primary_address: row.primary_address, backup_address: row.backup_address,
      })), { org_id: '2', name: 'Station', kind: 'station', parent_org_id: '1', ancestors: [['1', 'Line']] })
      expect(m.confirm.mock.calls[0]?.[0].message).toContain('所选 2 台调整至「Line / Station」')
      if (reason.startsWith('destination organization ')) {
        expect(wrapper.text()).toContain('目标组织已变化或退役，整批未写入。请刷新组织结构后重新选择目标。')
        expect(wrapper.text()).not.toContain('批量结果未确认')
      } else {
        expect(wrapper.text()).toContain('批量结果未确认，请刷新核对，不要重复提交。')
        expect(wrapper.text()).not.toContain('整批未写入')
      }
      expect(m.success).not.toHaveBeenCalled()
      expect(m.warning).toHaveBeenCalledTimes(1)
      wrapper.unmount()
    },
  )

  it('keeps explicit batch selection across pages, rejects over-budget additions, and clears selections on a scope change', async () => {
    const makeRows = (start: number, end: number) => Array.from({ length: end - start }, (_, index) => ({
      ...device, device_id: (BigInt(highId) + BigInt(start + index)).toString(), name: 'Switch ' + (start + index),
    }))
    const first = makeRows(0, 50), secondPage = makeRows(50, 100), third = makeRows(100, 101)
    m.list.mockResolvedValueOnce(page(first, first.at(-1)!.device_id))
      .mockResolvedValueOnce(page(secondPage, secondPage.at(-1)!.device_id))
      .mockResolvedValueOnce(page(third, null))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已选 50 台 · 本页 50 台')
    await clickText(wrapper, '下一页'); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('已选 100 台 · 本页 50 台')
    await clickText(wrapper, '下一页'); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('最多选择 100 台')
    expect(wrapper.text()).toContain('已选 100 台 · 本页 0 台')
    await clickText(wrapper, '清空选择'); await flushPromises()
    expect(wrapper.text()).not.toContain('已选 100 台')
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台')
    const launchB = 'b'.repeat(32)
    m.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId:'9', launchId:launchB } })
    m.ready.mockResolvedValue({ ...ready, site_id:9, launch_id:launchB })
    m.list.mockResolvedValue({ ...page(third,null), site_id:9, launch_id:launchB })
    m.organizations.mockResolvedValue({ ...orgPage, site_id:9, launch_id:launchB })
    await wrapper.setProps({ expectedSiteId:'9', expectedLaunchId:launchB }); await flushPromises()
    expect(wrapper.text()).not.toContain('已选 1 台')
    expect(m.retire).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('exports exact cross-page selected IDs without applying current filters or unsafe numeric conversion', async () => {
    m.download.mockReset().mockResolvedValue({status:'saved'})
    const other = { ...device, device_id: '9007199254740994', name: 'Other switch' }
    m.list.mockResolvedValueOnce(page([device], highId)).mockResolvedValueOnce(page([other], null))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    await clickText(wrapper, '下一页'); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    await wrapper.get('input').setValue('different current filter')
    await clickText(wrapper,'搜索'); await flushPromises()
    await clickText(wrapper, '导出勾选 CSV'); await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith({apiPath:'/api/v2/integer/catalog/device-archive/export',
      query:{site_id:'8',requested_launch_id:launch,mode:'selected',selected_ids:highId+',9007199254740994'},
      suggestedName:'NetConsole-V2-设备档案.csv',filters:[{name:'CSV 文件',extensions:['csv']}]})
    expect(wrapper.text()).toContain('已保存勾选设备的档案 CSV')
    wrapper.unmount()
  })

  it.each(['cancelled','selection','site','filter'])('does not claim selected CSV saved after %s', async change => {
    m.download.mockReset()
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    let finish!: (value:{status:string}) => void
    m.download.mockImplementationOnce(() => new Promise(resolve => {finish=resolve}))
    await clickText(wrapper,'导出勾选 CSV')
    const frozen = {...m.download.mock.calls[0][0].query}
    if(change==='selection') {await clickText(wrapper,'清空选择'); await flushPromises()}
    if(change==='site') m.runtime.mockReturnValue({hostType:'electron',integerPersistentReadOnly:{siteId:'9',launchId:launch}})
    if(change==='filter') {await wrapper.get('input').setValue('new filter');await clickText(wrapper,'搜索');await flushPromises()}
    finish({status:change==='cancelled'?'cancelled':'saved'}); await flushPromises()
    expect(wrapper.text()).not.toContain('已保存勾选设备的档案 CSV')
    expect(m.download.mock.calls[0][0].query).toEqual(frozen)
    expect(m.download).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('drops a previously selected snapshot when the real device metadata changes on returning to its page', async () => {
    const second = { ...device, device_id: '9007199254740994', name: 'Other switch' }
    m.list.mockResolvedValueOnce(page([device], highId))
      .mockResolvedValueOnce(page([second], null))
      .mockResolvedValueOnce(page([{ ...device, name: 'Updated switch' }], highId))
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="select-current-page"]').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台')
    await clickText(wrapper, '下一页'); await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台 · 本页 0 台')
    await clickText(wrapper, '上一页'); await flushPromises()
    expect(wrapper.text()).toContain('已取消这些选择')
    expect(wrapper.text()).not.toContain('已选 1 台')
    expect(m.retire).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('fails closed when backend write readiness is lost before save', async () => {
    const wrapper = open(); await flushPromises()
    await wrapper.get('[data-testid="inventory-create"]').trigger('click')
    await wrapper.get('[data-testid="inventory-device-name"]').setValue('New device')
    m.ready.mockResolvedValue({...ready, write_enabled:false})
    await wrapper.get('[data-testid="inventory-save"]').trigger('click')
    await flushPromises()
    expect(m.create).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="inventory-create"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('never enables writes on a mismatched ready launch', async () => {
    m.ready.mockResolvedValue({...ready, launch_id:'b'.repeat(32)})
    const wrapper = open(); await flushPromises()
    expect(wrapper.get('[data-testid="inventory-create"]').attributes('disabled')).toBeDefined()
    expect(m.create).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
