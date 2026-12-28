import { afterEach, describe, expect, it, vi } from 'vitest'
import { getV2CollectionHistory, getV2CollectionTaskStatus, getV2ImportedMrMeshHistory, getV2QuickPingHistoryRawEvidence } from './v2CollectionHistory'
import { decodeV2HistoryRawText } from './v2HistoryRawText'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => mocks)

afterEach(() => vi.unstubAllGlobals())

const rawScope = { siteId: '41', launchId: 'a'.repeat(32) }
const quickPingReference = { task_id: '9007199254740993', collection_id: '9007199254740994', sequence: 0,
  capture_launch_id: 'c'.repeat(32), receipt_sha256: 'b'.repeat(64) }

describe('Quick Ping History Raw evidence', () => {
  it.each([rawScope.launchId, quickPingReference.capture_launch_id])('reads the exact probe captured under launch %s', async captureLaunch => {
    const payload = new TextEncoder().encode('{"probe_sequence":0}')
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', payload))
    const digest = Array.from(hash, byte => byte.toString(16).padStart(2, '0')).join('')
    const fetchRaw = vi.fn(async (_path: string, _options: RequestInit) => new Response(payload, { headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': quickPingReference.receipt_sha256,
      'x-netconsole-raw-payload-sha256': digest,
    } }))
    vi.stubGlobal('fetch', fetchRaw)
    const signal = new AbortController().signal
    await expect(getV2QuickPingHistoryRawEvidence(rawScope, { ...quickPingReference, capture_launch_id: captureLaunch }, signal)).resolves.toEqual(payload)
    const [path, options] = fetchRaw.mock.calls[0]!
    const url = new URL(path, 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/quick-ping/history/9007199254740993/raw')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      site_id: '41', launch_id: rawScope.launchId, session_id: '9007199254740994', probe_sequence: '0',
      receipt_sha256: quickPingReference.receipt_sha256,
      ...(captureLaunch !== rawScope.launchId ? { prior_launch_id: captureLaunch } : {}),
    })
    expect(options).toMatchObject({ signal, redirect: 'error' })
  })

  it.each([{ capture_launch_id: undefined }, { sequence: 3 }, { collection_id: '0' }, { receipt_sha256: 'bad' }])(
    'rejects invalid exact probe proof %j before requesting bytes', async invalid => {
      const fetchRaw = vi.fn()
      vi.stubGlobal('fetch', fetchRaw)
      await expect(getV2QuickPingHistoryRawEvidence(rawScope, { ...quickPingReference, ...invalid })).rejects.toThrow('Raw')
      expect(fetchRaw).not.toHaveBeenCalled()
    },
  )

  it.each(['c'.repeat(64), quickPingReference.receipt_sha256])('refuses mismatched receipt or payload evidence', async receipt => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('tampered raw', { headers: {
      'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': receipt,
      'x-netconsole-raw-payload-sha256': 'd'.repeat(64),
    } })))
    await expect(getV2QuickPingHistoryRawEvidence(rawScope, quickPingReference)).rejects.toThrow('SHA-256')
  })
})

const emptyPage = () => ({
  site_id: 1, launch_id: 'a'.repeat(32), operation: 'SWITCH_LLDP', device_id: 4, address_id: 5,
  evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [],
})

describe('native collection History paging', () => {
  it('forwards the exact AC/FIT-AP address role into collection History scope', async () => {
    mocks.apiRequest.mockResolvedValue(emptyPage())
    await getV2CollectionHistory({
      siteId: '1', launchId: 'a'.repeat(32), operation: 'FIT_AP_OPTICAL',
      deviceId: '4', addressId: '5', role: 'BACKUP',
    })
    const query = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost').searchParams
    expect(query.get('device_id')).toBe('4')
    expect(query.get('address_id')).toBe('5')
    expect(query.get('role')).toBe('BACKUP')
  })

  it('narrows batch History lookup to the exact collection session', async () => {
    mocks.apiRequest.mockResolvedValue(emptyPage())
    await getV2CollectionHistory({
      siteId: '1', launchId: 'a'.repeat(32), operation: 'AC_FIT_AP_RESOURCES',
      deviceId: '4', addressId: '5', collectionId: '6', taskId: '7', role: 'BACKUP',
    })
    const query = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost').searchParams
    expect(query.get('collection_id')).toBe('6')
    expect(query.get('task_id')).toBe('7')
    expect(query.get('role')).toBe('BACKUP')
  })

  it('forwards the selected exact role into imported Mesh History scope', async () => {
    mocks.apiRequest.mockResolvedValue({
      ...emptyPage(), evidence: 'MACHINE_RETURN_RECONCILED', next_cursor: null,
    })
    await getV2ImportedMrMeshHistory({ siteId: '1', launchId: 'a'.repeat(32), deviceId: '4', addressId: '5', operation: 'MR_MESH_LINK', role: 'PRIMARY' },
      { afterObservedAtNs: '10', beforeObservedAtNs: '20' })
    const query = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost').searchParams
    expect(query.get('role')).toBe('PRIMARY')
  })
  it('forwards exact decimal timestamp and task cursor without numeric coercion', async () => {
    const scope = { siteId: '1', launchId: 'a'.repeat(32), operation: 'SWITCH_LLDP' as const, deviceId: '4', addressId: '5' }
    mocks.apiRequest.mockResolvedValue(emptyPage())
    const signal = new AbortController().signal
    await getV2CollectionHistory(scope, {
      afterObservedAtNs: '1760000000000000123', afterTaskId: '9007199254740993',
      beforeObservedAtNs: '1760000000000000124', limit: 2, signal,
    })
    const [uri, opts] = mocks.apiRequest.mock.calls.at(-1)!
    const query = new URL(uri, 'http://localhost').searchParams
    expect(query.get('after_observed_at_ns')).toBe('1760000000000000123')
    expect(query.get('after_task_id')).toBe('9007199254740993')
    expect(query.get('before_observed_at_ns')).toBe('1760000000000000124')
    expect(opts).toEqual({ signal, coalesce: false })
    await getV2CollectionHistory(scope)
    const firstQuery = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost').searchParams
    expect(firstQuery.get('after_observed_at_ns')).toBe('0')
    expect(firstQuery.has('after_task_id')).toBe(false)
  })

  it('normalizes compact numeric IDs and large decimal-string IDs without precision loss', async () => {
    mocks.apiRequest.mockResolvedValue({
      ...emptyPage(),
      site_id: 7, device_id: 17, address_id: 13,
      items: [{
        task_id: 21, session_id: '9007199254740993', site_id: 7, operation: 'SWITCH_LLDP',
        source_id: 31, generation_id: '9223372036854775807', device_id: 17, address_id: 13,
        role: 'PRIMARY', observed_at_ns: '1760000000000000123', outcome: 'OBSERVED', fact_count: 2,
        raw_receipt_sha256: 'b'.repeat(64), raw_file_id: 'raw-file', receipt_file_id: 'receipt-file',
        raw_locator: 'collection/raw-file',
      }],
      next_cursor: { observed_at_ns: '1760000000000000123', task_id: 22 },
    })

    const page = await getV2CollectionHistory({
      siteId: '7', launchId: 'a'.repeat(32), operation: 'SWITCH_LLDP', deviceId: '17', addressId: '13',
    })

    expect(page.site_id).toBe('7')
    expect(page.device_id).toBe('17')
    expect(page.address_id).toBe('13')
    expect(page.items[0]).toMatchObject({
      task_id: '21', session_id: '9007199254740993', site_id: '7', source_id: '31',
      generation_id: '9223372036854775807', device_id: '17', address_id: '13',
    })
    expect(page.next_cursor).toEqual({ observed_at_ns: '1760000000000000123', task_id: '22' })
  })

  it('rejects unsafe numeric IDs instead of accepting rounded JavaScript values', async () => {
    mocks.apiRequest.mockResolvedValue({
      ...emptyPage(),
      items: [{
        task_id: Number.MAX_SAFE_INTEGER + 1, session_id: 2, site_id: 1, operation: 'SWITCH_LLDP',
        source_id: null, generation_id: null, device_id: 4, address_id: 5, role: 'PRIMARY',
        observed_at_ns: '1760000000000000123', outcome: 'OBSERVED', fact_count: 0,
        raw_receipt_sha256: null, raw_file_id: null, receipt_file_id: null, raw_locator: null,
      }],
    })

    await expect(getV2CollectionHistory({
      siteId: '1', launchId: 'a'.repeat(32), operation: 'SWITCH_LLDP', deviceId: '4', addressId: '5',
    })).rejects.toThrow('History task_id')
  })

  it('normalizes compact and large IDs returned by collection task status', async () => {
    mocks.apiRequest.mockResolvedValue({
      site_id: 8, launch_id: 'a'.repeat(32), task_id: '9223372036854775807', session_id: 9,
      operation: 'HEARTBEAT', state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1, completed_at_ns: '1760000000000000123',
    })

    await expect(getV2CollectionTaskStatus({ siteId: '8', launchId: 'a'.repeat(32) }, '9223372036854775807'))
      .resolves.toMatchObject({ site_id: '8', task_id: '9223372036854775807', session_id: '9' })
  })
  it('decodes UTF-8 and H3C GB18030 Raw previews without replacement characters', () => {
    expect(decodeV2HistoryRawText(new TextEncoder().encode('交换机端口历史'))).toBe('交换机端口历史')
    expect(decodeV2HistoryRawText(new Uint8Array([0xd6, 0xd0, 0xce, 0xc4]))).toBe('中文')
  })
})
