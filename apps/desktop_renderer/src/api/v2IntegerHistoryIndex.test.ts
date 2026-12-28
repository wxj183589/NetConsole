import { afterEach, expect, it, vi } from 'vitest'
import { getIntegerHistoryIndex, getIntegerHistoryIndexScope, getCopyHeartbeatFact, getEnrolledHeartbeatFact, getEnrolledHeartbeatRawEvidence, historyScopeMatches, exactHistoryReceiptTime, type HistoryIndexItem, type HistoryIndexPage, type HistorySelection } from './v2IntegerHistoryIndex'

const selection: HistorySelection = { siteId: '9007199254740993', launchId: 'a'.repeat(32), kind: 'QUICK_PING',
  deviceId: '9007199254740995', addressId: '13', role: 'BACKUP', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
const sample: HistoryIndexItem = { session_id: '9223372036854775807', run_id: null, sequence: 0, task_id: 6, capture_launch_id: 'b'.repeat(32), source_id: 4, generation_id: 5,
  device_id: selection.deviceId, address_id: 13, role: 'BACKUP', received_at: '2026-12-21T08:00:00.123+08:00', received_utc: '2026-12-21T00:00:00.123Z',
  vehicle_location: { status: 'MATCHED', vehicle_id: 18, fleet_code: '车组18' } }
const cursor = { received_utc: sample.received_utc, collection_id: sample.session_id!, sequence: 0 }
const page: HistoryIndexPage = { site_id: selection.siteId, launch_id: selection.launchId, kind: selection.kind, device_id: selection.deviceId, address_id: 13, role: 'BACKUP',
  received_from: selection.from, received_before: selection.before, collection_id: null, evidence: 'COMMITTED_FACT_METADATA_ONLY', coverage: 'RAW_ONLY_OR_MISSING_NOT_ENUMERATED', items: [sample], has_more: true, next_cursor: cursor }
const json = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
afterEach(() => vi.unstubAllGlobals())
it('guards the actual site and launch without inventing a scope or coercing unsafe numeric IDs', () => {
  expect(historyScopeMatches({ site_id: selection.siteId, launch_id: selection.launchId }, selection)).toBe(true)
  expect(historyScopeMatches({ site_id: Number(selection.siteId), launch_id: selection.launchId }, selection)).toBe(false)
  expect(historyScopeMatches({ site_id: selection.siteId, launch_id: 'c'.repeat(32) }, selection)).toBe(false)
  expect(historyScopeMatches({ site_id: 41, launch_id: selection.launchId }, selection)).toBe(false)
})

it('uses the authenticated native range and exact 64-bit cursor without reducing IDs through JS number', async () => {
  const nextSample = { ...sample, sequence: 1 }
  const fetchMock = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ ...page, items: [nextSample], has_more: false, next_cursor: null }))
  vi.stubGlobal('fetch', fetchMock)
  expect((await getIntegerHistoryIndex(selection, { limit: 1 })).items).toEqual([sample])
  expect((await getIntegerHistoryIndex(selection, { after: cursor, limit: 1 })).items).toEqual([nextSample])
  const url = new URL(String(fetchMock.mock.calls[1]?.[0]), 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/history-index')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({ site_id: selection.siteId, device_id: selection.deviceId,
    after_collection_id: sample.session_id, after_sequence: '0', requested_launch_id: selection.launchId, received_before: selection.before })
  expect(fetchMock.mock.calls[1]?.[1]?.method).toBeUndefined()
})

it('allows real heartbeat index entries without inventing capture launch or task identity', async () => {
  const heartbeat = { ...sample, run_id: 5, session_id: null, task_id: null, capture_launch_id: null, sequence: 1 }
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...page, kind: 'HEARTBEAT', items: [heartbeat], has_more: false, next_cursor: null })))
  expect((await getIntegerHistoryIndex({ ...selection, kind: 'HEARTBEAT' })).items[0]?.capture_launch_id).toBeNull()
})

it.each([
  { ...page, launch_id: 'c'.repeat(32) },
  { ...page, role: 'PRIMARY' },
  { ...page, items: [{ ...sample, received_utc: selection.before }] },
  { ...page, items: [{ ...sample, device_id: 101 }] },
  { ...page, items: [{ ...sample, vehicle_location: { status: 'MATCHED', vehicle_id: null, fleet_code: '车组18' } }] },
  { ...page, next_cursor: { ...cursor, collection_id: 8 } },
  { ...page, coverage: 'COMPLETE' },
])('rejects mismatched history metadata rather than fabricating missing facts', async bad => {
  vi.stubGlobal('fetch', vi.fn(async () => json(bad)))
  await expect(getIntegerHistoryIndex(selection, { limit: 1 })).rejects.toThrow('历史')
})

it('rejects stale duplicate cursor and invalid date windows before displaying data', async () => {
  const fetchMock = vi.fn(async () => json(page))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHistoryIndex({ ...selection, before: selection.from })).rejects.toThrow('历史')
  expect(fetchMock).not.toHaveBeenCalled()
  await expect(getIntegerHistoryIndex(selection, { after: cursor, limit: 1 })).rejects.toThrow('顺序')
})

const heartbeatSelection: HistorySelection = { ...selection, kind: 'HEARTBEAT' }
const hbRow: HistoryIndexItem = { ...sample, session_id: null, task_id: null, capture_launch_id: null, run_id: 3, sequence: 12 }
const heartbeatFactResponse = { model: 'netconsole-v2-integer', schema_version: 1, site_id: selection.siteId, launch_id: selection.launchId,
  run_id: hbRow.run_id, sequence: hbRow.sequence, source_id: hbRow.source_id, generation_id: hbRow.generation_id,
  device_id: hbRow.device_id, address_id: hbRow.address_id, role: hbRow.role, received_utc: hbRow.received_utc, evidence: 'MANIFEST_BOUND_COMMITTED_FACTS',
  fact: { received_at: hbRow.received_at, probe_sequence: 0, outcome: 'REPLY', rtt_ms: 2.5, timeout_ms: 100, observed_target: '10.0.0.3' } }
it('uses only exact indexed Heartbeat identity to read manifest-bound copy fact', async () => {
  const fetchMock = vi.fn(async () => json(heartbeatFactResponse)); vi.stubGlobal('fetch', fetchMock)
  expect(await getCopyHeartbeatFact(heartbeatSelection, hbRow)).toEqual(heartbeatFactResponse.fact)
  const [url] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL]
  expect(new URL(String(url), 'http://localhost').pathname).toBe('/api/v2/integer/history-index/heartbeat-fact')
  expect(String(url)).not.toContain('capture_launch_id')
})
it.each([{ ...heartbeatFactResponse, sequence: 13 }, { ...heartbeatFactResponse, evidence: 'RAW_VERIFIED' }, { ...heartbeatFactResponse, fact: { ...heartbeatFactResponse.fact, rtt_ms: null } }])('rejects unbound or false copy heartbeat detail', async response => {
  vi.stubGlobal('fetch', vi.fn(async () => json(response))); await expect(getCopyHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

it('discovers only the bound existing approval, and gracefully allows an empty grant', async () => {
  const {site_id, launch_id, kind, device_id, address_id, role, received_from, received_before} = page
  const fetchMock = vi.fn().mockResolvedValueOnce(json({site_id, launch_id, kind, device_id, address_id, role, received_from, received_before})).mockResolvedValueOnce(json({}))
  vi.stubGlobal('fetch', fetchMock)
  const binding = {siteId: selection.siteId, launchId: selection.launchId}
  expect(await getIntegerHistoryIndexScope(binding)).toEqual(selection)
  expect(await getIntegerHistoryIndexScope(binding)).toBeUndefined()
  const url = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/history-index/scope')
  expect(Object.fromEntries(url.searchParams)).toEqual({site_id, requested_launch_id: launch_id})
})
it('rejects scope discovery from another launch', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({...page, launch_id: 'c'.repeat(32)})))
  await expect(getIntegerHistoryIndexScope(selection)).rejects.toThrow('已登记历史范围无效')
})


it.each([
  ['2026-12-21T08:00:00.123+08:00', '2026-12-21T00:00:00.123Z', true],
  ['2026-12-20T19:00:00.1-05:00', '2026-12-21T00:00:00.100Z', true],
  ['2026-12-21T00:00:00Z', '2026-12-21T00:00:00.000Z', true],
  ['2026-02-30T00:00:00Z', '2026-03-02T00:00:00.000Z', false],
  ['2026-12-21T00:00:00.1239Z', '2026-12-21T00:00:00.123Z', false],
  ['2026-12-21T00:00:00-00:00', '2026-12-21T00:00:00.000Z', false],
  ['2026-12-21T24:00:00Z', '2026-12-22T00:00:00.000Z', false],
  ['0000-01-01T00:00:00Z', '0000-01-01T00:00:00.000Z', false],
])('matches only exact native offset-aware millisecond timestamps', (original, utc, expected) => {
  expect(exactHistoryReceiptTime(original, utc)).toBe(expected)
})

it('rejects a returned index row whose sub-millisecond text Date.parse would truncate', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...page, items: [{ ...sample, received_at: '2026-12-21T08:00:00.1234+08:00' }] })))
  await expect(getIntegerHistoryIndex(selection, { limit: 1 })).rejects.toThrow('历史记录身份或时间无效')
})

it('rejects a copied Heartbeat fact with an altered original receipt timezone even when the absolute instant matches', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, fact: { ...heartbeatFactResponse.fact, received_at: hbRow.received_utc } })))
  await expect(getCopyHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

it('rejects a late index page even if the response transport ignores cancellation', async () => {
  let resolve!: (value: Response) => void
  const transport = new Promise<Response>(done => { resolve = done })
  vi.stubGlobal('fetch', vi.fn(() => transport))
  const controller = new AbortController()
  const pending = getIntegerHistoryIndex(selection, { limit: 1, signal: controller.signal })
  controller.abort()
  resolve(json(page))
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
})

it('requires exact enrolled Tasks/Raw/Facts evidence, never copy-only evidence', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).resolves.toEqual(heartbeatFactResponse.fact)
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, evidence: 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED' })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).resolves.toEqual({ ...heartbeatFactResponse.fact, machine_return: true })
  await expect(getCopyHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
  vi.stubGlobal('fetch', vi.fn(async () => json(heartbeatFactResponse)))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

const nativeReceipt = 'c'.repeat(64)

it('accepts the selected Raw receipt from a reconciled native Heartbeat fact', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse,
    evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', raw_receipt_sha256: nativeReceipt,
  })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).resolves.toEqual({ ...heartbeatFactResponse.fact, raw_receipt_sha256: nativeReceipt })
})

it.each([null, 'bad'])('rejects a malformed native Heartbeat receipt (%s)', async receipt => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse,
    evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', raw_receipt_sha256: receipt,
  })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

it('rejects a Raw receipt offered by either non-native Heartbeat source', async () => {
  const response = { ...heartbeatFactResponse, raw_receipt_sha256: nativeReceipt }
  vi.stubGlobal('fetch', vi.fn(async () => json(response)))
  await expect(getCopyHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...response, evidence: 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED' })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

async function heartbeatRawResponse(payload: string, headers: HeadersInit = {}, status = 200) {
  const bytes = new TextEncoder().encode(payload)
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  const payloadHash = Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('')
  return new Response(bytes, { status, headers: {
    'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': nativeReceipt,
    'x-netconsole-raw-payload-sha256': payloadHash, ...headers,
  } })
}

it('reads the bound Heartbeat bytes by exact stored IDs and receipt time', async () => {
  const selected = { ...hbRow, run_id: '9223372036854775807' }
  const signal = new AbortController().signal
  const payload = '{"resp":{"host":"10.0.0.3","seq":12,"rtt":2.5}}'
  const fetchRaw = vi.fn(async (_path: string, _options: RequestInit) => heartbeatRawResponse(payload))
  vi.stubGlobal('fetch', fetchRaw)
  await expect(getEnrolledHeartbeatRawEvidence({ ...heartbeatSelection, collectionId: selected.run_id }, selected, nativeReceipt, signal))
    .resolves.toEqual(new TextEncoder().encode(payload))
  const [path, options] = fetchRaw.mock.calls[0]!
  const url = new URL(path, 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/history-index/heartbeat-fact/raw')
  expect(Object.fromEntries(url.searchParams)).toEqual({
    site_id: selection.siteId, requested_launch_id: selection.launchId, run_id: selected.run_id, sequence: '12',
    source_id: '4', generation_id: '5', device_id: selection.deviceId, address_id: '13', role: 'BACKUP',
    received_utc: selected.received_utc, receipt_sha256: nativeReceipt,
  })
  expect(options).toMatchObject({ signal, redirect: 'error' })
})

it.each<{ payload?: string; headers?: Record<string, string>; status?: number }>([
  { headers: { 'cache-control': 'public' } },
  { headers: { 'x-netconsole-raw-receipt-sha256': 'e'.repeat(64) } },
  { headers: { 'x-netconsole-raw-payload-sha256': 'e'.repeat(64) } },
  { payload: '' }, { payload: 'x'.repeat(64 * 1024 + 1) }, { status: 403 },
])('rejects invalid Heartbeat Raw bytes or response metadata', async ({ payload, headers, status }) => {
  vi.stubGlobal('fetch', vi.fn(async () => heartbeatRawResponse(payload ?? 'verified payload', headers, status)))
  await expect(getEnrolledHeartbeatRawEvidence(heartbeatSelection, hbRow, nativeReceipt)).rejects.toThrow('Raw')
})

it('fails before transport if the Heartbeat Raw selection is out of scope or lacks an exact receipt', async () => {
  const fetchRaw = vi.fn()
  vi.stubGlobal('fetch', fetchRaw)
  await expect(getEnrolledHeartbeatRawEvidence({ ...heartbeatSelection, collectionId: '4' }, hbRow, nativeReceipt)).rejects.toThrow('Heartbeat')
  await expect(getEnrolledHeartbeatRawEvidence(heartbeatSelection, { ...hbRow, received_utc: selection.before }, nativeReceipt)).rejects.toThrow('Heartbeat')
  await expect(getEnrolledHeartbeatRawEvidence(heartbeatSelection, hbRow, 'bad')).rejects.toThrow('Raw')
  expect(fetchRaw).not.toHaveBeenCalled()
})

it('rejects an aborted Heartbeat Raw read even if the transport responds', async () => {
  let resolve!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(done => { resolve = done })))
  const controller = new AbortController()
  const pending = getEnrolledHeartbeatRawEvidence(heartbeatSelection, hbRow, nativeReceipt, controller.signal)
  const response = await heartbeatRawResponse('verified payload')
  controller.abort()
  resolve(response)
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
})

const returnedOrigin = { origin_run_id: '9007199254740992', origin_slot_sequence: 4 }
const returnedEvidence = 'ENROLLED_MACHINE_RETURN_RAW_FACTS_RECONCILED'
it('decodes only a valid pair from a reconciled machine return', async () => {
  const fact = { ...heartbeatFactResponse.fact, ...returnedOrigin }
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, evidence: returnedEvidence, fact })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).resolves.toEqual({ ...fact, machine_return: true })
})

it.each([
  { origin_run_id: 1 }, { origin_slot_sequence: 1 }, { ...returnedOrigin, origin_run_id: null },
  { ...returnedOrigin, origin_run_id: 9007199254740992 }, { ...returnedOrigin, origin_run_id: '01' },
  { ...returnedOrigin, origin_slot_sequence: 0 }, { ...returnedOrigin, origin_slot_sequence: true },
])('rejects incomplete or invalid origin IDs', async origin => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, evidence: returnedEvidence, fact: { ...heartbeatFactResponse.fact, ...origin } })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

it('rejects origin IDs on native and copy facts, and a wire-supplied return flag', async () => {
  const fact = { ...heartbeatFactResponse.fact, ...returnedOrigin }
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED', fact })))
  await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, fact })))
  await expect(getCopyHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, fact: { ...heartbeatFactResponse.fact, machine_return: true } })))
  await expect(getCopyHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
})

it.each([false, 'invalid', [], { ...heartbeatFactResponse.fact, ...returnedOrigin, raw_locator: 'unexpected' }])(
  'fails closed on malformed fact bodies and unknown fields', async fact => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ ...heartbeatFactResponse, evidence: returnedEvidence, fact })))
    await expect(getEnrolledHeartbeatFact(heartbeatSelection, hbRow)).rejects.toThrow('Heartbeat')
  },
)

it('adds exact collection_id to the history query and requires the same returned scope', async () => {
  const scoped = { ...selection, collectionId: '9223372036854775800' }
  const scopedPage = { ...page, items: [{ ...sample, session_id: scoped.collectionId }], collection_id: scoped.collectionId, has_more: false, next_cursor: null }
  const fetchMock = vi.fn(async (_input: RequestInfo | URL) => json(scopedPage))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHistoryIndex(scoped, { limit: 1 })).resolves.toEqual(scopedPage)
  const url = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://localhost')
  expect(url.searchParams.get('collection_id')).toBe('9223372036854775800')
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...scopedPage, collection_id: null })))
  await expect(getIntegerHistoryIndex(scoped, { limit: 1 })).rejects.toThrow('历史响应')
})

it('rejects an invalid collection_id before transport', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHistoryIndex({ ...selection, collectionId: '0' }, { limit: 1 })).rejects.toThrow('筛选无效')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('preserves the selected Heartbeat run across ordered receive-time pages', async () => {
  const scoped = { ...heartbeatSelection, collectionId: '9007199254740993' }
  const first = { ...hbRow, run_id: scoped.collectionId }
  const next = { ...first, sequence: 13 }
  const after = { received_utc: first.received_utc, collection_id: first.run_id, sequence: first.sequence }
  const envelope = { ...page, kind: 'HEARTBEAT', collection_id: scoped.collectionId }
  const fetchMock = vi.fn().mockResolvedValueOnce(json({ ...envelope, items: [first], next_cursor: after }))
    .mockResolvedValueOnce(json({ ...envelope, items: [next], has_more: false, next_cursor: null }))
  vi.stubGlobal('fetch', fetchMock)
  expect((await getIntegerHistoryIndex(scoped, { limit: 1 })).items).toEqual([first])
  expect((await getIntegerHistoryIndex(scoped, { limit: 1, after })).items).toEqual([next])
  const other = { ...next, run_id: '9007199254740994' }
  fetchMock.mockResolvedValueOnce(json({ ...envelope, items: [other], has_more: false, next_cursor: null }))
  await expect(getIntegerHistoryIndex(scoped, { limit: 1, after })).rejects.toThrow('历史')
})

it('does not use a cursor from another Heartbeat run to paginate a filtered selection', async () => {
  const fetchMock = vi.fn(async () => json({ ...page, kind: 'HEARTBEAT', collection_id: '3', items: [], has_more: false, next_cursor: null }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getIntegerHistoryIndex({ ...heartbeatSelection, collectionId: '3' }, {
    after: { received_utc: hbRow.received_utc, collection_id: 4, sequence: hbRow.sequence },
  })).rejects.toThrow('游标')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('does not fetch verified evidence for a Heartbeat row outside the selected run', async () => {
  const fetchMock = vi.fn(async () => json({ ...heartbeatFactResponse, evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(getEnrolledHeartbeatFact({ ...heartbeatSelection, collectionId: '4' }, hbRow)).rejects.toThrow('Heartbeat')
  expect(fetchMock).not.toHaveBeenCalled()
  await expect(getEnrolledHeartbeatFact({ ...heartbeatSelection, collectionId: '3' }, hbRow)).resolves.toEqual(heartbeatFactResponse.fact)
})
