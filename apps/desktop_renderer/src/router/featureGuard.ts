import type { RouteLocationNormalized } from 'vue-router'

import { isFeatureEnabled, loadRendererFeatures } from '../features'
import { getRuntimeConfig } from '../platform/runtime'


type FeatureGuardTarget = Pick<RouteLocationNormalized, 'meta'> & Partial<Pick<RouteLocationNormalized, 'name'>>

export async function enforceRouteFeature(to: FeatureGuardTarget) {
  const runtime = getRuntimeConfig()
  if (runtime.hostType === 'electron' && runtime.integerTest) {
    // The TEST backend implements one integer device page, not the full legacy
    // module.devices feature family (archives, detail, tasks, or other routes).
    return to.name === 'dashboard' || to.name === 'device-management'
      ? true
      : { name: 'dashboard' }
  }
  if (to.meta.desktopOnly === true && !(typeof window !== 'undefined' && window.netconsoleDesktop)) return { name: 'dashboard' }
  const featureId = typeof to.meta.featureId === 'string' ? to.meta.featureId : ''
  if (!featureId) return true
  try {
    await loadRendererFeatures()
  } catch {
    return { name: 'dashboard' }
  }
  return isFeatureEnabled(featureId) ? true : { name: 'dashboard' }
}
