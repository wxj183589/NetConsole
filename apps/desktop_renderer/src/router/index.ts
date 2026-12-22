import { createRouter, createWebHistory } from 'vue-router'

import { enforceRouteFeature } from './featureGuard'
import { appRoutes } from './routes'
import { installRouteLoading } from './routeLoading'
import { enforceV2ProductRoute } from './v2ProductGuard'

const router = createRouter({
  history: createWebHistory(),
  routes: appRoutes,
})

installRouteLoading(router)
router.beforeEach((to) => enforceV2ProductRoute(to) || enforceRouteFeature(to))

export default router
