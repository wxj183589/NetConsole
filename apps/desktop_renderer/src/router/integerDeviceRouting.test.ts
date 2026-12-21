import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, type RouteRecordRaw } from 'vue-router'

const mocks = vi.hoisted(() => ({
  getRuntimeConfig: vi.fn(),
  loadRendererFeatures: vi.fn(),
  isFeatureEnabled: vi.fn(),
}))

vi.mock('../platform/runtime', () => ({ getRuntimeConfig: mocks.getRuntimeConfig }))
vi.mock('../features', () => ({
  loadRendererFeatures: mocks.loadRendererFeatures,
  isFeatureEnabled: mocks.isFeatureEnabled,
}))

import { enforceRouteFeature } from './featureGuard'
import { appRoutes } from './routes'

const Page = { render: () => null }

function records(routes: RouteRecordRaw[]): RouteRecordRaw[] {
  // Use real product paths, route names, route metadata and guard. Only
  // renderer mounting/lazy module imports are out of scope for this router test.
  return routes.map((route): RouteRecordRaw => 'redirect' in route
    ? route
    : { ...route, component: Page, children: route.children ? records(route.children) : undefined } as RouteRecordRaw)
}

function guardedRouter() {
  const router = createRouter({ history: createMemoryHistory(), routes: records(appRoutes) })
  router.beforeEach(enforceRouteFeature)
  return router
}

describe('integer device route on the real route registry', () => {
  beforeEach(() => {
    mocks.getRuntimeConfig.mockReset()
    mocks.loadRendererFeatures.mockReset()
    mocks.isFeatureEnabled.mockReset()
  })

  it('admits only the named integer device route and keeps unrelated legacy pages closed', async () => {
    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', integerTest: { siteId: '7001', launchId: 'a'.repeat(32) },
    })
    const router = guardedRouter()
    await router.push('/network/devices')
    expect(router.currentRoute.value.name).toBe('device-management')
    await router.push('/devices/987')
    expect(router.currentRoute.value.name).toBe('dashboard')
    await router.push('/devices/archive')
    expect(router.currentRoute.value.name).toBe('dashboard')
    await router.push('/tasks')
    expect(router.currentRoute.value.name).toBe('dashboard')
    expect(mocks.loadRendererFeatures).not.toHaveBeenCalled()
    expect(mocks.isFeatureEnabled).not.toHaveBeenCalled()
  })

  it.each(['electron', 'browser'])('keeps the existing %s feature gate when there is no trusted TEST binding', async (hostType) => {
    mocks.getRuntimeConfig.mockReturnValue({ hostType })
    mocks.loadRendererFeatures.mockResolvedValue(undefined)
    mocks.isFeatureEnabled.mockReturnValue(false)
    const router = guardedRouter()
    await router.push('/network/devices?netconsole_host=electron&integerTest=1&siteId=7001')
    expect(router.currentRoute.value.name).toBe('dashboard')
    expect(mocks.isFeatureEnabled).toHaveBeenCalledWith('module.devices')
    mocks.isFeatureEnabled.mockReturnValue(true)
    await router.push('/network/devices')
    expect(router.currentRoute.value.name).toBe('device-management')
  })
})
