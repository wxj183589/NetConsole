// @vitest-environment happy-dom

import { describe, expect, it } from 'vitest'

import { flattenNavigation } from '../navigation/registry'
import { appRoutes } from './routes'

describe('Web route ownership', () => {
  const root = appRoutes.find((route) => route.path === '/')!
  const routes = root.children ?? []

  it('gives every business route navigation ownership or marks it hidden', () => {
    expect(root.path).toBe('/')
    for (const route of routes) {
      const meta = route.meta ?? {}
      expect(Boolean(meta.navigationId || meta.hiddenRoute)).toBe(true)
      expect(typeof meta.moduleId).toBe('string')
      expect(typeof meta.title).toBe('string')
      expect(typeof meta.desktopOnly).toBe('boolean')
    }
  })

  it('maps every implemented navigation leaf to a named route', () => {
    const routeNames = new Set(routes.flatMap((route) => route.name ? [String(route.name)] : []))
    const leaves = flattenNavigation().filter((item) => item.implemented && item.route_name)
    expect(leaves.every((item) => routeNames.has(String(item.route_name)))).toBe(true)
  })

  it('keeps legacy AC, train-online, and toolbox redirects', () => {
    expect(routes.find((route) => route.path === 'ac-management')?.name).toBe('ac-controllers')
    expect(routes.find((route) => route.path === 'ac-management/optical')?.redirect).toEqual({ name: 'ac-controllers' })
    const meshRedirect = routes.find((route) => route.path === 'ac-management/mesh-links')?.redirect
    const monitorRedirect = routes.find((route) => route.path === 'ac/mesh-link-monitor')?.redirect
    expect(typeof meshRedirect).toBe('function')
    expect(typeof monitorRedirect).toBe('function')
    expect((meshRedirect as (to: { query: Record<string, string> }) => object)({ query: { query: '01' } })).toEqual({ name: 'ground-unattended', query: { query: '01' } })
    expect((monitorRedirect as (to: { query: Record<string, string> }) => object)({ query: {} })).toEqual({ name: 'ground-unattended', query: {} })
    const trainOnlineRedirect = routes.find((route) => route.path === 'rail-transit/train-online')?.redirect
    expect(typeof trainOnlineRedirect).toBe('function')
    expect((trainOnlineRedirect as (to: { query: Record<string, string>; hash: string }) => object)({ query: { query: '01' }, hash: '#details' })).toEqual({ name: 'ground-unattended', query: { query: '01' }, hash: '#details' })
    expect(typeof routes.find((route) => route.path === 'rail-transit/car-network-diagnostic')?.redirect).toBe('function')
    expect(routes.find((route) => route.path === 'network-tools/overview')?.redirect).toEqual({ name: 'tools-connectivity' })
    const trafficRedirect = routes.find((route) => route.path === 'network-tools/traffic')?.redirect
    const toolboxRedirect = routes.find((route) => route.path === 'network-tools/toolbox')?.redirect
    const wirelessRedirect = routes.find((route) => route.path === 'network-tools/wireless-scan')?.redirect
    expect(typeof trafficRedirect).toBe('function')
    expect(typeof toolboxRedirect).toBe('function')
    expect(typeof wirelessRedirect).toBe('function')
    expect((trafficRedirect as (to: { query: Record<string, string>; hash: string }) => object)({ query: { run: '1' }, hash: '#top' })).toEqual({ name: 'tools-traffic', query: { run: '1' }, hash: '#top' })
    expect((toolboxRedirect as (to: { query: Record<string, string>; hash: string }) => object)({ query: {}, hash: '' })).toEqual({ name: 'tools-connectivity', query: {}, hash: '' })
    expect((wirelessRedirect as (to: { query: Record<string, string>; hash: string }) => object)({ query: {}, hash: '' })).toEqual({ name: 'tools-wireless-scan', query: {}, hash: '' })
    expect(routes.find((route) => route.path === 'rail-transit/train-communication')).toBeUndefined()
    expect(routes.find((route) => route.path === 'rail-transit/trackside-ap-plan')?.redirect).toEqual({
      name: 'rail-transit-base-data', query: { tab: 'trackside-ap-planning' },
    })
    expect(routes.find((route) => route.path === 'config-center')?.meta?.navigationId).toBe('files.config-collection')
    const legacyFiles = routes.find((route) => route.path === 'device-files')
    expect(legacyFiles?.meta?.hiddenRoute).toBe(true)
    expect(typeof legacyFiles?.redirect).toBe('function')
    if (typeof legacyFiles?.redirect !== 'function') throw new Error('Expected device file compatibility redirect')
    expect(legacyFiles.redirect({ query: { device_uuid: 'device-1' }, hash: '#remote' } as never, {} as never)).toEqual({
      name: 'device-file-manager', query: { device_uuid: 'device-1', view: 'sftp' }, hash: '#remote',
    })
    const legacyLocalFiles = routes.find((route) => route.path === 'file-management')
    expect(typeof legacyLocalFiles?.redirect).toBe('function')
    if (typeof legacyLocalFiles?.redirect !== 'function') throw new Error('Expected local file compatibility redirect')
    expect(legacyLocalFiles.redirect({ query: { compat: '1' }, hash: '#local' } as never, {} as never)).toEqual({
      name: 'device-file-manager', query: { compat: '1', view: 'downloads' }, hash: '#local',
    })
    expect(routes.find((route) => route.path === 'file-manager')?.meta?.navigationId).toBe('files.manager')
    expect(routes.find((route) => route.path === 'device-files/diagnostics')?.meta?.navigationId).toBe('files.device-diagnostics')
  })

  it('redirects the old standalone command reference to the logs workspace', () => {
    const route = routes.find((item) => item.name === 'command-reference')
    expect(route?.path).toBe('command-reference')
    expect(route?.component).toBeUndefined()
    if (typeof route?.redirect !== 'function') throw new Error('Expected command reference redirect')
    expect(route.redirect({
      query: { source: 'legacy' },
      hash: '#commands',
    } as never, {} as never)).toEqual({
      name: 'logs',
      query: { source: 'legacy', tab: 'command-reference' },
      hash: '#commands',
    })
  })

  it('owns the console route as an independent workspace', () => {
    const route = routes.find((item) => item.name === 'device-console')
    expect(route?.meta).toMatchObject({
      navigationId: 'device-console',
      featureId: 'module.console',
      moduleId: 'console',
      workspace: { identity: 'resource', resourceQuery: ['site_id', 'device_uuid', 'terminal_device'], cache: true, allowDuplicate: false },
    })
  })

  it('registers the standalone device detail route with archive navigation context', () => {
    const route = routes.find((item) => item.name === 'device-detail')
    expect(route?.path).toBe('devices/:deviceId')
    expect(route?.meta?.navigationId).toBe('device-archives')
    expect(route?.meta?.hiddenRoute).toBe(true)
  })

  it('gives live and archived ground runs different workspaces under the same feature gate', () => {
    const live = routes.find((item) => item.name === 'ground-unattended')
    const replay = routes.find((item) => item.name === 'ground-unattended-replay')
    expect(replay?.path).toBe('rail-transit/ground-unattended-replay')
    expect(replay?.meta?.featureId).toBe(live?.meta?.featureId)
    expect(replay?.component).not.toBe(live?.component)
  })

  it('keeps one cached trackside AP business workspace', () => {
    const route = routes.find((item) => item.name === 'rail-trackside-ap-business')

    expect(route?.meta?.workspace).toEqual({
      identity: 'singleton',
      cache: true,
      allowDuplicate: false,
    })
  })

  it('keeps the complete task center inside the main application shell', () => {
    const taskCenter = routes.find((route) => route.name === 'tasks')
    expect(taskCenter?.path).toBe('tasks')
    expect(appRoutes.some((route) => route.path === '/desktop/tasks')).toBe(false)
  })

  it('registers the external tool collection route as a visible toolbox child', () => {
    const route = routes.find((item) => item.name === 'tool-collection')
    expect(route?.path).toBe('tools')
    expect(route?.meta).toMatchObject({
      navigationId: 'tools.external-tools',
      featureId: 'module.tools',
      moduleId: 'tools',
      desktopOnly: true,
    })
    expect(route?.meta?.hiddenRoute).toBeUndefined()
    expect(route?.component).toBeDefined()
    expect(route?.meta?.workspace).toEqual({ identity: 'singleton', cache: true, allowDuplicate: false })
  })

  it('registers the consolidated toolbox routes', () => {
    expect(routes.find((route) => route.name === 'tools-traffic')?.path).toBe('tools/traffic')
    expect(routes.find((route) => route.name === 'tools-connectivity')?.path).toBe('tools/connectivity')
    expect(routes.find((route) => route.name === 'tools-wireless-scan')?.path).toBe('tools/wireless-scan')
    expect(routes.find((route) => route.name === 'tools-network-components')?.path).toBe('tools/network-components')
  })

  it('does not register excluded or unfinished routes', () => {
    const paths = routes.map((route) => `/${route.path}`)
    expect(paths.some((path) => /snmp|wifi-survey/.test(path))).toBe(false)
    expect(paths).toContain('/network-tools/wireless-scan')
    expect(routes.find((route) => route.path === 'command-reference')?.meta?.hiddenRoute).toBe(true)
  })
})
