// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import View from './RailTransitInfrastructureView.vue'
import { ApiRequestError } from '../../api/client'

const m = vi.hoisted(() => ({
  runtime: vi.fn(), ready: vi.fn(), profile: vi.fn(), organizations: vi.fn(), list: vi.fn(), detail: vi.fn(),
  legacyRefresh: vi.fn(), legacyObserver: vi.fn(), observe: vi.fn(), create: vi.fn(), update: vi.fn(), updateOrg: vi.fn(), renameOrg: vi.fn(), moveOrg: vi.fn(), removeOrg: vi.fn(), engineeringBatch: vi.fn(), railPlacement: vi.fn(), confirm: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: m.runtime, onPlatformRuntimeStatusChanged: m.observe }))
vi.mock('../../api/v2IntegerCatalog', () => ({
  getIntegerRuntimeReady: m.ready, getIntegerCatalogSiteProfile: m.profile, listIntegerCatalogOrganizations: m.organizations,
  updateIntegerCatalogDevice: m.update,
}))
vi.mock('../../api/v2OrganizationInventory', () => ({ createIntegerCatalogOrganization: m.create, updateIntegerCatalogOrganization: m.updateOrg, renameIntegerCatalogOrganization: m.renameOrg, moveIntegerCatalogOrganization: m.moveOrg, retireUnusedIntegerCatalogOrganization: m.removeOrg }))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: m.confirm }) }))
vi.mock('../../api/v2DeviceInventory', () => ({ listIntegerInventory: m.list, getIntegerInventoryDetail: m.detail, updateDeviceEngineeringAttributesBatch: m.engineeringBatch }))
vi.mock('../../api/v2RailPlacement', () => ({ getRailPlacement: m.railPlacement }))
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
  primary_address: '192.0.2.1', backup_address: '198.51.100.8', engineering_attributes: {
    project_phase: 'unspecified', debugging_status: 'unspecified', work_scope_status: 'included', updated_at_ns: null,
  } }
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
  m.railPlacement.mockResolvedValue({ ...scope, stations: [{ org_id: highId, name: 'Demo Station' }], segments: [{ segment_id: '11', from_org_id: highId, to_org_id: highId, direction: 'UP' }], aps: [{ device_id: row.device_id, name: row.name }], placements: [{ device_id: row.device_id, segment_id: '11' }] })
})

type TreeStubNode = { id: string; label: string; children: TreeStubNode[] }
function flattenTree(items: TreeStubNode[]): TreeStubNode[] {
  return items.flatMap(item => [item, ...flattenTree(item.children)])
}
async function open(query = "") {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/rail-transit/infrastructure', component: View }, { path: '/rail-transit/trackside-ap-business', name: 'rail-trackside-ap-business', component: { template: '<div />' } }] })
  await router.push('/rail-transit/infrastructure' + query); await router.isReady()
  return mount(View, { global: { plugins: [router], directives: { loading: () => undefined }, stubs: {
    DeviceGroupPanel: { props: ['organizationTree'], emits: ['select'], template: '<aside><button data-testid="station" @click="$emit(\'select\',[organizationTree[0].children[0].id])">{{organizationTree[0]?.children[0]?.label}}</button></aside>' },
    NcDataTable: { props: ['data'], template: '<div><slot name="header-selection"/><div v-for="row in data" :key="row.device_id">{{row.name}} · {{row.primary_address}}<slot name="cell-selection" :row="row"/><slot name="cell-actions" :row="row"/></div></div>' },
    ContextPanel: { template: '<aside><slot/></aside>' },
    'el-button': { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
    'el-select': { props: ['ariaLabel', 'modelValue'], emits: ['update:modelValue'], template: '<select v-if="ariaLabel === \'组织类型\'" :aria-label="ariaLabel" :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><option value="station">车站</option><option value="depot">车辆段</option></select><button v-else type="button" @click="$emit(\'update:modelValue\', \'phase_2\')">set phase</button>' }, 'el-option': true, 'el-alert': { props: ['title'], template: '<div>{{title}}<slot/></div>' }, 'el-empty': true, 'el-skeleton': true, 'el-tag': true,
    'el-dialog': { props: ['modelValue'], template: '<section v-if="modelValue"><slot/><slot name="footer"/></section>' },
    'el-form': { template: '<form><slot/></form>' }, 'el-form-item': { template: '<div><slot/></div>' },
    'el-tree-select': { props: ['modelValue','data'], emits:['update:modelValue'], methods: { flattenTree }, template: '<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><option value="">无上级</option><option v-for="item in flattenTree(data || [])" :value="item.id">{{item.label}}</option></select>' },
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
    const link = wrapper.findAll('a').find(a => a.text().includes('查看本组织及已登记子组织的轨旁 AP'))
    expect(link?.attributes('href')).toContain(`org_id=${highId}&org_site=${site}&org_launch=${launch}&org_children=1`)
    wrapper.unmount()
  })
  it('loads the formal Static engineering relationships from the exact site and launch scope', async () => {
    const wrapper = await open()
    await flushPromises()
    await button(wrapper, '关联关系').trigger('click')
    await flushPromises()
    expect(m.railPlacement).toHaveBeenCalledWith({ siteId: site, launchId: launch }, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('Demo Station → Demo Station · UP')
    expect(wrapper.text()).toContain('Station Switch · Demo Station → Demo Station · UP')
    expect(wrapper.text()).not.toContain('工程关系的编辑与变更暂未接入 V2')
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
    expect(m.create).toHaveBeenCalledWith(site, launch, {
      name: 'New Station', kind: 'station', parent_id: highId,
      expected_parent: { name: 'Demo Station', kind: 'station', parent_id: 1 },
    })
    expect(m.organizations.mock.calls.length).toBeGreaterThan(1)
    expect(m.list.mock.lastCall?.[1].organization).toBe(id)
    expect(wrapper.text()).toContain('已新增组织并重新读取实际资料')
    expect(wrapper.text()).toContain('New Station')
    expect(wrapper.text()).not.toContain(id)
    wrapper.unmount()
  })
  it('ordinary enrolled creation allocates a new exact organization but does not enable moving existing nodes', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled:false, organization_rename_enabled:true, organization_create_enabled:true })
    const id='9007199254740996'
    m.create.mockImplementation(async () => {
      m.organizations.mockResolvedValue(pages([...orgRows,{org_id:id,parent_org_id:highId,kind:'station',name:'New Station'}]))
      return {...scope,org_id:id}
    })
    const wrapper=await open(); await flushPromises()
    await enterCreate(wrapper)
    await button(wrapper,'保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledWith(site, launch, {
      name: 'New Station', kind: 'station', parent_id: highId,
      expected_parent: { name: 'Demo Station', kind: 'station', parent_id: 1 },
    })
    expect(wrapper.text()).toContain('已新增组织并重新读取实际资料')
    expect(m.updateOrg).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('keeps the organization draft after the Catalog confirms a capacity rejection', async () => {
    m.ready.mockResolvedValue({ ...ready, organization_create_enabled: true })
    m.create.mockRejectedValueOnce(new ApiRequestError('snapshot at capacity', 409, 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
    const wrapper = await open(); await flushPromises()
    await enterCreate(wrapper)
    const reads = m.organizations.mock.calls.length
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(1)
    expect(m.organizations).toHaveBeenCalledTimes(reads)
    expect(wrapper.text()).toContain('基础资料超过快照容量上限，变更未写入。')
    expect(wrapper.text()).not.toContain('组织新增结果未确认')
    expect(wrapper.get<HTMLInputElement>('input[aria-label="组织名称"]').element.value).toBe('New Station')
    expect(wrapper.get<HTMLSelectElement>('select[aria-label="上级组织"]').element.value).toBe(highId)
    wrapper.unmount()
  })
  it('requires explicit parent reselection after refreshing a changed parent', async () => {
    m.ready.mockResolvedValue({ ...ready, organization_create_enabled: true })
    const refreshed = [orgRows[0], { ...orgRows[1], name: 'Renamed Station' }]
    const id = '9007199254740996'
    m.create.mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(pages(refreshed))
      throw new ApiRequestError('parent changed', 409, 'ORGANIZATION_PARENT_CHANGED')
    }).mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(pages([...refreshed, { org_id: id, parent_org_id: highId, kind: 'depot', name: 'New Station' }]))
      return { ...scope, org_id: id }
    })
    const wrapper = await open(); await flushPromises()
    await enterCreate(wrapper)
    const name = wrapper.get<HTMLInputElement>('input[aria-label="组织名称"]')
    const kind = wrapper.get<HTMLSelectElement>('select[aria-label="组织类型"]')
    const parent = wrapper.get<HTMLSelectElement>('select[aria-label="上级组织"]')
    await kind.setValue('depot')
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('上级组织已变化，请刷新后重新选择。')
    expect(wrapper.text()).toContain('Renamed Station')
    expect(wrapper.text()).not.toContain('已新增组织并重新读取实际资料')
    expect(name.element.value).toBe('New Station')
    expect(kind.element.value).toBe('depot')
    expect(parent.element.value).toBe('')
    expect(button(wrapper, '保存').attributes('disabled')).toBeDefined()
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(1)

    await parent.setValue(highId)
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.create).toHaveBeenCalledTimes(2)
    expect(m.create).toHaveBeenLastCalledWith(site, launch, {
      name: 'New Station', kind: 'depot', parent_id: highId,
      expected_parent: { name: 'Renamed Station', kind: 'station', parent_id: 1 },
    })
    expect(wrapper.text()).toContain('已新增组织并重新读取实际资料')
    wrapper.unmount()
  })
  it('requires explicit confirmation and exact scoped empty organization readback before reporting removal', async () => {
    const higher = { org_id:'9007199254740999', parent_org_id:1, kind:'station', name:'Later node' }
    m.ready.mockResolvedValue({...ready, organization_retire_unused_enabled:true})
    m.organizations.mockResolvedValue(pages([...orgRows,higher]))
    m.list.mockResolvedValue(pages([]))
    m.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    m.removeOrg.mockImplementation(async () => {
      m.organizations.mockResolvedValue(pages([orgRows[0],{...orgRows[1],retired:true},higher]))
      return {...scope,org_id:highId,retired:true}
    })
    const wrapper=await open('?org_id='+highId+'&org_site='+site+'&org_launch='+launch); await flushPromises()
    await button(wrapper,'退役空组织').trigger('click'); await flushPromises()
    expect(m.removeOrg).not.toHaveBeenCalled()
    await button(wrapper,'退役空组织').trigger('click'); await flushPromises()
    expect(m.removeOrg).toHaveBeenCalledWith(site,highId,{expected_name:'Demo Station',expected_kind:'station',expected_parent_id:1})
    expect(wrapper.text()).toContain('已退役未使用空组织')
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
  const targetOrg = '9007199254740997'
  const childOrg = '9007199254740998'
  const editableRows = [...orgRows, {org_id:targetOrg, name:'Other depot',kind:'depot',parent_org_id:null},
    {org_id:childOrg,name:'Child platform',kind:'station',parent_org_id:highId}]
  async function openOrganizationEdit() {
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    m.organizations.mockResolvedValue(pages(editableRows))
    const wrapper = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    await button(wrapper, '编辑节点').trigger('click')
    await flushPromises()
    return wrapper
  }
  it('edits the actual existing stable node, excludes self and descendants, reads back exact parent and identity', async () => {
    const wrapper = await openOrganizationEdit()
    const parent = wrapper.get('select[aria-label="上级组织"]')
    expect(parent.findAll('option').map(option => option.attributes('value'))).not.toContain(highId)
    expect(parent.findAll('option').map(option => option.attributes('value'))).not.toContain(childOrg)
    expect(parent.findAll('option').map(option => option.attributes('value'))).toContain(targetOrg)
    await parent.setValue(targetOrg)
    await wrapper.get('input[aria-label="组织名称"]').setValue('Renamed station')
    const updated = editableRows.map(org => org.org_id === highId ? { ...org, name: 'Renamed station', parent_org_id: targetOrg } : org)
    m.updateOrg.mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(pages(updated))
      return { ...scope, org_id: highId }
    })
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).toHaveBeenCalledTimes(1)
    expect(m.updateOrg).toHaveBeenCalledWith(site, highId, { name: 'Renamed station', parent_id: targetOrg,
      expected_name:'Demo Station', expected_kind:'station', expected_parent_id:1 })
    expect(m.list.mock.lastCall?.[1].organization).toBe(highId)
    expect(wrapper.text()).toContain('已保存组织并重新读取实际资料')
    expect(wrapper.text()).toContain('Renamed station')
    expect(wrapper.text()).toContain('Other depot')
    expect(wrapper.text()).not.toContain(highId)
    wrapper.unmount()
  })
  it('ordinary enrolled rename selects exact same-named node and never offers parent move or create', async () => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: false, organization_rename_enabled: true })
    const sameName = { org_id: '9007199254740999', name: 'Demo Station', kind: 'station', parent_org_id: targetOrg }
    const rows = [...editableRows, sameName]
    m.organizations.mockResolvedValue(pages(rows))
    const wrapper = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    expect(button(wrapper, '新增节点').attributes('disabled')).toBeDefined()
    await button(wrapper, '编辑节点').trigger('click')
    await flushPromises()
    const parent = wrapper.get('select[aria-label="上级组织"]')
    expect(parent.attributes('disabled')).toBeDefined()
    await wrapper.get('input[aria-label="组织名称"]').setValue('Precise rename')
    m.renameOrg.mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(pages(rows.map(org => org.org_id === highId ? { ...org, name: 'Precise rename' } : org)))
      return { ...scope, org_id: highId }
    })
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.renameOrg).toHaveBeenCalledWith(site, highId, {
      name: 'Precise rename', expected_name: 'Demo Station', expected_kind: 'station', expected_parent_id: 1,
    })
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(m.create).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('已保存组织并重新读取实际资料')
    wrapper.unmount()
  })
  it('rejects an organization retired after opening its edit dialog before dispatch', async () => {
    const wrapper = await openOrganizationEdit()
    await wrapper.get('input[aria-label="组织名称"]').setValue('Renamed station')
    m.organizations.mockResolvedValue(pages(editableRows.map(org => org.org_id === highId
      ? { ...org, retired: true } : org)))
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(m.renameOrg).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('组织资料已经变化')
    wrapper.unmount()
  })
  it.each(['create', 'edit'])('does not report %s success when exact readback is retired', async mode => {
    m.ready.mockResolvedValue({ ...ready, write_enabled: true })
    const wrapper = mode === 'edit' ? await openOrganizationEdit() : await open()
    await flushPromises()
    if (mode === 'create') await enterCreate(wrapper)
    else await wrapper.get('input[aria-label="组织名称"]').setValue('Renamed station')
    const id = mode === 'edit' ? highId : '9007199254740996'
    const write = mode === 'edit' ? m.updateOrg : m.create
    write.mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(pages(mode === 'edit'
        ? editableRows.map(org => org.org_id === highId ? { ...org, name: 'Renamed station', retired: true } : org)
        : [...orgRows, { org_id: id, parent_org_id: highId, kind: 'station', name: 'New Station', retired: true }]))
      return { ...scope, org_id: id }
    })
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(write).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain(mode === 'edit' ? '组织修改结果未确认' : '组织新增结果未确认')
    expect(wrapper.text()).not.toContain('并重新读取实际资料')
    expect(wrapper.find('input[aria-label="组织名称"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('preserves a confirmed move after capacity rejection and retries it with authoritative readback', async () => {
    const rows = [...orgRows, { org_id: targetOrg, name:'Region', kind:'other', parent_org_id:1 }]
    m.organizations.mockResolvedValue(pages(rows))
    m.ready.mockResolvedValue({ ...ready, organization_move_enabled:true, organization_rename_enabled:true })
    const wrapper = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    await button(wrapper, '编辑节点').trigger('click'); await flushPromises()
    await wrapper.get('select[aria-label="上级组织"]').setValue(targetOrg)
    m.confirm.mockResolvedValueOnce(false)
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.moveOrg).not.toHaveBeenCalled()
    m.confirm.mockResolvedValueOnce(true)
    m.moveOrg.mockRejectedValueOnce(new ApiRequestError('snapshot at capacity', 409, 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED'))
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('基础资料超过快照容量上限，变更未写入。')
    expect(wrapper.get<HTMLSelectElement>('select[aria-label="上级组织"]').element.value).toBe(targetOrg)
    expect(wrapper.text()).not.toContain('已保存组织并重新读取实际资料')
    m.confirm.mockResolvedValueOnce(true)
    m.moveOrg.mockImplementationOnce(async () => {
      m.organizations.mockResolvedValue(pages(rows.map(org => org.org_id === highId ? { ...org, parent_org_id:targetOrg } : org)))
      return {...scope,org_id:highId,parent_id:targetOrg}
    })
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.moveOrg).toHaveBeenCalledTimes(2)
    expect(m.moveOrg.mock.calls[0]).toEqual(m.moveOrg.mock.calls[1])
    expect(m.moveOrg).toHaveBeenLastCalledWith(site, launch, highId, { expected:{name:'Demo Station',kind:'station',parent_id:1},target_id:targetOrg,expected_target:{name:'Region',kind:'other',parent_id:1} })
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('已保存组织并重新读取实际资料')
    wrapper.unmount()
  })

  it.each(['revoked', 'unavailable'])('does not move an organization when authorization becomes %s during confirmation', async state => {
    m.organizations.mockResolvedValue(pages([...orgRows, { org_id:targetOrg, name:'Region', kind:'other', parent_org_id:1 }]))
    m.ready.mockResolvedValue({ ...ready, organization_move_enabled:true, organization_rename_enabled:true })
    const wrapper = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    await button(wrapper, '编辑节点').trigger('click'); await flushPromises()
    await wrapper.get('select[aria-label="上级组织"]').setValue(targetOrg)
    let finish!:(value:boolean)=>void
    m.confirm.mockImplementationOnce(()=>new Promise<boolean>(resolve=>{finish=resolve}))
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.confirm).toHaveBeenCalledTimes(1)
    if (state === 'revoked') m.ready.mockResolvedValue({ ...ready, organization_rename_enabled:true })
    else m.ready.mockRejectedValue(new Error('ready unavailable'))
    finish(true); await flushPromises()
    expect(m.moveOrg).not.toHaveBeenCalled()
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(m.renameOrg).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('当前局点没有组织写入授权')
    expect(wrapper.text()).not.toContain('已保存组织并重新读取实际资料')
    wrapper.unmount()
  })

  it('ordinary rename rejects revoked capability and no optimistic overwrite', async () => {
    m.ready.mockResolvedValue({ ...ready, organization_rename_enabled: true })
    const wrapper = await open('?org_id=' + highId + '&org_site=' + site + '&org_launch=' + launch)
    await flushPromises()
    await button(wrapper, '编辑节点').trigger('click'); await flushPromises()
    await wrapper.get('input[aria-label="组织名称"]').setValue('Not authorized')
    m.ready.mockResolvedValue(ready)
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.renameOrg).not.toHaveBeenCalled()
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('当前局点没有组织写入授权')
    wrapper.unmount()
  })

  it('refuses organization editing when original source was independently changed or writer readiness revoked', async () => {
    const wrapper = await openOrganizationEdit()
    await wrapper.get('input[aria-label="组织名称"]').setValue('Renamed station')
    m.organizations.mockResolvedValueOnce(pages(editableRows.map(org => org.org_id === highId
      ? { ...org, name: 'Other process edit' } : org)))
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('组织资料已经变化')
    wrapper.unmount()
    const revoked = await openOrganizationEdit()
    await revoked.get('input[aria-label="组织名称"]').setValue('Renamed station')
    m.ready.mockResolvedValue({ ...ready, write_enabled: false })
    await button(revoked, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).not.toHaveBeenCalled()
    expect(revoked.text()).toContain('当前局点没有组织写入授权')
    revoked.unmount()
  })
  it('reports backend duplicate/cycle rejection without claiming success or retrying; null parent stays native null', async () => {
    const wrapper = await openOrganizationEdit()
    await wrapper.get('select[aria-label="上级组织"]').setValue('')
    await wrapper.get('input[aria-label="组织名称"]').setValue('Renamed station')
    m.updateOrg.mockRejectedValueOnce(new ApiRequestError('duplicate organization under the same parent', 400))
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).toHaveBeenCalledWith(site, highId, { name: 'Renamed station', parent_id: null,
      expected_name:'Demo Station', expected_kind:'station', expected_parent_id:1 })
    expect(m.updateOrg).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('目标上级下已存在同名同类别组织')
    expect(wrapper.text()).not.toContain('已保存组织并重新读取实际资料')
    expect(wrapper.find('input[aria-label="组织名称"]').exists()).toBe(true)
    m.updateOrg.mockRejectedValueOnce(new ApiRequestError('organization parent cycle',400))
    // A second, explicitly clicked attempt may be rejected by the backend; there is no automatic retry.
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('上级组织不能是自己或下级组织')
    wrapper.unmount()
  })
  it('does not accept a successful-looking receipt for a different organization or reopen after switching owner', async () => {
    const wrapper = await openOrganizationEdit()
    await wrapper.get('input[aria-label="组织名称"]').setValue('Renamed station')
    m.updateOrg.mockResolvedValueOnce({ ...scope, org_id: targetOrg })
    await button(wrapper, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('组织修改结果未确认')
    expect(wrapper.text()).not.toContain('已保存组织并重新读取实际资料')
    wrapper.unmount()
    m.updateOrg.mockClear()
    const switched = await openOrganizationEdit()
    await switched.get('input[aria-label="组织名称"]').setValue('Later rename')
    let resolve!: (value: unknown) => void
    m.updateOrg.mockImplementationOnce(() => new Promise(done => { resolve = done }))
    await button(switched, '保存').trigger('click'); await flushPromises()
    expect(m.updateOrg).toHaveBeenCalledTimes(1)
    onRuntime({state:'starting'})
    await flushPromises()
    resolve({ ...scope, org_id: highId }); await flushPromises()
    expect(switched.text()).not.toContain('已保存组织并重新读取实际资料')
    expect(switched.find('input[aria-label="组织名称"]').exists()).toBe(false)
    switched.unmount()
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
    expect(m.update).toHaveBeenCalledWith(site, row.device_id, { name: row.name, kind: row.kind, org_id: 1,
      expected_name:row.name, expected_kind:row.kind, expected_org_id:highId })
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

  it('writes selected engineering fields through the scoped integer batch route and keeps untouched fields', async () => {
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true })
    m.engineeringBatch.mockResolvedValue({ ...scope, items: [{ device_id: row.device_id, status: 'SAVED', engineering_attributes: { ...row.engineering_attributes, project_phase: 'phase_2', updated_at_ns: '9' } }] })
    const wrapper = await open(); await flushPromises()
    await wrapper.findAll('button').find(item => item.text() === '工程属性')!.trigger('click')
    const selectPage = wrapper.get('input[aria-label="选择本页设备"]')
    expect(selectPage.attributes('disabled')).toBeUndefined()
    await selectPage.setValue(true)
    expect(wrapper.text()).toContain('修改所选 1 台')
    await wrapper.findAll('label').find(item => item.text().includes('建设阶段'))!.find('button').trigger('click')
    await button(wrapper, '修改所选 1 台').trigger('click')
    expect(wrapper.text()).toContain('将所选 1 台设备的已选择字段分别写入 V2 Static')
    await button(wrapper, '确认写入').trigger('click'); await flushPromises()
    expect(m.engineeringBatch).toHaveBeenCalledTimes(1)
    expect(m.engineeringBatch.mock.calls[0]).toEqual([site, launch, [{
      device_id: row.device_id, expected_updated_at_ns: null, fields: { project_phase: 'phase_2' },
    }]])
    expect(wrapper.text()).toContain('已确认 1 台设备的工程属性，其中 1 台发生了修改')
    wrapper.unmount()
  })
  it('reports per-device engineering conflicts without claiming the failed item was saved', async () => {
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true })
    m.engineeringBatch.mockResolvedValue({ ...scope, items: [{ device_id: row.device_id, status: 'CONFLICT' }] })
    const wrapper = await open(); await flushPromises()
    await wrapper.findAll('button').find(item => item.text() === '工程属性')!.trigger('click')
    await wrapper.get('input[aria-label="选择本页设备"]').setValue(true)
    await wrapper.findAll('label').find(item => item.text().includes('建设阶段'))!.find('button').trigger('click')
    await button(wrapper, '修改所选 1 台').trigger('click')
    await button(wrapper, '确认写入').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('已写入 0 台')
    expect(wrapper.text()).toContain('Station Switch（版本冲突）')
    wrapper.unmount()
  })

  it('selects engineering updates across pages and sends each exact device revision once', async () => {
    const second = { ...row, device_id: '9007199254740995', name: 'Second Switch',
      engineering_attributes: { ...row.engineering_attributes, updated_at_ns: '9' } }
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true })
    m.list.mockImplementation(async (_site, _filters, options) => options.afterId === row.device_id
      ? pages([second]) : { ...pages([row]), next_cursor: row.device_id, has_more: true })
    m.engineeringBatch.mockResolvedValue({ ...scope, items: [
      { device_id: row.device_id, status: 'SAVED' }, { device_id: second.device_id, status: 'CONFLICT' },
    ] })
    const wrapper = await open(); await flushPromises()
    try {
      await button(wrapper, '工程属性').trigger('click')
      const engineering = wrapper.get('section[aria-label="工程属性"]')
      const pageButton = (label: string) => engineering.findAll('button').find(item => item.text() === label)!
      expect(pageButton('下一页')).toBeDefined()
      await engineering.get('input[aria-label="选择本页设备"]').setValue(true)
      await pageButton('下一页').trigger('click'); await flushPromises()
      expect(m.list.mock.lastCall?.[2].afterId).toBe(row.device_id)
      await engineering.get('input[aria-label="选择 Second Switch"]').setValue(true)
      await pageButton('上一页').trigger('click'); await flushPromises()
      expect((engineering.get('input[aria-label="选择 Station Switch"]').element as HTMLInputElement).checked).toBe(true)
      await engineering.findAll('label').find(item => item.text().includes('建设阶段'))!.find('button').trigger('click')
      await pageButton('修改所选 2 台').trigger('click')
      expect(m.engineeringBatch).not.toHaveBeenCalled()
      await button(wrapper, '确认写入').trigger('click'); await flushPromises()
      expect(m.engineeringBatch).toHaveBeenCalledExactlyOnceWith(site, launch, [
        { device_id: row.device_id, expected_updated_at_ns: null, fields: { project_phase: 'phase_2' } },
        { device_id: second.device_id, expected_updated_at_ns: '9', fields: { project_phase: 'phase_2' } },
      ])
      expect(engineering.text()).toContain('Second Switch（版本冲突）')
      expect(pageButton('修改所选 0 台').attributes('disabled')).toBeDefined()
    } finally {
      wrapper.unmount()
    }
  })

  it('blocks submitting after a page read fails and drops a stale selection when revisiting the page', async () => {
    const second = { ...row, device_id: '9007199254740995', name: 'Second Switch' }
    let failNext = true
    let revision: string | null = null
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true })
    m.list.mockImplementation(async (_site, _filters, options) => {
      if (options.afterId === row.device_id) {
        if (failNext) throw new Error('设备资料读取中断')
        return pages([second])
      }
      return { ...pages([{ ...row, engineering_attributes: { ...row.engineering_attributes, updated_at_ns: revision } }]),
        next_cursor: row.device_id, has_more: true }
    })
    const wrapper = await open(); await flushPromises()
    try {
      await button(wrapper, '工程属性').trigger('click')
      const engineering = wrapper.get('section[aria-label="工程属性"]')
      const pageButton = (label: string) => engineering.findAll('button').find(item => item.text() === label)!
      await engineering.get('input[aria-label="选择本页设备"]').setValue(true)
      await pageButton('下一页').trigger('click'); await flushPromises()
      expect(engineering.text()).toContain('设备资料读取中断')
      expect(engineering.text()).toContain('第 1 页')
      expect(pageButton('修改所选 1 台').attributes('disabled')).toBeDefined()
      await pageButton('重试读取').trigger('click'); await flushPromises()
      expect(m.list.mock.lastCall?.[2].afterId).toBe(row.device_id)
      expect(pageButton('修改所选 1 台').attributes('disabled')).toBeDefined()
      failNext = false
      await pageButton('重试读取').trigger('click'); await flushPromises()
      expect(m.list.mock.lastCall?.[2].afterId).toBe(row.device_id)
      expect(engineering.text()).toContain('第 2 页')
      expect(pageButton('修改所选 1 台').attributes('disabled')).toBeUndefined()
      revision = '12'
      m.list.mockRejectedValueOnce(new Error('设备资料读取中断'))
      await pageButton('上一页').trigger('click'); await flushPromises()
      expect(engineering.text()).toContain('第 2 页')
      expect(pageButton('修改所选 1 台').attributes('disabled')).toBeDefined()
      await pageButton('重试读取').trigger('click'); await flushPromises()
      expect(m.list.mock.lastCall?.[2].afterId).toBeUndefined()
      expect(engineering.text()).toContain('第 1 页')
      expect(engineering.text()).toContain('请核对后重新选择')
      expect(pageButton('修改所选 0 台').attributes('disabled')).toBeDefined()
      expect((engineering.get('input[aria-label="选择 Station Switch"]').element as HTMLInputElement).checked).toBe(false)
      expect(m.engineeringBatch).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('clears engineering selections when the organization filter changes', async () => {
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true })
    const wrapper = await open(); await flushPromises()
    try {
      await button(wrapper, '工程属性').trigger('click')
      await wrapper.get('input[aria-label="选择本页设备"]').setValue(true)
      expect(button(wrapper, '修改所选 1 台').attributes('disabled')).toBeUndefined()
      await wrapper.get('[data-testid="station"]').trigger('click'); await flushPromises()
      expect(m.list.mock.lastCall?.[1].organization).toBe(highId)
      await button(wrapper, '工程属性').trigger('click')
      expect(button(wrapper, '修改所选 0 台').attributes('disabled')).toBeDefined()
      expect(m.engineeringBatch).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('reloads the current page after an unconfirmed engineering write and requires a new selection', async () => {
    m.ready.mockResolvedValue({ ...ready, metadata_edit_enabled: true })
    m.engineeringBatch.mockRejectedValueOnce(new Error('工程属性写入回执连接中断'))
    const wrapper = await open(); await flushPromises()
    try {
      await button(wrapper, '工程属性').trigger('click')
      const engineering = wrapper.get('section[aria-label="工程属性"]')
      await engineering.get('input[aria-label="选择本页设备"]').setValue(true)
      await engineering.findAll('label').find(item => item.text().includes('建设阶段'))!.find('button').trigger('click')
      await button(wrapper, '修改所选 1 台').trigger('click')
      const previousReadCount = m.list.mock.calls.length
      await button(wrapper, '确认写入').trigger('click'); await flushPromises()
      expect(m.list).toHaveBeenCalledTimes(previousReadCount + 1)
      expect(m.engineeringBatch).toHaveBeenCalledTimes(1)
      expect(engineering.text()).toContain('写入结果未确认，请刷新核对后再操作')
      expect(button(wrapper, '修改所选 0 台').attributes('disabled')).toBeDefined()
      expect(wrapper.findAll('button').some(item => item.text() === '确认写入')).toBe(false)
    } finally {
      wrapper.unmount()
    }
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
