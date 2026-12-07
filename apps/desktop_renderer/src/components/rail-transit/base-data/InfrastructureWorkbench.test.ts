// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DeviceDetailPanel from '../../device-detail/DeviceDetailPanel.vue'
import InfrastructureWorkbench from './InfrastructureWorkbench.vue'
import workbenchSource from './InfrastructureWorkbench.vue?raw'
import type { Infrastructure } from '../../../api/railInfrastructure'
import { setRendererFeaturesForTest } from '../../../features'

const api = vi.hoisted(() => ({ getInfrastructure: vi.fn(), getInfrastructureSwitchAps: vi.fn(), getStationWorkspace: vi.fn(), changeApAssignments: vi.fn() }))
vi.mock('../../../api/railInfrastructure', () => api)
vi.mock('../../../api/railRelationships', () => ({ relationshipHistory: vi.fn(async () => ({ items: [] })) }))
vi.mock('vue-router', () => ({
  useRouter: () => ({
    currentRoute: { value: { query: {} } },
    resolve: (route: { name: string }) => ({ fullPath: route.name === 'rail-transit-base-data' ? '/rail-transit/base-data' : '/devices/archive' }),
  }),
}))
vi.mock('../../../api/deviceManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../../api/deviceManagement')>(),
  getDeviceOverview: vi.fn(async () => ({ model: '', engineering_context: {} })),
}))

const snapshot: Infrastructure = {
  site_id: 'demo', site_name: '试验局点', line_name: '试验线', schema_available: true, device_count: 2,
  unassociated_device_count: 1, unresolved_binding_count: 1, unassociated_devices: [],
  nodes: [{
    uid: 'station-1', kind: 'station', code: '0101', name: '大道站', source: 'engineering', station: null,
    aliases: [{ name: '旧东站', name_type: 'historical', source: 'fixture', valid_from: null, valid_to: null }],
    projects: [{ project_id: 'p1', name: '初建', stage: '一期' }, { project_id: 'p2', name: '扩建', stage: '二期' }],
    sections: [], ac_service_stations: [],
    devices: [{ device_uuid: 'sw-1', name: '交换机 A', device_type: 'switch', device_role: 'switch', role: '车站交换机', source: 'engineering', section_uid: null,
      engineering_properties: [{ project_id: 'p1', project_name: '初建', construction_stage: 'phase_1', debugging_status: 'included' }] }],
  }],
}

describe('Infrastructure workbench', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    setRendererFeaturesForTest({ 'module.trackside_ap': {visible:true,enabled:true}, 'module.devices': {visible:true,enabled:true} })
    api.getInfrastructure.mockResolvedValue(snapshot)
    api.getInfrastructureSwitchAps.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 50 })
    api.getStationWorkspace.mockResolvedValue({
      revision:'1',station_uid:'station-1',station_name:'大道站',station_code:'0101',line_name:'试验线',construction_stage:'phase_1',work_scope_status:'included',platform_layout:'island',direction_rule:'小里程 → 大里程 = 上行；大里程 → 小里程 = 下行',direction_configured:true,writable:true,
      switches:[{device_uuid:'sw-1',name:'交换机 A',ap_count:0}],aps:[],sections:[],area_groups:[],
    })
  })

  it('searches historical names and opens the station-specific workbench without a fixed context column', async () => {
    const wrapper = mount(InfrastructureWorkbench, {
      props: { siteId: 'demo' },
      global: { stubs: { DeviceDetailPanel: true, RelationshipEditor: true, ElAlert: true, ElButton: true }, directives: { loading: () => {} } },
    })
    await flushPromises()
    const intervals = wrapper.findAll('details').find(group => group.get('summary').text().startsWith('站间区间'))!
    expect(intervals.attributes('open')).toBeUndefined()
    await intervals.get('summary').trigger('click')
    expect(intervals.attributes('open')).toBeDefined()
    expect(wrapper.text()).not.toContain('车辆段与停车场')
    expect(wrapper.text()).toContain('车辆段')
    expect(wrapper.text()).toContain('停车场')
    expect(wrapper.text()).toContain('暂无已配置工程对象')
    await wrapper.get('input[type=search]').setValue('旧东站')
    await wrapper.get('.organization .tree-node').trigger('click')
    await flushPromises()
    expect(api.getStationWorkspace).toHaveBeenCalledWith('demo', 'station-1', expect.any(AbortSignal), true)
    expect(wrapper.text()).toContain('大道站')
    expect(wrapper.text()).not.toContain('方向规则')
    expect(intervals.attributes('open')).toBeDefined()
    await intervals.get('summary').trigger('click')
    expect(intervals.attributes('open')).toBeUndefined()
    expect(wrapper.find('.context-panel').exists()).toBe(false)
    expect(wrapper.get('.workbench-columns').classes()).toContain('context-closed')
    wrapper.unmount()
  })

  it('collapses the navigation and reopens it without losing the station or search', async () => {
    const wrapper = mount(InfrastructureWorkbench, {
      props: { siteId: 'demo' },
      global: { stubs: { DeviceDetailPanel: true, RelationshipEditor: true, ElAlert: true, ElButton: true }, directives: { loading: () => {} } },
    })
    await flushPromises()
    const search = wrapper.get<HTMLInputElement>('input[type=search]')
    await search.setValue('旧东站')
    await wrapper.get('.organization .tree-node').trigger('click')
    await flushPromises()
    const toggle = wrapper.get('.navigation-toggle')
    expect(toggle.attributes('aria-label')).toBe('收起组织结构导航')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(toggle.attributes('aria-label')).toBe('展开组织结构导航')
    expect(wrapper.get('.workbench-columns').classes()).toContain('navigation-collapsed')
    expect(wrapper.get<HTMLElement>('.navigation-tree').element.style.display).toBe('none')
    expect(wrapper.get('.station-workbench h2').text()).toBe('大道站')

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.get<HTMLElement>('.navigation-tree').element.style.display).not.toBe('none')
    expect(search.element.value).toBe('旧东站')
    expect(wrapper.get('.organization .tree-node').attributes('aria-pressed')).toBe('true')
    sessionStorage.removeItem('nc:organization:demo')
    wrapper.unmount()
  })

  it('keeps an unidentified or unassigned AP explicit instead of guessing an engineering assignment', async () => {
    api.getStationWorkspace.mockResolvedValue({
      revision:'1',station_uid:'station-1',station_name:'大道站',station_code:'0101',line_name:'试验线',construction_stage:'phase_1',work_scope_status:null,platform_layout:'unknown',direction_rule:'规则',direction_configured:false,writable:true,
      switches:[{device_uuid:'sw-1',name:'交换机 A',ap_count:1}],sections:[],area_groups:[],
      aps:[{row_id:'row',ap_identity_entity_id:'ap-id',ap_uuid:'ap',ap_name:'AP-01',ap_mac:'0000-0000-0001',serial_number:'',model:'',switch_device_uuid:'sw-1',switch_name:'交换机 A',interface_name:'GE1/0/10',link_status:'unknown',recognition_status:'identified',physical_station_uid:'station-1',physical_station_id:'base-1',physical_station_name:'大道站',physical_station_source:'switch_lldp_exact',station_affiliation_status:'confirmed',station_affiliation_reason:'',assignment:null}],
    })
    const wrapper = mount(InfrastructureWorkbench, {props:{siteId:'demo'},global:{stubs:{DeviceDetailPanel:true,RelationshipEditor:true,ElAlert:true,ElButton:true},directives:{loading:()=>{}}}})
    await flushPromises()
    await wrapper.get('.organization .tree-node').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AP-01')
    expect(wrapper.text()).toContain('大道站')
    expect(wrapper.text()).toContain('区间待配置')
    expect(wrapper.text()).toContain('未上图 AP')
    await wrapper.get('[aria-label="车站资源视图"]').findAll('button').find(button => button.text().includes('设备视图'))!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('GE1/0/10')
    wrapper.unmount()
  })

  it('renders a dedicated node workbench and keeps base data as an independent route', async () => {
    const wrapper = mount(InfrastructureWorkbench, {
      props: { siteId: 'demo', initialNodeUid: 'station-1' },
      global: {
        stubs: { DeviceDetailPanel: true, RelationshipEditor: true, ElAlert: true, ElButton: true },
        directives: { loading: () => {} },
      },
    })
    await flushPromises()
    const tabs = wrapper.get('[aria-label="车站资源视图"]')
    expect(tabs.text()).toContain('综合视图')
    expect(tabs.text()).toContain('设备视图')
    expect(tabs.text()).toContain('区间视图')
    expect(wrapper.find('[data-testid="embedded-base-data"]').exists()).toBe(false)
    expect(wrapper.find('.station-dual-track-ap-layout').exists()).toBe(true)
    await tabs.findAll('button').find(button => button.text().includes('设备视图'))!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.device-view').exists()).toBe(true)
    expect(workbenchSource).toContain('<InfrastructureStationWorkbench')
    expect(workbenchSource).not.toContain('RailTransitBaseDataView')
    expect(workbenchSource).toContain("name: 'rail-transit-base-data'")
    wrapper.unmount()
  })

  it('keeps train and MR engineering relationships inside the organization workbench', () => {
    expect(workbenchSource).not.toContain("openBaseData('trains')")
    expect(workbenchSource).not.toContain('列车与车载 MR</el-button>')
    expect(workbenchSource).toContain("node.kind === 'train' && field.label.startsWith('MR-')")
    expect(workbenchSource).toContain('<RelationshipEditor')
    expect(workbenchSource).toContain(":entity-kind=\"node.kind\"")
  })

  it('keeps node governance without duplicating the global trackside AP resource page', () => {
    expect(workbenchSource).not.toContain('轨旁 AP 资源')
    expect(workbenchSource).not.toContain('<InfrastructureApResourceView')
    expect(workbenchSource).toContain('<InfrastructureControlCenterWorkbench')
    expect(workbenchSource).toContain('<InfrastructureLineOverview')
    expect(workbenchSource).toContain('<NcContextMenu')
    expect(workbenchSource).toContain("runNodeAction('add-child')")
    expect(workbenchSource).toContain("runNodeAction('merge')")
    expect(workbenchSource).toContain("runNodeAction('delete')")
    expect(workbenchSource).toContain('preflightOrganizationNode')
    expect(workbenchSource).toContain('device_station_field')
    expect(workbenchSource).toContain('openDependencyArchive(item)')
    expect(workbenchSource).toContain('reassignOrganizationDevices')
    expect(workbenchSource).toContain('物理删除节点')
  })
})
