import { shallowRef } from 'vue'
import type { RouteLocationNormalized, Router } from 'vue-router'

export const routeLoading = shallowRef(false)
export const failedRoute = shallowRef('')

export function installRouteLoading(router: Router): void {
  let pending: RouteLocationNormalized | undefined
  let timer: ReturnType<typeof setTimeout> | undefined

  function finish(target: RouteLocationNormalized): boolean {
    if (pending !== target) return false
    clearTimeout(timer)
    pending = undefined
    routeLoading.value = false
    return true
  }

  router.beforeEach((target) => {
    clearTimeout(timer)
    pending = target
    failedRoute.value = ''
    timer = setTimeout(() => { routeLoading.value = true }, 180)
  })
  router.afterEach((target) => { finish(target) })
  router.onError((_cause, target) => {
    if (finish(target)) failedRoute.value = target.fullPath
  })
}
