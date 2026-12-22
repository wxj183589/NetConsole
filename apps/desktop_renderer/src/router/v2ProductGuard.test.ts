import { describe, expect, it } from 'vitest'

import { enforceV2ProductRoute } from './v2ProductGuard'

const route = (name: string, title = '设备档案') => ({ name, meta: { title }, query: {}, hash: '' }) as never

describe('V2 product route guard', () => {
  it('keeps the native integer product route and blocks unsupported mature pages', () => {
    expect(enforceV2ProductRoute(route('device-management'), true)).toEqual({
      name: 'device-management', query: { v2_product: '1' }, hash: '',
    })
    expect(enforceV2ProductRoute(route('device-archives'), true)).toEqual({
      name: 'v2-product-unavailable', query: { feature: '设备档案' },
    })
  })

  it('does not affect the mature non-V2 renderer', () => {
    expect(enforceV2ProductRoute(route('device-archives'), false)).toBeUndefined()
  })

  it('lands the product root on the mature device workspace and restores its product marker', () => {
    expect(enforceV2ProductRoute(route('dashboard'), true)).toEqual({
      name: 'device-management', query: { v2_product: '1' }, hash: '',
    })
  })

  it('keeps the authoritative product marker after a router URL change', () => {
    expect(enforceV2ProductRoute({ name: 'device-management', query: { tab: 'syslog' }, meta: {} } as never, true)).toEqual({
      name: 'device-management', query: { tab: 'syslog', v2_product: '1' }, hash: undefined,
    })
  })
})
