// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { ApConnectionEvent } from '../../api/v2ApConnectionEvidence'
import GroundNativeCombinedHistory from './GroundNativeCombinedHistory.vue'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'

const readEvents = vi.hoisted(() => vi.fn())
vi.mock('../../api/v2ApConnectionEvidence', async original => ({
  ...await original<typeof import('../../api/v2ApConnectionEvidence')>(), readApConnectionEvents: readEvents,
}))
vi.mock('../../api/v2IntegerHistoryIndex', () => ({
  getIntegerHistoryIndex: async () => ({ items: [], next_cursor: null }),
}))
vi.mock('../../api/v2CopySyslogHistory', async original => ({
  ...await original<typeof import('../../api/v2CopySyslogHistory')>(),
  getEnrolledSyslogHistory: async () => ({ items: [], next_cursor: null }),
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', apiToken: 'local-session' }),
  resolveApiUrl: (path: string) => new URL(path, 'http://127.0.0.1').href,
}))

const target = { siteId: '8', launchId: 'a'.repeat(32), deviceId: '11', addressId: '22', role: 'BACKUP' as const,
  from: '2026-12-24T00:00:00.000Z', before: '2026-12-24T01:00:00.000Z' }
const received = '1798070400987654321'
const after = { received_ns: '1798070400000000000', session_id: 3, raw_stream_id: 4, sequence: 10 }
const packet = '<189>Dec 24 08:00:00 APMGR/5/AP_ONLINE: station-ap'
const raw = new TextEncoder().encode(packet)
const receipt = 'b'.repeat(64)

async function event(): Promise<ApConnectionEvent> {
  const digest = await crypto.subtle.digest('SHA-256', raw)
  const sha = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
  return {
    site_id: 8, source_id: 1, generation_id: 2, device_id: 11, address_id: 22,
    current_catalog_role: 'BACKUP', historical_role: null,
    task_id: 31, task_session_id: 32, raw_session_id: 3, raw_stream_id: 4, run_id: 5, segment_id: 6,
    sequence: 11, received_ns: received, reported_time_text: null, device_time_with_offset: null,
    raw_locator: 'syslog/run-5-session-3-stream-4/6.raw', raw_sha256: sha, segment_receipt_sha256: receipt,
    raw_bytes: raw.length, origin: 'NATIVE_CAPTURE', reported_event_type: 'APMGR_AP_ONLINE', event_kind: 'AP_ONLINE',
    evidence_state: 'PARSED', ap_name: 'station-ap', ap_reported_state: 'RUN',
    peer_mac: null, previous_peer_mac: null, peer_radio_mac: null, previous_peer_radio_mac: null,
    old_active_link_missing: null, ap_device_id: null, previous_ap_device_id: null,
    ap_identity_state: 'UNKNOWN', previous_ap_identity_state: 'UNKNOWN',
    transport: 'UDP', source_ip: '192.0.2.22', source_port: 514, reported_rssi: null, previous_reported_rssi: null,
    interface_name: null, reason_code: null, reason_raw: null, switch_reason_code: null,
    source_catalog_name: null, source_catalog_name_state: 'UNAVAILABLE',
  }
}

function open() {
  return shallowMount(GroundNativeCombinedHistory, { props: { target, copied: false, mrEligible: true }, global: {
    stubs: {
      ElButton: { props: ['disabled'], emits: ['click'], template: `<button :disabled="disabled" @click="$emit('click')"><slot /></button>` },
      GroundNativeMrHistory: { methods: { restart() {}, stop() {} }, template: '<div />' },
    },
  } })
}

function rawResponse(row: ApConnectionEvent, tampered = false) {
  const data = raw.slice()
  if (tampered) data[0] = 0
  return new Response(data, { headers: {
    'cache-control': 'no-store', 'content-type': 'application/octet-stream',
    'x-netconsole-raw-payload-sha256': row.raw_sha256, 'x-netconsole-raw-receipt-sha256': row.segment_receipt_sha256,
  } })
}

afterEach(() => { vi.resetAllMocks(); vi.unstubAllGlobals() })

it('reads Raw using the selected AP page cursor and displays only a verified packet', async () => {
  const row = await event()
  readEvents.mockResolvedValueOnce({ items: [], next_cursor: after }).mockResolvedValueOnce({ items: [row], next_cursor: null })
  const fetch = vi.fn().mockResolvedValueOnce(rawResponse(row, true)).mockResolvedValueOnce(rawResponse(row))
  vi.stubGlobal('fetch', fetch)
  const wrapper = open()
  try {
    await flushPromises()
    await wrapper.get('[data-testid="ap-events-next"]').trigger('click')
    await flushPromises()
    expect(readEvents).toHaveBeenLastCalledWith(target, expect.objectContaining({ after }))

    const button = wrapper.get('[data-testid="combined-ap-raw-read"]')
    expect(fetch).not.toHaveBeenCalled()
    await button.trigger('click')
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(1)
    const url = new URL(fetch.mock.calls[0]![0])
    expect(url.pathname).toBe('/api/v2/integer/history-index/ap-connection-events')
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      site_id: target.siteId, requested_launch_id: target.launchId, device_id: target.deviceId, address_id: target.addressId,
      role: target.role, after_received_ns: after.received_ns, after_session_id: '3',
      after_raw_stream_id: '4', after_sequence: '10', source_id: '1', generation_id: '2',
      raw_task_id: '31', raw_task_session_id: '32', raw_session_id: '3', raw_stream_id: '4', raw_sequence: '11',
      raw_sha256: row.raw_sha256, segment_receipt_sha256: receipt,
    })
    await vi.waitFor(() => expect(wrapper.get('[data-testid="combined-ap-raw-error"]').text()).toContain('未能核证'))
    expect(wrapper.find('[data-testid="combined-ap-raw-preview"]').exists()).toBe(false)

    await button.trigger('click')
    await flushPromises()
    await vi.waitFor(() => expect(wrapper.get('[data-testid="combined-ap-raw-preview"]').text()).toBe(packet))
    expect(wrapper.get('[data-testid="combined-ap-raw-bytes"]').text()).toContain(String(raw.length))
    expect(wrapper.find('[data-testid="combined-ap-raw-error"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})

it.each(['marker', 'page', 'target', 'restart', 'stop', 'close'] as const)('discards an AP Raw response after leaving the selected row by %s', async (action) => {
  const row = await event()
  readEvents.mockResolvedValueOnce({ items: [row, { ...row, sequence: 12 }], next_cursor: { ...after, received_ns: received, sequence: 12 } })
    .mockResolvedValue({ items: [], next_cursor: null })
  let complete!: (response: Response) => void
  const fetch = vi.fn((_url: string, _options: RequestInit) => new Promise<Response>(resolve => { complete = resolve }))
  vi.stubGlobal('fetch', fetch)
  const wrapper = open()
  try {
    await flushPromises()
    await wrapper.findAll('[data-testid="combined-ap-raw-read"]')[0]!.trigger('click')
    const signal = fetch.mock.calls[0]![1].signal
    expect(signal?.aborted).toBe(false)
    if (action === 'marker') wrapper.getComponent(HistoryV2TimeNavigator).vm.$emit('select-event', 'AP_CONNECTION:3:4:12')
    if (action === 'page') await wrapper.get('[data-testid="ap-events-next"]').trigger('click')
    if (action === 'target') await wrapper.setProps({ target: { ...target, addressId: '23' } })
    if (action === 'restart') await wrapper.findAll('button').find(button => button.text() === '重新查询全部来源')!.trigger('click')
    if (action === 'stop') await wrapper.findAll('button').find(button => button.text() === '停止多来源查询')!.trigger('click')
    if (action === 'close') wrapper.unmount()
    expect(signal?.aborted).toBe(true)
    complete(rawResponse(row))
    await flushPromises()
    if (action !== 'close') {
      expect(wrapper.find('[data-testid="combined-ap-raw-preview"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="combined-ap-raw-error"]').exists()).toBe(false)
    }
  } finally { if (action !== 'close') wrapper.unmount() }
})
