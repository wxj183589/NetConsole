import { afterEach, expect, it, vi } from 'vitest'
import {
  getIntegerUnattendedStatus, startIntegerUnattended, type IntegerUnattendedSelection,
  type IntegerUnattendedStatus, type IntegerUnattendedSwitchTarget, type UnattendedOwner,
  UNATTENDED_OWNERS,
} from './v2IntegerUnattended'

const scope = { siteId: '8', launchId: 'a'.repeat(32) }
const first = { operation: 'SWITCH_LLDP', device_id: '9007199254740993', address_id: '2' } as const
const second = { operation: 'SWITCH_PORT_INVENTORY', device_id: '4', address_id: '7' } as const
const selection: IntegerUnattendedSelection = {
  quick_ping_targets: [], heartbeat_targets: [], syslog: false, syslog_revision: null, period_seconds: 5,
  switch_targets: [first, { ...first, operation: 'SWITCH_PORT_INVENTORY' }, second],
}
const reserved = ['quick_ping', 'heartbeat', 'mr_mesh_link', 'ac_fit_ap_resources',
  'switch_lldp', 'switch_port_inventory'] as const
const owners = Object.fromEntries(UNATTENDED_OWNERS.map(owner => [owner, reserved.some(item => item === owner)
  ? { configured: true, state: 'READY', drain: 'NOT_PROBED' }
  : { configured: false, state: 'NOT_CONFIGURED', drain: 'NOT_CONFIGURED' },
])) as Record<UnattendedOwner, IntegerUnattendedStatus['owners'][UnattendedOwner]>
const running: IntegerUnattendedStatus = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: Number(scope.siteId), launch_id: scope.launchId,
  state: 'OPEN', availability: 'PARTIAL', terminal_for_launch: false, aggregate_start_available: false,
  owners, aggregate_reserved_owners: [...reserved],
  cycle: {
    active: true, state: 'WAITING', period_seconds: 5, rounds_started: 1, rounds_completed: 1,
    generation: 9, local_stop_available: true, local_stop_pending: false, fault: null,
    last_results: [
      { owner: 'quick_ping', status: 'COMPLETED' }, { owner: 'heartbeat', status: 'COMPLETED' },
      { owner: 'ac_fit_ap_resources', status: 'COMPLETED' }, { owner: 'switch_collection', status: 'COMPLETED' },
    ],
  },
}
const json = (value: unknown) => new Response(JSON.stringify(value), {
  headers: { 'Content-Type': 'application/json' },
})

afterEach(() => vi.unstubAllGlobals())

it('starts one periodic switch collection with the selected operation and decimal IDs', async () => {
  const startResults = [{ owner: 'switch_collection', status: 'QUEUED' }]
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => json({
    ...running, aggregate_reserved_owners: ['switch_lldp', 'switch_port_inventory'],
    cycle: { ...running.cycle, last_results: [{ owner: 'switch_collection', status: 'COMPLETED' }] },
    start_results: startResults,
  }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(startIntegerUnattended(scope, selection)).resolves.toMatchObject({ start_results: startResults })
  const [url, request] = fetchMock.mock.calls[0]!
  expect(String(url)).toBe('/api/v2/integer/unattended/start?site_id=8&launch_id=' + scope.launchId)
  expect(request?.method).toBe('POST')
  expect(JSON.parse(String(request?.body))).toEqual(selection)
})

it('keeps multi-device MR and Heartbeat selections alongside periodic switch collection', async () => {
  const mixed: IntegerUnattendedSelection = {
    ...selection,
    heartbeat_targets: [{ device_id: '9', address_id: '10' }, { device_id: '9', address_id: '11' }],
    mr_mesh_targets: [{ device_id: '12', address_id: '13' }, { device_id: '14', address_id: '15' }],
  }
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => json({
    ...running,
    start_results: [
      { owner: 'heartbeat', status: 'QUEUED' }, { owner: 'mr_mesh_link', status: 'ACCEPTED' },
      { owner: 'switch_collection', status: 'QUEUED' },
    ],
  }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(startIntegerUnattended(scope, mixed)).resolves.toMatchObject({ cycle: running.cycle })
  expect(JSON.parse(String(fetchMock.mock.calls[0]![1]?.body))).toEqual(mixed)
})

it.each([
  null, [first, first], [first, { ...second, device_id: first.device_id }],
  [first, second, { ...first, device_id: '9' }], [first, first, first, first, first],
  [{ ...first, device_id: 1 }], [{ ...first, device_id: '01' }], [{ ...first, device_id: '1\n' }],
  [{ ...first, address_id: '9223372036854775808' }], [{ ...first, operation: 'CONFIG_SNAPSHOT' }],
  [{ ...first, address: '192.0.2.1' }],
].map(value => ({ value })))('rejects an invalid switch selection before POST', async ({ value }) => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(startIntegerUnattended(scope, {
    ...selection, switch_targets: value as IntegerUnattendedSwitchTarget[],
  })).rejects.toThrow('管理地址')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('requires an explicit period for switch collection', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(startIntegerUnattended(scope, { ...selection, period_seconds: undefined })).rejects.toThrow('管理地址')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('accepts the combined round result and requires the real switch owners in reservations', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(running))
    .mockResolvedValueOnce(json({ ...running, aggregate_reserved_owners: ['switch_collection'] }))
    .mockResolvedValueOnce(json({ ...running, cycle: { ...running.cycle, last_results: [
      { owner: 'switch_lldp', status: 'COMPLETED' },
    ] } }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(getIntegerUnattendedStatus(scope)).resolves.toEqual(running)
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('预约')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('续轮')
})


it('checks advertised Ground switch cycle support against the configured runtime owners', async () => {
  const capabilities = ['SWITCH_LLDP']
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json({ ...running, switch_cycle_operations: capabilities }))
    .mockResolvedValueOnce(json({ ...running, switch_cycle_operations: ['SWITCH_LLDP', 'SWITCH_LLDP'] }))
    .mockResolvedValueOnce(json({ ...running, switch_cycle_operations: ['CONFIG_SNAPSHOT'] }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(getIntegerUnattendedStatus(scope)).resolves.toMatchObject({ switch_cycle_operations: capabilities })
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('switch cycle capabilities')
  await expect(getIntegerUnattendedStatus(scope)).rejects.toThrow('switch cycle capabilities')
})

it('requires the batch form when selecting Heartbeat alongside switch collection', async () => {
  const legacy = { ...selection, heartbeat_targets: undefined }
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(startIntegerUnattended(scope, {
    ...legacy, heartbeat_target: { device_id: '9', address_id: '10' },
  })).rejects.toThrow('管理地址')
  expect(fetchMock).not.toHaveBeenCalled()
})
