import type { RouteLocationNormalized, RouteLocationRaw } from 'vue-router'

import { getRuntimeConfig } from '../platform/runtime'
import { scopedDeviceArchiveIdentity } from '../views/devices/deviceInventoryIdentity'

// These original business routes now have concrete integer-native product branches.
const V2_PRODUCT_ROUTES = new Set([
  'device-management', 'device-archives', 'device-console', 'config-collection', 'ac-controllers', 'rail-transit-infrastructure', 'rail-trackside-ap-business', 'rail-transit-ap-design', 'rail-transit-base-data',
  'ground-unattended-replay', 'rail-history-v2', 'v2-mr-log-preview', 'site-storage', 'tasks', 'system-settings',
  'v2-product-unavailable', 'tools-connectivity', 'tools-traffic', 'tools-wireless-scan', 'runtime-self-check',
])

export function isV2ProductMode(): boolean {
  const runtime = getRuntimeConfig()
  return runtime.hostType === 'electron' && Boolean(runtime.integerPersistentReadOnly)
}

export function enforceV2ProductRoute(
  to: RouteLocationNormalized,
  v2Product = isV2ProductMode(),
): RouteLocationRaw | undefined {
  if (!v2Product || !to.name) return undefined
  if (String(to.name) === 'dashboard') {
    return {
      name: 'device-management',
      query: to.query,
      hash: to.hash,
    }
  }
  if (String(to.name) === 'online-mr-realtime') {
    if(Object.keys(to.query).length)return {name:'online-mr-realtime',query:{},hash:to.hash}
    return undefined
  }
  if (String(to.name) === 'ground-unattended') {
    const tab = typeof to.query.tab === 'string' ? to.query.tab : ''
    if (['quick-ping', 'heartbeat', 'syslog', 'ac-mesh-link', 'mr-mesh-link'].includes(tab)) return undefined
    if (!tab) {
      return {
        name: 'ground-unattended',
        query: { ...to.query, tab: 'quick-ping' },
        hash: to.hash,
      }
    }
    return {
      name: 'v2-product-unavailable',
      query: { feature: to.meta.title ? `${String(to.meta.title)} / ${tab}` : tab },
      hash: to.hash,
    }
  }
  if (String(to.name) === 'device-detail' && scopedDeviceArchiveIdentity(to.query.site_id,to.params?.deviceId) && Object.keys(to.query).length===1) return undefined
  if (String(to.name) === 'device-file-manager') {
    if (to.query.view === undefined || to.query.view === 'sftp') return undefined
    return { name: 'v2-product-unavailable', query: { feature: '文件管理 / 本地目录与历史下载尚未接管' }, hash: to.hash }
  }
  if (String(to.name) === 'online-mr-analysis') {
    // V2 archive is site/address scoped. Never restore a legacy session
    // selector (including stale saved workspace URLs) into the native page.
    if(Object.keys(to.query).length)return {name:'online-mr-analysis',query:{},hash:to.hash}
    return undefined
  }
  if (String(to.name) === 'logs') {
    const tab = to.query.tab
    if (tab === undefined || tab === 'logs' || tab === 'about' || tab === 'command-reference') return undefined
    return { name: 'v2-product-unavailable', query: { feature: '日志与维护 / 此页面尚未接管' }, hash: to.hash }
  }
  if (V2_PRODUCT_ROUTES.has(String(to.name))) return undefined
  return {
    name: 'v2-product-unavailable',
    query: { feature: typeof to.meta.title === 'string' ? to.meta.title : '当前功能' },
  }
}
