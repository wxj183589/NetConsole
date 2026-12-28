import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  getIntegerSyslogConfig, getIntegerSyslogHistory, getIntegerSyslogHistoryScope, getIntegerSyslogReadback, getIntegerSyslogStatus, integerSyslogHistoryRawDownloadRequest,
  reopenIntegerSyslog, restartIntegerSyslogConfig, stopIntegerSyslog,
} from './v2IntegerSyslog'

describe('V2 integer Syslog API', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('requests exactly one explicitly confirmed live restart for the saved revision', async () => {
    const fetchMock=vi.fn(async (_input:RequestInfo|URL,_options?:RequestInit)=>new Response(JSON.stringify({restart_stage:'RESTARTED'}),{status:200,headers:{'Content-Type':'application/json'}}))
    vi.stubGlobal('fetch',fetchMock)
    const config={address:'127.0.0.1',port:1514,tcp_enabled:true,udp_enabled:true}
    await restartIntegerSyslogConfig('41','a'.repeat(32),config,'b'.repeat(64))
    expect(String(fetchMock.mock.calls[0][0])).toBe(`/api/v2/integer/syslog/config/restart?site_id=41&launch_id=${'a'.repeat(32)}`)
    expect(fetchMock.mock.calls[0][1]?.method).toBe('POST')
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({...config,expected_revision:'b'.repeat(64),confirm_restart:true})
    expect(()=>restartIntegerSyslogConfig('41','a'.repeat(32),{...config,port:0},'b'.repeat(64))).toThrow()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('uses the authenticated site and launch scope for config, status, readback, reopen, and stop', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _options?: RequestInit) => new Response(JSON.stringify({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: 'a'.repeat(32),
      saved_listener: { address: '0.0.0.0', port: 514, tcp_enabled: true, udp_enabled: true, revision: 'c'.repeat(64) },
      state: 'RUNNING', address: { host: '0.0.0.0', port: 514 },
      tcp_address: { host: '0.0.0.0', port: 514 }, udp_address: null, loss: {}, reopened: true,
      readback: [], count: 0,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerSyslogConfig('41', 'a'.repeat(32))
    await getIntegerSyslogStatus('41', 'a'.repeat(32))
    await getIntegerSyslogReadback('41', 'a'.repeat(32))
    await reopenIntegerSyslog('41', 'a'.repeat(32))
    await stopIntegerSyslog('41', 'a'.repeat(32))

    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      `/api/v2/integer/syslog/config?site_id=41&launch_id=${'a'.repeat(32)}`,
      `/api/v2/integer/syslog/status?site_id=41&launch_id=${'a'.repeat(32)}`,
      `/api/v2/integer/syslog/readback?site_id=41&launch_id=${'a'.repeat(32)}`,
      `/api/v2/integer/syslog/reopen?site_id=41&launch_id=${'a'.repeat(32)}`,
      `/api/v2/integer/syslog/stop?site_id=41&launch_id=${'a'.repeat(32)}`,
    ])
    const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
    expect(calls[3]?.[1]?.method).toBe('POST')
    expect(calls[4]?.[1]?.method).toBe('POST')
  })

  it('passes the separately approved bounded History scope without inventing authority', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _options?: RequestInit) => new Response(JSON.stringify({
      site_id: '41', launch_id: 'b'.repeat(32), capture_launch_id: 'c'.repeat(32),
      run_id: '9007199254740993', session_id: '9007199254740994',
      raw_stream_id: '9007199254740995', segment_id: '9007199254740996',
      items: [], has_more: false, next_cursor: null,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerSyslogHistory('41', 'b'.repeat(32), {
      captureLaunchId: 'c'.repeat(32), runId: '9007199254740993', sessionId: '9007199254740994',
      rawStreamId: '9007199254740995', segmentId: '9007199254740996', rawSha256: 'd'.repeat(64),
    }, { afterSequence: '9007199254740997', limit: 32, signal: new AbortController().signal })

    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      `/api/v2/integer/syslog/history?site_id=41&requested_launch_id=${'b'.repeat(32)}`
      + `&capture_launch_id=${'c'.repeat(32)}&run_id=9007199254740993&session_id=9007199254740994`
      + '&raw_stream_id=9007199254740995&segment_id=9007199254740996&after_sequence=9007199254740997&limit=32',
    )
  })

  it('discovers only the authenticated site, audience launch, and exact History scope IDs', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _options?: RequestInit) => new Response(JSON.stringify({
      site_id: '41', launch_id: 'b'.repeat(32), capture_launch_id: 'c'.repeat(32),
      run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4',
      raw_sha256: 'd'.repeat(64),
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerSyslogHistoryScope('41', 'b'.repeat(32), new AbortController().signal)

    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      `/api/v2/integer/syslog/history/scope?site_id=41&requested_launch_id=${'b'.repeat(32)}`,
    )
  })

  it('binds the Raw download request to the exact approved sealed segment and digest', () => {
    const request = integerSyslogHistoryRawDownloadRequest('41', 'b'.repeat(32), {
      captureLaunchId: 'c'.repeat(32), runId: '1', sessionId: '2', rawStreamId: '3', segmentId: '4', rawSha256: 'd'.repeat(64),
    })
    expect(request).toEqual({
      apiPath: '/api/v2/integer/syslog/history/raw',
      query: { site_id: '41', requested_launch_id: 'b'.repeat(32), capture_launch_id: 'c'.repeat(32),
        run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4', raw_sha256: 'd'.repeat(64) },
      suggestedName: 'NetConsole-V2-Syslog-1-segment-4.raw',
    })
    expect(() => integerSyslogHistoryRawDownloadRequest('41', 'b'.repeat(32), {
      captureLaunchId: 'c'.repeat(32), runId: '1', sessionId: '2', rawStreamId: '3', segmentId: '4', rawSha256: 'invalid',
    })).toThrow()
  })
})
