// @vitest-environment happy-dom
import { defineComponent } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import GroundUnattendedEntry from './GroundUnattendedEntry.vue'

const mocks = vi.hoisted(() => ({
  ready: vi.fn(),
  scope: { siteId: '41', launchId: 'a'.repeat(32) },
}))
vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => false }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => ({ integerPersistentReadOnly: mocks.scope }) }))
vi.mock('../../api/v2IntegerCatalog', () => ({ integerQuickPingIdText: (value: unknown) => String(value), getIntegerRuntimeReady: mocks.ready }))
vi.mock('./GroundNativeEntry.vue', () => ({ __esModule: true, __isTeleport: false, __isKeepAlive: false, __v_isVNode: false, default: defineComponent({ template: '<div data-testid="native-ground" />' }) }))
vi.mock('./GroundUnattendedView.vue', () => ({ __esModule: true, __isTeleport: false, __isKeepAlive: false, __v_isVNode: false, default: defineComponent({ template: '<div data-testid="legacy-ground" />' }) }))

const binding = (scope = mocks.scope) => ({
  model: 'netconsole-v2-integer', schema_version: 1, profile: 'persistent-readonly', status: 'ready',
  site_id: scope.siteId, launch_id: scope.launchId,
})
const priorLaunch = () => ({ ...binding(), launch_fallback_reason: 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING' })

async function mountGround() {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/ground', name: 'ground-unattended', component: GroundUnattendedEntry },
    { path: '/tasks', name: 'tasks', component: defineComponent({ template: '<div />' }) },
  ] })
  await router.push({ name: 'ground-unattended' })
  return { router, wrapper: mount(GroundUnattendedEntry, { props: { initialTab: 'syslog' }, global: { plugins: [router] } }) }
}
function setScope() {
  setActiveSiteContext({ siteId: mocks.scope.siteId, revision: mocks.scope.launchId })
}
beforeEach(() => {
  mocks.ready.mockReset()
  mocks.scope = { siteId: '41', launchId: 'a'.repeat(32) }
  setSiteContextMode('v2-product')
  setScope()
})
afterEach(() => {
  setSiteContextMode('legacy')
  clearSiteContext()
})

it('explains the exact read-only launch and opens task summaries without mounting capture controls', async () => {
  mocks.ready.mockResolvedValue(priorLaunch())
  const { router, wrapper } = await mountGround()
  try {
    await vi.waitFor(() => expect(wrapper.get('[data-testid="v2-ground-prior-launch"]').text()).toContain('缺少上一次正式运行的停机证明'))
    expect(wrapper.find('[data-testid="native-ground"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="legacy-ground"]').exists()).toBe(false)
    await wrapper.get('[data-testid="v2-ground-prior-tasks"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe('tasks'))
  } finally { wrapper.unmount() }
})

it.each(['site_id', 'launch_id'] as const)('ignores a ready response with a different %s', async key => {
  mocks.ready.mockResolvedValue({ ...priorLaunch(), [key]: '8'.repeat(32) })
  const { wrapper } = await mountGround()
  try {
    await vi.waitFor(() => expect(wrapper.find('[data-testid="native-ground"]').exists()).toBe(true))
    expect(wrapper.find('[data-testid="v2-ground-prior-launch"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it('discards a prior-launch response that arrives after switching to a new authorized run', async () => {
  const old = priorLaunch()
  let resolveOld!: (response: unknown) => void
  mocks.ready.mockReturnValueOnce(new Promise(resolve => { resolveOld = resolve }))
  const { wrapper } = await mountGround()
  try {
    await vi.waitFor(() => expect(mocks.ready).toHaveBeenCalledOnce())
    expect(wrapper.find('[data-testid="native-ground"]').exists()).toBe(false)
    markSiteContextSwitching()
    mocks.scope = { siteId: '42', launchId: 'b'.repeat(32) }
    mocks.ready.mockResolvedValueOnce(binding())
    setScope()
    await vi.waitFor(() => expect(wrapper.find('[data-testid="native-ground"]').exists()).toBe(true))
    expect((mocks.ready.mock.calls[0][0] as AbortSignal).aborted).toBe(true)
    resolveOld(old)
    await flushPromises()
    expect(wrapper.find('[data-testid="v2-ground-prior-launch"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-ground"]').exists()).toBe(true)
  } finally { wrapper.unmount() }
})
