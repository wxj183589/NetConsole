// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { downloadBackendResource } from '../../platform/runtime'
import SwitchManagementAddressHistory from './SwitchManagementAddressHistory.vue'

const scope = { siteId: '8', launchId: 'a'.repeat(32), deviceId: '9007199254740993', deviceKind: 'ac' }
const closedBackup = { address_id: '9007199254741011', role: 'BACKUP', address: '2001:db8::21',
  opened_at_ns: null, closed_at_ns: '1792000000000000123' }
const closedPrimary = { ...closedBackup, address_id: '9007199254741010', role: 'PRIMARY', address: '192.0.2.18' }
const apMac = '001122334455'
const fitApId = '9007199254741093'
const assignmentPeriod = 2
const observedAt = String(BigInt(closedBackup.closed_at_ns) - 1n)
const previousObservedAt = String(BigInt(observedAt) - 1n)
const receipt = 'b'.repeat(64)
const task = { task_id: '30', session_id: '40', state: 'COMPLETED', operation: 'AC_FIT_AP_RESOURCES',
  outcome: 'OBSERVED', fact_count: 1, completed_at_ns: observedAt }
const api = vi.mocked(apiRequest)
const download = vi.mocked(downloadBackendResource)

vi.mock('../../api/client', () => ({ apiRequest: vi.fn() }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: scope.siteId, launchId: scope.launchId } }),
  downloadBackendResource: vi.fn(), resolveApiUrl: (path: string) => path,
}))

function mountHistory() {
  return mount(SwitchManagementAddressHistory, { props: scope, global: {
    stubs: {
      'el-button': { props: { disabled: Boolean, nativeType: { type: String, default: 'button' } },
        template: '<button :disabled="disabled" :type="nativeType"><slot/></button>' },
      'el-dialog': { props: ['modelValue'], template: '<div v-if="modelValue"><slot/></div>' },
      'el-alert': { props: ['title'], template: '<p role="alert">{{ title }}</p>' },
      'el-table': { template: '<div><slot/></div>' }, 'el-table-column': true,
      V2CollectionHistoryPanel: true,
    },
    directives: { loading: () => undefined },
  } })
}

function decodePath(path: string) {
  return new URL(path, 'http://localhost')
}

const closedBackupSelector = '[data-testid="switch-closed-address-' + closedBackup.address_id + '"]'
const closedPrimarySelector = '[data-testid="switch-closed-address-' + closedPrimary.address_id + '"]'
const historyToggle = '[data-testid="switch-address-history-toggle"]'
const eventsOpen = '[data-testid="ac-fit-ap-history-events-open"]'
const replayOpen = '[data-testid="ac-fit-ap-history-connection-record"]'
const connectionObservation = '[data-testid="ac-fit-ap-history-connection-observation"]'

describe('closed AC address history', () => {
  let replayAssignmentPeriod: number

  beforeEach(() => {
    replayAssignmentPeriod = assignmentPeriod
    api.mockReset().mockImplementation(async path => {
      const url = decodePath(path)
      const params = url.searchParams
      const endpoint = { site_id: Number(scope.siteId), launch_id: scope.launchId, ac_id: scope.deviceId,
        address_id: params.get('address_id'), from_ns: params.get('from_ns'), before_ns: params.get('before_ns') }
      if (url.pathname.endsWith('/management-address-history')) {
        return { model: 'netconsole-v2-integer', schema_version: 1, site_id: scope.siteId, launch_id: scope.launchId,
          device_id: scope.deviceId, items: [closedBackup, closedPrimary], next_cursor: null }
      }
      if (url.pathname.endsWith('/history-events')) {
        const events = endpoint.before_ns === closedBackup.closed_at_ns ? [{
          ac_id: scope.deviceId, address_id: closedBackup.address_id, role: closedBackup.role, address: closedBackup.address,
          event_kind: 'AP_OFFLINE', source_id: 4, generation_id: 5, apid: 7, ap_mac: apMac, ap_name: 'Old AP',
          previous_state: 'online', state: 'offline', observed_at_ns: observedAt, previous_observed_at_ns: previousObservedAt,
          fit_ap_id: fitApId, fit_ap_assignment_period: assignmentPeriod,
          previous_task_id: 29, task_id: Number(task.task_id), previous_session_id: 39, session_id: Number(task.session_id),
          previous_raw_sha256: 'a'.repeat(64), raw_sha256: 'c'.repeat(64),
          previous_raw_receipt_sha256: 'd'.repeat(64), raw_receipt_sha256: receipt,
        }] : []
        return { ...endpoint, model: 'netconsole-v2-ac-fit-ap-history-events', schema_version: 1,
          coverage: 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS',
          projection: 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE',
          scanned_snapshots: events.length ? 2 : 0, events, unresolved: [], has_more: false, next_cursor: null }
      }
      if (url.pathname.endsWith('/connection-history')) {
        return { ...endpoint, role: closedBackup.role, address: closedBackup.address, ap_mac: apMac, next_cursor: null,
          observations: [{ task_id: task.task_id, session_id: task.session_id, observed_at_ns: observedAt, reason: null,
            raw_receipt_sha256: receipt, fact_count: 1, fit_ap_id: fitApId, fit_ap_assignment_period: replayAssignmentPeriod,
            record: { ap_name: 'Old AP', apid: '7', state: 'Offline', ip: '192.0.2.71', device_time: '10-14 12:30:04' } }] }
      }
      if (url.pathname.endsWith('/tasks/' + task.task_id)) {
        return { site_id: Number(scope.siteId), launch_id: scope.launchId,
          task: { ...task, task_id: Number(task.task_id), session_id: Number(task.session_id) } }
      }
      throw new Error('Unexpected request: ' + path)
    })
    download.mockReset().mockResolvedValue({ status: 'saved' })
  })

  it('reads structured history at nanosecond precision and saves the original closed backup Raw', async () => {
    const wrapper = mountHistory()
    try {
      await wrapper.get(historyToggle).trigger('click')
      await flushPromises()
      await wrapper.get(closedBackupSelector).trigger('click')
      await wrapper.get(eventsOpen).trigger('click')
      await flushPromises()
      const events = decodePath(api.mock.lastCall![0]).searchParams
      expect(events.get('ac_id')).toBe(scope.deviceId)
      expect(events.get('address_id')).toBe(closedBackup.address_id)
      expect(events.get('before_ns')).toBe(closedBackup.closed_at_ns)
      await wrapper.get(replayOpen).trigger('click')
      await flushPromises()
      const exactQuery = decodePath(api.mock.lastCall![0]).searchParams
      expect(Object.fromEntries(exactQuery)).toMatchObject({
        address_id: closedBackup.address_id, role: closedBackup.role, address: closedBackup.address,
        from_ns: observedAt, before_ns: closedBackup.closed_at_ns, after_ns: observedAt, after_task_id: '29',
      })
      expect(wrapper.get(connectionObservation).text()).toContain(`FIT-AP ID ${fitApId} · 归属期 ${assignmentPeriod}`)
      const earlier = new Date('2026-07-06T00:00:00')
      await wrapper.get('input[type=date]').setValue('2026-07-05')
      await flushPromises()
      expect(decodePath(api.mock.lastCall![0]).searchParams.get('before_ns')).toBe(String(BigInt(earlier.getTime()) * 1_000_000n))

      const form = wrapper.get('form')
      await form.get('input').setValue('00:11:22:33:44:55')
      await form.trigger('submit')
      await flushPromises()
      const connection = decodePath(api.mock.lastCall![0])
      expect(connection.pathname.endsWith('/connection-history')).toBe(true)
      expect(Object.fromEntries(connection.searchParams)).toMatchObject({
        site_id: scope.siteId, requested_launch_id: scope.launchId, ac_id: scope.deviceId,
        address_id: closedBackup.address_id, role: closedBackup.role, address: closedBackup.address,
        ap_mac: apMac, before_ns: closedBackup.closed_at_ns,
      })
      const history = wrapper.get('[data-testid="ac-fit-ap-connection-history"]')
      expect(history.text()).toContain(`FIT-AP ID ${fitApId}`)
      expect(history.text()).toContain('10-14 12:30:04')
      await history.get('tbody button').trigger('click')
      await flushPromises()
      expect(download).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
        apiPath: '/api/v2/integer/tasks/history/30/raw',
        query: { site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: task.session_id, receipt_sha256: receipt },
      }))
    } finally {
      wrapper.unmount()
    }
  })

  it('rejects connection replay from a different FIT-AP assignment period', async () => {
    replayAssignmentPeriod = assignmentPeriod + 1
    const wrapper = mountHistory()
    try {
      await wrapper.get(historyToggle).trigger('click')
      await flushPromises()
      await wrapper.get(closedBackupSelector).trigger('click')
      await wrapper.get(eventsOpen).trigger('click')
      await flushPromises()
      await wrapper.get(replayOpen).trigger('click')
      await flushPromises()
      expect(wrapper.find(connectionObservation).exists()).toBe(false)
      expect(wrapper.text()).toContain('未核实所选快照的 AP 连接记录。')
    } finally {
      wrapper.unmount()
    }
  })

  it('aborts reads for the previous AC address when another closed address is selected', async () => {
    const wrapper = mountHistory()
    try {
      await wrapper.get(historyToggle).trigger('click')
      await flushPromises()
      await wrapper.get(closedBackupSelector).trigger('click')
      api.mockImplementation(() => new Promise(() => {}))
      await wrapper.get(eventsOpen).trigger('click')
      const eventSignal = api.mock.lastCall?.[1]?.signal
      const form = wrapper.get('form')
      await form.get('input').setValue(apMac)
      await form.trigger('submit')
      const connectionSignal = api.mock.lastCall?.[1]?.signal
      expect(eventSignal?.aborted).toBe(false)
      expect(connectionSignal?.aborted).toBe(false)
      await wrapper.get(closedPrimarySelector).trigger('click')
      expect(eventSignal?.aborted).toBe(true)
      expect(connectionSignal?.aborted).toBe(true)
      expect(wrapper.get<HTMLInputElement>('form input').element.value).toBe('')
      expect(wrapper.find('[data-testid="ac-fit-ap-history-events"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })
})
