// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ApConnectionEvent } from '../../api/v2ApConnectionEvidence'
import type { MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import GroundNativeCombinedHistory from './GroundNativeCombinedHistory.vue'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'

const readEvents = vi.hoisted(() => vi.fn())
const readLogs = vi.hoisted(() => vi.fn())
const readCopiedLogs = vi.hoisted(() => vi.fn())
const download = vi.hoisted(() => vi.fn())
vi.mock('../../api/v2ApConnectionEvidence', async original => ({
  ...await original<typeof import('../../api/v2ApConnectionEvidence')>(), readApConnectionEvents: readEvents,
}))
vi.mock('../../api/v2IntegerHistoryIndex', () => ({
  getIntegerHistoryIndex: async () => ({ items: [], next_cursor: null }),
}))
vi.mock('../../api/v2CopySyslogHistory', async original => ({
  ...await original<typeof import('../../api/v2CopySyslogHistory')>(),
  getEnrolledSyslogHistory: readLogs,
  getCopySyslogHistory: readCopiedLogs,
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', apiToken: 'local-session' }),
  resolveApiUrl: (path: string) => new URL(path, 'http://127.0.0.1').href,
  downloadBackendResource: download,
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

function open({ copied = false, mrEligible = true } = {}) {
  return shallowMount(GroundNativeCombinedHistory, { props: { target, copied, mrEligible }, global: {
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

beforeEach(() => { readLogs.mockResolvedValue({ items: [], next_cursor: null }) })
afterEach(() => { vi.resetAllMocks(); vi.unstubAllGlobals() })

it('shows the device-reported AP time with its offset while the timeline follows receipt order', async () => {
  const row = await event()
  const firstDeviceTime = '2026-12-24T08:00:02.123456+08:00'
  const secondDeviceTime = '2026-12-24T00:00:01.234567+00:00'
  readEvents.mockResolvedValue({ items: [
    { ...row, received_ns: '1798070400987654321', device_time_with_offset: firstDeviceTime },
    { ...row, sequence: 12, received_ns: '1798070401987654321', device_time_with_offset: secondDeviceTime,
      reported_event_type: 'MESH_ACTIVELINK_SWITCH', event_kind: 'ACTIVE_LINK_SWITCH',
      reported_switch_position: { status: 'UNKNOWN', reason: 'PEER_RADIO_PERIOD_UNAVAILABLE' },
      position_evidence: { status: 'MATCHED', reason: 'EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED',
        ap_device_id: 51, segment_id: 71, from_station_id: 81, to_station_id: 82,
        event_time_ns: '1798070401234567000', mac_evidence: { period_id: 31 } } },
    { ...row, sequence: 13, received_ns: '1798070402987654321', reported_time_text: 'Dec 24 08:00:03' },
    { ...row, sequence: 14, received_ns: '1798070403987654321',
      reported_event_type: 'MESH_ACTIVELINK_SWITCH', event_kind: 'ACTIVE_LINK_SWITCH',
      position_evidence: { status: 'AMBIGUOUS', reason: 'FIT_AP_SEGMENT_PERIOD_OVERLAP' } },
  ], next_cursor: null })
  const wrapper = open()
  try {
    await flushPromises()
    const rows = wrapper.findAll('.ap-lane li')
    expect(rows).toHaveLength(4)
    expect(rows[0]!.text()).toContain('接收时间：2026-12-24 08:00:00.987654321')
    expect(rows[0]!.text()).toContain('设备自报时间：' + firstDeviceTime)
    expect(rows[1]!.text()).toContain('设备自报时间：' + secondDeviceTime)
    expect(rows[1]!.text()).toContain('已核证事件位置：AP 51 · 区间 71（端站 81 / 82）')
    expect(rows[1]!.text()).toContain('报告事件时间 UTC 2026-12-24T00:00:01.234567000Z · MAC 有效期 ID 31')
    expect(rows[1]!.text()).not.toContain('事件位置未确认')
    expect(rows[2]!.text()).toContain('设备自报时间：未确认')
    expect(rows[2]!.text()).not.toContain('Dec 24 08:00:03')
    expect(rows[3]!.text()).toContain('事件位置冲突')
    expect(rows[3]!.find('[title="AP 的区间有效期重叠"]').exists()).toBe(true)
    const markers = wrapper.getComponent(HistoryV2TimeNavigator).props('events')
    expect(markers?.map(({ timestamp, time_semantic }) => [timestamp, time_semantic])).toEqual([
      ['2026-12-24T00:00:00.987Z', 'receive_time'],
      ['2026-12-24T00:00:01.987Z', 'receive_time'],
      ['2026-12-24T00:00:02.987Z', 'receive_time'],
      ['2026-12-24T00:00:03.987Z', 'receive_time'],
    ])
  } finally { wrapper.unmount() }
})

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

it.each(['marker', 'page', 'target', 'eligibility', 'restart', 'stop', 'close'] as const)('discards an AP Raw response after leaving the selected row by %s', async (action) => {
  const row = await event()
  readEvents.mockResolvedValueOnce({ items: [row, { ...row, sequence: 12 }], next_cursor: { ...after, received_ns: received, sequence: 12 } })
    .mockResolvedValue({ items: [], next_cursor: null })
  let finishPage!: (page: { items: ApConnectionEvent[]; next_cursor: null }) => void
  if (action === 'page') readEvents.mockImplementationOnce(() => new Promise(resolve => { finishPage = resolve }))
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
    if (action === 'page') {
      await wrapper.get('[data-testid="ap-events-next"]').trigger('click')
      expect(wrapper.getComponent(HistoryV2TimeNavigator).props('events')).toEqual([])
    }
    if (action === 'target') await wrapper.setProps({ target: { ...target, addressId: '23' } })
    if (action === 'eligibility') await wrapper.setProps({ mrEligible: false })
    if (action === 'restart') await wrapper.findAll('button').find(button => button.text() === '重新查询全部来源')!.trigger('click')
    if (action === 'stop') await wrapper.findAll('button').find(button => button.text() === '停止多来源查询')!.trigger('click')
    if (action === 'close') wrapper.unmount()
    expect(signal?.aborted).toBe(true)
    complete(rawResponse(row))
    if (action === 'page') finishPage({ items: [], next_cursor: null })
    await flushPromises()
    if (action !== 'close') {
      expect(wrapper.find('[data-testid="combined-ap-raw-preview"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="combined-ap-raw-error"]').exists()).toBe(false)
    }
  } finally { if (action !== 'close') wrapper.unmount() }
})

it.each(['pending', 'verified'] as const)('keeps %s AP Raw bound to the selected row while Syslog changes page', async (state) => {
  const row = await event()
  readEvents.mockResolvedValue({ items: [row], next_cursor: null })
  let finishPage!: (page: { items: MappedSyslogFact[]; next_cursor: null }) => void
  readLogs.mockResolvedValueOnce({ items: [await logRow()], next_cursor: { ...after, received_ns: received, sequence: 11 } })
    .mockImplementationOnce(() => new Promise(resolve => { finishPage = resolve }))
  let completeRaw!: (response: Response) => void
  const fetch = vi.fn((_url: string, _options: RequestInit) => new Promise<Response>(resolve => { completeRaw = resolve }))
  vi.stubGlobal('fetch', fetch)
  const preview = '[data-testid="combined-ap-raw-preview"]'
  const wrapper = open()
  try {
    await flushPromises()
    await wrapper.get('[data-testid="combined-ap-raw-read"]').trigger('click')
    const signal = fetch.mock.calls[0]![1].signal
    const cleared = wrapper.emitted('clearDetail')?.length
    if (state === 'verified') {
      completeRaw(rawResponse(row))
      await vi.waitFor(() => expect(wrapper.get(preview).text()).toBe(packet))
    }

    const syslog = wrapper.findAll('.lane').find(lane => lane.get('h4').text() === 'Syslog')!
    const next = syslog.findAll('button').find(button => button.text() === '下一页')!
    await next.trigger('click')
    expect(next.attributes('disabled')).toBeDefined()
    expect(wrapper.getComponent(HistoryV2TimeNavigator).props('events')).toEqual([
      expect.objectContaining({ event_id: 'AP_CONNECTION:3:4:11' }),
    ])
    expect(signal?.aborted).toBe(false)
    expect(wrapper.emitted('clearDetail')?.length).toBe(cleared)
    if (state === 'pending') completeRaw(rawResponse(row))
    await vi.waitFor(() => expect(wrapper.get(preview).text()).toBe(packet))

    finishPage({ items: [], next_cursor: null })
    await flushPromises()
    expect(wrapper.get(preview).text()).toBe(packet)
  } finally { wrapper.unmount() }
})

const ordinaryMessage = '<34>Dec 24 08:01:37 switch ordinary system message'
const ordinaryPacket = new TextEncoder().encode(ordinaryMessage)
async function logRow(): Promise<MappedSyslogFact> {
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', ordinaryPacket))
  return {
    ...after, received_ns: received, sequence: 11, run_id: 5, segment_id: 6,
    transport: 'UDP', source_ip: '192.0.2.22', source_port: 514, parse_state: 'PARSED', format: 'RFC3164',
    priority: 34, message: 'ordinary system message', reported_time_text: null, device_time_with_offset: null,
    origin: 'NATIVE_CAPTURE', device_id: 11, address_id: 22, mapping_state: 'MAPPED', radio_event: null,
    raw_evidence: { size: ordinaryPacket.length, sha256: Array.from(hash, byte => byte.toString(16).padStart(2, '0')).join(''),
      segment_receipt_sha256: receipt },
  }
}

function logResponse(row: MappedSyslogFact, tampered = false) {
  const bytes = ordinaryPacket.slice()
  if (tampered) bytes[0] = 0
  return new Response(bytes, { headers: {
    'cache-control': 'no-store', 'content-type': 'application/octet-stream',
    'x-netconsole-raw-payload-sha256': row.raw_evidence!.sha256,
    'x-netconsole-raw-receipt-sha256': row.raw_evidence!.segment_receipt_sha256,
  } })
}

const logPreview = '[data-testid="combined-syslog-raw-preview"]'
const logRead = '[data-testid="combined-syslog-raw-read"]'
const logError = '[data-testid="combined-syslog-raw-error"]'
const logSave = '[data-testid="combined-syslog-raw-save"]'
const logSaveStatus = '[data-testid="combined-syslog-raw-save-status"]'

it('requests only the selected ordinary Syslog packet from the displayed page and checks the bytes', async () => {
  const row = await logRow()
  readLogs.mockResolvedValueOnce({ items: [], next_cursor: after }).mockResolvedValueOnce({ items: [row], next_cursor: null })
  const fetch = vi.fn().mockResolvedValueOnce(logResponse(row, true)).mockResolvedValueOnce(logResponse(row))
  vi.stubGlobal('fetch', fetch)
  const wrapper = open({ mrEligible: false })
  try {
    await flushPromises()
    const syslog = wrapper.findAll('.lane').find(lane => lane.get('h4').text() === 'Syslog')!
    await syslog.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    await flushPromises()
    expect(fetch).not.toHaveBeenCalled()
    expect(wrapper.find(logSave).exists()).toBe(false)
    await wrapper.get(logRead).trigger('click')
    await vi.waitFor(() => expect(wrapper.get(logError).text()).toContain('未能核证'))
    expect(wrapper.find(logPreview).exists()).toBe(false)
    expect(wrapper.find(logSave).exists()).toBe(false)
    const url = new URL(fetch.mock.calls[0]![0])
    expect(url.pathname).toBe('/api/v2/integer/history-index/syslog-facts')
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      site_id: target.siteId, requested_launch_id: target.launchId, device_id: target.deviceId, address_id: target.addressId,
      after_received_ns: after.received_ns, after_session_id: '3', after_raw_stream_id: '4', after_sequence: '10', limit: '32',
      raw_received_ns: received, raw_run_id: '5', raw_segment_id: '6', raw_session_id: '3', raw_stream_id: '4',
      raw_sequence: '11', raw_origin: 'NATIVE_CAPTURE', raw_sha256: row.raw_evidence!.sha256, segment_receipt_sha256: receipt,
    })
    await wrapper.get(logRead).trigger('click')
    await vi.waitFor(() => expect(wrapper.get(logPreview).text()).toBe(ordinaryMessage))
  } finally { wrapper.unmount() }
})

it.each(['NATIVE_CAPTURE', 'MACHINE_RETURN'] as const)('saves the exact verified %s Syslog message with its page cursor', async origin => {
  const row = { ...await logRow(), origin }
  readLogs.mockResolvedValueOnce({ items: [], next_cursor: after }).mockResolvedValueOnce({ items: [row], next_cursor: null })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(logResponse(row)))
  download.mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
  const wrapper = open({ mrEligible: false })
  try {
    await flushPromises()
    const syslog = wrapper.findAll('.lane').find(lane => lane.get('h4').text() === 'Syslog')!
    await syslog.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    await flushPromises()
    await wrapper.get(logRead).trigger('click')
    await vi.waitFor(() => expect(wrapper.get(logPreview).text()).toBe(ordinaryMessage))
    await wrapper.get(logSave).trigger('click')
    await flushPromises()
    expect(download).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/history-index/syslog-facts',
      query: {
        site_id: target.siteId, requested_launch_id: target.launchId, device_id: target.deviceId, address_id: target.addressId,
        received_from_ns: '1798070400000000000', received_before_ns: '1798074000000000000', limit: '32',
        after_received_ns: after.received_ns, after_session_id: '3', after_raw_stream_id: '4', after_sequence: '10',
        raw_run_id: '5', raw_segment_id: '6', raw_session_id: '3', raw_stream_id: '4', raw_sequence: '11', raw_received_ns: received,
        raw_origin: origin, raw_sha256: row.raw_evidence!.sha256, segment_receipt_sha256: receipt,
      },
      suggestedName: 'NetConsole-V2-Syslog-5-3-4-11.raw',
      expectedSizeBytes: ordinaryPacket.length, expectedSha256: row.raw_evidence!.sha256,
    })
    expect(wrapper.get(logSaveStatus).text()).toContain('已取消保存')
    await wrapper.get(logSave).trigger('click')
    await flushPromises()
    expect(wrapper.get(logSaveStatus).text()).toContain('已核验并保存')
  } finally { wrapper.unmount() }
})

it.each(['marker', 'page', 'target'] as const)('drops a pending Syslog save result after %s', async action => {
  const row = await logRow()
  const nextRow = { ...row, sequence: 13, address_id: action === 'target' ? 23 : 22 }
  const second = { ...row, sequence: 12 }
  readLogs.mockResolvedValueOnce({ items: [row, second], next_cursor: { ...after, received_ns: received, sequence: 12 } })
    .mockResolvedValue({ items: [nextRow], next_cursor: null })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(logResponse(row)).mockResolvedValueOnce(logResponse(nextRow)))
  let complete!: (result: { status: 'saved' }) => void
  download.mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
  const wrapper = open({ mrEligible: false })
  try {
    await flushPromises()
    await wrapper.findAll(logRead)[0]!.trigger('click')
    await vi.waitFor(() => expect(wrapper.get(logPreview).text()).toBe(ordinaryMessage))
    await wrapper.get(logSave).trigger('click')
    expect(wrapper.get(logSave).attributes('disabled')).toBeDefined()
    if (action === 'marker') wrapper.getComponent(HistoryV2TimeNavigator).vm.$emit('select-event', 'SYSLOG:' + received + ':3:4:12')
    if (action === 'page') await wrapper.findAll('.lane').find(lane => lane.get('h4').text() === 'Syslog')!
      .findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    if (action === 'target') await wrapper.setProps({ target: { ...target, addressId: '23' } })
    await flushPromises()
    expect(wrapper.find(logSave).exists()).toBe(false)
    await wrapper.findAll(logRead).at(-1)!.trigger('click')
    await vi.waitFor(() => expect(wrapper.get(logPreview).text()).toBe(ordinaryMessage))
    complete({ status: 'saved' })
    await vi.waitFor(() => expect(wrapper.get(logSave).attributes('disabled')).toBeUndefined())
    expect(wrapper.find(logSaveStatus).exists()).toBe(false)
    expect(download).toHaveBeenCalledTimes(1)
  } finally { wrapper.unmount() }
})

it.each(['marker', 'page', 'target', 'stop', 'close'] as const)('discards a pending Syslog Raw response after %s', async (action) => {
  const row = await logRow()
  readLogs.mockResolvedValueOnce({ items: [row, { ...row, sequence: 12 }], next_cursor: { ...after, received_ns: received, sequence: 12 } })
    .mockResolvedValue({ items: [], next_cursor: null })
  let complete!: (response: Response) => void
  const fetch = vi.fn((_url: string, _options: RequestInit) => new Promise<Response>(resolve => { complete = resolve }))
  vi.stubGlobal('fetch', fetch)
  const wrapper = open({ mrEligible: false })
  try {
    await flushPromises()
    await wrapper.findAll(logRead)[0]!.trigger('click')
    const signal = fetch.mock.calls[0]![1].signal
    expect(signal?.aborted).toBe(false)
    if (action === 'marker') wrapper.getComponent(HistoryV2TimeNavigator).vm.$emit('select-event', 'SYSLOG:' + received + ':3:4:12')
    if (action === 'page') await wrapper.findAll('.lane').find(lane => lane.get('h4').text() === 'Syslog')!
      .findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    if (action === 'target') await wrapper.setProps({ target: { ...target, addressId: '23' } })
    if (action === 'stop') await wrapper.findAll('button').find(button => button.text() === '停止多来源查询')!.trigger('click')
    if (action === 'close') wrapper.unmount()
    expect(signal?.aborted).toBe(true)
    complete(logResponse(row))
    await flushPromises()
    if (action !== 'close') {
      expect(wrapper.find(logPreview).exists()).toBe(false)
      expect(wrapper.find(logError).exists()).toBe(false)
    }
  } finally { if (action !== 'close') wrapper.unmount() }
})

it('leaves stopped-copy Syslog rows in fact-only mode', async () => {
  readCopiedLogs.mockResolvedValue({ items: [await logRow()], next_cursor: null })
  const wrapper = open({ copied: true, mrEligible: false })
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('ordinary system message')
    expect(wrapper.find(logRead).exists()).toBe(false)
    expect(wrapper.find(logSave).exists()).toBe(false)
  } finally { wrapper.unmount() }
})
