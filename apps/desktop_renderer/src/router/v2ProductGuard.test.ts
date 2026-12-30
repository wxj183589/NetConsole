import { describe, expect, it, vi } from 'vitest'

import { enforceV2ProductRoute } from './v2ProductGuard'

const route = (name: string, title = '设备档案', query: Record<string,string> = {}) => ({ name, meta: { title }, query, hash: '' }) as never
const retiredRoutes = [
  { name: 'mesh-analysis', path: 'rail-transit/mesh-analysis', feature: '轨道交通 / MR 原始 MESH 日志分析' },
  { name: 'ac-extensions', path: 'ac-management/extensions', feature: '无线管理 / AP 扩展信息' },
  { name: 'device-diagnostic-downloads', path: 'device-files/diagnostics', feature: '设备诊断下载' },
]

describe('V2 product route guard', () => {
  it('registers redirects for retired pages in the V2 build profile', async () => {
    vi.stubEnv('MODE', 'v2-product')
    vi.resetModules()
    try {
      const { appRoutes } = await import('./routes')
      const children = appRoutes[0].children!
      for (const { name, path, feature } of retiredRoutes) {
        const retired = children.find(record => record.name === name)
        expect(retired).toMatchObject({
          path,
          redirect: { name: 'v2-product-unavailable', query: { feature } },
        })
        expect(retired).not.toHaveProperty('component')
      }
      expect(children.find(record => record.name === 'v2-mr-log-preview')).toMatchObject({
        path: 'rail-transit/mr-log-preview', component: expect.any(Function),
      })
    } finally {
      vi.unstubAllEnvs()
      vi.resetModules()
    }
  })

  it.each(['test', 'development'])('registers the mature page components in %s mode', async mode => {
    vi.stubEnv('MODE', mode)
    vi.resetModules()
    try {
      const { appRoutes } = await import('./routes')
      const children = appRoutes[0].children!
      for (const { name, path } of retiredRoutes) {
        const record = children.find(candidate => candidate.name === name)
        expect(record).toMatchObject({ path, component: expect.any(Function) })
        expect(record).not.toHaveProperty('redirect')
      }
    } finally {
      vi.unstubAllEnvs()
      vi.resetModules()
    }
  })

  it('keeps the native integer product route and blocks unsupported mature pages', () => {
    for (const name of [
      'device-management', 'device-archives', 'device-console', 'config-collection', 'ac-controllers', 'rail-transit-infrastructure', 'rail-trackside-ap-business',
      'ground-unattended-replay', 'rail-history-v2', 'online-mr-realtime', 'online-mr-analysis', 'site-storage', 'tasks', 'system-settings', 'runtime-self-check', 'tools-traffic', 'tools-wireless-scan', 'device-file-manager',
    ]) expect(enforceV2ProductRoute(route(name), true)).toBeUndefined()
    for (const name of ['device-detail', 'tasks-backup', 'ac-extensions', 'device-diagnostic-downloads']) {
      expect(enforceV2ProductRoute(route(name), true)).toEqual({
        name: 'v2-product-unavailable', query: { feature: '设备档案' },
      })
    }
  })

  it('allows only explicit site-scoped integer device archives, never old UUID or unscoped IDs',()=>{
    const target={name:'device-detail',meta:{title:'设备档案'},hash:'',params:{deviceId:'9007199254740995'},query:{site_id:'9007199254740993'}}
    expect(enforceV2ProductRoute(target as never,true)).toBeUndefined()
    for(const bad of [{params:{deviceId:'legacy-uuid'}},{query:{}},{query:{site_id:'1',bad:'x'}},{params:{deviceId:'9223372036854775808'}}]){
      expect(enforceV2ProductRoute({...target,...bad} as never,true)).toMatchObject({name:'v2-product-unavailable'})
    }
  })
  it('strips obsolete MR selectors on the native realtime route and leaves unsupported offline parsing closed',()=>{
    expect(enforceV2ProductRoute(route('online-mr-realtime','MR',{mr_id:'legacy-uuid'}),true)).toEqual({name:'online-mr-realtime',query:{},hash:''})
    expect(enforceV2ProductRoute(route('mesh-analysis'),true)).toMatchObject({name:'v2-product-unavailable'})
  })
  it('admits only native SFTP view in the file manager',()=>{
    expect(enforceV2ProductRoute(route('device-file-manager','文件管理',{view:'sftp'}),true)).toBeUndefined()
    for(const view of ['local','downloads','unknown']){
      expect(enforceV2ProductRoute(route('device-file-manager','文件管理',{view}),true)).toMatchObject({name:'v2-product-unavailable'})
    }
  })

  it('admits only native current diagnostic and about maintenance tabs',()=>{
    expect(enforceV2ProductRoute(route('logs'),true)).toBeUndefined()
    expect(enforceV2ProductRoute(route('logs','设备档案',{tab:'about'}),true)).toBeUndefined()
    expect(enforceV2ProductRoute(route('logs','设备档案',{tab:'command-reference'}),true)).toBeUndefined()
    for(const tab of ['cleanup','task-logs','service-logs','changelog','open-source']){
      expect(enforceV2ProductRoute(route('logs','设备档案',{tab}),true)).toMatchObject({name:'v2-product-unavailable'})
    }
  })
  it('removes old session and UUID selectors from the native archive without unlocking offline analysis',()=>{
    expect(enforceV2ProductRoute(route('online-mr-analysis','MR',{session_id:'old',device_uuid:'legacy'}),true)).toEqual({name:'online-mr-analysis',query:{},hash:''})
    expect(enforceV2ProductRoute(route('mesh-analysis','offline'),true)).toMatchObject({name:'v2-product-unavailable'})
    expect(enforceV2ProductRoute(route('online-mr-analysis','MR',{session_id:'old'}),false)).toBeUndefined()
  })
  it('does not affect the mature non-V2 renderer', () => {
    expect(enforceV2ProductRoute(route('device-archives'), false)).toBeUndefined()
  })

  it('lands the product root on the mature device workspace and restores its product marker', () => {
    expect(enforceV2ProductRoute(route('dashboard'), true)).toEqual({
      name: 'device-management', query: {}, hash: '',
    })
  })

  it('does not require a mutable URL marker after a router URL change', () => {
    expect(enforceV2ProductRoute({ name: 'device-management', query: { tab: 'syslog' }, meta: {} } as never, true)).toBeUndefined()
  })

  it('normalizes the mature ground route to the supported Quick Ping tab', () => {
    expect(enforceV2ProductRoute(route('ground-unattended'), true)).toEqual({
      name: 'ground-unattended', query: { tab: 'quick-ping' }, hash: '',
    })
    expect(enforceV2ProductRoute(route('ground-unattended', '地面无人值守'), true)).toEqual({
      name: 'ground-unattended', query: { tab: 'quick-ping' }, hash: '',
    })
    expect(enforceV2ProductRoute({
      name: 'ground-unattended', query: { tab: 'quick-ping' }, meta: {}, hash: '',
    } as never, true)).toBeUndefined()
    expect(enforceV2ProductRoute({
      name: 'ground-unattended', query: { tab: 'heartbeat' }, meta: {}, hash: '',
    } as never, true)).toBeUndefined()
    expect(enforceV2ProductRoute({
      name: 'ground-unattended', query: { tab: 'syslog' }, meta: {}, hash: '',
    } as never, true)).toBeUndefined()
    expect(enforceV2ProductRoute({
      name: 'ground-unattended', query: { tab: 'ac-mesh-link' }, meta: {}, hash: '',
    } as never, true)).toBeUndefined()
    expect(enforceV2ProductRoute({
      name: 'ground-unattended', query: { tab: 'mr-mesh-link' }, meta: {}, hash: '',
    } as never, true)).toBeUndefined()
  })

  it('fails closed for unsupported V2 ground tabs', () => {
    expect(enforceV2ProductRoute({
      name: 'ground-unattended', query: { tab: 'history' }, meta: { title: '地面无人值守' }, hash: '',
    } as never, true)).toEqual({
      name: 'v2-product-unavailable', query: { feature: '地面无人值守 / history' }, hash: '',
    })
  })
})
