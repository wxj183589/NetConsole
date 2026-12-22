import type { RouteLocationNormalized, RouteLocationRaw } from 'vue-router'

import { getRuntimeConfig } from '../platform/runtime'

const V2_PRODUCT_ROUTES = new Set(['device-management', 'v2-product-unavailable'])

export function isV2ProductMode(): boolean {
  return Boolean(getRuntimeConfig().integerPersistentReadOnly)
}

export function enforceV2ProductRoute(
  to: RouteLocationNormalized,
  v2Product = isV2ProductMode(),
): RouteLocationRaw | undefined {
  if (!v2Product || !to.name) return undefined
  if (String(to.name) === 'dashboard') {
    return {
      name: 'device-management',
      query: { ...to.query, v2_product: '1' },
      hash: to.hash,
    }
  }
  if (String(to.name) === 'device-management') {
    if (to.query.v2_product === '1') return undefined
    return {
      name: 'device-management',
      query: { ...to.query, v2_product: '1' },
      hash: to.hash,
    }
  }
  if (V2_PRODUCT_ROUTES.has(String(to.name))) return undefined
  return {
    name: 'v2-product-unavailable',
    query: { feature: typeof to.meta.title === 'string' ? to.meta.title : '当前功能' },
  }
}
