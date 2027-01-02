import { afterEach, expect, it, vi } from 'vitest'
import { enrolledSyslogRawDownloadRequest, enrolledUnassociatedSyslogRawDownloadRequest, getCopySyslogHistory, getEnrolledSyslogHistory, getCopyUnassociatedSyslogHistory, getEnrolledUnassociatedSyslogHistory, type UnassociatedSyslogFact, type UnassociatedSyslogSelection, type SyslogReplaySelection, type CopySyslogPage } from './v2CopySyslogHistory'

const selection: SyslogReplaySelection = { siteId: '9007199254740993', launchId: 'e'.repeat(32), kind: 'SYSLOG', deviceId: '9007199254740994', addressId: '17', from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
const from = String(BigInt(Date.parse(selection.from)) * 1_000_000n)
const before = String(BigInt(Date.parse(selection.before)) * 1_000_000n)
const cursor = { received_ns: String(BigInt(from) + 123456789n), session_id: 7, raw_stream_id: '9007199254740995', sequence: 3 }
const row = { ...cursor, run_id: 3, segment_id: 5, transport: 'TCP', source_ip: '192.0.2.5', source_port: 514, parse_state: 'PARSED', format: 'RFC5424', priority: 13, message: '真实消息', reported_time_text: '2026-12-20T22:00:00Z', device_time_with_offset: null, device_id: selection.deviceId, address_id: 17, mapping_state: 'MAPPED' } as const
const page: CopySyslogPage = { model: 'netconsole-v2-integer', schema_version: 1, site_id: selection.siteId, launch_id: selection.launchId, device_id: selection.deviceId, address_id: 17, received_from_ns: from, received_before_ns: before, evidence: 'MANIFEST_BOUND_COMMITTED_FACTS', coverage: 'MAPPED_COMMITTED_FACTS_ONLY', items: [row], has_more: true, next_cursor: cursor }
const json = (value: unknown) => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
afterEach(() => vi.unstubAllGlobals())
it('retains native nanosecond time and exact integer seek cursor, and no role is inferred', async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(json(page)).mockResolvedValueOnce(json({ ...page, items: [{ ...row, received_ns: String(BigInt(cursor.received_ns) + 1n) }], has_more: false, next_cursor: null }))
  vi.stubGlobal('fetch', fetchMock)
  expect((await getCopySyslogHistory(selection, { limit: 1 })).items[0]).toEqual(row)
  await getCopySyslogHistory(selection, { limit: 1, after: cursor })
  const url = new URL(String(fetchMock.mock.calls[1]?.[0]), 'http://localhost')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({ received_from_ns: from, received_before_ns: before, after_received_ns: cursor.received_ns, after_raw_stream_id: cursor.raw_stream_id })
  expect(url.searchParams.has('role')).toBe(false)
})
it.each([{ ...page, coverage: 'COMPLETE' }, { ...page, items: [{ ...row, mapping_state: 'UNMAPPED' }] }, { ...page, items: [{ ...row, address_id: 19 }] }, { ...page, items: [{ ...row, received_ns: before }] }, { ...page, next_cursor: { ...cursor, received_ns: String(BigInt(cursor.received_ns) + 1n) } }])('rejects wrong mapping or malformed metadata without a legacy fallback', async response => {
  vi.stubGlobal('fetch', vi.fn(async () => json(response)))
  await expect(getCopySyslogHistory(selection, { limit: 1 })).rejects.toThrow('Syslog')
})

const unassociatedSelection: UnassociatedSyslogSelection = {siteId:selection.siteId,launchId:selection.launchId,
  sourceIp:'192.0.2.5',mappingState:'UNMAPPED',from:selection.from,before:selection.before}
const unassociatedRow = {...row,device_id:null,address_id:null,mapping_state:'UNMAPPED'}
const {device_id: _d,address_id: _a,...copyMeta} = page
const unassociatedPage = {...copyMeta,source_ip:unassociatedSelection.sourceIp,mapping_state:'UNMAPPED',
  coverage:'UNASSOCIATED_COMMITTED_FACTS_ONLY',items:[unassociatedRow]}
it('reads an exact unassociated source and state, preserves null identities and checked nanosecond cursor',async()=>{
  const fetchMock = vi.fn().mockResolvedValueOnce(json(unassociatedPage)).mockResolvedValueOnce(json({...unassociatedPage,
    items:[{...unassociatedRow,sequence:4}],has_more:false,next_cursor:null}))
  vi.stubGlobal('fetch',fetchMock)
  expect((await getCopyUnassociatedSyslogHistory(unassociatedSelection,{limit:1})).items[0]).toEqual(unassociatedRow)
  await getCopyUnassociatedSyslogHistory(unassociatedSelection,{limit:1,after:cursor})
  const url = new URL(String(fetchMock.mock.calls[1]?.[0]),'http://localhost')
  expect(url.pathname).toContain('syslog-unassociated-facts')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({source_ip:'192.0.2.5',mapping_state:'UNMAPPED',after_received_ns:cursor.received_ns,after_sequence:'3'})
  expect(url.searchParams.has('device_id')).toBe(false)
  expect(url.searchParams.has('address_id')).toBe(false)
})
it.each([{...unassociatedPage,coverage:'COMPLETE'}, {...unassociatedPage,items:[{...unassociatedRow,device_id:17}]},
  {...unassociatedPage,items:[{...unassociatedRow,source_ip:'192.0.2.6'}]}, {...unassociatedPage,mapping_state:'AMBIGUOUS'},
  {...unassociatedPage,next_cursor:{...cursor,sequence:4}}])('rejects copied unassociated page with changed source, identity, state or cursor',async response=>{
  vi.stubGlobal('fetch',vi.fn(async()=>json(response)))
  await expect(getCopyUnassociatedSyslogHistory(unassociatedSelection,{limit:1})).rejects.toThrow('Syslog')
})

it('enrolled Syslog accepts only native Tasks/Raw/Facts reconciliation evidence', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...page, evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' })))
  expect((await getEnrolledSyslogHistory(selection, {limit:1})).items).toEqual([row])
  vi.stubGlobal('fetch', vi.fn(async () => json(page)))
  await expect(getEnrolledSyslogHistory(selection, {limit:1})).rejects.toThrow('Syslog')
})

it('builds a fixed Save As request from one enrolled Syslog row and its exact Raw receipt', () => {
  const evidenceRow = { ...row, origin: 'MACHINE_RETURN' as const,
    raw_evidence: { size: 4, sha256: 'f'.repeat(64), segment_receipt_sha256: 'a'.repeat(64) } }
  const request = enrolledSyslogRawDownloadRequest({ ...selection, transport: 'TCP', keyword: '真实' }, evidenceRow,
    { after: { ...cursor, sequence: 2 }, limit: 1 })
  expect(request).toMatchObject({
    apiPath: '/api/v2/integer/history-index/syslog-facts',
    query: {
      site_id: selection.siteId, requested_launch_id: selection.launchId, device_id: selection.deviceId, address_id: selection.addressId,
      received_from_ns: from, received_before_ns: before, transport: 'TCP', keyword: '真实', after_sequence: '2',
      raw_run_id: '3', raw_segment_id: '5', raw_session_id: '7', raw_stream_id: cursor.raw_stream_id,
      raw_sequence: '3', raw_received_ns: cursor.received_ns, raw_origin: 'MACHINE_RETURN',
      raw_sha256: 'f'.repeat(64), segment_receipt_sha256: 'a'.repeat(64),
    },
    expectedSizeBytes: 4, expectedSha256: 'f'.repeat(64),
  })
  expect(request.suggestedName).toMatch(/^[A-Za-z0-9._-]+\.raw$/)
  expect(() => enrolledSyslogRawDownloadRequest(selection, { ...evidenceRow, raw_evidence: undefined })).toThrow('Syslog')
  expect(() => enrolledSyslogRawDownloadRequest(selection, { ...evidenceRow, origin: undefined })).toThrow('Syslog')
  expect(() => enrolledSyslogRawDownloadRequest(selection, { ...evidenceRow, device_id: '18' })).toThrow('Syslog')
})

it('binds unassociated Raw Save As to the exact source, saved state, page and row', () => {
  const observation: UnassociatedSyslogFact = { ...unassociatedRow, mapping_state: 'UNMAPPED', origin: 'MACHINE_RETURN',
    raw_evidence: { size: 4, sha256: 'f'.repeat(64), segment_receipt_sha256: 'a'.repeat(64) } }
  const after = { ...cursor, sequence: 2 }
  expect(enrolledUnassociatedSyslogRawDownloadRequest(unassociatedSelection, observation, { after, limit: 1 })).toMatchObject({
    apiPath: '/api/v2/integer/history-index/syslog-facts', expectedSizeBytes: 4, expectedSha256: 'f'.repeat(64),
    query: { source_ip: observation.source_ip, mapping_state: 'UNMAPPED', after_sequence: '2', raw_sequence: '3',
      raw_session_id: '7', raw_segment_id: '5', raw_origin: 'MACHINE_RETURN', segment_receipt_sha256: 'a'.repeat(64) },
  })
  const request = enrolledUnassociatedSyslogRawDownloadRequest(unassociatedSelection, observation)
  expect(request.query).not.toHaveProperty('device_id')
  expect(request.query).not.toHaveProperty('address_id')
  expect(() => enrolledUnassociatedSyslogRawDownloadRequest(unassociatedSelection, observation, { after: cursor })).toThrow('Syslog')
  for (const changes of [{ source_ip: '192.0.2.6' }, { mapping_state: 'AMBIGUOUS' as const }, { raw_evidence: undefined }]) {
    expect(() => enrolledUnassociatedSyslogRawDownloadRequest(unassociatedSelection, { ...observation, ...changes })).toThrow('Syslog')
  }
})

it.each([
  { read: getCopySyslogHistory, evidence: 'MANIFEST_BOUND_COMMITTED_FACTS' },
  { read: getEnrolledSyslogHistory, evidence: 'ENROLLED_TASKS_RAW_FACTS_RECONCILED' },
])('binds optional Syslog run and session filters for $evidence', async ({ read, evidence }) => {
  const filteredSelection = { ...selection, runId: '3', sessionId: '7' }
  const filteredPage = { ...page, evidence, run_id: 3, session_id: 7 }
  const fetchMock = vi.fn(async (_input: RequestInfo | URL) => json(filteredPage))
  vi.stubGlobal('fetch', fetchMock)
  expect((await read(filteredSelection, { limit: 1 })).items).toEqual([row])
  const url = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://localhost')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({ run_id: '3', session_id: '7' })

  vi.stubGlobal('fetch', vi.fn(async () => json({ ...filteredPage, session_id: 8 })))
  await expect(read(filteredSelection, { limit: 1 })).rejects.toThrow('范围或证据')
  const invalidSelection = { ...selection, runId: '0' }
  const invalidFetch = vi.fn()
  vi.stubGlobal('fetch', invalidFetch)
  await expect(read(invalidSelection)).rejects.toThrow('查询范围无效')
  expect(invalidFetch).not.toHaveBeenCalled()
})


it('verifies enrolled unassociated return provenance without inventing device/address IDs', async () => {
  const returned={...unassociatedRow,origin:'MACHINE_RETURN'}
  vi.stubGlobal('fetch',vi.fn(async()=>json({...unassociatedPage,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',items:[returned]})))
  expect((await getEnrolledUnassociatedSyslogHistory(unassociatedSelection,{limit:1})).items).toEqual([returned])
  await expect(getCopyUnassociatedSyslogHistory(unassociatedSelection,{limit:1})).rejects.toThrow('Syslog')
  vi.stubGlobal('fetch',vi.fn(async()=>json({...unassociatedPage,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',items:[{...returned,device_id:17}]})))
  await expect(getEnrolledUnassociatedSyslogHistory(unassociatedSelection,{limit:1})).rejects.toThrow('Syslog')
})

it('rejects conversion evidence and origins in production Syslog history', async () => {
  const migrated = {...unassociatedRow, origin:'LEGACY_WMESH_CONVERSION', run_id:7, session_id:7, raw_stream_id:7, segment_id:1}
  const migratedPage = {...unassociatedPage, items:[migrated], evidence:'ENROLLED_UNASSOCIATED_RAW_FACTS_RECONCILED', has_more:false, next_cursor:null}
  vi.stubGlobal('fetch',vi.fn(async()=>json(migratedPage)))
  await expect(getEnrolledUnassociatedSyslogHistory(unassociatedSelection)).rejects.toThrow('Syslog')
  await expect(getCopyUnassociatedSyslogHistory(unassociatedSelection)).rejects.toThrow('Syslog')
  vi.stubGlobal('fetch',vi.fn(async()=>json({...migratedPage,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})))
  await expect(getEnrolledUnassociatedSyslogHistory(unassociatedSelection)).rejects.toThrow('Syslog')
  vi.stubGlobal('fetch',vi.fn(async()=>json({...page,items:[{...row,origin:migrated.origin}],evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED'})))
  await expect(getEnrolledSyslogHistory(selection,{limit:1})).rejects.toThrow('Syslog')
})

it('preserves verified original radio event metadata and rejects inconsistent event identity',async()=>{
  const classified={...row,origin:'MACHINE_RETURN',radio_event:{state:'PARSED',family:'WMESH',event_type:'MESH_LINKUP',peer_mac:'0200-0000-0001',reported_rssi:25}}
  const envelope={...page,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',items:[classified]}
  vi.stubGlobal('fetch',vi.fn(async()=>json(envelope)))
  expect((await getEnrolledSyslogHistory(selection,{limit:1})).items[0]).toEqual(classified)
  vi.stubGlobal('fetch',vi.fn(async()=>json({...envelope,items:[{...classified,radio_event:{...classified.radio_event,event_type:'IFNET_PHY_UPDOWN'}}]})))
  await expect(getEnrolledSyslogHistory(selection,{limit:1})).rejects.toThrow('Syslog')
})

it('checks literal committed message and protocol across exact enrolled keyset pages',async()=>{
  const filtered:SyslogReplaySelection={...selection,transport:'TCP',keyword:'真实%_'}
  const matched={...row,message:'真实%_日志'}
  const envelope={...page,evidence:'ENROLLED_TASKS_RAW_FACTS_RECONCILED',filter:{transport:'TCP',keyword:'真实%_'},items:[matched]}
  const fetchMock=vi.fn().mockResolvedValueOnce(json(envelope)).mockResolvedValueOnce(json({...envelope,
    items:[{...matched,sequence:4}],has_more:false,next_cursor:null}))
  vi.stubGlobal('fetch',fetchMock)
  expect((await getEnrolledSyslogHistory(filtered,{limit:1})).items).toEqual([matched])
  await getEnrolledSyslogHistory(filtered,{limit:1,after:cursor})
  const url=new URL(String(fetchMock.mock.calls[1]?.[0]),'http://localhost')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({transport:'TCP',keyword:'真实%_',after_sequence:'3'})
  for(const wrong of [{...envelope,filter:{transport:'UDP',keyword:'真实%_'}},{...envelope,filter:undefined},
    {...envelope,items:[{...matched,message:'真实XY日志'}]},{...envelope,items:[{...matched,transport:'UDP'}]}]) {
    vi.stubGlobal('fetch',vi.fn(async()=>json(wrong)))
    await expect(getEnrolledSyslogHistory(filtered,{limit:1})).rejects.toThrow('Syslog')
  }
  await expect(getCopySyslogHistory(filtered,{limit:1})).rejects.toThrow('Syslog')
})
