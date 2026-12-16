// @vitest-environment happy-dom

import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { setActiveSiteContext } from '../stores/siteContext'
import { useWorkspaceStore } from '../stores/workspace'
import { useDeviceConsoleTab } from './useDeviceConsoleTab'

vi.mock('../stores/workspace', () => ({ useWorkspaceStore: vi.fn() }))

describe('useDeviceConsoleTab', () => {
  const openOrActivateRoute = vi.fn()
  const updateTabTitle = vi.fn()
  const setTabReturnTarget = vi.fn()

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    setActiveSiteContext({ site_id: 'site-a', display_name: '杭州地铁9号线' })
    openOrActivateRoute.mockResolvedValue({ id: 'console-tab' })
    vi.mocked(useWorkspaceStore).mockReturnValue({ activeTabId: 'archive-tab', openOrActivateRoute, updateTabTitle, setTabReturnTarget } as never)
  })

  it('opens and activates one resource tab with non-sensitive device context', async () => {
    const { openDeviceConsoleTab } = useDeviceConsoleTab()
    await openDeviceConsoleTab({
      deviceUuid: 'device / 01',
      deviceName: '无线控制器 1',
      primaryAddress: '10.82.21.209',
      protocol: 'SSH',
    })

    const route = String(openOrActivateRoute.mock.calls[0][0])
    const parsed = new URL(route, 'http://netconsole.local')
    expect(parsed.pathname).toBe('/console')
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      site_id: 'site-a',
      device_uuid: 'device / 01',
      device_name: '无线控制器 1',
      primary_address: '10.82.21.209',
      protocol: 'SSH',
    })
    expect(route).not.toMatch(/password|secret|token|authorization/i)
    expect(setTabReturnTarget).toHaveBeenCalledWith('console-tab', 'archive-tab')
    expect(updateTabTitle).toHaveBeenCalledWith('控制台 · 无线控制器 1', 'console-tab')
  })

  it('opens the generic site console without inventing device parameters', async () => {
    const { openDeviceConsoleTab } = useDeviceConsoleTab()
    await openDeviceConsoleTab()
    const parsed = new URL(String(openOrActivateRoute.mock.calls[0][0]), 'http://netconsole.local')
    expect(Object.fromEntries(parsed.searchParams)).toEqual({ site_id: 'site-a' })
    expect(updateTabTitle).toHaveBeenCalledWith('控制台', 'console-tab')
  })

  it('passes FIT-AP identity and marks the route as temporary', async () => {
    const { openDeviceConsoleTab } = useDeviceConsoleTab()
    await openDeviceConsoleTab({
      deviceUuid: 'terminal-fit-ap-ap-1',
      deviceName: 'AP-A',
      primaryAddress: '10.82.41.25',
      temporaryFitAp: { acDeviceUuid: 'ac-1', apUuid: 'ap-1' },
    })

    const parsed = new URL(String(openOrActivateRoute.mock.calls[0][0]), 'http://netconsole.local')
    expect(Object.fromEntries(parsed.searchParams)).toMatchObject({
      site_id: 'site-a',
      device_uuid: 'terminal-fit-ap-ap-1',
      device_name: 'AP-A',
      primary_address: '10.82.41.25',
      temporary_fit_ap: '1',
      fit_ap_ac_id: 'ac-1',
      fit_ap_id: 'ap-1',
    })
    expect(parsed.searchParams.get('temporary_fit_ap_reopen')).toMatch(/^\d+$/)
  })
})
