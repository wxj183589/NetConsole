import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiRequestMock = vi.hoisted(() => vi.fn())

vi.mock('./client', () => ({ apiRequest: apiRequestMock }))

import {
  applySiteRetention,
  getActiveSiteRuntimeContext,
  getActiveSiteRuntimeDatabaseStatus,
  getLatestSiteRetention,
  scanSiteRetention,
} from './siteStorage'

describe('site storage retention API', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiRequestMock.mockResolvedValue({})
  })

  it('uses encoded site ids and server-issued scan tokens', async () => {
    await scanSiteRetention('line/12')
    await getLatestSiteRetention('line/12')
    await applySiteRetention('line/12', 'a'.repeat(64), ['candidate-1'])

    expect(apiRequestMock).toHaveBeenNthCalledWith(
      1,
      '/api/v1/sites/line%2F12/retention/scan',
      { method: 'POST' },
    )
    expect(apiRequestMock).toHaveBeenNthCalledWith(
      2,
      '/api/v1/sites/line%2F12/retention/latest',
    )
    expect(apiRequestMock).toHaveBeenNthCalledWith(
      3,
      '/api/v1/sites/line%2F12/retention/apply',
      {
        method: 'POST',
        body: JSON.stringify({
          scan_token: 'a'.repeat(64),
          candidate_ids: ['candidate-1'],
          confirmed: true,
          authorization_token: 'SITE_RETENTION_APPLY_AUTHORIZED',
        }),
      },
    )
  })

  it('loads the lightweight active-site runtime context', async () => {
    await getActiveSiteRuntimeContext()

    expect(apiRequestMock).toHaveBeenCalledWith('/api/v1/sites/runtime-context')
  })

  it('loads the active-site primary database status', async () => {
    await getActiveSiteRuntimeDatabaseStatus()

    expect(apiRequestMock).toHaveBeenCalledWith('/api/v1/sites/runtime-context/database')
  })
})

describe('site return authority wire contract', () => {
  it('sends the same explicit authority to preview and import without changing the ordinary route', async () => {
    apiRequestMock.mockClear().mockResolvedValue({})
    const { inspectSitePackage, importSite } = await import('./siteStorage')
    const pin = {
      package_sha256: 'a'.repeat(64),
      site_uuid: '11111111-1111-4111-8111-111111111111',
      baseline_id: '22222222-2222-4222-8222-222222222222',
      source_package_id: '33333333-3333-4333-8333-333333333333',
    }
    const signal = new AbortController().signal
    await inspectSitePackage('return.ncresult', 'receiver', pin, signal)
    await importSite({ package_path: 'return.ncresult', site_id: 'receiver', return_authority: pin })
    await inspectSitePackage('return.zip')
    await importSite({ package_path: 'return.zip', site_id: 'new' })

    expect(apiRequestMock).toHaveBeenNthCalledWith(1, '/api/v1/sites/import/inspect', {
      method: 'POST', signal,
      body: JSON.stringify({ package_path: 'return.ncresult', target_site_id: 'receiver', return_authority: pin }),
    })
    expect(apiRequestMock).toHaveBeenNthCalledWith(2, '/api/v1/sites/import', {
      method: 'POST',
      body: JSON.stringify({ package_path: 'return.ncresult', site_id: 'receiver', return_authority: pin, authorization_token: 'SITE_IMPORT_AUTHORIZED' }),
    })
    expect(apiRequestMock).toHaveBeenNthCalledWith(3, '/api/v1/sites/import/inspect', {
      method: 'POST', body: JSON.stringify({ package_path: 'return.zip', target_site_id: '' }),
    })
    expect(apiRequestMock).toHaveBeenNthCalledWith(4, '/api/v1/sites/import', {
      method: 'POST', body: JSON.stringify({ package_path: 'return.zip', site_id: 'new', authorization_token: 'SITE_IMPORT_AUTHORIZED' }),
    })
  })
})
