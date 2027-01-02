// @vitest-environment happy-dom

import { computed, defineComponent, h, inject, provide, type ComputedRef, type PropType } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  ConfigConfirmation,
  ConfigDevice,
  ConfigSnapshot,
  ConfigTaskReference,
  ConfigTaskStatus,
} from '../../types/configCollection'

const api = vi.hoisted(() => ({
  configArtifactDownloadRequest: vi.fn(),
  confirmSaveForce: vi.fn(),
  confirmSnapshotDelete: vi.fn(),
  getConfigDirectory: vi.fn(),
  getConfigTask: vi.fn(),
  issueSnapshotDelete: vi.fn(),
  listConfigDevices: vi.fn(),
  listConfigSnapshots: vi.fn(),
  listConfigTasks: vi.fn(),
  previewSaveForce: vi.fn(),
  submitConfigDiffExport: vi.fn(),
  submitConfigCollection: vi.fn(),
  submitConfigSnapshotsExport: vi.fn(),
  submitDeviceConfigDiff: vi.fn(),
  submitLatestConfigDiff: vi.fn(),
  submitSnapshotConfigDiff: vi.fn(),
  submitSnapshotContent: vi.fn(),
}))
const confirmDialog = vi.hoisted(() => vi.fn())
const routerPush = vi.hoisted(() => vi.fn())
const downloadBackendResource = vi.hoisted(() => vi.fn())
const getPlatformAdapter = vi.hoisted(() => vi.fn())
const message = vi.hoisted(() => ({
  error: vi.fn(),
  info: vi.fn(),
  success: vi.fn(),
  warning: vi.fn(),
}))
const monacoRevealDifference = vi.hoisted(() => vi.fn())

vi.mock('../../api/configCollection', () => api)
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))
vi.mock('../../platform/runtime', () => ({
  downloadBackendResource,
  getPlatformAdapter,
}))
vi.mock('../../api/siteStorage', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/siteStorage')>(),
  getActiveSite: vi.fn(async () => ({ site_id: 'test-site', display_name: 'TEST' })),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: routerPush }) }))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: confirmDialog }) }))
vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<typeof import('element-plus')>()
  return {
    ...actual,
    ElMessage: message,
  }
})

import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext } from '../../stores/siteContext'
import { bindingForTask } from '../../composables/useUserSelectedExport'
import ConfigCollectionView from './ConfigCollectionView.vue'
import source from './ConfigCollectionView.vue?raw'

describe('Config collection responsive layout', () => {
  it('fills the route and gives both tables their card remaining height', () => {
    expect(source).toContain('.config-collection { display: flex; width: 100%; height: 100%; max-width: none;')
    expect(source).toContain('.main-grid { display: grid; min-width: 0; min-height: 0; flex: 1;')
    expect(source).toContain('.device-card, .snapshot-card { display: flex; min-width: 0; min-height: 0;')
    expect(source).toContain('height="100%"')
    expect(source).not.toContain('max-width: 1780px')
    expect(source).not.toContain('height="calc(100vh - 430px)"')
  })
})

const deviceA: ConfigDevice = {
  id: 1,
  device_uuid: 'device-a',
  name: 'SW-A',
  system_name: 'SW-A',
  device_type: 'SW',
  station: 'A站',
  group_id: null,
}
const deviceB: ConfigDevice = {
  id: 2,
  device_uuid: 'device-b',
  name: 'SW-B',
  system_name: 'SW-B',
  device_type: 'SW',
  station: 'B站',
  group_id: null,
}
const snapshotA: ConfigSnapshot = snapshot(101, deviceA, 'running', '20260715_101500')
const snapshotASaved: ConfigSnapshot = snapshot(102, deviceA, 'saved', '20260715_101500')
const snapshotB: ConfigSnapshot = snapshot(201, deviceB, 'running', '20260716_121500')

const tableRowsKey = Symbol('config-table-rows')
const TableStub = defineComponent({
  name: 'ElTable',
  props: { data: { type: Array as PropType<unknown[]>, default: () => [] } },
  emits: ['row-click', 'selection-change'],
  setup(props, { slots }) {
    provide(tableRowsKey, computed(() => props.data))
    return () => h('div', { class: 'el-table-stub' }, slots.default?.())
  },
})
const TableColumnStub = defineComponent({
  name: 'ElTableColumn',
  setup(_props, { slots }) {
    const rows = inject<ComputedRef<unknown[]>>(tableRowsKey, computed(() => []))
    return () => h(
      'div',
      { class: 'el-table-column-stub' },
      slots.default
        ? rows.value.map((row, index) => h('div', { class: 'el-table-cell-stub', key: index }, slots.default?.({ row })))
        : [],
    )
  },
})
const ButtonStub = defineComponent({
  name: 'ElButton',
  inheritAttrs: false,
  props: { disabled: Boolean },
  emits: ['click'],
  setup(props, { attrs, emit, slots }) {
    return () => h('button', {
      ...attrs,
      disabled: props.disabled,
      onClick: (event: MouseEvent) => emit('click', event),
    }, slots.default?.())
  },
})
const SlotStub = defineComponent({
  inheritAttrs: false,
  setup(_props, { attrs, slots }) {
    return () => h('div', attrs, slots.default?.())
  },
})
const OptionStub = defineComponent({
  name: 'ElOption',
  props: { label: String },
  setup(props) {
    return () => h('span', props.label)
  },
})
const MonacoDiffStub = defineComponent({
  name: 'ConfigMonacoDiff',
  props: {
    originalText: { type: String, default: '' },
    modifiedText: { type: String, default: '' },
    originalLabel: { type: String, default: '' },
    modifiedLabel: { type: String, default: '' },
    comparisonId: { type: String, default: '' },
    renderSideBySide: Boolean,
    wordWrap: Boolean,
  },
  emits: ['ready', 'initializationError'],
  setup(props, { expose }) {
    expose({
      revealDifference: monacoRevealDifference,
      layout: vi.fn(),
      focus: vi.fn(),
    })
    return () => h('div', {
      'data-testid': 'monaco-diff-stub',
      'data-original-text': props.originalText,
      'data-modified-text': props.modifiedText,
    }, `${props.originalLabel} | ${props.modifiedLabel}`)
  },
})

describe('ConfigCollectionView mounted workflow', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
    Element.prototype.scrollIntoView = vi.fn()
    confirmDialog.mockResolvedValue(true)
    getPlatformAdapter.mockReset().mockReturnValue({ hostType: 'browser' })
    downloadBackendResource.mockResolvedValue({ status: 'saved' })
    api.configArtifactDownloadRequest.mockImplementation((artifactId, suggestedName) => ({ artifactId, suggestedName }))
    api.listConfigDevices.mockResolvedValue({
      items: [deviceA, deviceB],
      total: 2,
      page: 1,
      page_size: 50,
      total_pages: 1,
      groups: [],
    })
    api.listConfigSnapshots.mockImplementation((deviceId: number) => Promise.resolve(
      deviceId === deviceA.id ? [snapshotA, snapshotASaved] : [snapshotB],
    ))
    api.listConfigTasks.mockResolvedValue([])
    api.getConfigTask.mockRejectedValue(new Error('detail unavailable'))
    api.submitConfigCollection.mockResolvedValue([taskReference('collect-task', 'config_web_snapshot_fetch')])
    api.submitSnapshotContent.mockResolvedValue(taskReference('content-task', 'config_snapshot_load_content'))
    api.previewSaveForce.mockResolvedValue(confirmation('save_force'))
    api.confirmSaveForce.mockResolvedValue(taskReference('save-task', 'config_web_save_force'))
    api.issueSnapshotDelete.mockResolvedValue(confirmation('delete_snapshots'))
    api.confirmSnapshotDelete.mockResolvedValue(taskReference('delete-task', 'config_snapshot_delete_many'))
    api.submitSnapshotConfigDiff.mockResolvedValue(taskReference('diff-task', 'config_compare_snapshot_pair'))
    api.submitConfigDiffExport.mockResolvedValue(taskReference('export-task', 'config_web_export_diff'))
    api.submitConfigSnapshotsExport.mockResolvedValue(taskReference('zip-task', 'config_web_export_snapshots'))
    monacoRevealDifference.mockClear()
  })

  afterEach(() => {
    clearSiteContext()
    vi.useRealTimers()
    Reflect.deleteProperty(window, 'netconsoleDesktop')
  })

  it('supports collapsing only the device selection panel', async () => {
    const wrapper = await mountView()
    const toggle = wrapper.get('button[aria-controls="config-device-selection"]')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(source).toContain('v-show="!devicePanelCollapsed"')

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(toggle.text()).toContain('展开设备选择')
    expect(wrapper.find('.snapshot-card').exists()).toBe(true)

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(toggle.text()).toContain('收起设备选择')
    wrapper.unmount()
  })

  it('将未知快照大小显示为缺失值', async () => {
    api.listConfigSnapshots.mockImplementation((deviceId: number) => Promise.resolve(
      deviceId === deviceA.id ? [{ ...snapshotA, size_bytes: null }] : [snapshotB],
    ))

    const wrapper = await mountView()
    const snapshotTable = wrapper.findAllComponents(TableStub)[1]

    expect(snapshotTable.text()).toContain('—')
    expect(snapshotTable.text()).not.toContain('null B')
    wrapper.unmount()
  })

  it('discards snapshots from a prior device after a fast switch', async () => {
    const wrapper = await mountView()
    let finishOldRead: ((rows: ConfigSnapshot[]) => void) | undefined
    let oldSignal: AbortSignal | undefined
    api.listConfigSnapshots.mockImplementationOnce((_deviceId, _type, signal) => {
      oldSignal = signal
      return new Promise<ConfigSnapshot[]>(resolve => { finishOldRead = resolve })
    })
    try {
      wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceA)
      await flushPromises()
      wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceB)
      await flushPromises()
      expect(oldSignal?.aborted).toBe(true)
      finishOldRead?.([snapshotA])
      await flushPromises()
      expect(wrapper.findAllComponents(TableStub)[1].props('data')).toEqual([snapshotB])
    } finally {
      wrapper.unmount()
    }
  })

  it('drives collection, save force confirmation and deletion confirmation through mocked APIs', async () => {
    const wrapper = await mountView()
    const tables = wrapper.findAllComponents(TableStub)
    tables[0].vm.$emit('selection-change', [deviceA])
    await wrapper.vm.$nextTick()

    await button(wrapper, '采集 running / saved').trigger('click')
    await flushPromises()
    expect(api.submitConfigCollection).toHaveBeenCalledWith([deviceA.id])

    api.listConfigTasks.mockResolvedValue([
      terminalTask('collect-task', 'config_web_snapshot_fetch', {}),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    await button(wrapper, '保存配置').trigger('click')
    await flushPromises()
    expect(api.previewSaveForce).toHaveBeenCalledWith([deviceA.id])
    expect(confirmDialog).toHaveBeenCalledWith(expect.objectContaining({
      type: 'DANGER',
      title: '确认保存配置',
      confirmText: '确认保存配置',
      message: expect.stringContaining('固定执行 save force'),
    }))
    expect(api.confirmSaveForce).toHaveBeenCalledTimes(1)

    api.listConfigTasks.mockResolvedValue([
      terminalTask('collect-task', 'config_web_snapshot_fetch', {}),
      terminalTask('save-task', 'config_web_save_force', { saved: 1, total: 1, failed: 0 }),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA])
    await wrapper.vm.$nextTick()
    await button(wrapper, '删除历史').trigger('click')
    await flushPromises()

    expect(api.issueSnapshotDelete).toHaveBeenCalledWith([snapshotA.id])
    expect(confirmDialog).toHaveBeenCalledWith(expect.objectContaining({
      type: 'DESTRUCTIVE',
      title: '删除快照',
      confirmText: '确认删除快照',
      message: expect.stringContaining('确认'),
    }))
    expect(api.confirmSnapshotDelete).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('serializes save-force preview and confirmation while the request is pending', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[0].vm.$emit('selection-change', [deviceA])
    await wrapper.vm.$nextTick()
    let resolvePreview!: (value: ConfigConfirmation) => void
    api.previewSaveForce.mockReturnValueOnce(new Promise((resolve) => { resolvePreview = resolve }))
    const save = button(wrapper, '保存配置')
    await save.trigger('click')
    await save.trigger('click')
    expect(api.previewSaveForce).toHaveBeenCalledTimes(1)
    expect(save.attributes('disabled')).toBeDefined()

    resolvePreview(confirmation('save_force'))
    await flushPromises()
    expect(confirmDialog).toHaveBeenCalledTimes(1)
    expect(api.confirmSaveForce).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('serializes snapshot deletion preview and confirmation while the request is pending', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA])
    await wrapper.vm.$nextTick()
    let resolvePreview!: (value: ConfigConfirmation) => void
    api.issueSnapshotDelete.mockReturnValueOnce(new Promise((resolve) => { resolvePreview = resolve }))
    const remove = button(wrapper, '删除历史')
    await remove.trigger('click')
    await remove.trigger('click')
    expect(api.issueSnapshotDelete).toHaveBeenCalledTimes(1)
    expect(remove.attributes('disabled')).toBeDefined()

    resolvePreview(confirmation('delete_snapshots'))
    await flushPromises()
    expect(confirmDialog).toHaveBeenCalledTimes(1)
    expect(api.confirmSnapshotDelete).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('keeps independent cross-device choices, navigates diff, exports Artifact and opens the shared task window', async () => {
    const openTaskWindow = vi.fn().mockResolvedValue({ success: true })
    Object.defineProperty(window, 'netconsoleDesktop', {
      configurable: true,
      value: { openTaskWindow },
    })
    const wrapper = await mountView()

    await buttons(wrapper, '设为左侧')[0].trigger('click')
    wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceB)
    await flushPromises()
    await buttons(wrapper, '设为右侧')[0].trigger('click')

    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain(
      'SW-A · 运行配置 · 20260715_101500',
    )
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain(
      'SW-B · 运行配置 · 20260716_121500',
    )

    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()
    expect(api.submitSnapshotConfigDiff).toHaveBeenCalledWith(snapshotA.id, snapshotB.id)

    api.listConfigTasks.mockResolvedValue([
      terminalTask('diff-task', 'config_compare_snapshot_pair', {
        raw_diff: '--- SW-A\n+++ SW-B',
        left_label: 'SW-A · 运行配置 · 20260715_101500',
        right_label: 'SW-B · 运行配置 · 20260716_121500',
        left_text: '#\nsysname SW-A',
        right_text: '#\nsysname SW-B\nvlan 20',
        diff_rows: [
          { left_line: 1, left_text: '#', status: '=', right_line: 1, right_text: '#' },
          { left_line: 2, left_text: 'sysname SW-A', status: '~', right_line: 2, right_text: 'sysname SW-B' },
          { left_line: null, left_text: '', status: '+', right_line: 3, right_text: 'vlan 20' },
        ],
        diff_summary: { added: 1, removed: 0, modified: 1 },
      }),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(wrapper.text()).toContain('配置差异 · SW-A · 运行配置 · 20260715_101500 → SW-B · 运行配置 · 20260716_121500')
    expect(wrapper.text()).toContain('新增 1 · 删除 0 · 修改块 1')
    expect(wrapper.text()).toContain('1 / 2')
    const monaco = wrapper.getComponent(MonacoDiffStub)
    expect(monaco.props()).toEqual(expect.objectContaining({
      originalText: '#\nsysname SW-A',
      modifiedText: '#\nsysname SW-B\nvlan 20',
      originalLabel: 'SW-A · 运行配置 · 20260715_101500',
      modifiedLabel: 'SW-B · 运行配置 · 20260716_121500',
      renderSideBySide: true,
      wordWrap: false,
    }))
    monacoRevealDifference.mockClear()
    await button(wrapper, '下一处差异').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('2 / 2')
    expect(monacoRevealDifference).toHaveBeenCalledWith(null, 3)

    await button(wrapper, '差异明细').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(MonacoDiffStub).exists()).toBe(false)
    wrapper.get('[aria-label="配置差异双栏视图"]')

    await button(wrapper, '导出左右差异').trigger('click')
    await flushPromises()
    expect(api.submitConfigDiffExport).toHaveBeenCalledWith(snapshotA.id, snapshotB.id)

    api.listConfigTasks.mockResolvedValue([
      terminalTask('diff-task', 'config_compare_snapshot_pair', {}),
      terminalTask('export-task', 'config_web_export_diff', {
        artifact_id: 'export-artifact',
        display_name: 'SW-A_to_SW-B.diff',
      }),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    await button(wrapper, '下载文件').trigger('click')
    await flushPromises()
    expect(api.configArtifactDownloadRequest).toHaveBeenCalledWith('export-artifact', 'SW-A_to_SW-B.diff')
    expect(downloadBackendResource).toHaveBeenCalledTimes(1)

    await buttonContaining(wrapper, '任务中心').trigger('click')
    await flushPromises()
    expect(openTaskWindow).toHaveBeenCalledWith({ module: 'config' })
    expect(routerPush).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('loads the focused terminal diff detail before rendering the comparison', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()

    api.listConfigTasks.mockResolvedValue([
      terminalTask('diff-task', 'config_compare_snapshot_pair', {
        raw_diff: '--- truncated',
        left_label: 'left',
        right_label: 'right',
        left_text: 'truncated-left',
        right_text: 'truncated-right',
        diff_rows: [],
        diff_summary: { added: 0, removed: 0, modified: 0 },
      }),
    ])
    api.getConfigTask.mockResolvedValue(terminalTask('diff-task', 'config_compare_snapshot_pair', {
      raw_diff: '--- full',
      left_label: 'left',
      right_label: 'right',
      left_text: 'full-left\nline-2',
      right_text: 'full-right\nline-2',
      diff_rows: [
        { left_line: 1, left_text: 'full-left', status: '~', right_line: 1, right_text: 'full-right' },
      ],
      diff_summary: { added: 0, removed: 0, modified: 1 },
    }))

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(api.getConfigTask).toHaveBeenCalledWith('diff-task')
    expect(wrapper.getComponent(MonacoDiffStub).props()).toEqual(expect.objectContaining({
      originalText: 'full-left\nline-2',
      modifiedText: 'full-right\nline-2',
    }))
    wrapper.unmount()
  })

  it('falls back to structured details when Monaco initialization fails', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()
    api.listConfigTasks.mockResolvedValue([
      terminalTask('diff-task', 'config_compare_snapshot_pair', {
        raw_diff: '--- running\n+++ saved',
        left_label: '运行配置',
        right_label: '保存配置',
        left_text: '#\nvlan 10',
        right_text: '#\nvlan 20',
        diff_rows: [
          { left_line: 1, left_text: '#', status: '=', right_line: 1, right_text: '#' },
          { left_line: 2, left_text: 'vlan 10', status: '~', right_line: 2, right_text: 'vlan 20' },
        ],
        diff_summary: { added: 0, removed: 0, modified: 1 },
      }),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    wrapper.getComponent(MonacoDiffStub).vm.$emit(
      'initializationError',
      '高级配置对比器加载失败，已切换到基础差异视图。',
    )
    await flushPromises()

    expect(wrapper.get('.diff-fallback-alert').attributes('title')).toContain('高级配置对比器加载失败')
    expect(wrapper.findComponent(MonacoDiffStub).exists()).toBe(false)
    wrapper.get('[aria-label="配置差异双栏视图"]')
    wrapper.unmount()
  })

  it.each([
    {
      name: '两个空配置',
      leftText: '',
      rightText: '',
      rows: [],
    },
    {
      name: '两个相同配置',
      leftText: '#\nreturn',
      rightText: '#\nreturn',
      rows: [
        { left_line: 1, left_text: '#', status: '=', right_line: 1, right_text: '#' },
        { left_line: 2, left_text: 'return', status: '=', right_line: 2, right_text: 'return' },
      ],
    },
  ])('keeps a valid result and Monaco mounted for $name', async ({ leftText, rightText, rows }) => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()
    api.listConfigTasks.mockResolvedValue([
      terminalTask('diff-task', 'config_compare_snapshot_pair', {
        raw_diff: '',
        left_label: '左侧',
        right_label: '右侧',
        left_text: leftText,
        right_text: rightText,
        diff_rows: rows,
        diff_summary: { added: 0, removed: 0, modified: 0 },
      }),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(wrapper.text()).toContain('新增 0 · 删除 0 · 修改块 0')
    expect(wrapper.getComponent(MonacoDiffStub).props()).toEqual(expect.objectContaining({
      originalText: leftText,
      modifiedText: rightText,
    }))
    await button(wrapper, '清空').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(MonacoDiffStub).exists()).toBe(false)
    expect(wrapper.text()).not.toContain('配置差异 · 左侧 → 右侧')
    wrapper.unmount()
  })

  it('keeps an empty snapshot content result in the ordinary read-only view', async () => {
    const wrapper = await mountView()
    await buttons(wrapper, '查看')[0].trigger('click')
    await flushPromises()
    api.listConfigTasks.mockResolvedValue([
      terminalTask('content-task', 'config_snapshot_load_content', {
        snapshot_type: 'running',
        text: '',
      }),
    ])
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(wrapper.text()).toContain('配置内容为空')
    expect(wrapper.findComponent(MonacoDiffStub).exists()).toBe(false)
    wrapper.unmount()
  })

  it('uses two checked snapshots as the visible comparison pair', async () => {
    const wrapper = await mountView()
    const snapshotTable = wrapper.findAllComponents(TableStub)[1]

    snapshotTable.vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()

    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain(
      'SW-A · 运行配置 · 20260715_101500',
    )
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain(
      'SW-A · 保存配置 · 20260715_101500',
    )
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('来自当前勾选')
    expect((button(wrapper, '比较左右快照').element as HTMLButtonElement).disabled).toBe(false)

    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()

    expect(api.submitSnapshotConfigDiff).toHaveBeenCalledWith(snapshotA.id, snapshotASaved.id)
    wrapper.unmount()
  })

  it('exports the same pair selected by the snapshot checkboxes', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()

    await button(wrapper, '导出左右差异').trigger('click')
    await flushPromises()

    expect(api.submitConfigDiffExport).toHaveBeenCalledWith(snapshotA.id, snapshotASaved.id)
    wrapper.unmount()
  })

  it('does not start a diff export while the site switch is in progress', async () => {
    setActiveSiteContext({ site_id: 'line-a', revision: 'a1' })
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    markSiteContextSwitching()
    await wrapper.vm.$nextTick()
    const exportButton = button(wrapper, '导出左右差异')
    expect(exportButton.element).toHaveProperty('disabled', true)
    await exportButton.trigger('click')
    expect(api.submitConfigDiffExport).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['switching', 'A→B→A'])('does not submit old snapshot IDs after the native save picker during %s', async (phase) => {
    setActiveSiteContext({ site_id: 'line-a', revision: 'a1' })
    let choosePath!: (value: { cancelled: boolean; path: string }) => void
    const chooseSavePath = vi.fn(() => new Promise(resolve => { choosePath = resolve }))
    getPlatformAdapter.mockReturnValue({ hostType: 'electron', chooseSavePath })
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    await button(wrapper, '导出左右差异').trigger('click')
    await flushPromises()
    expect(chooseSavePath).toHaveBeenCalledOnce()

    markSiteContextSwitching()
    if (phase === 'A→B→A') {
      setActiveSiteContext({ site_id: 'line-b', revision: 'b1' })
      await flushPromises()
      setActiveSiteContext({ site_id: 'line-a', revision: 'a2' })
      await flushPromises()
    }
    choosePath({ cancelled: false, path: '/isolated/synthetic.diff' })
    await flushPromises()
    expect(api.submitConfigDiffExport).not.toHaveBeenCalled()
    expect(downloadBackendResource).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('does not bind a late export task to a download after switching sites', async () => {
    setActiveSiteContext({ site_id: 'line-a', revision: 'a1' })
    let finish!: (value: ConfigTaskReference) => void
    api.submitConfigDiffExport.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    await button(wrapper, '导出左右差异').trigger('click')
    await flushPromises()
    expect(api.submitConfigDiffExport).toHaveBeenCalledOnce()

    setActiveSiteContext({ site_id: 'line-b', revision: 'b1' })
    await flushPromises()
    finish(taskReference('late-cross-site-export', 'config_web_export_diff'))
    await flushPromises()
    expect(bindingForTask('late-cross-site-export')).toBeNull()
    expect(message.success).not.toHaveBeenCalledWith('配置差异导出任务已提交，完成后将写入所选位置')
    expect(downloadBackendResource).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps comparison disabled when only one snapshot is checked without a manual pair', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA])
    await wrapper.vm.$nextTick()

    expect((button(wrapper, '比较左右快照').element as HTMLButtonElement).disabled).toBe(true)
    expect((button(wrapper, '导出左右差异').element as HTMLButtonElement).disabled).toBe(true)
    wrapper.unmount()
  })

  it('blocks comparison for more than two checked snapshots without disabling batch actions', async () => {
    const snapshotAOlder = snapshot(103, deviceA, 'running', '20260714_091500')
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit(
      'selection-change',
      [snapshotA, snapshotASaved, snapshotAOlder],
    )
    await wrapper.vm.$nextTick()

    expect(message.warning).toHaveBeenCalledWith(
      '快照对比只能选择两条记录；批量勾选仍可用于导出 ZIP 或删除。',
    )
    expect((button(wrapper, '比较左右快照').element as HTMLButtonElement).disabled).toBe(true)
    expect((button(wrapper, '导出左右差异').element as HTMLButtonElement).disabled).toBe(true)
    expect((button(wrapper, '导出 ZIP').element as HTMLButtonElement).disabled).toBe(false)
    expect((button(wrapper, '删除历史').element as HTMLButtonElement).disabled).toBe(false)

    await button(wrapper, '导出 ZIP').trigger('click')
    await flushPromises()
    expect(api.submitConfigSnapshotsExport).toHaveBeenCalledWith([
      snapshotA.id,
      snapshotASaved.id,
      snapshotAOlder.id,
    ])
    await button(wrapper, '删除历史').trigger('click')
    await flushPromises()
    expect(api.issueSnapshotDelete).toHaveBeenCalledWith([
      snapshotA.id,
      snapshotASaved.id,
      snapshotAOlder.id,
    ])
    expect(api.submitSnapshotConfigDiff).not.toHaveBeenCalled()
    expect(api.submitConfigDiffExport).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('does not reuse checked snapshots after switching device or snapshot type', async () => {
    const wrapper = await mountView()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()

    wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceB)
    await flushPromises()
    expect((button(wrapper, '比较左右快照').element as HTMLButtonElement).disabled).toBe(true)

    wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceA)
    await flushPromises()
    wrapper.findAllComponents(TableStub)[1].vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    await wrapper.get('[placeholder="配置类型"]').trigger('change')
    await flushPromises()

    expect((button(wrapper, '比较左右快照').element as HTMLButtonElement).disabled).toBe(true)
    expect(api.submitSnapshotConfigDiff).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('never compares old-site choices as reused snapshot IDs in the new site', async () => {
    setActiveSiteContext({ site_id: 'line-a', revision: 'a1' })
    const wrapper = await mountView()
    await buttons(wrapper, '设为左侧')[0].trigger('click')
    await buttons(wrapper, '设为右侧')[1].trigger('click')
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('SW-A')
    expect(button(wrapper, '比较左右快照').element).toHaveProperty('disabled', false)

    api.listConfigDevices.mockResolvedValue({ items: [deviceB], total: 1, page: 1, page_size: 50, total_pages: 1, groups: [] })
    api.listConfigSnapshots.mockResolvedValue([
      snapshot(snapshotA.id, deviceB, 'running', '20260716_130000'),
      snapshot(snapshotASaved.id, deviceB, 'saved', '20260716_130000'),
    ])
    setActiveSiteContext({ site_id: 'line-b', revision: 'b1' })
    await flushPromises()
    const compare = button(wrapper, '比较左右快照')
    expect(compare.element).toHaveProperty('disabled', true)
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).not.toContain('SW-A')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).not.toContain('SW-A')
    await compare.trigger('click')
    expect(api.submitSnapshotConfigDiff).not.toHaveBeenCalled()

    await buttons(wrapper, '设为左侧')[0].trigger('click')
    await buttons(wrapper, '设为右侧')[1].trigger('click')
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('SW-B')
    await button(wrapper, '比较左右快照').trigger('click')
    expect(api.submitSnapshotConfigDiff).toHaveBeenCalledOnce()
    expect(api.submitSnapshotConfigDiff).toHaveBeenCalledWith(snapshotA.id, snapshotASaved.id)
    wrapper.unmount()
  })

  it('ignores an old comparison submission that completes after switching A→B→A', async () => {
    setActiveSiteContext({ site_id: 'line-a', revision: 'a1' })
    let finishOld!: (value: ConfigTaskReference) => void
    api.submitSnapshotConfigDiff.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
    const wrapper = await mountView()
    await buttons(wrapper, '设为左侧')[0].trigger('click')
    await buttons(wrapper, '设为右侧')[1].trigger('click')
    await button(wrapper, '比较左右快照').trigger('click')
    setActiveSiteContext({ site_id: 'line-b', revision: 'b1' })
    await flushPromises()
    setActiveSiteContext({ site_id: 'line-a', revision: 'a2' })
    await flushPromises()
    finishOld(taskReference('old-comparison-id', 'config_compare_snapshot_pair'))
    await flushPromises()
    expect(message.success).not.toHaveBeenCalledWith('快照差异任务已提交')
    expect(wrapper.text()).not.toContain('old-comparison-id')
    expect(button(wrapper, '比较左右快照').element).toHaveProperty('disabled', true)
    wrapper.unmount()
  })

  it('does not render an old comparison detail after the active site changes', async () => {
    setActiveSiteContext({ site_id: 'line-a', revision: 'a1' })
    const wrapper = await mountView()
    await buttons(wrapper, '设为左侧')[0].trigger('click')
    await buttons(wrapper, '设为右侧')[1].trigger('click')
    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()
    const finished = terminalTask('diff-task', 'config_compare_snapshot_pair', {
      raw_diff: 'synthetic comparison from the previous site',
    })
    let finishDetail!: (value: ConfigTaskStatus) => void
    api.getConfigTask.mockImplementationOnce(() => new Promise(resolve => { finishDetail = resolve }))
    api.listConfigTasks.mockResolvedValueOnce([finished])
    await vi.advanceTimersByTimeAsync(2_000)
    expect(api.getConfigTask).toHaveBeenCalledWith('diff-task')
    setActiveSiteContext({ site_id: 'line-b', revision: 'b1' })
    await flushPromises()
    finishDetail(finished)
    await flushPromises()
    expect(wrapper.find('.result-card').exists()).toBe(false)
    wrapper.unmount()
  })

  it('clears stale checked state on refresh and falls back to preserved manual choices', async () => {
    const wrapper = await mountView()
    await buttons(wrapper, '设为左侧')[0].trigger('click')
    wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceB)
    await flushPromises()
    await buttons(wrapper, '设为右侧')[0].trigger('click')
    wrapper.findAllComponents(TableStub)[0].vm.$emit('row-click', deviceA)
    await flushPromises()

    const snapshotTable = wrapper.findAllComponents(TableStub)[1]
    snapshotTable.vm.$emit('selection-change', [snapshotA, snapshotASaved])
    await wrapper.vm.$nextTick()
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('保存配置')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('来自当前勾选')

    await button(wrapper, '刷新').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('SW-A · 运行配置')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('SW-B · 运行配置')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('手动指定')
    expect((button(wrapper, '比较左右快照').element as HTMLButtonElement).disabled).toBe(false)

    await button(wrapper, '比较左右快照').trigger('click')
    await flushPromises()
    expect(api.submitSnapshotConfigDiff).toHaveBeenCalledWith(snapshotA.id, snapshotB.id)
    wrapper.unmount()
  })
})

async function mountView(): Promise<VueWrapper> {
  const wrapper = mount(ConfigCollectionView, {
    global: {
      directives: { loading: () => undefined },
      stubs: {
        ElAlert: SlotStub,
        ElButton: ButtonStub,
        ElButtonGroup: SlotStub,
        ElInput: SlotStub,
        ElOption: OptionStub,
        ElPagination: SlotStub,
        ElSelect: SlotStub,
        ElTable: TableStub,
        ElTableColumn: TableColumnStub,
        ElTag: SlotStub,
        ConfigMonacoDiff: MonacoDiffStub,
      },
    },
  })
  await flushPromises()
  return wrapper
}

function snapshot(id: number, device: ConfigDevice, type: string, timestamp: string): ConfigSnapshot {
  return {
    id,
    device_id: device.id,
    device_uuid: device.device_uuid,
    timestamp,
    type,
    size_bytes: 128,
    artifact_id: `snapshot-${id}`,
    filename: `${id}.txt`,
    hash: `hash-${id}`,
    created_at: timestamp,
    error_message: '',
  }
}

function taskReference(id: string, type: string): ConfigTaskReference {
  return {
    id,
    type,
    status: 'RUNNING',
    progress: 0,
    device_id: '',
    device_name: '',
    message: '',
  }
}

function terminalTask(id: string, type: string, result: Record<string, unknown>): ConfigTaskStatus {
  return {
    ...taskReference(id, type),
    status: 'COMPLETED',
    progress: 100,
    stage: '',
    created_time: '2026-07-15T10:15:00',
    started_time: '2026-07-15T10:15:01',
    finished_time: '2026-07-15T10:15:02',
    error_message: '',
    result,
  }
}

function confirmation(action: ConfigConfirmation['action']): ConfigConfirmation {
  return {
    action,
    confirmation_token: `${action}-token`,
    digest: `${action}-digest`,
    summary: action === 'save_force' ? '确认保存配置' : '确认删除 1 个快照',
    expires_at: '2026-07-15T10:20:00',
    snapshot_ids: action === 'delete_snapshots' ? [snapshotA.id] : [],
    device_ids: action === 'save_force' ? [deviceA.id] : [],
    action_plan: action === 'save_force' ? ['固定执行 save force'] : [],
  }
}

function buttons(wrapper: VueWrapper, text: string) {
  return wrapper.findAll('button').filter((candidate) => candidate.text().trim() === text)
}

function button(wrapper: VueWrapper, text: string) {
  const candidate = buttons(wrapper, text)[0]
  if (!candidate) throw new Error(`button not found: ${text}`)
  return candidate
}

function buttonContaining(wrapper: VueWrapper, text: string) {
  const candidate = wrapper.findAll('button').find((item) => item.text().includes(text))
  if (!candidate) throw new Error(`button not found: ${text}`)
  return candidate
}
