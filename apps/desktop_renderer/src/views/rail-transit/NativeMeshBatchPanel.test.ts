// @vitest-environment happy-dom
import { defineComponent } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import NativeMeshBatchPanel from './NativeMeshBatchPanel.vue'

const mocks = vi.hoisted(() => ({
  getDetail: vi.fn(),
  start: vi.fn(),
  cancel: vi.fn(),
  recover: vi.fn(),
}))
vi.mock('../../api/v2IntegerCatalog', async original => ({
  ...await original<typeof import('../../api/v2IntegerCatalog')>(),
  getIntegerCatalogDevice: mocks.getDetail,
}))
vi.mock('../../api/v2MeshBatch', async original => ({
  ...await original<typeof import('../../api/v2MeshBatch')>(),
  startMeshBatch: mocks.start,
  cancelMeshBatch: mocks.cancel,
}))
vi.mock('../../platform/runtime', async original => ({
  ...await original<typeof import('../../platform/runtime')>(),
  getRuntimeConfig: () => ({ integerPersistentReadOnly: { siteId: '41', launchId: 'a'.repeat(32) } }),
  getPlatformAdapter: () => ({ recoverV2NativeCollection: mocks.recover }),
}))

const ElSelect = defineComponent({
  props: { modelValue: { type: [String, Array], default: undefined } },
  emits: ['update:modelValue'],
  template: '<div><slot /></div>',
})

const ElButton = defineComponent({
  props: { disabled: Boolean, loading: Boolean },
  emits: ['click'],
  template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
})

const ElOption = defineComponent({ props: { label: String }, template: '<span>{{ label }}</span>' })
const ElTag = defineComponent({ template: '<span><slot /></span>' })
const ElAlert = defineComponent({ props: { title: String }, template: '<div role="alert">{{ title }}</div>' })
const HistoryStub = defineComponent({
  props: { siteId: [String, Number], launchId: String, operation: String, deviceId: [String, Number], addressId: [String, Number], addressRole: String, autoLoad: Boolean },
  template: '<div data-testid="history-stub">{{ siteId }} {{ launchId }} {{ operation }} {{ deviceId }} {{ addressId }} {{ addressRole }}</div>',
})

it('shows operator cancellation separately from a failed MESH batch', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockResolvedValue({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: '41', name: 'MR-41', kind: 'mr', retired: false },
    addresses: { items: [{ address_id: '61', role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null },
  })
  mocks.start.mockResolvedValue({ status: 'cancelled', items: [] })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation: 'mr-mesh-link', kind: 'mr', runtimeMode: true,
      devices: [{ device_id: '41', name: 'MR-41', kind: 'mr', org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert, ElTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', ['41'])
    await flushPromises()
    await flushPromises()
    expect(wrapper.get('[data-testid="native-mesh-batch-start"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已取消，未提交任何 MESH 采集目标。')
    expect(wrapper.text()).not.toContain('批量已返回逐目标结果')
  } finally { wrapper.unmount() }
})

it('stops later targets through the formal bridge and keeps completed evidence', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockImplementation(async (_site: string, id: string) => ({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: id, name: `MR-${id}`, kind: 'mr', retired: false },
    addresses: { items: [{ address_id: `${Number(id) + 20}`, role: 'PRIMARY', address: `192.0.2.${id}` }], has_more: false, next_cursor: null },
  }))
  let resolveBatch!: (value: unknown) => void
  mocks.start.mockReturnValue(new Promise(resolve => { resolveBatch = resolve }))
  mocks.cancel.mockResolvedValue({ status: 'requested' })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation: 'mr-mesh-link', kind: 'mr', runtimeMode: true,
      devices: [{ device_id: '41', name: 'MR-41', kind: 'mr', org_id: null, retired: false }, { device_id: '42', name: 'MR-42', kind: 'mr', org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert, ElTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', ['41', '42'])
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-cancel"]').trigger('click')
    await flushPromises()
    expect(mocks.cancel).toHaveBeenCalledExactlyOnceWith()
    expect(wrapper.text()).toContain('已请求停止后续目标')

    resolveBatch({ status: 'cancelled', items: [{ device_id: '41', address_id: '61', role: 'PRIMARY', address: '192.0.2.41', status: 'observed', task_id: '71', session_id: '81', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }] })
    await flushPromises()
    expect(wrapper.text()).toContain('已完成 1 个目标，保留其 Raw / Facts / Tasks / History 证据。')
  } finally { wrapper.unmount() }
})

afterEach(() => {
  clearSiteContext(); setSiteContextMode('legacy'); vi.resetAllMocks()
})

it('resolves selected AC targets in bounded waves and submits one batch with per-target statuses', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockImplementation(async (_site: string, id: string) => ({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: id, name: `AC-${id}`, kind: 'ac', retired: false },
    addresses: { items: [{ address_id: `${Number(id) + 20}`, role: 'PRIMARY', address: `192.0.2.${id}` }], has_more: false, next_cursor: null },
  }))
  mocks.start.mockResolvedValue({ status: 'partial', items: [
    { device_id: '1', address_id: '21', role: 'PRIMARY', address: '192.0.2.1', status: 'observed', fact_count: 2, raw_receipt_sha256: 'a'.repeat(64) },
    { device_id: '2', address_id: '22', role: 'PRIMARY', address: '192.0.2.2', status: 'raw_only', fact_count: null, raw_receipt_sha256: 'b'.repeat(64) },
  ] })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: {
      operation: 'ac-mesh-link', kind: 'ac', runtimeMode: true,
      devices: [{ device_id: '1', name: 'AC-1', kind: 'ac', org_id: null, retired: false }, { device_id: '2', name: 'AC-2', kind: 'ac', org_id: null, retired: false }],
    },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert: true, ElTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    const selects = wrapper.findAllComponents(ElSelect)
    await selects[0]!.vm.$emit('update:modelValue', ['1', '2'])
    await flushPromises()
    expect(mocks.getDetail).toHaveBeenCalledTimes(2)
    expect(wrapper.findAllComponents(ElSelect)).toHaveLength(3)
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    expect(mocks.start).toHaveBeenCalledExactlyOnceWith({ operation: 'ac-mesh-link', targets: [
      { device_id: '1', address_id: '21', role: 'PRIMARY', address: '192.0.2.1' },
      { device_id: '2', address_id: '22', role: 'PRIMARY', address: '192.0.2.2' },
    ] })
    expect(wrapper.text()).toContain('正式有界 Scheduler 负责跨设备并发')
    expect(wrapper.text()).not.toContain('每波最多 2 个')
    expect(wrapper.text()).toContain('observed')
    expect(wrapper.text()).toContain('raw_only')
    expect(wrapper.text()).toContain('Facts 2')
    expect(wrapper.text()).toContain(`Raw ${'a'.repeat(64)}`)
    expect(wrapper.emitted('finished')?.[0]?.[0]).toMatchObject({ status: 'partial' })
    expect(wrapper.getComponent(HistoryStub).props('autoLoad')).toBe(true)
    await wrapper.findAll('[data-testid="native-mesh-batch-history"]')[0]!.trigger('click')
    expect(wrapper.get('[data-testid="history-stub"]').text()).toContain('AC_MESH_LINK 1 21 PRIMARY')
  } finally { wrapper.unmount() }
})

it('opens the exact MR target in the formal History and Raw path with task identity', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockResolvedValue({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: '31', name: 'MR-31', kind: 'mr', retired: false },
    addresses: { items: [{ address_id: '41', role: 'PRIMARY', address: '192.0.2.41' }], has_more: false, next_cursor: null },
  })
  const target = { device_id: '31', address_id: '41', role: 'PRIMARY' as const, address: '192.0.2.41' }
  mocks.start.mockResolvedValue({ status: 'partial', items: [{ ...target, status: 'raw_only' as const, task_id: '51', session_id: '52', fact_count: null, raw_receipt_sha256: 'c'.repeat(64) }] })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation: 'mr-mesh-link', kind: 'mr', runtimeMode: true,
      devices: [{ device_id: '31', name: 'MR-31', kind: 'mr', org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert: true, ElTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', ['31'])
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-history"]').trigger('click')
    expect(wrapper.text()).toContain('Task 51 · Session 52')
    expect(wrapper.text()).toContain(`Raw ${'c'.repeat(64)}`)
    expect(wrapper.get('[data-testid="history-stub"]').text()).toContain('MR_MESH_LINK 31 41 PRIMARY')
  } finally { wrapper.unmount() }
})

it.each([
  ['ac-mesh-link', 'ac', '1', '21', '192.0.2.1'],
  ['mr-mesh-link', 'mr', '31', '41', '192.0.2.41'],
] as const)('confirms %s unconfirmed target drain without retrying', async (operation, kind, deviceId, addressId, address) => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32), display_name: 'fixture' })
  mocks.getDetail.mockResolvedValue({
    site_id: '41', launch_id: 'a'.repeat(32),
    device: { device_id: deviceId, name: `${kind}-${deviceId}`, kind, retired: false },
    addresses: { items: [{ address_id: addressId, role: 'PRIMARY', address }], has_more: false, next_cursor: null },
  })
  mocks.start.mockResolvedValue({ status: 'unconfirmed', items: [{
    device_id: deviceId, address_id: addressId, role: 'PRIMARY', address, status: 'unconfirmed',
    task_id: '71', session_id: '81', fact_count: null, raw_receipt_sha256: 'd'.repeat(64),
  }] })
  mocks.recover.mockResolvedValue({ status: 'drained' })
  const wrapper = shallowMount(NativeMeshBatchPanel, {
    props: { operation, kind, runtimeMode: true,
      devices: [{ device_id: deviceId, name: `${kind}-${deviceId}`, kind, org_id: null, retired: false }] },
    global: { stubs: { ElSelect, ElButton, ElOption, ElAlert: true, ElTag, V2CollectionHistoryPanel: HistoryStub } },
  })
  try {
    await wrapper.findAllComponents(ElSelect)[0]!.vm.$emit('update:modelValue', [deviceId])
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-start"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="native-mesh-batch-recover"]').trigger('click')
    await flushPromises()

    expect(mocks.recover).toHaveBeenCalledExactlyOnceWith({ operation, deviceId, addressId })
    expect(mocks.start).toHaveBeenCalledOnce()
    expect(wrapper.findAllComponents(ElTag).some(tag => tag.text() === 'failed')).toBe(true)
    expect(wrapper.text()).toContain('Task 71 · Session 81')
    expect(wrapper.text()).toContain('Raw ' + 'd'.repeat(64))
  } finally { wrapper.unmount() }
})
