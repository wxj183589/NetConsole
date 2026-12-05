// @vitest-environment happy-dom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RouterView, createMemoryHistory, createRouter } from 'vue-router'
import type { RailDesignPoint, RailDesignWorkspace } from '../../api/railApDesign'
import { resetRendererFeaturesForTest, setRendererFeaturesForTest } from '../../features'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { notifyBeforeSiteSwitch } from '../../workspace/site-switch'
import RailApDesignView from './RailApDesignView.vue'

const api = vi.hoisted(() => ({
  listRailDesignProjects: vi.fn(),
  getRailDesignProject: vi.fn(),
  createRailDesignProject: vi.fn(),
  cloneRailDesignVersion: vi.fn(),
  saveRailDesignVersion: vi.fn(),
  previewRailDesignGeneration: vi.fn(),
  previewRailDesignPublication: vi.fn(),
  publishRailDesignVersion: vi.fn(),
  previewRailDesignWorkbook: vi.fn(),
  startRailDesignExport: vi.fn(),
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

async function openPage() {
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
        ElAlert: { props: ['title'], template: '<div role="alert">{{ title }}</div>' },
        ElButton: { props: ['nativeType'], template: '<button :type="nativeType || \'button\'"><slot /></button>' },
        ElDialog: { props: ['modelValue', 'title'], template: '<section v-if="modelValue" :aria-label="title"><slot /><slot name="footer" /></section>' },
        ElTabs: true, ElTabPane: true, RailApDesignRecordTable: true,
      },
      directives: { loading: () => {} },
    },
  })
  await flushPromises()
  return {
    view, router,
    button: (name: string) => {
      const button = view.findAll('button').find(item => item.text() === name)
      if (!button) throw new Error(`Button not rendered: ${name}`)
      return button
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
  it('previews generated points, explicitly applies them to the draft, and publishes with the preview token', async () => {
    api.previewRailDesignGeneration.mockResolvedValue({ points: [point], issues: [] })
    const saved: RailDesignWorkspace = { ...workspace, version: {
      ...workspace.version, revision: 4, data: { ...workspace.version.data, points: [point] },
    } }
    api.saveRailDesignVersion.mockResolvedValue(saved)
    api.previewRailDesignPublication.mockResolvedValue({ expected_published_version_id: 'publication-base', added: [point], changed: [], removed: [] })
    api.publishRailDesignVersion.mockResolvedValue({ ...saved, version: { ...saved.version, status: 'published' } })
    const { button, view } = await openPage()
    const address = { siteId: 'test-site', projectId: 'project-1', versionId: 'version-1' }

    await button('预览自动布点').trigger('click')
    await flushPromises()
    expect(api.previewRailDesignGeneration).toHaveBeenCalledWith(address, 3, workspace.version.data)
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
    const { button, router, view } = await openPage()
    const lineName = view.findAll('label').find(item => item.text().includes('所属线路'))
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
    expect(api.previewRailDesignWorkbook).toHaveBeenCalledWith('test-site', 'project-1', file)
    expect(view.text()).toContain('站点信息 · 3 · UNCONFIGURED · 待确认')
    expect(view.text()).not.toContain('草稿有未保存的修改')
    await button('应用到草稿').trigger('click')
    await flushPromises()
    expect(view.text()).toContain('草稿有未保存的修改')
    expect(api.saveRailDesignVersion).not.toHaveBeenCalled()
    expect(api.publishRailDesignVersion).not.toHaveBeenCalled()
  })
})
