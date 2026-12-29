// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import MrReportedSwitchHistory from './MrReportedSwitchHistory.vue'
import { filterNativeWmeshRows, nativeWmeshEvidenceCsv, type NativeWmeshSelection } from './nativeWmeshHistory'
import type { IntegerSyslogHistoryFact } from '../../api/v2IntegerSyslog'

const binding = { siteId: '41', launchId: 'a'.repeat(32) }
const runtime = vi.hoisted(() => ({ download: vi.fn(), collect: vi.fn() }))

vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => ({ integerPersistentReadOnly: binding, v2RuntimeCollectionOperations: ['mr-mesh-switch-history'] }),
  getPlatformRuntimeStatus: () => ({ state: 'ready' }),
  downloadBackendResource: runtime.download,
  getPlatformAdapter: () => ({ requestV2NativeCollection: runtime.collect }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))
vi.mock('../../api/client', async original => ({ ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn() }))

const api = vi.mocked(apiRequest)

afterEach(() => {
  clearSiteContext()
  setSiteContextMode('legacy')
  vi.resetAllMocks()
})

const selection: NativeWmeshSelection = {
  deviceId: '21', addressId: '23', address: '192.0.2.2', role: 'BACKUP',
  startTime: '2026-12-22T00:00:00.000Z', endTime: '2026-12-22T01:00:00.000Z',
  eventType: 'MR_LOG',
}

function syslogFact(overrides: Partial<IntegerSyslogHistoryFact> = {}): IntegerSyslogHistoryFact {
  return {
    sequence: '1', transport: 'UDP', source_ip: selection.address, source_port: 514,
    received_ns: '1797897600000000000', device_id: selection.deviceId, address_id: selection.addressId,
    mapping_state: 'MAPPED', parse_state: 'PARSED', format: 'WMESH', priority: 134,
    message: 'peer switched', reported_time_text: null, device_time_with_offset: null,
    ...overrides,
  }
}

it('keeps MESH facts separated after an address/device replacement and preserves CSV evidence', () => {
  const rows = [
    syslogFact({ sequence: '1', message: '=stale-device', device_id: '21', address_id: '23' }),
    syslogFact({ sequence: '2', message: 'same IP but replaced device', device_id: '22', address_id: '23' }),
    syslogFact({ sequence: '3', message: 'same device but another address', device_id: '21', address_id: '24' }),
    syslogFact({ sequence: '4', message: 'unmapped evidence', mapping_state: 'UNMAPPED' }),
  ]

  const visible = filterNativeWmeshRows(selection, rows, true)
  expect(visible.map(row => row.message)).toEqual(['=stale-device'])
  const csv = nativeWmeshEvidenceCsv(visible, selection, 'MR-21')
  expect(csv).toContain("'=stale-device")
  expect(csv).not.toContain('same IP but replaced device')
  expect(csv).not.toContain('unmapped evidence')
})

it('retains the last verified MR switch page when the next page fails, then retries with the same cursor', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: binding.siteId, revision: binding.launchId })
  let failNext = true
  const command = (taskId: number) => ({
    site_id: 41, device_id: 21, address_id: 23, observed_address: selection.address,
    task_id: taskId, session_id: taskId + 100, received_ns: '1797897600000000000',
    terminal_at_ns: '1797897600000000000', historical_role: 'BACKUP', origin: 'NATIVE_CAPTURE' as const,
    source_id: 1, generation_id: 1, raw_receipt_sha256: 'a'.repeat(64), raw_sha256: 'b'.repeat(64),
    observation_semantics: 'DEVICE_REPORTED_SWITCH_HISTORY' as const,
    observations: [{ ordinal: 1, peer_name: `AP-${taskId}`, peer_mac: 'bc5a-3457-cdef', reported_role: 'A',
      reported_reason: 'Better RSSI', in_rssi: 54, out_rssi: 0, reported_switched_at: '12-31 23:59:59',
      reported_active_time: '00h 00m 07s', event_at_ns: null, ap_device_id: null, ap_identity_state: 'UNKNOWN' as const }],
  })
  api.mockImplementation(async path => {
    const query = new URL(path, 'http://localhost').searchParams
    const afterTask = query.get('after_task_id')
    if (afterTask && failNext) throw new Error('next page temporarily unavailable')
    const first = !afterTask
    const items = first ? [1, 2, 3, 4].map(command) : [5].map(command)
    return {
      site_id: 41, launch_id: binding.launchId, device_id: 21, address_id: 23, role: 'BACKUP',
      from_ns: query.get('from_ns'), before_ns: query.get('before_ns'), operation: 'MR_MESH_SWITCH_HISTORY',
      evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED', items,
      has_more: first, next_cursor: first ? { received_ns: '1797897600000000000', task_id: 4 } : null,
    }
  })

  const table = { props: ['data'], template: '<div data-testid="switch-rows"><span v-for="row in data" :key="row.record_key">{{ row.peer_name }}</span></div>' }
  const button = { props: ['disabled'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>' }
  const wrapper = shallowMount(MrReportedSwitchHistory, {
    props: {
      target: { deviceId: selection.deviceId, addressId: selection.addressId, role: selection.role, name: 'MR-21', address: selection.address },
      historyOnly: true, fixedWindow: { from: selection.startTime, before: selection.endTime },
    },
    global: { stubs: {
      NcDataTable: table, 'el-button': button, 'el-alert': { props: ['title'], template: '<p role="alert">{{ title }}</p>' },
      'el-select': true, 'el-option': true, 'el-empty': true,
    } },
  })
  try {
    await flushPromises()
    expect(wrapper.get('[data-testid="switch-rows"]').text()).toContain('AP-1')
    expect(wrapper.get('[data-testid="switch-rows"]').text()).not.toContain('AP-5')

    await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="switch-rows"]').text()).toContain('AP-1')
    expect(wrapper.get('[data-testid="switch-rows"]').text()).not.toContain('AP-5')
    expect(wrapper.text()).toContain('next page temporarily unavailable')

    failNext = false
    await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="switch-rows"]').text()).toContain('AP-5')
    expect(wrapper.get('[data-testid="switch-rows"]').text()).not.toContain('AP-1')
    const calls = api.mock.calls.map(([path]) => String(path))
    expect(calls.filter(path => path.includes('after_task_id=4'))).toHaveLength(2)
  } finally {
    wrapper.unmount()
  }
})
