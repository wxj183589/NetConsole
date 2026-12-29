// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { getAcFitApHistoryEventPage, type AcFitApHistoryEventPage } from '../../api/v2AcFitApHistoryEvents'
import { getAcFitApConnectionHistoryPage, type AcFitApConnectionHistoryPage } from '../../api/v2AcFitApConnectionHistory'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import AcFitApHistoryEvents from './AcFitApHistoryEvents.vue'

vi.mock('../../api/v2AcFitApHistoryEvents', () => ({ getAcFitApHistoryEventPage: vi.fn() }))
vi.mock('../../api/v2AcFitApConnectionHistory', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2AcFitApConnectionHistory')>(),
  getAcFitApConnectionHistoryPage: vi.fn(),
}))
vi.mock('../../api/v2CollectionHistory', () => ({ getV2PersistedTaskRawEvidence: vi.fn() }))
vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<typeof import('element-plus')>()
  return { ...actual, ElMessage: { error: vi.fn() } }
})

const first: AcFitApHistoryEventPage = {
  model: 'netconsole-v2-ac-fit-ap-history-events', schema_version: 1, site_id: '1', launch_id: 'a'.repeat(32),
  ac_id: '2', address_id: '3', from_ns: '1780000000000', before_ns: '1780086400000',
  coverage: 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS',
  projection: 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE', scanned_snapshots: 2,
  events: [], unresolved: [{ task_id: '30', apid: '8', reason: 'SOURCE_GENERATION_OR_TARGET_CHANGED' }],
  has_more: true, next_cursor: { observed_at_ns: '1780040000000', task_id: '31' },
}
const second = { ...first, scanned_snapshots: 1, unresolved: [], has_more: false, next_cursor: null }

const event = {
  event_kind: 'AP_OFFLINE' as const, ac_id: '2', address_id: '3', source_id: '4', generation_id: '5', apid: '8',
  role: 'BACKUP' as const, address: '192.0.2.23',
  ap_mac: '001122334455', ap_name: 'AP-01', previous_state: 'online' as const, state: 'offline' as const,
  observed_at_ns: '1780040000000', previous_task_id: '30', task_id: '31', previous_session_id: '40', session_id: '41',
  previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
  previous_raw_receipt_sha256: 'c'.repeat(64), raw_receipt_sha256: 'd'.repeat(64),
}
const raw = (outputs: Record<string, string>) => new TextEncoder().encode(JSON.stringify(outputs))

async function openHistory(page: AcFitApHistoryEventPage) {
  vi.mocked(getAcFitApHistoryEventPage).mockReset().mockResolvedValue(page)
  const wrapper = mount(AcFitApHistoryEvents, {
    props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
    global: {
      stubs: {
        'el-button': defineComponent({ emits: ['click'], setup(_, { emit, slots }) { return () => h('button', { onClick: () => emit('click') }, slots.default?.()) } }),
        'el-dialog': { template: '<div><slot /></div>' }, 'el-table': { template: '<div><slot /></div>' },
        'el-table-column': true, 'el-alert': { props: ['title'], template: '<div>{{ title }}</div>' },
      },
      directives: { loading: () => undefined },
    },
  })
  await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
  await flushPromises()
  return wrapper
}

function openHistoryWithEvidence(evidence: AcFitApHistoryEventPage['events'][number] = event) {
  return openHistory({ ...second, events: [evidence] })
}

describe('AC FIT-AP history events consumer', () => {
  it('shows endpoint continuity gaps without displaying a state change', async () => {
    const wrapper = await openHistory({ ...second, unresolved: [
      { task_id: '31', reason: 'AC_ENDPOINT_CHANGED' },
      { task_id: '32', reason: 'AC_ENDPOINT_UNPROVEN' },
    ] })
    try {
      expect(wrapper.text()).toContain('采集时的 AC 地址或主备角色变化')
      expect(wrapper.text()).toContain('无法核实当次 AC 采集地址或角色')
      expect(wrapper.find('[data-testid=ac-fit-ap-history-connection-record]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it.each([undefined, '9007199254740993'])('shows CAPWAP times and both captures (FIT-AP ID %s)', async (fit_ap_id) => {
    const wrapper = await openHistory({ ...second, capwap_establishment_updates: [{
      ...event, fit_ap_id, previous_observed_at_ns: '1780039000000',
      device_time_source: 'AC_CONNECTION_RECORD', observed_at_source: 'AC_RESOURCE_CAPTURE',
      previous_device_time: '12-28 15:00:01', device_time: '12-28 15:00:02',
    }] })
    try {
      const updates = wrapper.get('[data-testid=ac-fit-ap-capwap-time-updates]')
      expect(updates.text()).toContain('设备记录时间 12-28 15:00:01 → 12-28 15:00:02')
      if (fit_ap_id === undefined) expect(updates.text()).not.toContain('FIT-AP ID')
      else expect(updates.text()).toContain('FIT-AP ID 9007199254740993')
      expect(updates.text()).toContain('备用 192.0.2.23')
      expect(updates.text()).toContain('采集时间')
      expect(wrapper.find('[data-testid=ac-fit-ap-history-connection-record]').exists()).toBe(false)
      const evidence = vi.mocked(getV2PersistedTaskRawEvidence).mockReset()
        .mockResolvedValueOnce(raw({ 'display wlan ap all connection-record': 'previous' }))
        .mockResolvedValueOnce(raw({ 'display wlan ap all': 'inventory', 'display wlan ap all connection-record': 'current' }))
      await updates.get('[data-testid=ac-fit-ap-capwap-previous-raw]').trigger('click')
      await flushPromises()
      expect(evidence.mock.calls[0]?.slice(1, 4)).toEqual(['30', '40', event.previous_raw_receipt_sha256])
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe('previous')
      await updates.get('[data-testid=ac-fit-ap-capwap-current-raw]').trigger('click')
      await flushPromises()
      expect(evidence.mock.calls[1]?.slice(1, 4)).toEqual(['31', '41', event.raw_receipt_sha256])
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe('current')
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview]').text()).not.toContain('inventory')
    } finally {
      wrapper.unmount()
    }
  })

  it('reads the original connection time from the old AC event without a Current AP row', async () => {
    const connectionPage: AcFitApConnectionHistoryPage = {
      site_id: '1', launch_id: 'a'.repeat(32), ac_id: '2', address_id: '3', role: 'BACKUP',
      address: '192.0.2.23', ap_mac: event.ap_mac, from_ns: event.observed_at_ns, before_ns: '1780040000001',
      observations: [{
        task_id: event.task_id, session_id: event.session_id, observed_at_ns: event.observed_at_ns,
        reason: null, raw_receipt_sha256: event.raw_receipt_sha256, fact_count: 1, fit_ap_id: 42,
        record: { ap_name: 'AP-01', apid: event.apid, state: 'Offline', ip: '192.0.2.31', device_time: '12-28 15:00:01' },
      }],
      next_cursor: null,
    }
    const read = vi.mocked(getAcFitApConnectionHistoryPage).mockReset().mockResolvedValueOnce(connectionPage)
    const wrapper = await openHistoryWithEvidence()
    try {
      const open = wrapper.get('[data-testid="ac-fit-ap-history-connection-record"]')
      await open.trigger('click')
      await flushPromises()
      expect(read).toHaveBeenCalledExactlyOnceWith({
        siteId: '1', launchId: 'a'.repeat(32), acId: '2', addressId: '3', role: 'BACKUP',
        address: '192.0.2.23', apMac: event.ap_mac,
      }, {
        fromNs: event.observed_at_ns, beforeNs: '1780040000001',
        after: { observed_at_ns: event.observed_at_ns, task_id: '30' }, signal: expect.any(AbortSignal),
      })
      const displayed = wrapper.get('[data-testid="ac-fit-ap-history-connection-observation"]').text()
      expect(displayed).toContain('APID 8 · Offline · FIT-AP ID 42')
      expect(displayed).toContain('12-28 15:00:01')

      const observation = connectionPage.observations[0]!
      read.mockResolvedValueOnce({ ...connectionPage, observations: [{ ...observation, record: {
        ...observation.record!, apid: '9', device_time: '12-28 15:01:01',
      } }] })
      await open.trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="ac-fit-ap-history-connection-observation"]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('12-28 15:01:01')
      expect(wrapper.text()).not.toContain('FIT-AP ID 42')

      let finishRead!: (page: AcFitApConnectionHistoryPage) => void
      read.mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve }))
      await open.trigger('click')
      const signal = read.mock.calls.at(-1)?.[1].signal
      await wrapper.setProps({ addressId: '6' })
      expect(signal?.aborted).toBe(true)
      finishRead(connectionPage)
      await flushPromises()
      expect(wrapper.find('[data-testid="ac-fit-ap-history-connection-observation"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('offers Raw evidence when the snapshot lacks a proven capture endpoint', async () => {
    const wrapper = await openHistoryWithEvidence({ ...event, role: undefined, address: undefined })
    try {
      expect(wrapper.find('[data-testid=ac-fit-ap-history-connection-record]').exists()).toBe(false)
      expect(wrapper.find('[data-testid=ac-fit-ap-history-current-raw]').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })

  it('shows the inventory change from the exact Raw pair when the optional connection record still reports Run', async () => {
    const inventoryHeader = 'AP name APID State Model Serial ID Group name Online time\n'
    const previousInventory = inventoryHeader + 'AP-01 8 R/M WA6624X SN-01 default 1:00:00'
    const currentInventory = inventoryHeader + 'AP-01 8 Idle WA6624X SN-01 default 1:00:00'
    const legacyConnectionRecord = 'AP-01 Run 12-28 15:00:00'
    vi.mocked(getV2PersistedTaskRawEvidence).mockReset()
      .mockResolvedValueOnce(raw({ 'display wlan ap all': previousInventory, 'display wlan ap all connection-record': legacyConnectionRecord }))
      .mockResolvedValueOnce(raw({ 'display wlan ap all': currentInventory, 'display wlan ap all connection-record': legacyConnectionRecord }))
      .mockResolvedValueOnce(raw({ 'display wlan ap all': currentInventory }))
    const wrapper = await openHistoryWithEvidence()
    try {
      await wrapper.get('[data-testid=ac-fit-ap-history-previous-raw]').trigger('click')
      await flushPromises()
      const scope = { siteId: '1', launchId: 'a'.repeat(32) }
      expect(getV2PersistedTaskRawEvidence).toHaveBeenNthCalledWith(1, scope, '30', '40', 'c'.repeat(64), expect.any(AbortSignal))
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe(previousInventory)

      const current = wrapper.get('[data-testid=ac-fit-ap-history-current-raw]')
      await current.trigger('click')
      await flushPromises()
      expect(getV2PersistedTaskRawEvidence).toHaveBeenNthCalledWith(2, scope, '31', '41', 'd'.repeat(64), expect.any(AbortSignal))
      const preview = wrapper.get('[data-testid=ac-fit-ap-history-raw-preview]')
      expect(preview.get('pre').text()).toBe(currentInventory)
      await preview.get('[data-testid=ac-fit-ap-history-raw-connection-output]').trigger('click')
      expect(preview.get('pre').text()).toBe(legacyConnectionRecord)

      await current.trigger('click')
      await flushPromises()
      const inventoryOnly = wrapper.get('[data-testid=ac-fit-ap-history-raw-preview]')
      expect(inventoryOnly.get('pre').text()).toBe(currentInventory)
      expect(inventoryOnly.find('[data-testid=ac-fit-ap-history-raw-connection-output]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('aborts Raw when the AC address changes and ignores late evidence', async () => {
    let finishRaw!: (payload: Uint8Array) => void
    const readRaw = vi.mocked(getV2PersistedTaskRawEvidence).mockReset().mockImplementation(
      () => new Promise(resolve => { finishRaw = resolve }),
    )
    const wrapper = await openHistoryWithEvidence()
    try {
      await wrapper.get('[data-testid=ac-fit-ap-history-current-raw]').trigger('click')
      const signal = readRaw.mock.calls[0]?.[4]
      expect(signal?.aborted).toBe(false)
      await wrapper.setProps({ addressId: '6' })
      expect(signal?.aborted).toBe(true)
      finishRaw(raw({ 'display wlan ap all connection-record': 'stale raw' }))
      await flushPromises()
      expect(wrapper.find('[data-testid=ac-fit-ap-history-raw-preview]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('stale raw')
    } finally {
      wrapper.unmount()
    }
  })

  it('keeps a late inventory row reachable from the same verified payload', async () => {
    const headline = 'AP name APID State Model Serial ID Group name Online time\n'
    const earlierRows = Array.from({ length: 180 }, (_, index) =>
      'another AP-' + index + ' ' + (index + 10) + ' R/M WA6624X SN-' + index + ' default 1:00:00\n',
    ).join('')
    const selectedRow = 'AP-01 8 Idle WA6624X SN-01 default 1:00:00'
    const rawRead = vi.mocked(getV2PersistedTaskRawEvidence).mockReset().mockResolvedValueOnce(raw({
      'display wlan ap all': headline + earlierRows + selectedRow,
    }))
    const wrapper = await openHistoryWithEvidence()
    try {
      await wrapper.get('[data-testid=ac-fit-ap-history-current-raw]').trigger('click')
      await flushPromises()
      const preview = wrapper.get('[data-testid=ac-fit-ap-history-raw-preview]')
      expect(preview.get('pre').text()).not.toContain(selectedRow)
      await preview.findAll('button').find(button => button.text() === '下一段回显')!.trigger('click')
      expect(preview.get('pre').text()).toContain(selectedRow)
      expect(rawRead).toHaveBeenCalledTimes(1)
      await preview.findAll('button').find(button => button.text() === '上一段回显')!.trigger('click')
      expect(preview.get('pre').text()).toContain(headline.trim())
    } finally {
      wrapper.unmount()
    }
  })

  it('retains the page window, accumulates pagination, and shows unresolved lineage', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1780086400000)
    vi.mocked(getAcFitApHistoryEventPage).mockReset().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const wrapper = mount(AcFitApHistoryEvents, {
      props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
      global: { stubs: { 'el-button': defineComponent({ emits: ['click'], setup(_, { emit }) { return () => h('button', { onClick: () => emit('click') }) } }), 'el-dialog': { template: '<div><slot /></div>' }, 'el-table': { template: '<div><slot /></div>' }, 'el-table-column': true, 'el-alert': true }, directives: { loading: () => undefined } },
    })
    await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('SOURCE_GENERATION_OR_TARGET_CHANGED')
    await wrapper.get('.event-actions button').trigger('click')
    await flushPromises()
    expect(getAcFitApHistoryEventPage).toHaveBeenCalledTimes(2)
    expect(vi.mocked(getAcFitApHistoryEventPage).mock.calls[1]?.[1]).toMatchObject({ fromNs: 1780000000000, beforeNs: 1780086400000, after: first.next_cursor })
    expect(wrapper.text()).toContain('已读取 3 个完整快照')
    wrapper.unmount()
    vi.restoreAllMocks()
  })

  it('replays an older event from the selected window and discards late pages and Raw from the old window', async () => {
    const dayMs = 86_400_000
    const beforeMs = 1_780_086_400_000
    const clock = vi.spyOn(Date, 'now').mockReturnValue(beforeMs)
    const eventFromTwoDaysAgo = {
      ...event, ap_name: 'AP-older', observed_at_ns: String(BigInt(beforeMs - 2 * dayMs) * 1_000_000n),
      previous_task_id: '50', task_id: '51', previous_session_id: '60', session_id: '61',
      previous_raw_receipt_sha256: 'e'.repeat(64), raw_receipt_sha256: 'f'.repeat(64),
    }
    const olderCursor = { observed_at_ns: eventFromTwoDaysAgo.observed_at_ns, task_id: eventFromTwoDaysAgo.task_id }
    const wrapper = await openHistory({ ...first, events: [event] })
    const read = vi.mocked(getAcFitApHistoryEventPage)
    let finishOldPage!: (value: AcFitApHistoryEventPage) => void
    read.mockImplementationOnce(() => new Promise(resolve => { finishOldPage = resolve }))
      .mockResolvedValueOnce({ ...first, events: [eventFromTwoDaysAgo], unresolved: [], next_cursor: olderCursor })
      .mockResolvedValueOnce(second)
    let finishOldRaw!: (value: Uint8Array) => void
    const readRaw = vi.mocked(getV2PersistedTaskRawEvidence).mockReset()
      .mockImplementationOnce(() => new Promise(resolve => { finishOldRaw = resolve }))
      .mockResolvedValueOnce(raw({ 'display wlan ap all': 'older previous inventory' }))
      .mockResolvedValueOnce(raw({ 'display wlan ap all': 'older current inventory' }))
    try {
      const range = wrapper.get<HTMLSelectElement>('select')
      expect(range.element.value).toBe('1')
      expect(read.mock.calls[0]?.[1]).toMatchObject({ fromNs: beforeMs - dayMs, beforeNs: beforeMs })
      await wrapper.get('[data-testid=ac-fit-ap-history-current-raw]').trigger('click')
      await wrapper.get('.event-actions button').trigger('click')
      await range.setValue('7')
      expect(readRaw.mock.calls[0]?.[4]?.aborted).toBe(true)
      expect(read.mock.calls[1]?.[1].signal?.aborted).toBe(true)
      expect(read.mock.calls[2]?.[1]).toMatchObject({ fromNs: beforeMs - 7 * dayMs, beforeNs: beforeMs, after: undefined })
      finishOldPage({ ...second, unresolved: [{ task_id: '99', reason: 'LATE_OLD_PAGE' }] })
      finishOldRaw(raw({ 'display wlan ap all': 'late old Raw' }))
      await flushPromises()
      expect(wrapper.text()).not.toContain('LATE_OLD_PAGE')
      expect(wrapper.find('[data-testid=ac-fit-ap-history-raw-preview]').exists()).toBe(false)
      expect(wrapper.findAll('[data-testid=ac-fit-ap-history-current-raw]')).toHaveLength(1)

      clock.mockReturnValue(beforeMs + dayMs)
      await wrapper.get('.event-actions button').trigger('click')
      await flushPromises()
      expect(read.mock.calls[3]?.[1]).toMatchObject({ fromNs: beforeMs - 7 * dayMs, beforeNs: beforeMs, after: olderCursor })
      const scope = { siteId: '1', launchId: 'a'.repeat(32) }
      await wrapper.get('[data-testid=ac-fit-ap-history-previous-raw]').trigger('click')
      await flushPromises()
      expect(readRaw).toHaveBeenNthCalledWith(2, scope, '50', '60', 'e'.repeat(64), expect.any(AbortSignal))
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe('older previous inventory')
      await wrapper.get('[data-testid=ac-fit-ap-history-current-raw]').trigger('click')
      await flushPromises()
      expect(readRaw).toHaveBeenNthCalledWith(3, scope, '51', '61', 'f'.repeat(64), expect.any(AbortSignal))
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe('older current inventory')

      read.mockResolvedValueOnce(second)
      await range.setValue('31')
      await flushPromises()
      expect(read.mock.calls[4]?.[1]).toMatchObject({
        fromNs: beforeMs - 30 * dayMs, beforeNs: beforeMs + dayMs, after: undefined,
      })
      expect(wrapper.find('[data-testid=ac-fit-ap-history-raw-preview]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
      clock.mockRestore()
    }
  })

  it('aborts an in-flight request when AC target changes', async () => {
    let signal: AbortSignal | undefined
    vi.mocked(getAcFitApHistoryEventPage).mockImplementation((_target, options) => {
      signal = options?.signal
      return new Promise(() => undefined)
    })
    const wrapper = mount(AcFitApHistoryEvents, {
      props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
      global: { stubs: { 'el-button': defineComponent({ emits: ['click'], setup(_, { emit }) { return () => h('button', { onClick: () => emit('click') }) } }), 'el-dialog': true }, directives: { loading: () => undefined } },
    })
    await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
    await flushPromises()
    await wrapper.setProps({ acId: '4' })
    expect(signal?.aborted).toBe(true)
    wrapper.unmount()
  })

  it('shows a readable failure and clears loading after a failed request', async () => {
    vi.mocked(getAcFitApHistoryEventPage).mockRejectedValue(new Error('unavailable'))
    const wrapper = mount(AcFitApHistoryEvents, {
      props: { siteId: 1, launchId: 'a'.repeat(32), acId: 2, addressId: 3 },
      global: { stubs: { 'el-button': defineComponent({ emits: ['click'], setup(_, { emit }) { return () => h('button', { onClick: () => emit('click') }) } }), 'el-dialog': { template: '<div><slot /></div>' }, 'el-alert': { props: ['title'], template: '<div>{{ title }}</div>' } }, directives: { loading: () => undefined } },
    })
    await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AC FIT-AP 状态历史读取失败')
    expect(wrapper.find('[data-testid=ac-fit-ap-history-events-open]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('retains the verified page and Raw when the same window refresh fails', async () => {
    vi.mocked(getV2PersistedTaskRawEvidence).mockReset().mockResolvedValueOnce(raw({ 'display wlan ap all': 'verified inventory' }))
    const wrapper = await openHistory({ ...second, events: [event] })
    try {
      await wrapper.get('[data-testid=ac-fit-ap-history-current-raw]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe('verified inventory')
      vi.mocked(getAcFitApHistoryEventPage).mockRejectedValueOnce(new Error('temporary failure'))
      await wrapper.get('[data-testid=ac-fit-ap-history-events-open]').trigger('click')
      await flushPromises()
      expect(getAcFitApHistoryEventPage).toHaveBeenCalledTimes(2)
      expect(wrapper.text()).toContain('APID 8')
      expect(wrapper.get('[data-testid=ac-fit-ap-history-raw-preview] pre').text()).toBe('verified inventory')
      expect(wrapper.text()).toContain('AC FIT-AP 状态历史读取失败')
    } finally {
      wrapper.unmount()
    }
  })
})
