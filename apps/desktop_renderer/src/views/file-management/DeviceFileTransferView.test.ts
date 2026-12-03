// @vitest-environment happy-dom
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { activeSiteContext } from '../../stores/siteContext'
import DeviceFileTransferView from './DeviceFileTransferView.vue'

const routing = vi.hoisted(() => ({ name: 'device-file-manager', query: {} as Record<string, string>, replace: vi.fn() }))
const api = vi.hoisted(() => ({ listRemoteDevices: vi.fn(), listFileDownloads: vi.fn() }))

vi.mock('vue-router', () => ({ useRoute: () => routing, useRouter: () => ({ replace: routing.replace }) }))
vi.mock('../../api/fileManagement', () => api)
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))

const SftpStub = defineComponent({
  props: ['remoteDevices', 'requestedDeviceId'],
  emits: ['device-selected', 'local-file-selected'],
  setup(_props, { emit }) {
    return () => h('div', { class: 'sftp-workspace' }, [
      h('button', { class: 'select-child-device', onClick: () => emit('device-selected', 'device-1') }, 'child device'),
      h('button', { class: 'select-local-file', onClick: () => emit('local-file-selected', { entry_id: 'file-1', name: 'startup.cfg', file_type: 'cfg', size_bytes: 42, modified_at: '2026-12-04', is_dir: false }) }, 'local file'),
    ])
  },
})
const Stub = (name: string) => defineComponent({ setup: () => () => h('div', { class: name }, name) })
const ContextStub = defineComponent({
  props: ['mode', 'title'], emits: ['update:mode'],
  setup(props, { slots }) { return () => props.mode === 'closed' ? null : h('aside', { class: 'context-stub' }, slots.default?.()) },
})
const ButtonStub = defineComponent({
  props: ['loading'], emits: ['click'],
  setup(_props, { emit, slots }) { return () => h('button', { onClick: () => emit('click') }, slots.default?.()) },
})

function render() {
  return mount(DeviceFileTransferView, { global: { stubs: {
    ElIcon: true, ElButton: ButtonStub, ElTag: true, ElAlert: true,
    Monitor: true, FolderOpened: true, InfoFilled: true, Clock: true,
    ContextPanel: ContextStub, DeviceSftpTransferView: SftpStub,
    FileManagerWorkspaceView: Stub('local-workspace'), FileManagementView: Stub('download-history'),
  } } })
}

beforeEach(() => {
  routing.name = 'device-file-manager'
  routing.query = {}
  routing.replace.mockReset()
  api.listRemoteDevices.mockReset().mockResolvedValue([
    { device_id: 'device-1', name: 'SW01', address: '192.0.2.1', group_id: 10, group_name: '车站', device_type: 'SW', station: 'A', file_download_supported: true },
    { device_id: 'device-2', name: 'MR01', address: '192.0.2.2', group_id: 20, group_name: '车载', device_type: 'MR', station: '', file_download_supported: false },
    { device_id: 'device-3', name: 'SW02', address: '192.0.2.3', group_id: 10, group_name: '车站', device_type: 'SW', station: 'B', file_download_supported: true },
  ])
  api.listFileDownloads.mockReset().mockResolvedValue([
    { task_id: 'task-1', status: 'FAILED', progress: 40, remote_name: 'startup.cfg', device_name: 'SW01', message: '连接中断', retry_reason: '' },
  ])
  activeSiteContext.value = { siteId: 'site-a', displayName: 'A', revision: '1' }
})

afterEach(() => { activeSiteContext.value = null })

describe('unified file management workbench', () => {
  it('loads supported devices once and filters the real group tree without another API request', async () => {
    const wrapper = render()
    await flushPromises()
    expect(wrapper.find('.sftp-workspace').exists()).toBe(true)
    expect(api.listRemoteDevices).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('车站')
    expect(wrapper.text()).not.toContain('车载')
    expect(wrapper.text()).toContain('SW01')
    expect(wrapper.text()).toContain('SW02')
    await wrapper.findAll('.device-resource-tree button').find(button => button.text().includes('车站'))!.trigger('click')
    expect(api.listRemoteDevices).toHaveBeenCalledTimes(1)
    await wrapper.findAll('.device-resource').find(button => button.text().includes('SW01'))!.trigger('click')
    expect(routing.replace).toHaveBeenCalledWith({ query: { view: 'sftp', device_uuid: 'device-1' } })
    expect(api.listRemoteDevices).toHaveBeenCalledTimes(1)
  })

  it('keeps local and transfer-history capabilities under the same resource rail', async () => {
    routing.query = { device_uuid: 'device-1', view: 'local' }
    const wrapper = render()
    await flushPromises()
    expect(wrapper.find('.local-workspace').exists()).toBe(true)
    await wrapper.findAll('.file-resource-nav > button').find(button => button.text() === '传输记录')!.trigger('click')
    expect(routing.replace).toHaveBeenCalledWith({ query: { device_uuid: 'device-1', view: 'downloads' } })
  })

  it('opens a non-reserving detail overlay with real task and selected-file data', async () => {
    routing.query = { device_uuid: 'device-1', view: 'sftp' }
    const wrapper = render()
    await flushPromises()
    await wrapper.get('.select-local-file').trigger('click')
    await wrapper.get('.detail-entry').trigger('click')
    await flushPromises()
    expect(api.listFileDownloads).toHaveBeenCalledWith('site-a', 20)
    expect(wrapper.get('.context-stub').text()).toContain('startup.cfg')
    expect(wrapper.get('.context-stub').text()).toContain('连接中断')
    expect(wrapper.get('.context-stub').text()).toContain('SW01')
  })

  it('does not leak cached file state into another active workspace route', async () => {
    const wrapper = render()
    await flushPromises()
    routing.name = 'device-archives'
    routing.query = {}

    await wrapper.get('.select-child-device').trigger('click')

    expect(routing.replace).not.toHaveBeenCalled()
  })
})
