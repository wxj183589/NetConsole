import { afterEach, describe, expect, it, vi } from 'vitest'
import { changeDeviceBackupAddress, changeDevicePrimaryAddress, getDeviceManagementAddressRoles,
  registerDeviceReplacement, swapDeviceManagementAddressRoles } from './v2DeviceInventory'

import {
  checkIntegerSiteDatabaseHealth, createIntegerCatalogDevice, getIntegerCatalogDevice, getIntegerCatalogSiteProfile, getIntegerQuickPingApprovedTarget, getIntegerQuickPingHistory, getIntegerQuickPingStatus, getIntegerRuntimeReady, listIntegerCatalogDevices,
  retireIntegerCatalogDevice, updateIntegerCatalogDevice,
  formatQuickPingCorrelation, integerQuickPingIdText, parseQuickPingCorrelation, registerIntegerQuickPingLocalSource, startIntegerQuickPing, stopIntegerQuickPing,
} from './v2IntegerCatalog'

describe('V2 integer catalog API', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('keeps compact and signed int64 IDs exact, rejecting unsafe or noncanonical values', () => {
    expect(integerQuickPingIdText(7)).toBe('7')
    expect(integerQuickPingIdText(Number.MAX_SAFE_INTEGER)).toBe('9007199254740991')
    expect(integerQuickPingIdText('9007199254740993')).toBe('9007199254740993')
    expect(integerQuickPingIdText('9223372036854775807')).toBe('9223372036854775807')
    for (const value of [0, -1, 1.1, 9007199254740992, '7', '09007199254740993', '9223372036854775808', null]) {
      expect(integerQuickPingIdText(value)).toBeNull()
    }
  })

  it('roundtrips display-only exact correlation IDs and rejects noncanonical forms', () => {
    const priorLaunchId = 'a'.repeat(32)
    const taskId = '9007199254740993'
    const sessionId = '9223372036854775807'
    const exact = `nc-v2-quick-ping:v1:${priorLaunchId}:${taskId}:${sessionId}`
    expect(formatQuickPingCorrelation(priorLaunchId, taskId, sessionId)).toBe(exact)
    expect(parseQuickPingCorrelation(exact)).toEqual({ priorLaunchId, taskId, sessionId })
    expect(parseQuickPingCorrelation(formatQuickPingCorrelation(priorLaunchId, '1', '2')!)).toEqual({
      priorLaunchId, taskId: '1', sessionId: '2',
    })
    for (const invalid of [
      exact.replace('v1:', 'v2:'), exact.replace(priorLaunchId, 'A'.repeat(32)),
      exact.replace(priorLaunchId, 'a'.repeat(31)), exact.replace(taskId, '0' + taskId),
      exact.replace(taskId, '0'), exact.replace(taskId, '-1'), exact.replace(taskId, '1.0'),
      exact.replace(sessionId, '9223372036854775808'), exact + '\n',
      exact + ':4', exact.replace(':' + sessionId, ''),
    ]) expect(parseQuickPingCorrelation(invalid)).toBeNull()
    expect(formatQuickPingCorrelation(priorLaunchId, '01', sessionId)).toBeNull()
    expect(formatQuickPingCorrelation(priorLaunchId, taskId, '9223372036854775808')).toBeNull()
  })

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

  it('reads the static site profile through the scoped read-only endpoint', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      site_id: '41', launch_id: 'a'.repeat(32),
      site_profile: { site_id: '41', display_name: 'Authoritative Site', line_org_id: '7' },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)
    const signal = new AbortController().signal

    await getIntegerCatalogSiteProfile('41', { signal })

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v2/integer/catalog/site-profile?site_id=41',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })

  it('posts the expected primary identity as a decimal string in the exact launch and site scope', async () => {
    const launch = 'a'.repeat(32)
    const site = '9007199254740993'
    const device = '9007199254740994'
    const request = { expected_primary_address_id: '14', expected_primary_address: '192.0.2.1',
      replacement_primary_address: '2001:db8::8' }
    const response = { model: 'netconsole-v2-integer', schema_version: 1, site_id: site, launch_id: launch,
      device_id: device, old_address_id: 14, address_id: '9007199254740995', primary_address: request.replacement_primary_address }
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(response)))
    vi.stubGlobal('fetch', fetchMock)

    await expect(changeDevicePrimaryAddress(site, launch, device, request)).resolves.toEqual(response)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      '/api/v2/integer/catalog/devices/' + device + '/change-primary-address?site_id=' + site + '&requested_launch_id=' + launch,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(request) }),
    )
  })

  it('reads and swaps management address roles under the exact site and launch bindings', async () => {
    const launch = 'a'.repeat(32), site = '41', device = '9007199254740994'
    const before = { site_id: 41, launch_id: launch, device_id: device, role_revision: '9223372036854775000',
      primary_address: '192.0.2.1', primary_address_id: 7, backup_address: '2001:db8::8', backup_address_id: '9007199254740995' }
    const after = { ...before, role_revision: '9223372036854775001', primary_address: before.backup_address,
      primary_address_id: before.backup_address_id, backup_address: before.primary_address, backup_address_id: before.primary_address_id }
    const request = { expected_role_revision: before.role_revision, expected_primary_address_id: '7', expected_primary_address: before.primary_address,
      expected_backup_address_id: before.backup_address_id, expected_backup_address: before.backup_address }
    const fetchMock = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => new Response(JSON.stringify(init?.method === 'POST' ? after : before)))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getDeviceManagementAddressRoles(site, launch, device, new AbortController().signal)).resolves.toEqual(before)
    await expect(swapDeviceManagementAddressRoles(site, launch, device, request)).resolves.toEqual(after)
    const binding = '?site_id=' + site + '&requested_launch_id=' + launch
    const path = '/api/v2/integer/catalog/devices/' + device
    expect(fetchMock).toHaveBeenNthCalledWith(1, path + '/management-address-roles' + binding,
      expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(fetchMock.mock.calls[0]?.[1]?.method ?? 'GET').toBe('GET')
    expect(fetchMock).toHaveBeenNthCalledWith(2, path + '/swap-management-address-roles' + binding,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(request) }))
  })

  it('posts the exact backup identity only through the backup endpoint', async () => {
    const launch = 'a'.repeat(32), site = '41', device = '9007199254740994'
    const request = { expected_backup_address_id: '9007199254740995', expected_backup_address: '192.0.2.1',
      replacement_backup_address: '192.0.2.2' }
    const response = { model: 'netconsole-v2-integer', schema_version: 1, site_id: 41, launch_id: launch,
      device_id: device, old_address_id: request.expected_backup_address_id, address_id: '9007199254740996',
      backup_address: request.replacement_backup_address }
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(response)))
    vi.stubGlobal('fetch', fetchMock)

    await expect(changeDeviceBackupAddress(site, launch, device, request)).resolves.toEqual(response)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      '/api/v2/integer/catalog/devices/' + device + '/change-backup-address?site_id=' + site + '&requested_launch_id=' + launch,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(request) }),
    )
  })

  it('posts the exact backup address identity for a backup-only replacement', async () => {
    const launch = 'a'.repeat(32), site = '41', device = '9007199254740994'
    const payload = { name: 'switch', kind: 'switch', org_id: 7, primary_address: null, backup_address: '192.0.2.1',
      expected_primary_address_id: null, expected_backup_address_id: '9007199254740995' }
    const response = { site_id: 41, launch_id: launch, old_device_id: device, device_id: '9007199254740996' }
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(response)))
    vi.stubGlobal('fetch', fetchMock)

    await expect(registerDeviceReplacement(site, launch, device, payload)).resolves.toEqual(response)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      `/api/v2/integer/catalog/devices/${device}/replace?site_id=${site}&requested_launch_id=${launch}`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
  })

  it('propagates release of the scoped read-only health request to the actual transport', async () => {
    let transport!:AbortSignal
    const fetchMock=vi.fn(async (_url:RequestInfo|URL,init?:RequestInit)=>new Promise<Response>((_resolve,reject)=>{
      transport=init!.signal!
      transport.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true})
    }))
    vi.stubGlobal('fetch',fetchMock)
    const controller=new AbortController()
    const launch='a'.repeat(32)
    const result=checkIntegerSiteDatabaseHealth('41',launch,controller.signal)
    const settled=expect(result).rejects.toBeDefined()
    expect(fetchMock).toHaveBeenCalledWith(`/api/v2/integer/catalog/site-storage/health?site_id=41&requested_launch_id=${launch}`,
      expect.objectContaining({method:'POST',body:JSON.stringify({confirmed:true}),signal:expect.any(AbortSignal)}))
    controller.abort()
    await settled
    expect(transport.aborted).toBe(true)
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  it('writes only the native integer device fields and keeps site scope in the URL', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      site_id: '41', launch_id: 'a'.repeat(32), device_id: '9007199254740993',
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)
    const payload = { name: 'switch', kind: 'switch', org_id: '7', primary_address: '192.0.2.1', backup_address: null }
    const updatePayload = { name: 'switch', kind: 'switch', org_id: '7', expected_name: 'switch', expected_kind: 'switch', expected_org_id: '7' }
    const correctionPayload = { ...updatePayload, primary_address: '192.0.2.2', backup_address: null, expected_primary_address: '192.0.2.1', expected_backup_address: null }

    await createIntegerCatalogDevice('41', payload)
    await updateIntegerCatalogDevice('41', '9007199254740993', updatePayload)
    await updateIntegerCatalogDevice('41', '9007199254740993', correctionPayload)
    await retireIntegerCatalogDevice('41', '9007199254740993')

    const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
    expect(calls.map(([url, init]) => [String(url), init?.method, init?.body])).toEqual([
      ['/api/v2/integer/catalog/devices?site_id=41', 'POST', JSON.stringify(payload)],
      ['/api/v2/integer/catalog/devices/9007199254740993?site_id=41', 'PUT', JSON.stringify(updatePayload)],
      ['/api/v2/integer/catalog/devices/9007199254740993?site_id=41', 'PUT', JSON.stringify(correctionPayload)],
      ['/api/v2/integer/catalog/devices/9007199254740993?site_id=41', 'DELETE', undefined],
    ])
  })

  it('uses dedicated Quick Ping status and stop endpoints', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: 'a'.repeat(32),
      status: 'cancelled', facts: 0, raw_records: 2,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerQuickPingStatus('41', 'a'.repeat(32))
    await stopIntegerQuickPing('41', 'a'.repeat(32))

    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      `/api/v2/integer/quick-ping/status?site_id=41&launch_id=${'a'.repeat(32)}`,
    )
    expect(fetchMock.mock.calls[1]?.[1]).toEqual(expect.objectContaining({ method: 'POST' }))
  })

  it('starts only through the approved product endpoint and reads history with returned IDs', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => new Response(JSON.stringify(
      String(input).includes('/start')
        ? { model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: 'a'.repeat(32), status: 'completed', task_id: '9007199254740993', session_id: '9007199254740994', facts: 2 }
        : { model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: 'a'.repeat(32), task_id: '9007199254740993', session_id: '9007199254740994', facts: [{ probe_sequence: '1', received_at: '2026-12-22T00:00:00Z', outcome: 'NO_REPLY', rtt_ms: null }] },
    ), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    const started = await startIntegerQuickPing('41', 'a'.repeat(32))
    await getIntegerQuickPingHistory('41', 'a'.repeat(32), integerQuickPingIdText(started.task_id)!, integerQuickPingIdText(started.session_id)!)

    expect(fetchMock).toHaveBeenNthCalledWith(1,
      `/api/v2/integer/quick-ping/start?site_id=41&launch_id=${'a'.repeat(32)}`,
      expect.objectContaining({ method: 'POST' }),
    )
    const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
    expect(calls[0]?.[1]).not.toHaveProperty('body')
    expect(String(calls[1]?.[0])).toBe(
      `/api/v2/integer/quick-ping/history?site_id=41&launch_id=${'a'.repeat(32)}&task_id=9007199254740993&session_id=9007199254740994`,
    )
    expect(calls[1]?.[1]).not.toHaveProperty('method')
  })

  it('reads the Host-approved Quick Ping target without accepting renderer IDs', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: 'a'.repeat(32),
      device_id: 11, address_id: 22, role: 'PRIMARY', address: '192.0.2.10',
      configuration: { packet_size: 64, probe_count: 3, interval_ms: 100, timeout_ms: 100 },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerQuickPingApprovedTarget('41', 'a'.repeat(32), new AbortController().signal)

    expect(fetchMock).toHaveBeenCalledWith(
      `/api/v2/integer/quick-ping/target?site_id=41&launch_id=${'a'.repeat(32)}`,
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })

  it('uses exact selected runtime device/address IDs for a read-only preview and admission POST body', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({}),
      { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)
    const launchId = 'a'.repeat(32), signal = new AbortController().signal
    const selected = { deviceId: '9007199254740993', addressId: '7' }
    await getIntegerQuickPingApprovedTarget('41', launchId, signal, selected)
    await startIntegerQuickPing('41', launchId, signal, selected)
    expect(fetchMock).toHaveBeenNthCalledWith(1,
      `/api/v2/integer/quick-ping/target?site_id=41&launch_id=${launchId}&device_id=9007199254740993&address_id=7`,
      expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `/api/v2/integer/quick-ping/start?site_id=41&launch_id=${launchId}`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ device_id: '9007199254740993', address_id: '7' }) }))
    expect(() => startIntegerQuickPing('41', launchId, signal, { ...selected, addressId: '07' })).toThrow('整数设备')
    expect(() => getIntegerQuickPingApprovedTarget('41', launchId, signal, { ...selected, addressId: '7\n' })).toThrow('整数设备')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('sends only exact selected catalog identities for one-time local source registration', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ status: 'registered' }),
      { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)
    const launchId = 'a'.repeat(32), signal = new AbortController().signal
    const selection = { deviceId: '9007199254740993', addressId: '7' }
    await registerIntegerQuickPingLocalSource('41', launchId, selection, signal)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      `/api/v2/integer/runtime/local-source?site_id=41&launch_id=${launchId}`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ device_id: '9007199254740993', address_id: '7' }) }))
    expect(() => registerIntegerQuickPingLocalSource('41', launchId, {...selection, deviceId:'01'}, signal)).toThrow('整数设备')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('passes only the approved prior-run scope and bounded page cursor', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      model: 'netconsole-v2-integer', schema_version: 1, site_id: '41', launch_id: 'b'.repeat(32),
      prior_launch_id: 'a'.repeat(32), task_id: '9007199254740993', session_id: '9007199254740994',
      has_more: true, next_cursor: 0, facts: [],
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)

    await getIntegerQuickPingHistory('41', 'b'.repeat(32), '9007199254740993', '9007199254740994', {
      priorLaunchId: 'a'.repeat(32), afterProbeSequence: 0, limit: 1,
      signal: new AbortController().signal,
    })

    expect(fetchMock).toHaveBeenCalledWith(
      `/api/v2/integer/quick-ping/history?site_id=41&launch_id=${'b'.repeat(32)}&task_id=9007199254740993&session_id=9007199254740994&prior_launch_id=${'a'.repeat(32)}&after_probe_sequence=0&limit=1`,
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })

  it('preserves the optional offset-aware receive bounds with exact prior run IDs and cursor', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ facts: [] }), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const receivedFrom = '2026-12-21T00:01:00.123456+08:00'
    const receivedBefore = '2026-12-20T16:01:00.123457Z'
    await getIntegerQuickPingHistory('41', 'b'.repeat(32), '9007199254740993', '9007199254740994', {
      priorLaunchId: 'a'.repeat(32), afterProbeSequence: 0, limit: 1, receivedFrom, receivedBefore,
    })
    const calls = fetchMock.mock.calls as unknown as Array<[RequestInfo | URL, RequestInit?]>
    const url = String(calls[0]![0])
    expect(url).toContain('%2B08%3A00')
    expect(Object.fromEntries(new URL(url, 'http://localhost').searchParams)).toEqual({
      site_id: '41', launch_id: 'b'.repeat(32), task_id: '9007199254740993',
      session_id: '9007199254740994', prior_launch_id: 'a'.repeat(32),
      after_probe_sequence: '0', limit: '1', received_from: receivedFrom, received_before: receivedBefore,
    })
    expect(calls[0]?.[1]).not.toHaveProperty('method')
  })
})
