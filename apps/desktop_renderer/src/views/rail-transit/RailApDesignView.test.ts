// @vitest-environment happy-dom
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RouterView, createMemoryHistory, createRouter } from 'vue-router'
import type { RailDesignEngineeringPreview, RailDesignPoint, RailDesignWorkspace } from '../../api/railApDesign'
import { resetRendererFeaturesForTest, setRendererFeaturesForTest } from '../../features'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { notifyBeforeSiteSwitch } from '../../workspace/site-switch'
import { engineeringPointFields, pointFields } from '../../components/rail-transit/railApDesignFields'
import RailApDesignView from './RailApDesignView.vue'

const api = vi.hoisted(() => ({
  listRailDesignProjects: vi.fn(),
  getRailDesignProject: vi.fn(),
  createRailDesignProject: vi.fn(),
  cloneRailDesignVersion: vi.fn(),
  saveRailDesignVersion: vi.fn(),
  previewRailDesignGeneration: vi.fn(),
  previewRailDesignEngineering: vi.fn(),
  getSavedRailDesignEngineering: vi.fn(),
  previewRailDesignPublication: vi.fn(),
  publishRailDesignVersion: vi.fn(),
  previewRailDesignWorkbook: vi.fn(),
  startRailDesignExport: vi.fn(),
  startRailDesignPdfExport: vi.fn(),
}))
const confirm = vi.hoisted(() => vi.fn())
const exportCoordinator = vi.hoisted(() => ({
  submitExportAfterDestinationSelected: vi.fn(), hasActiveExportAction: vi.fn(() => false),
}))
vi.mock('../../api/railApDesign', () => api)
vi.mock('../../api/railInfrastructure', () => ({ getInfrastructure: vi.fn(async () => ({ nodes: [] })) }))
vi.mock('../../composables/useUserSelectedExport', () => ({ useUserSelectedExport: () => exportCoordinator }))
vi.mock('element-plus', async importOriginal => ({
  ...await importOriginal<typeof import('element-plus')>(), ElMessageBox: { confirm },
}))

const point: RailDesignPoint = {
  id: 'point-1', code: 'Z-01', side: 'left', direction: 'down', mileage_m: 140,
  continuous_m: 140, station_id: 'station-1', owner_station_id: 'station-1', interval_id: 'interval-1',
  source: 'generated', locked: false, active: true, remark: '',
}
const project = { id: 'project-1', name: '工程一', published_version_id: '' }
const version = { id: 'version-1', number: 1, revision: 3, status: 'draft' as const }
const workbookTarget = { site_id: 'test-site', project_id: project.id, version_id: version.id, revision: version.revision }
const workspace: RailDesignWorkspace = {
  project, versions: [version],
  version: {
    ...version,
    data: {
      rules: { end_clearance_m: 20, min_spacing_m: 70, target_spacing_m: 100, max_spacing_m: 130, variants: [] },
      left: { direction: 'down', prefix: 'Z', curves: [], environments: [], ownership_boundaries: [] },
      right: { direction: 'up', prefix: 'Y', curves: [], environments: [], ownership_boundaries: [] },
      stations: [], chainages: [], auxiliary: [], points: [],
    },
  },
}

async function openPage(edit = true) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/rail-transit/ap-design', component: RailApDesignView }, { path: '/other', component: { template: '<div />' } }],
  })
  await router.push('/rail-transit/ap-design')
  await router.isReady()
  const view = mount(RouterView, {
    global: {
      plugins: [router],
      stubs: {
        Teleport: true,
        ElAlert: { props: ['title'], template: '<div role="alert">{{ title }}</div>' },
        ElButton: { props: ['nativeType'], template: '<button :type="nativeType || \'button\'"><slot /></button>' },
        ElDialog: { props: ['modelValue', 'title'], template: '<section v-if="modelValue" :aria-label="title"><slot /><slot name="footer" /></section>' },
        ElTabs: true, ElTabPane: true, RailApDesignRecordTable: true,
      },
      directives: { loading: () => {} },
    },
  })
  await flushPromises()
  if (edit) {
    await view.findAll('button').find(button => button.text() === '设计编辑模式')?.trigger('click')
    await flushPromises()
    await view.findAll('button').find(button => button.text() === '设计原则')?.trigger('click')
  }
  return {
    view, router,
    button: (name: string) => {
      const button = view.findAll('button').find(item => item.text() === name)
      if (!button) throw new Error(`Button not rendered: ${name}`)
      return button
    },
    stage: async (name: string) => {
      const stage = view.findAll('.workflow-stage').find(item => item.get('strong').text() === name)
      if (!stage) throw new Error(`Engineering stage not rendered: ${name}`)
      await stage.trigger('click')
    },
  }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  exportCoordinator.hasActiveExportAction.mockReturnValue(false)
  setActiveSiteContext({ site_id: 'test-site' })
  setRendererFeaturesForTest({ 'capability.rail_ap_design.write': { visible: true, enabled: true } })
  api.listRailDesignProjects.mockResolvedValue({ items: [project] })
  api.getRailDesignProject.mockResolvedValue(workspace)
})
afterEach(() => {
  clearSiteContext()
  resetRendererFeaturesForTest()
})

describe('AP placement design workspace', () => {
  it('opens a draft in preview and uses the same drawing after entering edit mode', async () => {
    const { button, view } = await openPage(false)
    expect(view.get('.design-modes [aria-pressed=true]').text()).toBe('预览模式')
    expect(view.findComponent({ name: 'RailApDesignConstructionPreview' }).exists()).toBe(true)
    await button('设计编辑模式').trigger('click')
    expect(view.get('.design-modes [aria-pressed=true]').text()).toBe('设计编辑模式')
    expect(view.findComponent({ name: 'RailApDesignConstructionPreview' }).exists()).toBe(true)
  })
  it('hides the source chainage review banner while retaining the engineering issue', async () => {
    const message = '长短链原文与差值待核查，图中暂未应用此修正：ZDK48+152.175长链2.175米=ZDK48+15.000'
    api.getSavedRailDesignEngineering.mockResolvedValue({
      code: 'AP_DESIGN_PARTIAL_ENGINEERING_AXIS', message,
      issues: [{ code: 'SOURCE_CHAINAGE_REVIEW', message, side: 'left' }], alignments: {},
      statistics: { total: 0, left: 0, right: 0, auxiliary: 0, station_count: 0, region_count: 0, auxiliary_count: 0,
        pending: 0, by_owner: [], by_interval: [], by_direction: [], by_region: [], by_auxiliary: [] },
    } satisfies RailDesignEngineeringPreview)
    const { view } = await openPage(false)
    await vi.waitFor(() => expect(api.getSavedRailDesignEngineering).toHaveBeenCalled())
    expect(view.findAll('.projection-warning')).toHaveLength(0)
    expect(view.text()).not.toContain(message)
  })
  it('opens a published snapshot read-only and forks only after explicit confirmation', async () => {
    const published = { ...workspace, version: { ...workspace.version, status: 'published' as const } }
    api.getRailDesignProject.mockResolvedValue(published)
    api.cloneRailDesignVersion.mockResolvedValue({ ...workspace, version: { ...workspace.version, id: 'new-draft' } })
    const { button, view } = await openPage(false)
    expect(view.get('.design-modes [aria-pressed=true]').text()).toBe('预览模式')
    expect(view.find('.engineering-workbench').exists()).toBe(false)
    await vi.waitFor(() => expect(api.getSavedRailDesignEngineering).toHaveBeenCalledWith(
      { siteId: 'test-site', projectId: project.id, versionId: version.id }, version.revision, expect.any(AbortSignal),
    ))
    expect(api.previewRailDesignEngineering).not.toHaveBeenCalled()
    confirm.mockRejectedValueOnce('cancel').mockResolvedValueOnce('confirm')
    await button('设计编辑模式').trigger('click')
    await flushPromises()
    expect(api.cloneRailDesignVersion).not.toHaveBeenCalled()
    await button('设计编辑模式').trigger('click')
    await flushPromises()
    expect(api.cloneRailDesignVersion).toHaveBeenCalledOnce()
    expect(view.get('.design-modes [aria-pressed=true]').text()).toBe('设计编辑模式')
  })

  it('requires a decision before previewing dirty data and discards only after confirmation', async () => {
    const { button, view, stage } = await openPage()
    await stage('工程基础资料')
    const line = view.findAll('label').find(item => item.text().includes('线路名称'))!
    await line.get('input').setValue('未保存设计')
    await button('预览模式').trigger('click')
    expect(view.find('[aria-label="存在未保存修改"]').exists()).toBe(true)
    await button('取消').trigger('click')
    expect((line.get('input').element as HTMLInputElement).value).toBe('未保存设计')
    await button('预览模式').trigger('click')
    await button('放弃修改').trigger('click')
    expect(view.get('.design-modes [aria-pressed=true]').text()).toBe('预览模式')
    expect(view.get('.design-preview-meta').text()).not.toContain('未保存设计')
    expect(api.saveRailDesignVersion).not.toHaveBeenCalled()
    expect(api.cloneRailDesignVersion).not.toHaveBeenCalled()
  })

  it('saves dirty data before preview and compares saved versions without changing selection', async () => {
    const archived = { ...version, id: 'previous', number: 0, status: 'archived' as const }
    const versions = [version, archived]
    api.getRailDesignProject.mockResolvedValueOnce({ ...workspace, versions })
    api.getRailDesignProject.mockResolvedValueOnce({ ...workspace, versions, version: { ...workspace.version, ...archived } })
    api.saveRailDesignVersion.mockImplementation(async (_target, _revision, data) => ({
      ...workspace, versions, version: { ...workspace.version, revision: 4, data: { ...data, points: [point] } },
    }))
    const { button, view, stage } = await openPage()
    await stage('工程基础资料')
    const line = view.findAll('label').find(item => item.text().includes('线路名称'))!
    await line.get('input').setValue('已保存工程线路')
    await button('预览模式').trigger('click')
    await button('保存并预览').trigger('click')
    await flushPromises()
    expect(api.saveRailDesignVersion).toHaveBeenCalledOnce()
    expect(view.get('.design-preview-meta').text()).toContain('已保存工程线路')
    await button('版本对比').trigger('click')
    await flushPromises()
    expect(view.get('.version-comparison').text()).toContain('新增 1')
    expect(view.get<HTMLSelectElement>('.design-toolbar label select').element.value).toBe(version.id)
  })

  it('creates mainline points without the previously selected auxiliary track', async () => {
    api.getRailDesignProject.mockResolvedValue({
      ...workspace, version: {
        ...workspace.version, data: {
          ...workspace.version.data, auxiliary: [{ id: 'siding', name: '存车线 A', type: 'stabling' }],
        },
      },
    } satisfies RailDesignWorkspace)
    const { button, stage, view } = await openPage()
    await stage('正线工程条件')
    await button('存车线及辅助线路').trigger('click')
    const tables = () => view.findAllComponents({ name: 'RailApDesignRecordTable' }) as VueWrapper<{
      $props: { tableId: string; newRow?: () => RailDesignPoint }
    }>[]
    const auxiliaryTable = tables().find(table => table.props('tableId') === 'ap-design-auxiliary-points')
    expect(auxiliaryTable?.props('newRow')?.()).toMatchObject({ auxiliary_id: 'siding', side: 'shared', direction: 'not_applicable' })

    await stage('正线 AP 布点')
    const mainlineTable = tables().find(table => table.props('tableId') === 'ap-design-left-points')
    const newPoint = mainlineTable?.props('newRow')?.()
    expect(newPoint).toMatchObject({ side: 'left', direction: 'down' })
    expect(newPoint).not.toHaveProperty('auxiliary_id')
  })

  it('saves an imported point remark without overwriting provenance or adding spacing rules', async () => {
    const imported = {
      ...point, source: 'import' as const, source_sheet: '左线正线段', source_row: 4, uncertainty_reasons: ['源表标记'],
    }
    const rules = { min_spacing_m: 70, target_spacing_m: 100, max_spacing_m: 130 }
    const data = { ...workspace.version.data, rules, points: [imported] }
    api.getRailDesignProject.mockResolvedValue({ ...workspace, version: { ...workspace.version, data } })
    api.saveRailDesignVersion.mockImplementation(async (_target, _revision, saved) => ({
      ...workspace, version: { ...workspace.version, revision: 4, data: saved },
    }))
    const { button, stage, view } = await openPage()
    await stage('正线 AP 布点')
    const table = view.findAllComponents({ name: 'RailApDesignRecordTable' })
      .find(item => item.props('tableId') === 'ap-design-left-points')!
    const prepare = table.props('prepareRow') as (row: RailDesignPoint, original: RailDesignPoint) => RailDesignPoint
    const remark = { ...imported, remark: '待补拍现场照片', uncertainty_reasons: [...imported.uncertainty_reasons] }
    const edited = prepare(remark, imported)
    expect(edited).toEqual(remark)
    expect(prepare({ ...remark, mileage_m: 145 }, imported).source).toBe('manual')
    table.vm.$emit('change', [edited])
    await flushPromises()
    await button('保存草稿').trigger('click')
    expect(api.saveRailDesignVersion).toHaveBeenCalledWith(
      expect.objectContaining({ versionId: version.id }), version.revision,
      expect.objectContaining({ rules, points: [remark] }),
    )
  })

  it('keeps unsaved engineering edits and retries a failed projection without showing the raw response', async () => {
    api.previewRailDesignEngineering.mockRejectedValueOnce(Object.assign(new Error('Method Not Allowed: private request details'), { status: 405 }))
      .mockResolvedValueOnce({
        issues: [], alignments: {},
        statistics: {
          total: 0, left: 0, right: 0, auxiliary: 0, station_count: 0, region_count: 0, auxiliary_count: 0, pending: 0,
          by_owner: [], by_interval: [], by_direction: [], by_region: [], by_auxiliary: [],
        },
        engineering_summary: { total: 18, manual_total: 18, point_total: 0, totals: [], stations: [], access: [], facilities: [] },
      } satisfies RailDesignEngineeringPreview)
    const { button, stage, view } = await openPage()
    await stage('CAD 坐标与里程')
    const startMileage = view.findAll('label').find(item => item.text().includes('起点里程（m）'))!.get('input')
    await startMileage.setValue('355.125')
    await stage('统计、校验与版本')
    await vi.waitFor(() => expect(view.text()).toContain('工程计算暂不可用'))
    expect(view.text()).toContain('HTTP 405')
    expect(view.text()).not.toContain('private request details')
    await button('重试').trigger('click')
    await vi.waitFor(() => expect(view.get('.engineering-summary').text()).toContain('全线 AP 总数18'))
    expect(api.previewRailDesignEngineering).toHaveBeenLastCalledWith(
      expect.objectContaining({ versionId: version.id }),
      expect.objectContaining({ left: expect.objectContaining({ start_m: 355.125 }) }),
      expect.any(AbortSignal),
    )
    expect(api.saveRailDesignVersion).not.toHaveBeenCalled()
  })

  it('distinguishes a non-JSON HTTP 200 from a valid business failure', async () => {
    api.getRailDesignProject.mockResolvedValue({
      ...workspace, version: { ...workspace.version, status: 'published' },
    })
    api.getSavedRailDesignEngineering
      .mockRejectedValueOnce(Object.assign(new Error('HTML fallback'), { status: 200, code: 'INVALID_JSON_RESPONSE' }))
      .mockResolvedValueOnce({
        success: false, code: 'AP_DESIGN_NO_ENGINEERING_AXIS', message: '左线长短链分段待核查',
        issues: [], alignments: {},
        statistics: { left: 0, right: 0 },
      })
    const { button, view } = await openPage(false)
    await vi.waitFor(() => expect(view.text()).toContain('后端未返回工程数据'))
    expect(view.text()).not.toContain('HTTP 200')
    await button('重试').trigger('click')
    await vi.waitFor(() => expect(view.text()).toContain('左线长短链分段待核查'))
    expect(view.text()).not.toContain('HTTP 200')
  })

  it('projects the engineering axis, opens point attributes, and drills into server statistic IDs', async () => {
    api.getRailDesignProject.mockResolvedValue({
      ...workspace, version: { ...workspace.version, data: { ...workspace.version.data, points: [point] } },
    })
    api.previewRailDesignEngineering.mockResolvedValue({
      issues: [],
      alignments: { left: {
        start_m: 0, end_m: 250, length_m: 250, direction: 'down',
        anchors: [{ id: 'endpoint', name: '线路起点', kind: 'endpoint', mileage_m: 0, position_m: 0 }],
        intervals: [], ranges: [], points: [{ id: point.id, position_m: 140, interval_id: 'interval-1' }],
      } },
      statistics: {
        total: 1, left: 1, right: 0, auxiliary: 0, station_count: 1, region_count: 0, auxiliary_count: 0, pending: 0,
        by_owner: [{ id: 'station-1', name: '车站 A', count: 1, point_ids: [point.id] }],
        by_interval: [], by_direction: [], by_region: [], by_auxiliary: [],
      },
    } satisfies RailDesignEngineeringPreview)
    const { view, stage } = await openPage()
    await stage('正线 AP 布点')
    await vi.waitFor(() => expect(view.find('[data-point-id="point-1"]').exists()).toBe(true))
    await view.get('[data-point-id="point-1"]').trigger('click')
    expect(view.get('.engineering-inspector').text()).toContain('ZDK0+140')

    await stage('统计、校验与版本')
    await view.get('.engineering-statistic').trigger('click')
    expect(view.find('[aria-label="车站 A"]').exists()).toBe(true)
    const fields = engineeringPointFields([])
    expect(fields.some(field => field.key === 'source_sheet' || field.key === 'uncertain')).toBe(false)
    expect(fields.find(field => field.key === 'continuous_m')?.hiddenColumn).toBe(true)
  })

  it('restores an archived version into a writable draft without publishing', async () => {
    const archived = { ...version, status: 'archived' as const }
    api.getRailDesignProject.mockResolvedValue({ ...workspace, version: { ...workspace.version, ...archived } })
    api.cloneRailDesignVersion.mockResolvedValue(workspace)
    confirm.mockResolvedValue('confirm')
    const { button, view } = await openPage(false)
    await button('恢复为新草稿').trigger('click')
    await flushPromises()
    expect(api.cloneRailDesignVersion).toHaveBeenCalledWith({ siteId: 'test-site', projectId: project.id, versionId: archived.id })
    expect(view.get('[aria-current=page]').text()).toBe('校验与版本')
    expect(api.publishRailDesignVersion).not.toHaveBeenCalled()
  })

  it('shows resolved interval labels and exact distance display without changing raw values', () => {
    const raw = { ...point, distance_to_prev_m: 99.9250000000029, distance_to_prev_display_m: '99.925' }
    const fields = pointFields([], false, [], () => '甲站 · 下行 · 甲站—乙站区间')
    expect(fields.find(field => field.key === 'interval_id')?.display?.(raw)).toBe('甲站 · 下行 · 甲站—乙站区间')
    expect(pointFields([]).find(field => field.key === 'interval_id')?.display?.(raw)).toBe('待确定')
    expect(fields.find(field => field.key === 'distance_to_prev_m')?.display?.(raw)).toBe('99.925')
    const auxiliaryDistance = pointFields([], true).find(field => field.key === 'distance_to_prev_m')
    expect(auxiliaryDistance?.display?.({ ...point, distance_to_prev_m: 0 })).toBe('0')
    expect(auxiliaryDistance?.display?.({ ...point, distance_to_prev_m: 105.4935 })).toBe('105.4935')
    expect(raw.distance_to_prev_m).toBe(99.9250000000029)
  })

  it('shows the source design version and totals classified from the actual auxiliary type', async () => {
    api.getRailDesignProject.mockResolvedValue({
      ...workspace,
      version: {
        ...workspace.version,
        data: {
          ...workspace.version.data,
          rules: {
            variants: [],
            source_workbook_identity: {
              full_name: '正式工程方案全名', source_version: 'V1.0.2', source_date: '2025-11-07',
              source_status: '正式发布', filename: '工程资料.xlsx', sha256: 'abc123',
            },
            source_spacing_rules: [{ source_label: '直道', min_spacing_m: 90, best_max_m: 130, max_spacing_m: 150 }],
          },
          auxiliary: [
            { id: 'siding', name: '辅助一区', type: 'stabling' },
            { id: 'entry', name: '辅助二区', type: 'depot_entry' },
          ],
          points: [
            point, { ...point, id: 'right', side: 'right', quantity: 89 },
            { ...point, id: 'siding', auxiliary_id: 'siding', quantity: 4, uncertain: true },
            { ...point, id: 'entry', side: 'right', auxiliary_id: 'entry', quantity: 9, uncertain: true },
          ],
        },
      },
    } satisfies RailDesignWorkspace)
    const { view } = await openPage()
    const source = view.get('[aria-label="来源设计资料"]')
    expect(source.text()).toContain('正式工程方案全名')
    expect(source.text()).toContain('来源设计版本V1.0.2')
    expect(source.text()).toContain('原始文件日期2025-11-07')
    expect(source.text()).toContain('原始文件状态正式发布')
    expect(source.text()).toContain('abc123')
    expect(view.get('.design-source-spacing').text()).toContain('90–130')
    const metrics = view.get('.design-metrics').text()
    expect(metrics).toContain('设计点位 103')
    expect(metrics).toContain('左线 1')
    expect(metrics).toContain('右线 89')
    expect(metrics).toContain('存车线及折返线 4')
    expect(metrics).toContain('车辆段入段线 9')
    expect(metrics).toContain('待现场确认 13')
  })

  it('displays source-review marks only on explicitly uncertain points and exposes their source fields', () => {
    const fields = pointFields([])
    const status = fields.find(field => field.key === 'uncertain')
    const sourcePoint = { ...point, uncertain: true, source_sheet: '原表', source_row: 17 }
    expect(status?.display?.(sourcePoint)).toBe('待现场确认')
    expect(status?.danger?.(sourcePoint)).toBe(true)
    expect(status?.display?.(point)).toBe('')
    expect(fields.filter(field => ['uncertainty_reasons', 'source_sheet', 'source_row'].includes(field.key)))
      .toHaveLength(3)
  })

  it('previews generated points, explicitly applies them to the draft, and publishes with the preview token', async () => {
    api.previewRailDesignGeneration.mockResolvedValue({ points: [point], issues: [] })
    const saved: RailDesignWorkspace = { ...workspace, version: {
      ...workspace.version, revision: 4, data: { ...workspace.version.data, points: [point] },
    } }
    api.saveRailDesignVersion.mockResolvedValue(saved)
    api.previewRailDesignPublication.mockResolvedValue({ expected_published_version_id: 'publication-base', added: [point], changed: [], removed: [] })
    api.publishRailDesignVersion.mockResolvedValue({ ...saved, version: { ...saved.version, status: 'published' } })
    const { button, view, stage } = await openPage()
    const address = { siteId: 'test-site', projectId: 'project-1', versionId: 'version-1' }

    await stage('正线 AP 布点')
    await button('预览自动布点').trigger('click')
    await flushPromises()
    expect(api.previewRailDesignGeneration).toHaveBeenCalledWith(address, 3, {
      ...workspace.version.data, regions: [], chainage_segments: [], project_engineering: {}, facility_counts: [],
    })
    expect(api.saveRailDesignVersion).not.toHaveBeenCalled()
    await button('应用到草稿').trigger('click')
    expect(view.text()).toContain('草稿有未保存的修改')
    expect(button('发布预览').attributes('disabled')).toBeDefined()
    await button('保存草稿').trigger('click')
    await flushPromises()
    expect(api.saveRailDesignVersion).toHaveBeenCalledWith(address, 3, expect.objectContaining({ points: [point] }))

    await button('发布预览').trigger('click')
    await flushPromises()
    expect(api.previewRailDesignPublication).toHaveBeenCalledWith(address, 4)
    expect(api.publishRailDesignVersion).not.toHaveBeenCalled()
    await button('确认发布').trigger('click')
    await flushPromises()
    expect(api.publishRailDesignVersion).toHaveBeenCalledWith(address, 4, 'publication-base')
    expect(view.findAll('button').some(item => item.text() === '保存草稿')).toBe(false)
  })

  it('preserves the draft when the user cancels leaving after a revision conflict', async () => {
    api.saveRailDesignVersion.mockRejectedValue(new Error('设计草稿已更新，请刷新后重试'))
    confirm.mockRejectedValue('cancel')
    const { button, router, view, stage } = await openPage()
    await stage('工程基础资料')
    const lineName = view.findAll('label').find(item => item.text().includes('线路名称'))
    await lineName!.get('input').setValue('线路一')
    await button('保存草稿').trigger('click')
    await flushPromises()

    expect(view.get('[role=alert]').text()).toContain('设计草稿已更新')
    expect(view.text()).toContain('草稿有未保存的修改')
    expect(await notifyBeforeSiteSwitch('other-site')).toBe(false)
    await router.push('/other')
    expect(router.currentRoute.value.path).toBe('/rail-transit/ap-design')
    expect(lineName!.get('input').element.value).toBe('线路一')
  })

  it('keeps Excel and version comparison available in the simplified preview toolbar', async () => {
    const { view } = await openPage(false)
    const buttons = view.findAll('button').map(button => button.text())
    expect(buttons).toEqual(expect.arrayContaining(['版本对比', '导出 Excel']))
    expect(buttons).not.toContain('打印')
    expect(buttons).not.toContain('导出 PDF')
  })

  it('does not request an export task when the destination dialog is cancelled', async () => {
    exportCoordinator.submitExportAfterDestinationSelected.mockResolvedValue({ status: 'cancelled' })
    const { button } = await openPage()
    await button('导出 Excel').trigger('click')
    await flushPromises()
    expect(exportCoordinator.submitExportAfterDestinationSelected).toHaveBeenCalledWith(expect.objectContaining({
      action: 'rail.ap_design_workbook', suggestedName: '工程一-V1.xlsx',
    }))
    expect(api.startRailDesignExport).not.toHaveBeenCalled()
  })

  it('previews the selected workbook for the project and imports into the draft only after confirmation', async () => {
    api.previewRailDesignWorkbook.mockResolvedValue({
      target: workbookTarget,
      data: { ...workspace.version.data, points: [point] },
      issues: [{ code: 'UNCONFIGURED', message: '待确认', sheet: '站点信息', row: 3 }],
      layout: { schema: 'historical', sheets: [] },
    })
    confirm.mockResolvedValue('confirm')
    const { button, view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    await input.trigger('change')
    expect(api.previewRailDesignWorkbook).not.toHaveBeenCalled()
    const file = new File(['sample'], '工程资料.xlsx')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()
    expect(api.previewRailDesignWorkbook).toHaveBeenCalledWith({ siteId: 'test-site', projectId: project.id, versionId: version.id }, file, undefined)
    expect(view.text()).toContain('站点信息 · 3 · UNCONFIGURED · 待确认')
    expect(view.text()).not.toContain('草稿有未保存的修改')
    await button('应用到草稿').trigger('click')
    await flushPromises()
    expect(view.text()).toContain('草稿有未保存的修改')
    expect(api.saveRailDesignVersion).not.toHaveBeenCalled()
    expect(api.publishRailDesignVersion).not.toHaveBeenCalled()
  })

  it('discards a delayed preview after a same-tick A → B → A site switch', async () => {
    let resolvePreview!: (value: unknown) => void
    api.previewRailDesignWorkbook.mockReturnValue(new Promise(resolve => { resolvePreview = resolve }))
    const { view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    Object.defineProperty(input.element, 'files', { value: [new File(['sample'], '工程资料.xlsx')] })
    await input.trigger('change')
    expect(api.previewRailDesignWorkbook).toHaveBeenCalledOnce()
    setActiveSiteContext({ site_id: 'other-site' })
    setActiveSiteContext({ site_id: 'test-site' })
    resolvePreview({
      target: workbookTarget, data: workspace.version.data,
      issues: [{ code: 'STALE_WORKBOOK', message: '过期工作簿' }], layout: { schema: 'historical', sheets: [] },
    })
    await flushPromises()
    expect(view.text()).not.toContain('过期工作簿')
    expect(view.text()).not.toContain('应用到草稿')
  })

  it('rejects a preview read from another revision of the same draft', async () => {
    api.previewRailDesignWorkbook.mockResolvedValue({
      target: { ...workbookTarget, revision: version.revision + 1 }, data: workspace.version.data,
      issues: [], layout: { schema: 'historical', sheets: [] },
    })
    const { view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    Object.defineProperty(input.element, 'files', { value: [new File(['sample'], '工程资料.xlsx')] })
    await input.trigger('change')
    await flushPromises()
    expect(view.text()).toContain('工作簿预览对应的设计草稿已变化')
    expect(view.text()).not.toContain('应用到草稿')
  })

  it('does not apply a new preview under a stale confirmation for a previous workbook', async () => {
    let approve!: (value: string) => void
    confirm.mockReturnValue(new Promise<string>(resolve => { approve = resolve }))
    api.previewRailDesignWorkbook.mockResolvedValue({
      target: workbookTarget, data: { ...workspace.version.data, points: [point] },
      issues: [], layout: { schema: 'historical', sheets: [] },
    })
    const { button, view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    Object.defineProperty(input.element, 'files', { value: [new File(['one'], '原工作簿.xlsx')], configurable: true })
    await input.trigger('change')
    await flushPromises()
    await button('应用到草稿').trigger('click')
    expect(confirm).toHaveBeenCalledOnce()
    Object.defineProperty(input.element, 'files', { value: [new File(['two'], '新工作簿.xlsx')] })
    await input.trigger('change')
    await flushPromises()
    approve('confirm')
    await flushPromises()
    expect(view.text()).toContain('应用到草稿')
    expect(view.text()).not.toContain('草稿有未保存的修改')
  })

  it('preserves station business allocations when applying a workbook to the draft', async () => {
    const allocation = {
      id: 'allocation-1', from_station_uid: 'station-a', to_station_uid: 'station-b', quantity: 10,
    }
    api.getRailDesignProject.mockResolvedValue({
      ...workspace,
      version: { ...workspace.version, data: { ...workspace.version.data, rules: { ...workspace.version.data.rules, trackside_ap_business_allocations: [allocation] } } },
    })
    api.previewRailDesignWorkbook.mockResolvedValue({
      target: workbookTarget,
      data: { ...workspace.version.data, rules: { end_clearance_m: 30 }, points: [point] },
      issues: [], layout: { schema: 'historical', sheets: [] },
    })
    api.saveRailDesignVersion.mockResolvedValue(workspace)
    confirm.mockResolvedValue('confirm')
    const { button, view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    const file = new File(['sample'], '工程资料.xlsx')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()
    await button('应用到草稿').trigger('click')
    await flushPromises()
    await button('保存草稿').trigger('click')
    await flushPromises()
    expect(api.saveRailDesignVersion).toHaveBeenCalledWith(
      expect.objectContaining({ versionId: version.id }), version.revision,
      expect.objectContaining({ rules: expect.objectContaining({ trackside_ap_business_allocations: [allocation] }) }),
    )
  })

  it('prefers explicit workbook allocations over the draft allocation', async () => {
    const existing = { id: 'allocation-old', from_station_uid: 'station-a', to_station_uid: 'station-b', quantity: 10 }
    const imported = { id: 'allocation-new', from_station_uid: 'station-c', to_station_uid: 'station-d', quantity: 4 }
    api.getRailDesignProject.mockResolvedValue({
      ...workspace,
      version: { ...workspace.version, data: { ...workspace.version.data, rules: { ...workspace.version.data.rules, trackside_ap_business_allocations: [existing] } } },
    })
    api.previewRailDesignWorkbook.mockResolvedValue({
      target: workbookTarget,
      data: { ...workspace.version.data, rules: { trackside_ap_business_allocations: [imported] }, points: [point] },
      issues: [], layout: { schema: 'historical', sheets: [] },
    })
    api.saveRailDesignVersion.mockResolvedValue(workspace)
    confirm.mockResolvedValue('confirm')
    const { button, view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    Object.defineProperty(input.element, 'files', { value: [new File(['sample'], '工程资料.xlsx')] })
    await input.trigger('change')
    await flushPromises()
    await button('应用到草稿').trigger('click')
    await flushPromises()
    await button('保存草稿').trigger('click')
    await flushPromises()
    expect(api.saveRailDesignVersion).toHaveBeenCalledWith(
      expect.anything(), version.revision,
      expect.objectContaining({ rules: expect.objectContaining({ trackside_ap_business_allocations: [imported] }) }),
    )
  })

  it('passes the phase-one numbering workbook first when both sources are selected', async () => {
    api.previewRailDesignWorkbook.mockResolvedValue({
      target: workbookTarget,
      data: workspace.version.data, issues: [], layout: { schema: 'hangzhou-line9-phase1', sheets: [] },
    })
    const { view } = await openPage()
    const input = view.get<HTMLInputElement>('input[type=file]')
    const numbers = new File(['numbers'], '杭9区间AP编号表.xlsx')
    const plan = new File(['plan'], '工程方案_v1.7.xlsx')
    Object.defineProperty(input.element, 'files', { value: [plan, numbers] })
    await input.trigger('change')
    await flushPromises()
    expect(api.previewRailDesignWorkbook).toHaveBeenCalledWith({ siteId: 'test-site', projectId: project.id, versionId: version.id }, numbers, plan)
    expect(api.saveRailDesignVersion).not.toHaveBeenCalled()
  })
})
