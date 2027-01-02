// @vitest-environment happy-dom
/// <reference types="node" />

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { getDevice, listDevices } from '../../api/deviceManagement'
import { setActiveSiteContext } from '../../stores/siteContext'
import { notifyDeviceInventoryChanged } from '../../workspace/device-inventory-events'
import { notifySiteContextChanged } from '../../workspace/site-switch'
import type { DeviceListItem, DevicePage } from '../../types/deviceManagement'
import source from './DeviceArchiveListView.vue?raw'
import { readFileSync } from 'node:fs'
const sharedArchiveStyle = readFileSync('src/views/devices/deviceArchiveWorkspace.css', 'utf8')
import DeviceArchiveListView from './DeviceArchiveListView.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))
const openDeviceConsoleTab = vi.hoisted(() => vi.fn())
vi.mock('../../composables/useDeviceConsoleTab', () => ({ useDeviceConsoleTab: () => ({ openDeviceConsoleTab }) }))
vi.mock('../../api/deviceManagement', () => ({
  getDevice: vi.fn(),
  getDeviceEditProfile: vi.fn(),
  getDeviceOverview: vi.fn(),
  getDeviceMaintenanceOptions: vi.fn(),
  previewDeviceMaintenance: vi.fn(),
  executeDeviceMaintenance: vi.fn(),
  retryDeviceMaintenance: vi.fn(),
  patchDeviceMaintenance: vi.fn(),
  listDevices: vi.fn(),
  listDeviceGroups: vi.fn(async () => [{ id: 7, name: '分组 A', device_count: 31 }]),
  getDeviceGroupTotals: vi.fn(async () => ({ total: 31, ungrouped: 0 })),
}))

const row = {
  device_uuid: 'device-1', name: '轨旁交换机 01', primary_address: '10.0.0.1', backup_address: '10.0.0.2',
  device_vendor: 'H3C', vendor_label: '新华三 H3C', device_category: 'SWITCH', device_category_label: '交换设备',
  device_subcategory: 'TRACKSIDE_SWITCH', device_subcategory_label: '轨旁交换机', device_model: 'S5130', model: 'S5130',
  station: '杭州地铁9号线', project_phase: 'phase_1', work_scope_status: 'included', connection_status: 'REACHABLE',
  metadata_updated_at: '2026-12-04T08:00:00Z', last_collected_at: '2026-12-04T08:30:00Z', last_collect_status: 'SUCCESS',
} as DeviceListItem

const page: DevicePage = {
  items: [row], groups: [{ id: 7, name: '分组 A' }], categories: [],
  classification_catalog: { version: '', vendors: [] }, site_name: 'archive-a',
  total: 31, page: 1, page_size: 50, total_pages: 1,
}

const render = () => mount(DeviceArchiveListView, {
  global: {
    directives: { loading: () => undefined },
    stubs: {
      ElButton: { template: '<button v-bind="$attrs"><slot /></button>' },
      ElIcon: true,
      ElInput: true,
      ElSelect: true,
      ElOption: true,
      ElAlert: true,
      ElSkeleton: true,
      ElTag: { template: '<span><slot /></span>' },
      ElPagination: { template: '<button data-page @click="$emit(\'current-change\', 2)">2</button>' },
      NcMultiValueFilter: true,
      NcDataTable: {
        props: ['data'],
        emits: ['selection-change'],
        template: '<div data-table>{{ data.map(row => row.name).join("|") }}<button v-if="data[0]" data-select @click="$emit(\'selection-change\', [data[0]])">选择</button><slot v-if="data[0]" name="cell-actions" :row="data[0]" /></div>',
      },
      ContextPanel: {
        props: ['mode'],
        emits: ['update:mode'],
        template: '<aside><button data-close @click="$emit(\'update:mode\', \'closed\')">关闭</button><slot /></aside>',
      },
    },
  },
})

describe('device archive workbench', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(listDevices).mockResolvedValue(page)
    vi.mocked(getDevice).mockResolvedValue({
      device: { ...row, mac_address: '00:11:22:33:44:55', remark: '核心设备' },
      fact: { serial_number: 'SN-001', mac_address: '00:11:22:33:44:55', model: 'S5130', software_version: 'R6635' },
    } as Awaited<ReturnType<typeof getDevice>>)
  })

  it('uses the same responsive workbench while keeping complete profile fields and advanced filters', () => {
    expect(sharedArchiveStyle).toContain('max-width: 2240px')
    expect(source).toContain('<DeviceGroupPanel')
    expect(source).toContain('<NcDataTable')
    expect(source).toContain('<ContextPanel')
    expect(source).not.toContain('v-model="query.projectPhaseValues"')
    expect(source).toContain('v-model="query.workScopeValues"')
    expect(source).toContain('table-id="device-archive-list-v2"')
    expect(source).not.toContain("key: 'engineering_affiliation', label: '工程关联'")
    expect(source).toContain("key: 'backup_address', label: '备用地址'")
    expect(source).toContain("key: 'mac_address', label: 'MAC 地址'")
    expect(source).toContain("key: 'serial_number', label: '序列号'")
    expect(source).toContain("key: 'login_protocol', label: '登录协议'")
    expect(source).toContain("key: 'site_name', label: '所属局点'")
    expect(source).toContain("key: 'collection_support', label: '采集适配'")
    expect(source).toContain('placeholder="全部参与范围"')
    expect(source).toContain('<dt>采集状态</dt><dd>{{ formatValue(archiveDetail.device.last_collect_status) }}</dd>')
    expect(source).not.toContain('<dt>工作状态</dt><dd>{{ formatValue(archiveDetail.device.last_collect_status) }}</dd>')
    expect(source).toContain("key: 'remark', label: '备注'")
    expect(source).toContain('archiveDetail.fact?.serial_number')
    expect(source).toContain('archiveDetail.device.remark')
    expect(source).toContain('openDeviceConsoleTab({')
    expect(source).toContain("fixed: 'right'")
    expect(source).toContain("key: 'selection'")
    expect(source).toContain('archive-batch-bar')
    expect(source).toContain('批量设置')
    expect(sharedArchiveStyle).toContain(".archive-detail-drawer { display: contents; }")
    expect(source).toContain('编辑基本资料')
    expect(source).toContain('编辑工程属性')
    expect(source).not.toContain('编辑关联关系')
  })

  it('keeps selected device UUIDs while the current page is reloaded', async () => {
    setActiveSiteContext({ site_id: 'archive-selection' })
    const wrapper = render()
    await flushPromises()
    await wrapper.get('[data-select]').trigger('click')
    expect(wrapper.text()).toContain('已选 1 台')

    vi.mocked(listDevices).mockResolvedValueOnce({ ...page, page: 2 })
    await wrapper.get('[data-page]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已选 1 台')

    await wrapper.get('.archive-batch-bar button:last-of-type').trigger('click')
    expect(wrapper.find('.archive-batch-bar').exists()).toBe(false)
    wrapper.unmount()
  })

  it('loads detail on demand without requesting the device list again when the drawer opens or closes', async () => {
    setActiveSiteContext({ site_id: 'archive-detail' })
    const wrapper = render()
    await flushPromises()
    const listCalls = vi.mocked(listDevices).mock.calls.length

    await wrapper.get('[data-table] button:not([data-select])').trigger('click')
    await flushPromises()
    expect(getDevice).toHaveBeenCalledWith('device-1')
    expect(wrapper.text()).toContain('SN-001')
    const detailCalls = vi.mocked(getDevice).mock.calls.length
    await wrapper.get('[data-table] button:not([data-select])').trigger('click')
    await flushPromises()
    expect(getDevice).toHaveBeenCalledTimes(detailCalls)
    expect(listDevices).toHaveBeenCalledTimes(listCalls)

    await wrapper.get('[data-close]').trigger('click')
    await flushPromises()
    expect(listDevices).toHaveBeenCalledTimes(listCalls)
    wrapper.unmount()
  })

  it('restores group and page state for one site, then resets them when the site changes', async () => {
    setActiveSiteContext({ site_id: 'archive-a' })
    const first = render()
    await flushPromises()
    await first.findAll('.device-groups > button').find(button => button.text().includes('分组 A'))!.trigger('click')
    await flushPromises()
    vi.mocked(listDevices).mockResolvedValueOnce({ ...page, page: 2 })
    await first.get('[data-page]').trigger('click')
    await flushPromises()
    first.unmount()

    let finishRestored!: (value: DevicePage) => void
    vi.mocked(listDevices).mockImplementationOnce(() => new Promise(resolve => { finishRestored = resolve }))
    const returned = render()
    await flushPromises()
    expect(listDevices).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: ['7'], page: 2 }), expect.any(AbortSignal))
    const previous = vi.mocked(listDevices).mock.calls.at(-1)?.[1]
    notifySiteContextChanged({ site_id: 'archive-b' })
    expect(previous?.aborted).toBe(true)
    finishRestored({ ...page, page: 2 })
    await flushPromises()
    expect(listDevices).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: [], page: 1 }), expect.any(AbortSignal))
    returned.unmount()
  })

  it('aborts the stale archive request and ignores its late response after a deletion broadcast', async () => {
    setActiveSiteContext({ site_id: 'archive-delete' })
    let finishStale!: (value: DevicePage) => void
    let staleSignal: AbortSignal | undefined
    vi.mocked(listDevices).mockImplementationOnce((_params, signal) => {
      staleSignal = signal
      return new Promise(resolve => { finishStale = resolve })
    })
    const freshRow = { ...row, device_uuid: 'device-2', name: '轨旁交换机 02', primary_address: '10.0.0.2' }
    vi.mocked(listDevices).mockResolvedValueOnce({ ...page, items: [freshRow], total: 1 })

    const wrapper = render()
    await flushPromises()
    expect(staleSignal?.aborted).toBe(false)

    notifyDeviceInventoryChanged({ siteId: 'archive-delete', deletedDeviceUuids: ['device-1'] })
    expect(staleSignal?.aborted).toBe(true)
    await flushPromises()
    expect(wrapper.get('[data-table]').text()).toContain('轨旁交换机 02')

    finishStale(page)
    await flushPromises()
    expect(wrapper.get('[data-table]').text()).toContain('轨旁交换机 02')
    expect(wrapper.get('[data-table]').text()).not.toContain('轨旁交换机 01')
    wrapper.unmount()
  })

  it('closes an open archive detail when that device is deleted in another window', async () => {
    setActiveSiteContext({ site_id: 'archive-delete-detail' })
    const wrapper = render()
    await flushPromises()
    await wrapper.get('[data-table] button:not([data-select])').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-close]').exists()).toBe(true)

    notifyDeviceInventoryChanged({ siteId: 'archive-delete-detail', deletedDeviceUuids: ['device-1'] })
    await flushPromises()
    expect(wrapper.find('[data-close]').exists()).toBe(false)
    wrapper.unmount()
  })
})
