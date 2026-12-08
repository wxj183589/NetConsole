// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { InfrastructureNode, StationWorkspace } from '../../../api/railInfrastructure'
import { setRendererFeaturesForTest, resetRendererFeaturesForTest } from '../../../features'
import InfrastructureStationWorkbench from './InfrastructureStationWorkbench.vue'

const api = vi.hoisted(() => ({
  getStationWorkspace: vi.fn(),
  changeApAssignments: vi.fn(),
}))
const designApi = vi.hoisted(() => ({ getDesignAssociation: vi.fn(), publishedDesignPoints: vi.fn(), changeDesignAssociationBatch: vi.fn() }))
vi.mock('../../../api/railApDesignAssociation', () => designApi)
const relationshipHistory = vi.hoisted(() => vi.fn())
const messageBoxConfirm = vi.hoisted(() => vi.fn(async () => 'confirm'))

vi.mock('../../../api/railInfrastructure', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../../api/railInfrastructure')>(),
  getStationWorkspace: api.getStationWorkspace,
  changeApAssignments: api.changeApAssignments,
}))
vi.mock('../../../api/railRelationships', () => ({ relationshipHistory }))
vi.mock('element-plus', async (importOriginal) => ({
  ...await importOriginal<typeof import('element-plus')>(),
  ElMessage: { warning: vi.fn(), success: vi.fn(), error: vi.fn() },
  ElMessageBox: { confirm: messageBoxConfirm },
}))

const floatingWindowStub = { props: ['modelValue', 'title'], template: '<section v-if="modelValue" role="dialog" :aria-label="title"><slot /></section>' }

const station: InfrastructureNode = {
  uid: 'station-a', kind: 'station', code: '0101', name: '车站A', source: 'engineering',
  station: null, aliases: [], projects: [], sections: [], ac_service_stations: [], devices: [],
}

const workspace: StationWorkspace = {
  revision: '7', station_uid: 'station-a', station_name: '车站A', station_code: '0101',
  line_name: '测试线', construction_stage: 'phase_2', work_scope_status: 'included',
  platform_layout: 'island', direction_rule: '小里程 → 大里程 = 上行；大里程 → 小里程 = 下行',
  direction_configured: true, writable: true,
  switches: [{ device_uuid: 'switch-a', name: 'SW-01', ap_count: 1 }],
  sections: [{
    id: 'section-up', name: 'A-B 上行区间', section_code: 'A-B-UP', section_kind: 'between_stations',
    path_code: 'mainline', direction_role: 'increasing', line_direction: 'up',
    start_node_type: 'station', start_node_uid: 'station-a', start_station: '车站A',
    end_node_type: 'station', end_node_uid: 'station-b', end_station: '车站B', line_side: '',
    auto_generated: false, generation_key: '', manual_override_fields: [],
    section_mileage_start_m: 1000, section_mileage_end_m: 2000,
    section_mileage_open_end: false, section_mileage_source: 'manual', enabled: true,
    source_kind: 'manual', ap_count: 1, mileage_min: 1000, mileage_max: 2000, remark: '',
  }],
  area_groups: [
    { key: 'up', label: '上行区间', area_type: 'section', direction: 'up', section_uids: ['section-up'], ap_count: 1 },
  ],
  aps: [{
    row_id: 'row-1', ap_identity_entity_id: 'identity-1', ap_uuid: 'ap-1', ap_name: 'FIT-AP-01',
    ap_mac: '0000-0000-0001', serial_number: 'SN-01', model: 'WA', switch_device_uuid: 'switch-a',
    switch_name: 'SW-01', interface_name: 'GE1/0/2', link_status: 'UP', recognition_status: 'identified',
    physical_station_uid: 'station-a', physical_station_id: 'base-a', physical_station_name: '车站A',
    physical_station_source: 'switch_lldp_exact', station_affiliation_status: 'confirmed', station_affiliation_reason: '',
    assignment: {
      ap_identity_entity_id: 'identity-1', station_uid: 'station-a', station_name: '车站A',
      direction: 'up', section_uid: 'section-up', section_name: 'A-B 上行区间',
      area_type: 'section', updated_at: '2026-12-05T00:00:00Z',
    },
  }],
}

function button(label: string): HTMLButtonElement {
  const target = [...document.body.querySelectorAll('button')]
    .find(item => item.textContent?.replace(/\s+/g, '').includes(label.replace(/\s+/g, '')))
  if (!target) throw new Error(`button not found: ${label}`)
  return target
}

describe('Infrastructure station workbench', () => {
  it('groups both directions by interval UID and filters backend review reasons', async () => {
    setRendererFeaturesForTest({ 'module.rail_ap_design': { visible: true, enabled: true } })
    const up = { ...workspace.sections[0], interval_uid: 'interval-ab' }
    const down = { ...up, id: 'section-down', line_direction: 'down' }
    const ap = workspace.aps[0]
    api.getStationWorkspace.mockResolvedValue({
      ...workspace, sections: [up, down], aps: [
        ap,
        { ...ap, row_id: 'down', ap_identity_entity_id: 'down', ap_uuid: 'down', ap_name: 'Down AP',
          assignment: { ...ap.assignment, section_uid: down.id } },
        { ...ap, row_id: 'ambiguous', ap_identity_entity_id: 'ambiguous', ap_uuid: 'ambiguous',
          ap_name: 'Ambiguous AP', assignment: null },
        { ...ap, row_id: 'missing', ap_identity_entity_id: 'missing', ap_uuid: 'missing',
          ap_name: 'Missing AP', assignment: null },
      ],
    })
    designApi.publishedDesignPoints.mockResolvedValue([
      { point: { id: 'ambiguous-point', code: 'A1' }, association: { ap_uuid: 'ambiguous' },
        formal_interval_status: 'AMBIGUOUS' },
      { point: { id: 'missing-point', code: 'A2' }, association: { ap_uuid: 'missing' },
        formal_interval_status: 'MISSING_SOURCE' },
    ])
    const wrapper = mount(InfrastructureStationWorkbench, {
      attachTo: document.body, props: { siteId: 'demo', node: station },
      global: { directives: { loading: () => {} }, stubs: { NcFloatingWindow: floatingWindowStub } },
    })
    await flushPromises()
    button('设备视图').click()
    await flushPromises()
    const filter = wrapper.findAllComponents({ name: 'ElSelect' })
      .find(select => select.props('placeholder') === '全部正式区间')!
    const intervals = filter.findAllComponents({ name: 'ElOption' })
      .filter(option => option.props('value') === 'interval-ab')
    expect(intervals).toHaveLength(1)
    expect(intervals[0].props('label')).toBe(up.name)
    filter.vm.$emit('update:modelValue', 'interval-ab')
    await flushPromises()
    expect(wrapper.findAll('.ap-row').map(row => row.text().includes('AP'))).toEqual([true, true])
    expect(wrapper.text()).toContain('Down AP')
    filter.vm.$emit('update:modelValue', 'status:review')
    await flushPromises()
    expect(wrapper.findAll('.ap-row')).toHaveLength(2)
    expect(wrapper.text()).toContain('区间歧义')
    expect(wrapper.text()).toContain('工程资料缺失')
    wrapper.unmount()
  })

  beforeEach(() => {
    api.getStationWorkspace.mockResolvedValue(structuredClone(workspace))
    api.changeApAssignments.mockResolvedValue({ revision: '8', changes: [{ before: workspace.aps[0].assignment, after: workspace.aps[0].assignment }], failures: [] })
    relationshipHistory.mockResolvedValue({ items: [{
      event_id: 'event-1', relationship_type: 'ap_engineering_assignment', action: 'update',
      reason: 'AP 工程归属变更', changed_at: '2026-12-05T00:00:00Z',
    }] })
  })

  afterEach(() => {
    resetRendererFeaturesForTest()
    document.body.innerHTML = ''
    vi.clearAllMocks()
  })

  it('keeps search in the overview and device views without filtering the interval view', async () => {
    const wrapper = mount(InfrastructureStationWorkbench, {
      attachTo: document.body,
      props: { siteId: 'demo', node: station },
      global: { directives: { loading: () => {} }, stubs: { NcFloatingWindow: floatingWindowStub } },
    })
    await flushPromises()
    expect(wrapper.find('.resource-toolbar').exists()).toBe(false)
    expect(wrapper.get('.section-view').text()).toContain('FIT-AP-01')

    button('设备视图').click()
    await flushPromises()
    const search = 'input[placeholder^="搜索 AP 名称"]'
    await wrapper.get(search).setValue('不存在的设备')
    expect(wrapper.find('.ap-row').exists()).toBe(false)

    button('综合视图').click()
    await flushPromises()
    expect(wrapper.get<HTMLInputElement>(search).element.value).toBe('不存在的设备')
    expect(wrapper.get('.station-pending').text()).not.toContain('FIT-AP-01')

    button('区间视图').click()
    await flushPromises()
    expect(wrapper.find('.resource-toolbar').exists()).toBe(false)
    expect(wrapper.get('.section-view').text()).toContain('FIT-AP-01')
    wrapper.unmount()
  })

  it('opens and closes the floating AP details and loads assignment history on demand', async () => {
    const wrapper = mount(InfrastructureStationWorkbench, {
      attachTo: document.body,
      props: { siteId: 'demo', node: station },
      global: { directives: { loading: () => {} }, stubs: { NcFloatingWindow: floatingWindowStub } },
    })
    await flushPromises()
    expect(wrapper.find('.station-dual-track-ap-layout').exists()).toBe(true)
    button('设备视图').click()
    await flushPromises()
    await wrapper.get('.ap-row').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role=dialog][aria-label="AP 详情"]').text()).toContain('FIT-AP-01')
    expect(wrapper.findAll('.el-overlay').some(overlay => overlay.isVisible())).toBe(false)
    expect(document.body.textContent).toContain('GE1/0/2')

    button('变更历史').click()
    await flushPromises()
    expect(relationshipHistory).toHaveBeenCalledWith('demo', 'identity-1')
    expect(document.body.textContent).toContain('AP 工程归属变更')

    button('关闭').click()
    await flushPromises()
    expect(wrapper.find('[role=dialog][aria-label="AP 详情"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows historical design names, current AP metadata and readable missing-object states', async () => {
    setRendererFeaturesForTest({ 'module.rail_ap_design': { visible: true, enabled: true } })
    const older = { id: 'link-old', ap_uuid: 'ap-1', point_id: 'old-point-id', version_id: 'old-version', status: 'active' }
    const newer = { id: 'link-new', ap_uuid: 'ap-1', point_id: 'new-point-id', version_id: 'new-version', status: 'active' }
    const snapshot = { code: 'YAP25-01', direction: 'up', side: 'right', mileage_m: 50810, formal_interval_name: 'A—B 区间' }
    designApi.publishedDesignPoints.mockResolvedValue([{ version_id: 'current-version', point: { id: 'old-point-id', code: '现在的点位名' } }])
    const created_at = '2026-12-07 03:16'
    designApi.getDesignAssociation.mockResolvedValue({
      current: null,
      history: [
        { action: 'link', before: null, after: older, created_at, design_snapshot: snapshot },
        { action: 'replace', before: { ...older, ap_uuid: 'missing-ap-id' }, after: newer, created_at,
          before_design_snapshot: snapshot, design_snapshot: { code: 'YAP25-02', direction: 'down' } },
        { action: 'unlink', before: newer, after: null, created_at, before_design_snapshot: { code: 'YAP25-02' } },
        { action: 'close', before: { ...older, point_id: 'archived-point-id' }, after: null, created_at },
      ],
    })
    const wrapper = mount(InfrastructureStationWorkbench, {
      attachTo: document.body, props: { siteId: 'demo', node: station },
      global: { directives: { loading: () => {} }, stubs: { NcFloatingWindow: floatingWindowStub } },
    })
    await flushPromises()
    button('设备视图').click()
    await flushPromises()
    await wrapper.get('.ap-row').trigger('click')
    const panel = wrapper.get('.ap-detail')
    await panel.findAll('button').find(item => item.text() === '设计关联')!.trigger('click')
    await flushPromises()
    const rows = panel.findAll('.association-history li').map(item => item.text())
    expect(rows[0]).toContain('FIT-AP-01')
    expect(rows[0]).toContain('YAP25-01')
    expect(rows[0]).toContain('YDK50+810')
    expect(rows[1]).toContain('原设备已归档')
    expect(rows[1]).toMatch(/原设计点位YAP25-01.*新设计点位YAP25-02/)
    expect(rows[2]).toMatch(/原设计点位YAP25-02.*已解除/)
    expect(rows[3]).toContain('原设计点位已归档')
    expect(rows.join(' ')).not.toMatch(/point-id|link-old|missing-ap-id|现在的点位名/)
    wrapper.unmount()
  })

  it('opens pending APs from the dual-track view and saves a single assignment through preview then apply', async () => {
    const wrapper = mount(InfrastructureStationWorkbench, {
      attachTo: document.body,
      props: { siteId: 'demo', node: station },
      global: { directives: { loading: () => {} }, stubs: { NcFloatingWindow: floatingWindowStub } },
    })
    await flushPromises()
    expect(wrapper.find('.station-dual-track-ap-layout').exists()).toBe(true)
    expect(wrapper.text()).toContain('区间待配置')
    expect(wrapper.text()).not.toContain('存车线')
    expect(wrapper.text()).not.toContain('出入线')

    button('FIT-AP-01').click()
    await flushPromises()
    button('编辑工程区域').click()
    await flushPromises()
    expect(document.body.textContent).toContain('编辑 AP 工程归属')
    button('预览并保存').click()
    await flushPromises()

    expect(api.changeApAssignments).toHaveBeenNthCalledWith(1, 'demo', expect.objectContaining({
      revision: '7', ap_identity_entity_ids: ['identity-1'], station_uid: 'station-a',
      direction: 'up', section_uid: 'section-up', area_type: 'section', explicit_confirmation: true,
    }), 'preview')
    expect(api.changeApAssignments).toHaveBeenNthCalledWith(2, 'demo', expect.any(Object), 'apply')
    expect(messageBoxConfirm).toHaveBeenCalledWith(
      expect.stringContaining('FIT-AP-01：区间 / 上行 / A-B 上行区间 → 区间 / 上行 / A-B 上行区间'),
      '归属变更预览',
      expect.any(Object),
    )
    expect(api.getStationWorkspace).toHaveBeenCalledTimes(2)
    expect(api.getStationWorkspace).toHaveBeenLastCalledWith('demo', 'station-a', expect.any(AbortSignal), true)
    wrapper.unmount()
  })

  it('focuses each selected station and preserves a manual view during refresh', async () => {
    api.getStationWorkspace.mockImplementation(async (_site: string, uid: string) => ({
      ...structuredClone(workspace), station_uid: uid, station_name: uid === 'station-b' ? '车站B' : '车站A',
    }))
    const wrapper = mount(InfrastructureStationWorkbench, {
      attachTo: document.body,
      props: { siteId: 'demo', node: station },
      global: { directives: { loading: () => {} }, stubs: { NcFloatingWindow: floatingWindowStub } },
    })
    await flushPromises()
    expect(wrapper.find('.station-dual-track-ap-layout').exists()).toBe(true)
    expect(api.getStationWorkspace).toHaveBeenLastCalledWith('demo', 'station-a', expect.any(AbortSignal), true)

    button('综合视图').click()
    await flushPromises()
    button('刷新').click()
    await flushPromises()
    expect(wrapper.find('.overview-view').exists()).toBe(true)
    expect(api.getStationWorkspace).toHaveBeenLastCalledWith('demo', 'station-a', expect.any(AbortSignal), true)

    await wrapper.setProps({ node: { ...station, uid: 'station-b', name: '车站B' } })
    await flushPromises()
    expect(wrapper.find('.station-dual-track-ap-layout').exists()).toBe(true)
    expect(wrapper.text()).toContain('车站B')
    expect(api.getStationWorkspace).toHaveBeenLastCalledWith('demo', 'station-b', expect.any(AbortSignal), true)
    wrapper.unmount()
  })
})
