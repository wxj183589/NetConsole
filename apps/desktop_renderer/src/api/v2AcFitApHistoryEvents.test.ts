import { describe, expect, it, vi } from 'vitest'
import { getAcFitApHistoryEventPage } from './v2AcFitApHistoryEvents'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => mocks)

const target = { siteId: '9007199254740993', launchId: 'a'.repeat(32), acId: '9007199254740994', addressId: '9007199254740995' }
const basePage = {
  model: 'netconsole-v2-ac-fit-ap-history-events', schema_version: 1, site_id: target.siteId, launch_id: target.launchId,
  ac_id: target.acId, address_id: target.addressId, from_ns: '1000000000', before_ns: '2000000000',
  coverage: 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS',
  projection: 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE', scanned_snapshots: 2,
  events: [], unresolved: [{ task_id: '9007199254740996', apid: '9007199254740997', reason: 'SOURCE_GENERATION_OR_TARGET_CHANGED' }],
  has_more: true, next_cursor: { observed_at_ns: '1500000000', task_id: '9007199254740998' },
}

describe('AC FIT-AP history event API', () => {
  it('keeps integer target, fixed time window, cursor, and unresolved evidence', async () => {
    mocks.apiRequest.mockResolvedValue(basePage)
    await expect(getAcFitApHistoryEventPage(target, { fromNs: '1000000000', beforeNs: '2000000000', after: { observed_at_ns: '1200000000', task_id: '9007199254740995' } })).resolves.toEqual(basePage)
    const [url, options] = mocks.apiRequest.mock.calls[0]!
    expect(url).toContain(`site_id=${target.siteId}`)
    expect(url).toContain('after_ns=1200000000')
    expect(url).toContain('after_task_id=9007199254740995')
    expect(options.coalesce).toBe(false)
  })

  it('rejects malformed unresolved rows and non-advancing cursors', async () => {
    mocks.apiRequest.mockResolvedValue({ ...basePage, unresolved: [{ task_id: '9007199254740996', reason: '' }] })
    await expect(getAcFitApHistoryEventPage(target, { fromNs: '1000000000', beforeNs: '2000000000' })).rejects.toThrow('历史未确认记录无效')
    mocks.apiRequest.mockResolvedValue({ ...basePage, unresolved: [], next_cursor: { observed_at_ns: '1200000000', task_id: '9007199254740996' } })
    await expect(getAcFitApHistoryEventPage(target, { fromNs: '1000000000', beforeNs: '2000000000', after: { observed_at_ns: '1200000000', task_id: '9007199254740996' } })).rejects.toThrow('历史事件游标无效')
  })

  it('rejects unordered events and a cursor older than the last returned event', async () => {
    const older = {
      event_kind: 'AP_OFFLINE' as const, ac_id: target.acId, address_id: target.addressId, source_id: 4, generation_id: 5,
      apid: 8, ap_mac: null, ap_name: 'AP-01', previous_state: 'online' as const, state: 'offline' as const,
      observed_at_ns: '1100000000', previous_task_id: 30, task_id: 31,
      previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
      previous_raw_receipt_sha256: 'c'.repeat(64), raw_receipt_sha256: 'd'.repeat(64),
    }
    const newer = { ...older, event_kind: 'AP_ONLINE' as const, previous_state: 'offline' as const,
      state: 'online' as const, observed_at_ns: '1200000000', previous_task_id: 31, task_id: 32 }
    mocks.apiRequest.mockResolvedValueOnce({ ...basePage, events: [newer, older], has_more: false, next_cursor: null })
    await expect(getAcFitApHistoryEventPage(target, { fromNs: basePage.from_ns, beforeNs: basePage.before_ns }))
      .rejects.toThrow('历史事件页顺序无效')

    mocks.apiRequest.mockResolvedValueOnce({ ...basePage, events: [older, newer], next_cursor: { observed_at_ns: '1150000000', task_id: 31 } })
    await expect(getAcFitApHistoryEventPage(target, { fromNs: basePage.from_ns, beforeNs: basePage.before_ns }))
      .rejects.toThrow('历史事件游标无效')
  })

  it('keeps distinct AP events and both Raw bindings from one snapshot on a continuation page', async () => {
    const snapshotEvent = {
      event_kind: 'AP_OFFLINE', ac_id: target.acId, address_id: target.addressId, source_id: 4, generation_id: 5,
      apid: '9007199254740993', ap_mac: '001122334455', ap_name: 'AP-01', previous_state: 'online', state: 'offline',
      observed_at_ns: '1400000000', previous_task_id: 30, task_id: 31, previous_session_id: 40, session_id: 41,
      role: 'PRIMARY', address: '192.0.2.23', previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
      previous_raw_receipt_sha256: 'c'.repeat(64), raw_receipt_sha256: 'd'.repeat(64),
    }
    const otherAp = { ...snapshotEvent, apid: 8, ap_mac: '001122334466', ap_name: 'AP-02',
      event_kind: 'AP_ONLINE', previous_state: 'offline', state: 'online' }
    const nextTask = { ...snapshotEvent, previous_task_id: 31, task_id: 32, previous_session_id: 41, session_id: 42,
      event_kind: 'AP_ONLINE', previous_state: 'offline', state: 'online',
      previous_raw_sha256: snapshotEvent.raw_sha256, previous_raw_receipt_sha256: snapshotEvent.raw_receipt_sha256,
      raw_sha256: 'e'.repeat(64), raw_receipt_sha256: 'f'.repeat(64) }
    const after = { observed_at_ns: '1200000000', task_id: 30 }
    const options = { fromNs: basePage.from_ns, beforeNs: basePage.before_ns, after }
    const next_cursor = { observed_at_ns: nextTask.observed_at_ns, task_id: nextTask.task_id }
    const page = { ...basePage, events: [snapshotEvent, otherAp, nextTask], next_cursor }
    mocks.apiRequest.mockResolvedValueOnce(page)
    await expect(getAcFitApHistoryEventPage(target, options)).resolves.toEqual(page)

    for (const events of [
      [snapshotEvent, otherAp, { ...snapshotEvent }],
      [nextTask, snapshotEvent],
      [snapshotEvent, { ...otherAp, session_id: 42 }],
      [{ ...snapshotEvent, ...after }],
    ]) {
      mocks.apiRequest.mockResolvedValueOnce({ ...page, events })
      await expect(getAcFitApHistoryEventPage(target, options)).rejects.toThrow('历史事件页顺序无效')
    }
  })

  it('accepts prior event pages and requires any new Raw session binding to be complete', async () => {
    const event = {
      event_kind: 'AP_OFFLINE', ac_id: target.acId, address_id: target.addressId, source_id: 4, generation_id: 5,
      apid: 8, ap_mac: null, ap_name: 'AP-01', previous_state: 'online', state: 'offline',
      observed_at_ns: '1400000000', previous_task_id: 30, task_id: 31,
      previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
      previous_raw_receipt_sha256: 'c'.repeat(64), raw_receipt_sha256: 'd'.repeat(64),
    }
    const options = { fromNs: basePage.from_ns, beforeNs: basePage.before_ns }
    const oldPage = { ...basePage, events: [event] }
    const exactEvent = { ...event, previous_session_id: 40, session_id: '9007199254740999' }
    const exactPage = { ...basePage, events: [{ ...exactEvent, role: 'BACKUP', address: '192.0.2.23' }] }
    const periodZero = { ...exactPage.events[0]!, previous_observed_at_ns: '900000000',
      fit_ap_id: '9007199254740993', fit_ap_assignment_period: '0' }
    const periodZeroPage = { ...basePage, events: [periodZero] }
    mocks.apiRequest.mockResolvedValueOnce(oldPage).mockResolvedValueOnce(exactPage)
      .mockResolvedValueOnce(periodZeroPage)
      .mockResolvedValueOnce({ ...basePage, events: [{ ...periodZero, fit_ap_id: undefined }] })
      .mockResolvedValueOnce({ ...basePage, events: [{ ...event, session_id: 41 }] })
      .mockResolvedValueOnce({ ...basePage, events: [{ ...exactEvent, role: 'BACKUP' }] })
    await expect(getAcFitApHistoryEventPage(target, options)).resolves.toEqual(oldPage)
    await expect(getAcFitApHistoryEventPage(target, options)).resolves.toEqual(exactPage)
    await expect(getAcFitApHistoryEventPage(target, options)).resolves.toEqual(periodZeroPage)
    await expect(getAcFitApHistoryEventPage(target, options)).rejects.toThrow('历史事件证据无效')
    await expect(getAcFitApHistoryEventPage(target, options)).rejects.toThrow('历史事件证据无效')
    await expect(getAcFitApHistoryEventPage(target, options)).rejects.toThrow('历史事件证据无效')
  })

  it('rejects event identities that cannot be traced to a physical AP MAC', async () => {
    const event = {
      event_kind: 'AP_OFFLINE', ac_id: target.acId, address_id: target.addressId, source_id: 4, generation_id: 5,
      apid: 8, ap_mac: '001122334455', ap_name: 'AP-01', previous_state: 'online', state: 'offline',
      observed_at_ns: '1400000000', previous_task_id: 30, task_id: 31,
      previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
      previous_raw_receipt_sha256: 'c'.repeat(64), raw_receipt_sha256: 'd'.repeat(64),
    }
    const options = { fromNs: basePage.from_ns, beforeNs: basePage.before_ns }
    for (const ap_mac of ['00112233445g', '01005e000001', '000000000000', '00:11:22:33:44:55']) {
      mocks.apiRequest.mockResolvedValueOnce({ ...basePage, events: [{ ...event, ap_mac }] })
      await expect(getAcFitApHistoryEventPage(target, options)).rejects.toThrow('历史事件证据无效')
    }
  })

  it('validates a reported CAPWAP time update independently of state changes', async () => {
    const update = {
      ac_id: target.acId, address_id: target.addressId, source_id: 4, generation_id: 5,
      apid: 8, ap_name: 'AP-01', ap_mac: '001122334455', role: 'BACKUP', address: '192.0.2.23',
      previous_observed_at_ns: '900000000', observed_at_ns: '1400000000',
      previous_task_id: 30, task_id: 31, previous_session_id: 40, session_id: 41,
      previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
      previous_raw_receipt_sha256: 'c'.repeat(64), raw_receipt_sha256: 'd'.repeat(64),
      device_time_source: 'AC_CONNECTION_RECORD', observed_at_source: 'AC_RESOURCE_CAPTURE',
      previous_device_time: '12-28 15:00:01', device_time: '12-28  15:00:02',
    }
    const options = { fromNs: basePage.from_ns, beforeNs: basePage.before_ns }
    const page = { ...basePage, capwap_establishment_updates: [update] }
    mocks.apiRequest.mockResolvedValueOnce(page)
    await expect(getAcFitApHistoryEventPage(target, options)).resolves.toEqual(page)
    const identifiedPage = { ...page, capwap_establishment_updates: [{ ...update,
      fit_ap_id: '9007199254740993', fit_ap_assignment_period: '0' }] }
    mocks.apiRequest.mockResolvedValueOnce(identifiedPage)
    await expect(getAcFitApHistoryEventPage(target, options)).resolves.toEqual(identifiedPage)
    for (const invalid of [
      { device_time: '12-28 15:00:00' }, { device_time: '12-29 15:00:02' },
      { previous_observed_at_ns: update.observed_at_ns }, { previous_session_id: undefined },
      { raw_receipt_sha256: 'missing' }, { address_id: 4 },
      { ap_mac: '01005e000001' }, { ap_mac: 'ffffffffffff' }, { ap_mac: '000000000000' },
      { fit_ap_id: null }, { fit_ap_id: 0 }, { fit_ap_id: 9007199254740992 }, { fit_ap_id: '9223372036854775808' },
      { fit_ap_assignment_period: '0' },
    ]) {
      mocks.apiRequest.mockResolvedValueOnce({ ...page, capwap_establishment_updates: [{ ...update, ...invalid }] })
      await expect(getAcFitApHistoryEventPage(target, options)).rejects.toThrow('最近接入时刻证据无效')
    }
  })
})
