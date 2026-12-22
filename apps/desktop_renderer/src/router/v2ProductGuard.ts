import type { RouteLocationNormalized, RouteLocationRaw } from 'vue-router'

import { getRuntimeConfig } from '../platform/runtime'

const V2_PRODUCT_ROUTES = new Set(['device-management', 'v2-product-unavailable'])

export function enforceV2ProductRoute(
  to: RouteLocationNormalized,
  v2Product = Boolean(getRuntimeConfig().integerPersistentReadOnly),
): RouteLocationRaw | undefined {
  if (!v2Product || !to.name || V2_PRODUCT_ROUTES.has(String(to.name))) return undefined
  return {
    name: 'v2-product-unavailable',
    query: { feature: typeof to.meta.title === 'string' ? to.meta.title : '当前功能' },
  }
}
