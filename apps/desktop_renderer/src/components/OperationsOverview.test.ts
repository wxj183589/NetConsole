// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { apiRequest } from '../api/client'
import { resetRendererFeaturesForTest, setRendererFeaturesForTest } from '../features'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../stores/siteContext'
import OperationsOverview from './OperationsOverview.vue'
import source from './OperationsOverview.vue?raw'

const mocks = vi.hoisted(() => ({
  requestTaskCenterOpen: vi.fn(),
}))

vi.mock('../api/client', () => ({ apiRequest: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../composables/useDeviceConsoleTab', () => ({ useDeviceConsoleTab: () => ({ openDeviceConsoleTab: vi.fn() }) }))
vi.mock('../task-center/events', () => ({ requestTaskCenterOpen: mocks.requestTaskCenterOpen }))
vi.mock('../platform/runtime', () => ({
  getPlatformRuntimeStatus: () => ({ state: 'ready' }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))

afterEach(() => {
  clearSiteContext()
  setSiteContextMode('legacy')
  resetRendererFeaturesForTest()
  mocks.requestTaskCenterOpen.mockReset()
  vi.resetAllMocks()
})

it('opens the generic console through the workspace tab helper', () => {
  expect(source).toContain('useDeviceConsoleTab')
  expect(source).toContain('@click="openDeviceConsoleTab()"')
  expect(source).not.toContain("router.push({name:'device-console'})")
})

it('keeps late inventory from the previous site out of the current dashboard', async () => {
  setRendererFeaturesForTest({ 'module.devices': { enabled: true, visible: true } })
  setActiveSiteContext({ site_id: 'first' })
  let finishFirst!: (value: unknown) => void
  vi.mocked(apiRequest).mockReturnValueOnce(new Promise(resolve => { finishFirst = resolve }))
    .mockResolvedValueOnce({ site_id: 'second', total: 8, reachable: 0, unreachable: 0, error: 0, testing: 0, unknown: 8 })
  const view = mount(OperationsOverview, { global: { stubs: { ElButton: true, ElAlert: true } } })
  await nextTick()
  setActiveSiteContext({ site_id: 'second' })
  await flushPromises()
  finishFirst({ site_id: 'first', total: 321, unknown: 321 })
  await flushPromises()
  expect(view.findAll('.counts dd').map(item => item.text())).toEqual(['8', '0', '0', '0', '8', '0'])
  expect(apiRequest).toHaveBeenCalledTimes(2)
  view.unmount()
})

it('preserves visible counts on refresh failure and retries in place', async () => {
  setRendererFeaturesForTest({ 'module.devices': { enabled: true, visible: true } })
  setActiveSiteContext({ site_id: 'demo' })
  function inventory(total: number) {
    return { site_id: 'demo', total, reachable: 0, unreachable: 0, error: 0, testing: 0, unknown: total }
  }
  vi.mocked(apiRequest).mockResolvedValueOnce(inventory(8))
    .mockRejectedValueOnce(new Error('Temporary read failure'))
    .mockResolvedValueOnce(inventory(10))
  const view = mount(OperationsOverview, {
    global: {
      stubs: {
        ElButton: { template: '<button><slot /></button>' },
        ElAlert: { template: '<div><slot /></div>' },
      },
    },
  })
  await flushPromises()
  await view.get('button[aria-label="刷新工作台"]').trigger('click')
  await flushPromises()
  expect(view.get('.counts dd').text()).toBe('8')
  await view.findAll('button').find(button => button.text() === '重试')!.trigger('click')
  await flushPromises()
  expect(view.get('.counts dd').text()).toBe('10')
  expect(view.text()).not.toContain('重试')
  view.unmount()
})

it('opens the existing task center for task detail, stop, and history handling', async () => {
  setRendererFeaturesForTest({
    'module.devices': { enabled: true, visible: true },
    'module.task_center': { enabled: true, visible: true },
  })
  setActiveSiteContext({ site_id: 'demo', display_name: '演示局点' })
  vi.mocked(apiRequest)
    .mockResolvedValueOnce({ site_id: 'demo', total: 1, reachable: 1, unreachable: 0, error: 0, testing: 0, unknown: 0 })
    .mockResolvedValueOnce([{ id: 'task-1', name: '连接测试', status: 'RUNNING', updated_time: '2026-12-22T08:00:00Z' }])
    .mockResolvedValueOnce({ total: 1, running: 1, queued: 0, unacknowledged_failed: 0, unacknowledged_warning: 0 })
  const view = mount(OperationsOverview, { global: { stubs: { ElButton: true, ElAlert: true } } })
  await flushPromises()

  expect(view.text()).toContain('演示局点')
  expect(view.text()).toContain('已就绪')
  expect(view.text()).toContain('1 个进行中')
  await view.get('.task').trigger('click')
  expect(mocks.requestTaskCenterOpen).toHaveBeenCalledWith({ taskId: 'task-1' })
  view.unmount()
})

it('does not call dashboard APIs while the trusted V2 site context is active', async () => {
  setRendererFeaturesForTest({
    'module.devices': { enabled: true, visible: true },
    'module.task_center': { enabled: true, visible: true },
  })
  setActiveSiteContext({ site_id: 'demo', display_name: 'V2 局点' })
  setSiteContextMode('v2-product')
  const view = mount(OperationsOverview, { global: { stubs: { ElButton: true, ElAlert: true } } })
  await flushPromises()
  expect(apiRequest).not.toHaveBeenCalled()
  view.unmount()
})
