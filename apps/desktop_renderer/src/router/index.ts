import { createRouter, createWebHistory } from 'vue-router'

import { enforceRouteFeature } from './featureGuard'
import { appRoutes } from './routes'
import { installRouteLoading } from './routeLoading'

const router = createRouter({
  history: createWebHistory(),
  routes: appRoutes,
})

installRouteLoading(router)
router.beforeEach(enforceRouteFeature)

export default router
