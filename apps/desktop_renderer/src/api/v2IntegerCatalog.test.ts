import { afterEach, describe, expect, it, vi } from 'vitest'

import { getIntegerCatalogDevice, getIntegerRuntimeReady, listIntegerCatalogDevices } from './v2IntegerCatalog'

describe('V2 integer catalog API', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('uses the authenticated integer runtime paths and keeps the site scope in the URL', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => new Response(JSON.stringify(
      String(input).includes('/ready')
        ? { model: 'netconsole-v2-integer', schema_version: 1, site_id: 41, launch_id: 'a'.repeat(32), status: 'ready' }
        : { site_id: 41, items: [], next_cursor: null, has_more: false },
    ), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerRuntimeReady()
    await listIntegerCatalogDevices('41', { limit: 500, afterId: '7' })

    await getIntegerCatalogDevice('9007199254740993', '9007199254740994', {
      afterAddressId: '9007199254740995', signal: new AbortController().signal,
    })

    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      '/api/v2/integer/ready',
      '/api/v2/integer/catalog/devices?site_id=41&limit=500&after_id=7',
      '/api/v2/integer/catalog/devices/9007199254740994?site_id=9007199254740993&limit=100&after_address_id=9007199254740995',
    ])
  })
})
