// @vitest-environment happy-dom

import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getActiveSiteRuntimeContext: vi.fn(),
  getIntegerRuntimeReady: vi.fn(),
  getIntegerCatalogSiteProfile: vi.fn(),
  getRuntimeConfig: vi.fn(),
}))

vi.mock('../api/siteStorage', () => ({ getActiveSiteRuntimeContext: mocks.getActiveSiteRuntimeContext }))
vi.mock('../api/v2IntegerCatalog', () => ({
  getIntegerRuntimeReady: mocks.getIntegerRuntimeReady,
  getIntegerCatalogSiteProfile: mocks.getIntegerCatalogSiteProfile,
}))
vi.mock('../platform/runtime', () => ({ getRuntimeConfig: mocks.getRuntimeConfig }))

import {
  activeSiteContext,
  clearSiteContext,
  getSiteContextSnapshot,
  refreshSiteContext,
  setSiteContextMode,
} from './siteContext'

const scopeA = { siteId: '41', launchId: 'a'.repeat(32) }
const scopeB = { siteId: '42', launchId: 'b'.repeat(32) }

function ready(scope: { siteId: string; launchId: string }) {
  return {
    model: 'netconsole-v2-integer' as const,
    schema_version: 1 as const,
    status: 'ready' as const,
    profile: 'persistent-readonly' as const,
    site_id: scope.siteId,
    launch_id: scope.launchId,
  }
}

function profile(scope: { siteId: string; launchId: string }, displayName: string) {
  return {
    site_id: scope.siteId,
    launch_id: scope.launchId,
    site_profile: { site_id: scope.siteId, display_name: displayName, line_org_id: '1' },
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((next) => { resolve = next })
  return { promise, resolve }
}

beforeEach(() => {
  setSiteContextMode('legacy')
  clearSiteContext()
  mocks.getActiveSiteRuntimeContext.mockReset()
  mocks.getIntegerRuntimeReady.mockReset()
  mocks.getIntegerCatalogSiteProfile.mockReset()
  mocks.getRuntimeConfig.mockReset()
  mocks.getRuntimeConfig.mockReturnValue({
    hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: scopeA,
  })
  mocks.getIntegerRuntimeReady.mockImplementation(async () => ready(scopeA))
  mocks.getIntegerCatalogSiteProfile.mockImplementation(async () => profile(scopeA, '局点 A'))
})

describe('V2 product site context', () => {
  it('reads the native profile for A to B to A and never calls the legacy site API', async () => {
    setSiteContextMode('v2-product')
    await expect(refreshSiteContext()).resolves.toMatchObject({ siteId: '41', displayName: '局点 A' })

    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: scopeB,
    })
    mocks.getIntegerRuntimeReady.mockImplementation(async () => ready(scopeB))
    mocks.getIntegerCatalogSiteProfile.mockImplementation(async () => profile(scopeB, '局点 B'))
    await expect(refreshSiteContext()).resolves.toMatchObject({ siteId: '42', displayName: '局点 B' })

    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: scopeA,
    })
    mocks.getIntegerRuntimeReady.mockImplementation(async () => ready(scopeA))
    mocks.getIntegerCatalogSiteProfile.mockImplementation(async () => profile(scopeA, '局点 A'))
    await expect(refreshSiteContext()).resolves.toMatchObject({ siteId: '41', displayName: '局点 A' })

    expect(getSiteContextSnapshot()).toMatchObject({ siteId: '41', displayName: '局点 A' })
    expect(mocks.getActiveSiteRuntimeContext).not.toHaveBeenCalled()
    expect(mocks.getIntegerRuntimeReady).toHaveBeenCalledTimes(3)
    expect(mocks.getIntegerCatalogSiteProfile).toHaveBeenCalledTimes(3)
  })

  it('does not let a late A response overwrite the current B then A binding', async () => {
    setSiteContextMode('v2-product')
    const staleA = deferred<ReturnType<typeof profile>>()
    const pendingB = deferred<ReturnType<typeof profile>>()
    let profileCall = 0
    mocks.getIntegerRuntimeReady.mockImplementation(async () => (
      profileCall === 0 ? ready(scopeA) : profileCall === 1 ? ready(scopeB) : ready(scopeA)
    ))
    mocks.getIntegerCatalogSiteProfile.mockImplementation(async () => {
      profileCall += 1
      if (profileCall === 1) return staleA.promise
      if (profileCall === 2) return pendingB.promise
      return profile(scopeA, '局点 A')
    })

    const first = refreshSiteContext()
    await vi.waitFor(() => expect(mocks.getIntegerCatalogSiteProfile).toHaveBeenCalledOnce())

    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: scopeB,
    })
    const second = refreshSiteContext()
    await vi.waitFor(() => expect(mocks.getIntegerCatalogSiteProfile).toHaveBeenCalledTimes(2))
    pendingB.resolve(profile(scopeB, '局点 B'))
    await expect(second).resolves.toMatchObject({ siteId: '42', displayName: '局点 B' })

    mocks.getRuntimeConfig.mockReturnValue({
      hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:8123', integerPersistentReadOnly: scopeA,
    })
    const third = refreshSiteContext()
    await expect(third).resolves.toMatchObject({ siteId: '41', displayName: '局点 A' })

    staleA.resolve(profile(scopeA, '过期的局点 A'))
    await expect(first).resolves.toMatchObject({ siteId: '41', displayName: '局点 A' })
    expect(activeSiteContext.value?.displayName).toBe('局点 A')
    expect(mocks.getActiveSiteRuntimeContext).not.toHaveBeenCalled()
  })
})
