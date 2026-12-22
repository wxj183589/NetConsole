// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DeviceManagementInventory from './DeviceManagementInventory.vue'
import { organizationTree } from './useDeviceInventory'

const m = vi.hoisted(() => ({ list: vi.fn(), detail: vi.fn(), organizations: vi.fn() }))
vi.mock('../../api/v2DeviceInventory', () => ({ listIntegerInventory: m.list, getIntegerInventoryDetail: m.detail }))
vi.mock('../../api/v2IntegerCatalog', () => ({ listIntegerCatalogOrganizations: m.organizations }))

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

function open() {
  return mount(DeviceManagementInventory, { props: params, global: {
    directives: { loading: () => undefined },
    stubs: {
      DeviceGroupPanel: { props: ['organizationTree'], emits: ['select'], template: '<aside><button data-testid="station" @click="$emit(\'select\',[\'2\'])">{{ organizationTree[0]?.children[0]?.label }}</button><slot/></aside>' },
      DevicePaneDivider: true,
      ContextPanel: { template: '<section><slot/></section>' },
      NcDataTable: { props: ['data', 'columns'], template: '<div><div v-for="row in data" :key="row.device_id"><span>{{row.name}}</span><span>{{row.primary_address}}</span><span>{{row.backup_address}}</span><slot name="cell-actions" :row="row"/></div></div>' },
      'el-button': { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>' },
      'el-input': { props: ['modelValue'], emits: ['update:modelValue'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>' },
      'el-select': true, 'el-option': true, 'el-dropdown': true, 'el-dropdown-menu': true, 'el-dropdown-item': true,
      'el-empty': true, 'el-alert': true, 'el-skeleton': true,
    },
  } })
}
function clickText(wrapper: ReturnType<typeof open>, text: string) {
  const button = wrapper.findAll('button').find(item => item.text() === text)
  if (!button) throw new Error('button not found: ' + text)
  return button.trigger('click')
}

describe('mature persistent inventory', () => {
  beforeEach(() => {
    m.list.mockReset().mockResolvedValue(page())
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

  it('keeps precise organization IDs and refuses missing or cyclic parents', () => {
    const large = { org_id: highId, parent_org_id: null, name: 'Large', kind: 'line' }
    expect(organizationTree([large])[0].id).toBe(highId)
    expect(() => organizationTree([{ ...large, parent_org_id: 2 }])).toThrow()
    expect(() => organizationTree([{ ...large, parent_org_id: highId }])).toThrow()
  })
})
