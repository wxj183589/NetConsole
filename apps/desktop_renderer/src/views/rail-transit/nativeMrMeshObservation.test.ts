// @vitest-environment happy-dom
import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { useNativeMrMeshObservation } from './nativeMrMeshObservation'

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  listDevices: vi.fn(),
  getDevice: vi.fn(),
  getTasks: vi.fn(),
  collectionHistory: vi.fn(),
  binding: { siteId: '41', launchId: 'a'.repeat(32) },
}))

vi.mock('../../api/client', () => ({ apiRequest: mocks.api }))
vi.mock('../../api/v2IntegerCatalog', () => ({
  getIntegerCatalogDevice: mocks.getDevice,
  listIntegerCatalogDevices: mocks.listDevices,
  validIntegerId: (value: unknown) => typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value),
}))
vi.mock('../../api/v2IntegerUnattended', () => ({
  cancelIntegerFiniteTask: vi.fn(),
  getIntegerUnattendedTasks: mocks.getTasks,
}))
vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistory: mocks.collectionHistory,
  getV2CollectionHistoryRawEvidence: vi.fn(),
}))
vi.mock('../../api/v2MeshBatch', () => ({}))
vi.mock('../../stores/siteContext', () => ({
  activeSiteContext: { value: { siteId: mocks.binding.siteId, revision: mocks.binding.launchId } },
  siteContextState: { value: 'ready' },
}))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ integerPersistentReadOnly: mocks.binding, v2RuntimeCollectionOperations: ['mr-mesh-link'] }),
  getPlatformRuntimeStatus: () => ({ state: 'ready' }),
  getPlatformAdapter: () => ({ recoverV2NativeCollection: vi.fn() }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
}))
vi.mock('../../platform/v2NativeCollection', () => ({
  canRequestV2NativeCollection: () => true,
  requestV2NativeCollection: vi.fn(),
}))

afterEach(() => vi.resetAllMocks())

it('keeps the last verified MR History page and cursor when Tasks/Raw reconciliation fails', async () => {
  let failCollectionHistory = false
  mocks.listDevices.mockResolvedValue({ site_id: 41, launch_id: mocks.binding.launchId,
    items: [{ device_id: 31, name: 'MR-CT', kind: 'mr', retired: false }], has_more: false, next_cursor: null })
  mocks.getDevice.mockResolvedValue({ site_id: 41, launch_id: mocks.binding.launchId,
    device: { device_id: 31, name: 'MR-CT', kind: 'mr', retired: false },
    addresses: { items: [{ address_id: 41, role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null } })
  mocks.getTasks.mockResolvedValue({ other_runs: [] })
  mocks.api.mockImplementation(async (path: string) => {
    const after = new URL(path, 'http://localhost').searchParams.has('after_ns')
    return after
      ? { site_id: '41', launch_id: mocks.binding.launchId, device_id: '31', address_id: '41', role: 'PRIMARY', operation: 'MR_MESH_LINK',
          evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED', has_more: false, next_cursor: null,
          items: [{ task_id: '52', session_id: '53', received_ns: '1797897601123456789', observations: [{ peer_name: 'AP-2', peer_mac: '00:11:22:33:44:66',
            bssid: '66:77:88:99:aa:bc', interface: 'WLAN1', reported_link_state: 'UP', rssi: -54, radio_mode: '11ac', reported_online_time: '2d' }] }] }
      : { site_id: '41', launch_id: mocks.binding.launchId, device_id: '31', address_id: '41', role: 'PRIMARY', operation: 'MR_MESH_LINK',
          evidence: 'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED', has_more: true,
          next_cursor: { received_ns: '1797897600123456789', task_id: '51' },
          items: [{ task_id: '51', session_id: '52', received_ns: '1797897600123456789', observations: [{ peer_name: 'AP-1', peer_mac: '00:11:22:33:44:55',
            bssid: '66:77:88:99:aa:bb', interface: 'WLAN0', reported_link_state: 'UP', rssi: -52, radio_mode: '11ac', reported_online_time: '1d' }] }] }
  })
  mocks.collectionHistory.mockImplementation(async () => {
    if (failCollectionHistory) throw new Error('simulated Tasks / Raw reconciliation failure')
    return { site_id: 41, launch_id: mocks.binding.launchId, operation: 'MR_MESH_LINK', device_id: 31, address_id: 41,
      evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX', items: [{ task_id: '51', session_id: '52', site_id: '41', operation: 'MR_MESH_LINK',
        source_id: null, generation_id: null, device_id: '31', address_id: '41', role: 'PRIMARY', observed_at_ns: '1797897600123456789',
        outcome: 'OBSERVED', fact_count: 1, raw_receipt_sha256: 'b'.repeat(64), raw_file_id: 'c'.repeat(32), receipt_file_id: 'd'.repeat(32),
        raw_locator: 'mr_mesh_link/session-52/1.raw' }] }
  })

  let native!: ReturnType<typeof useNativeMrMeshObservation>
  const wrapper = mount(defineComponent({
    setup() { native = useNativeMrMeshObservation(() => true, () => false); return {} },
    template: '<div />',
  }))
  try {
    await flushPromises()
    await native.selectDevice('31')
    await flushPromises()
    expect(native.observations.value?.map(row => row.peer_name)).toEqual(['AP-1'])
    expect(native.historyHasMore.value).toBe(true)

    failCollectionHistory = true
    await native.loadMoreHistory()
    await flushPromises()
    expect(native.observations.value?.map(row => row.peer_name)).toEqual(['AP-1'])
    expect(native.historyHasMore.value).toBe(true)

    failCollectionHistory = false
    await native.loadMoreHistory()
    await flushPromises()
    expect(native.observations.value?.map(row => row.peer_name)).toEqual(['AP-1', 'AP-2'])
    expect(native.historyHasMore.value).toBe(false)
  } finally {
    wrapper.unmount()
  }
})
