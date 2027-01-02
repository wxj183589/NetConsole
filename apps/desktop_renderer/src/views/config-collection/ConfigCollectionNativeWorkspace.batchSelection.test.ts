// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'

const m = vi.hoisted(() => ({ api: vi.fn(), start: vi.fn() }))
const site = '8', launch = 'a'.repeat(32)
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: '8', launchId: 'a'.repeat(32) },
    v2RuntimeCollectionOperations: ['config-snapshot'], v2ConfigBatch: true }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
  getPlatformAdapter: () => ({ startV2ConfigBatch: m.start }),
}))
vi.mock('../../api/client', () => ({ apiRequest: m.api }))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue', () => ({ default: { template: '<div />' } }))
import ConfigCollectionNativeWorkspace from './ConfigCollectionNativeWorkspace.vue'

afterEach(() => { setSiteContextMode('legacy'); clearSiteContext(); vi.clearAllMocks() })

function open(initialBatchReadFailure = false) {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: site, display_name: '批量测试局点', revision: launch })
  const devices = [1, 2].map(index => ({ device_id: String(index), name: 'Synthetic switch ' + index,
    kind: 'switch', org_id: null, retired: false, primary_address: '192.0.2.' + index, backup_address: null }))
  const scope = { site_id: site, launch_id: launch }
  const empty = { items: [], next_cursor: null, has_more: false }
  let finishPreview!: (value: unknown) => void
  let previewSignal!: AbortSignal
  let running = false
  let batchReadFailure = initialBatchReadFailure
  m.start.mockReset().mockResolvedValue({ status: 'cancelled' })
  m.api.mockReset().mockImplementation(async (path: string, options?: { signal: AbortSignal }) => {
    if (path.includes('/catalog/devices?')) return { ...scope, ...empty, items: devices }
    if (path.includes('/catalog/devices/1?')) return { ...scope, device: devices[0], controller_id: null,
      controller_name: null, addresses: { ...empty, items: [{ address_id: '11', role: 'PRIMARY', address: '192.0.2.1' }] },
      ports: empty, fit_aps: empty }
    if (path.includes('/config-snapshot/batch-targets?')) {
      previewSignal = options!.signal
      return new Promise(resolve => { finishPreview = resolve })
    }
    if (path.includes('/config-snapshot/batch?')) {
      if (batchReadFailure) throw new Error('batch status unreachable')
      return { ...scope, batch_id: running ? 'b'.repeat(32) : null, status: running ? 'running' : 'idle', items: [] }
    }
    if (path.includes('/config-snapshot?')) return { ...scope, device_id: '1', address_id: '11', items: [] }
    throw new Error('unexpected ' + path)
  })
  const wrapper = mount(ConfigCollectionNativeWorkspace, { global: {
    directives: { loading: () => undefined }, stubs: {
      NcDataTable: { name: 'NcDataTable', props: ['data'], emits: ['row-click', 'selection-change'],
        template: '<div><button v-for="row in data" :key="row.device_id" @click="$emit(\'row-click\', row)">{{row.name}}</button></div>' },
      ElButton: { name: 'ElButton', props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>' },
      ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>' },
      ElOption: { props: ['label', 'value'], template: '<option :value="value">{{label}}</option>' },
      ElInput: true, ElAlert: { props: ['title'], template: '<p>{{title}}</p>' }, RouterLink: true,
    },
  } })
  const button = (text: string) => wrapper.findAll('button').find(value => value.text() === text)!
  return { wrapper, button, devices,
    setBatchReadFailure: (value: boolean) => { batchReadFailure = value },
    markBatchRunning: () => { running = true },
    previewSignal: () => previewSignal,
    resolvePreview: () => finishPreview({ ...scope, items: [{ device_id: '2', name: devices[1]!.name,
      role: 'PRIMARY', address_id: '12', address: '192.0.2.2', eligible: true, reason: null }] }),
  }
}

it('waits for the checked-device address preview before submitting the exact displayed batch', async () => {
  const { wrapper, button, devices, resolvePreview } = open()
  try {
    await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click')
    wrapper.findAllComponents({ name: 'NcDataTable' })[0]!.vm.$emit('selection-change', [devices[1]])
    await flushPromises()
    await button('加入勾选设备（1）').trigger('click'); await flushPromises()
    expect(button('批量只读采集（1）').attributes('disabled')).toBeDefined()
    await button('批量只读采集（1）').trigger('click')
    wrapper.findAllComponents({ name: 'ElButton' }).find(value => value.text() === '批量只读采集（1）')!.vm.$emit('click')
    await flushPromises()
    expect(m.start).not.toHaveBeenCalled()
    resolvePreview(); await flushPromises()
    await button('批量只读采集（2）').trigger('click'); await flushPromises()
    expect(m.start).toHaveBeenCalledExactlyOnceWith([
      { device_id: '1', address_id: '11', role: 'PRIMARY', address: '192.0.2.1' },
      { device_id: '2', address_id: '12', role: 'PRIMARY', address: '192.0.2.2' },
    ])
  } finally { wrapper.unmount() }
})

it.each(['清空范围', '移除'])('cancels the pending address preview on %s and ignores its late response', async action => {
  const { wrapper, button, devices, previewSignal, resolvePreview } = open()
  try {
    await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click')
    wrapper.findAllComponents({ name: 'NcDataTable' })[0]!.vm.$emit('selection-change', [devices[1]])
    await flushPromises()
    await button('加入勾选设备（1）').trigger('click'); await flushPromises()
    await button(action).trigger('click')
    expect(previewSignal().aborted).toBe(true)
    resolvePreview(); await flushPromises()
    expect(button('批量只读采集（0）').attributes('disabled')).toBeDefined()
    expect(m.start).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('勾选设备管理地址未确认')
  } finally { wrapper.unmount() }
})

it.each(['role', 'selection'] as const)('cancels a pending preview when the checked-device %s changes and keeps confirmed targets', async change => {
  const { wrapper, button, devices, previewSignal, resolvePreview } = open()
  try {
    await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click')
    const table = wrapper.findAllComponents({ name: 'NcDataTable' })[0]!
    table.vm.$emit('selection-change', [devices[1]])
    await flushPromises()
    await button('加入勾选设备（1）').trigger('click'); await flushPromises()
    if (change === 'role') await wrapper.get('[aria-label="勾选设备管理地址角色"]').setValue('BACKUP')
    else { table.vm.$emit('selection-change', [devices[0]]); await flushPromises() }
    expect(previewSignal().aborted).toBe(true)
    resolvePreview(); await flushPromises()
    expect(button('批量只读采集（1）').attributes('disabled')).toBeUndefined()
    expect(wrapper.findAll('button').some(value => value.text() === '批量只读采集（2）')).toBe(false)
    expect(wrapper.text()).not.toContain('勾选设备管理地址未确认')
    await button('批量只读采集（1）').trigger('click'); await flushPromises()
    expect(m.start).toHaveBeenCalledExactlyOnceWith([
      { device_id: '1', address_id: '11', role: 'PRIMARY', address: '192.0.2.1' },
    ])
  } finally { wrapper.unmount() }
})

it('does not append a late preview when a refreshed real batch is already running', async () => {
  const { wrapper, button, devices, markBatchRunning, resolvePreview } = open()
  try {
    await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click')
    wrapper.findAllComponents({ name: 'NcDataTable' })[0]!.vm.$emit('selection-change', [devices[1]])
    await flushPromises()
    await button('加入勾选设备（1）').trigger('click'); await flushPromises()
    markBatchRunning()
    await button('刷新批次状态').trigger('click'); await flushPromises()
    resolvePreview(); await flushPromises()
    expect(button('批量只读采集（1）').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('button').some(value => value.text() === '批量只读采集（2）')).toBe(false)
    expect(m.start).not.toHaveBeenCalled()
  } finally { wrapper.unmount() }
})

it.each(['initial status missing', 'start result missing'])('requires a verified batch status after %s before any explicit new submission', async scenario => {
  const { wrapper, button, setBatchReadFailure } = open(scenario === 'initial status missing')
  try {
    await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click')
    let submitted = 0
    if (scenario === 'start result missing') {
      m.start.mockRejectedValueOnce(new Error('IPC result lost'))
      setBatchReadFailure(true)
      await button('批量只读采集（1）').trigger('click'); await flushPromises()
      submitted = 1
    }
    expect(button('批量只读采集（1）').attributes('disabled')).toBeDefined()
    wrapper.findAllComponents({ name: 'ElButton' }).find(value => value.text() === '批量只读采集（1）')!.vm.$emit('click')
    await flushPromises()
    expect(m.start).toHaveBeenCalledTimes(submitted)
    expect(wrapper.text()).toContain('配置批次状态未确认')

    setBatchReadFailure(false)
    await button('刷新批次状态').trigger('click'); await flushPromises()
    expect(button('批量只读采集（1）').attributes('disabled')).toBeUndefined()
    expect(m.start).toHaveBeenCalledTimes(submitted)
    await button('批量只读采集（1）').trigger('click'); await flushPromises()
    expect(m.start).toHaveBeenCalledTimes(submitted + 1)
  } finally { wrapper.unmount() }
})

it('does not let a late start result from a returned site clear the newer batch submission state', async () => {
  const { wrapper, button } = open()
  let finishOld!: (value: {status:'cancelled'}) => void
  let finishCurrent!: (value: {status:'cancelled'}) => void
  m.start.mockReset()
    .mockReturnValueOnce(new Promise(resolve => { finishOld = resolve }))
    .mockReturnValueOnce(new Promise(resolve => { finishCurrent = resolve }))
  try {
    await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click'); await flushPromises()
    await button('批量只读采集（1）').trigger('click'); await flushPromises()
    expect(m.start).toHaveBeenCalledTimes(1)

    setActiveSiteContext({site_id:'9',display_name:'另一个局点',revision:launch}); await flushPromises()
    setActiveSiteContext({site_id:site,display_name:'批量测试局点',revision:launch}); await flushPromises()
    await button('Synthetic switch 1').trigger('click'); await flushPromises()
    await button('将当前设备地址加入批次').trigger('click'); await flushPromises()
    await button('批量只读采集（1）').trigger('click'); await flushPromises()
    expect(m.start).toHaveBeenCalledTimes(2)
    expect(button('批量只读采集（1）').attributes('disabled')).toBeDefined()

    finishOld({status:'cancelled'}); await flushPromises()
    expect(button('批量只读采集（1）').attributes('disabled')).toBeDefined()
    expect(m.start).toHaveBeenCalledTimes(2)
  } finally {
    finishOld?.({status:'cancelled'}); finishCurrent?.({status:'cancelled'}); wrapper.unmount()
  }
})
