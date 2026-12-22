import type { RouteLocationNormalized } from 'vue-router'
import { createRouter, createWebHistory } from 'vue-router'

import { enforceRouteFeature } from './featureGuard'
import { appRoutes } from './routes'
import { installRouteLoading } from './routeLoading'
import { enforceV2ProductRoute, isV2ProductMode } from './v2ProductGuard'

const router = createRouter({
  history: createWebHistory(),
  routes: appRoutes,
})

installRouteLoading(router)

export async function enforceApplicationRoute(to: RouteLocationNormalized) {
  if (isV2ProductMode()) return enforceV2ProductRoute(to, true) ?? true
  return enforceRouteFeature(to)
}

router.beforeEach(enforceApplicationRoute)

export default router
