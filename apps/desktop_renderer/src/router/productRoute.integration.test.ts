// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { createMemoryHistory, createRouter, type RouteRecordRaw } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  enforceRouteFeature: vi.fn().mockResolvedValue(true),
  getRuntimeConfig: vi.fn(),
}))

vi.mock('./featureGuard', () => ({ enforceRouteFeature: mocks.enforceRouteFeature }))
vi.mock('../platform/runtime', () => ({ getRuntimeConfig: mocks.getRuntimeConfig }))

import { enforceApplicationRoute } from './index'
import { appRoutes } from './routes'
import { flattenNavigation, visibleV2ProductNavigation } from '../navigation/registry'

const Page = defineComponent({ render: () => null })

function records(routes: RouteRecordRaw[]): RouteRecordRaw[] {
  return routes.map((route): RouteRecordRaw => 'redirect' in route
    ? route
    : { ...route, component: Page, children: route.children ? records(route.children) : undefined } as RouteRecordRaw)
}

function guardedRouter() {
  const router = createRouter({ history: createMemoryHistory(), routes: records(appRoutes) })
  router.beforeEach(enforceApplicationRoute)
  return router
}

describe('V2 product route integration', () => {
  beforeEach(() => {
    mocks.enforceRouteFeature.mockClear()
    mocks.getRuntimeConfig.mockReset().mockReturnValue({
      hostType: 'electron',
      integerPersistentReadOnly: { siteId: '41', launchId: 'a'.repeat(32) },
    })
  })

  it('loads actual registered Product pages through guards', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: appRoutes })
    router.beforeEach(enforceApplicationRoute)
    const paths = new Set<string>()
    for (const entry of flattenNavigation(visibleV2ProductNavigation()).filter(item => !item.children.length)) {
      expect(entry.implemented, entry.navigation_id).toBe(true)
      expect(entry.route_path).toBeTruthy()
      expect(paths.has(entry.route_path!)).toBe(false)
      paths.add(entry.route_path!)
      await router.push(entry.route_path!)
      const route = router.currentRoute.value
      expect(route.name, entry.navigation_id).toBe(entry.route_name)
      expect(route.meta.navigationId, entry.navigation_id).toBe(entry.navigation_id)
      const component = route.matched.at(-1)?.components?.default as {__name?:string;name?:string}
      expect(component?.__name || component?.name, entry.navigation_id).toBeTruthy()
    }
    expect(paths.size).toBeGreaterThan(0)
    expect(mocks.enforceRouteFeature).not.toHaveBeenCalled()
  }, 90000)

  it('routes root and supported URL changes without invoking legacy feature APIs', async () => {
    const router = guardedRouter()

    await router.push('/')
    expect(router.currentRoute.value.name).toBe('device-management')
    expect(router.currentRoute.value.query).toEqual({})

    await router.push('/network/devices?tab=syslog')
    expect(router.currentRoute.value.name).toBe('device-management')
    expect(router.currentRoute.value.query).toEqual({ tab: 'syslog' })

    await router.push('/rail-transit/ground-unattended')
    expect(router.currentRoute.value.name).toBe('ground-unattended')
    expect(router.currentRoute.value.query).toEqual({ tab: 'quick-ping' })

    for (const [path, name] of [
      ['/devices/archive', 'device-archives'],
      ['/console', 'device-console'],
      ['/config-center', 'config-collection'],
      ['/ac-management', 'ac-controllers'],
      ['/ac-management/fit-aps', 'ac-controllers'],
      ['/rail-transit/infrastructure', 'rail-transit-infrastructure'],
      ['/rail-transit/trackside-ap-business', 'rail-trackside-ap-business'],
      ['/rail-transit/ground-unattended-replay', 'ground-unattended-replay'],
      ['/rail-transit/history-v2', 'rail-history-v2'],
      ['/rail-transit/online-mr-analysis?session_id=legacy','online-mr-analysis'],
      ['/rail-transit/online-mr?mr_id=legacy', 'online-mr-realtime'],
      ['/rail-transit/mr-log-preview', 'v2-mr-log-preview'],
      ['/storage-management', 'site-storage'],
      ['/tools/traffic', 'tools-traffic'],
      ['/tools/wireless-scan', 'tools-wireless-scan'],
      ['/runtime-self-check', 'runtime-self-check'],
      ['/logs?tab=about', 'logs'],
      ['/logs?tab=logs', 'logs'],
    ]) {
      await router.push(path)
      expect(router.currentRoute.value.name).toBe(name)
    }

    await router.push('/rail-transit/online-mr-analysis?session_id=old&device_uuid=legacy')
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/online-mr-analysis')
    await router.push('/rail-transit/mesh-analysis')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')

    await router.push('/rail-transit/online-mr?mr_id=legacy')
    expect(router.currentRoute.value.fullPath).toBe('/rail-transit/online-mr')
    await router.push('/rail-transit/ground-unattended?tab=syslog')
    expect(router.currentRoute.value.name).toBe('ground-unattended')

    await router.push('/rail-transit/mesh-analysis')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')

    await router.push('/devices/123')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')

    await router.push('/ac-management/extensions')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')

    await router.push('/tasks/backup')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')
    await router.push('/logs?tab=cleanup')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')
    await router.push('/command-reference')
    expect(router.currentRoute.value.name).toBe('logs')
    expect(router.currentRoute.value.query.tab).toBe('command-reference')
    await router.push('/file-manager')
    expect(router.currentRoute.value.name).toBe('device-file-manager')
    await router.push('/file-manager?view=local')
    expect(router.currentRoute.value.name).toBe('v2-product-unavailable')
    await router.push('/file-manager?view=sftp')
    expect(router.currentRoute.value.name).toBe('device-file-manager')
    await router.push('/tasks')
    expect(router.currentRoute.value.name).toBe('tasks')
    expect(mocks.enforceRouteFeature).not.toHaveBeenCalled()
  })

  it('uses the legacy guard only when the trusted V2 runtime mode is absent', async () => {
    mocks.getRuntimeConfig.mockReturnValue({ hostType: 'electron' })
    const router = guardedRouter()

    await router.push('/tasks')
    expect(mocks.enforceRouteFeature).toHaveBeenCalledOnce()
  })
})
