// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { listDevices } from '../../api/deviceManagement'
import { setActiveSiteContext } from '../../stores/siteContext'
import { notifySiteContextChanged } from '../../workspace/site-switch'
import type { DevicePage } from '../../types/deviceManagement'
import DeviceArchiveListView from './DeviceArchiveListView.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../../features', () => ({ isFeatureEnabled: () => true }))
vi.mock('../../api/deviceManagement', () => ({
  listDevices: vi.fn(),
  listDeviceGroups: vi.fn(async () => [{ id: 7, name: '分组 A', device_count: 31 }]),
  getDeviceGroupTotals: vi.fn(async () => ({ total: 31, ungrouped: 0 })),
}))

describe('device archive groups', () => {
  it('restores the query and cancels the previous Site request', async () => {
    setActiveSiteContext({ site_id: 'archive-a' })
    const page: DevicePage = {
      items: [], groups: [{ id: 7, name: '分组 A' }], categories: [],
      classification_catalog: { version: '', vendors: [] }, site_name: 'archive-a',
      total: 31, page: 1, page_size: 30, total_pages: 2,
    }
    const api = vi.mocked(listDevices)
    api.mockResolvedValue(page)

    const render = () => mount(DeviceArchiveListView, {
      global: {
        directives: { loading: () => undefined },
        stubs: {
          ElButton: { template: '<button><slot /></button>' },
          ElIcon: true, ElInput: true, ElTable: true, ElTableColumn: true, ElAlert: true, ElSkeleton: true,
          ElPagination: { template: '<button data-page @click="$emit(\'current-change\', 2)">2</button>' },
        },
      },
    })
    const first = render()
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: [], page: 1 }), expect.any(AbortSignal))
    await first.findAll('.device-groups > button').find(button => button.text().includes('分组 A'))!.trigger('click')
    await flushPromises()
    api.mockResolvedValueOnce({ ...page, page: 2 })
    await first.get('[data-page]').trigger('click')
    await flushPromises()
    first.unmount()

    let finishOld!: (value: DevicePage) => void
    api.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
    const returned = render()
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: ['7'], page: 2 }), expect.any(AbortSignal))
    const previous = api.mock.calls.at(-1)?.[1]
    notifySiteContextChanged({ site_id: 'archive-b' })
    expect(previous?.aborted).toBe(true)
    finishOld({ ...page, page: 2 })
    await flushPromises()
    expect(api).toHaveBeenLastCalledWith(expect.objectContaining({ group_values: [], page: 1 }), expect.any(AbortSignal))
    expect(returned.get('.device-groups > button').attributes('aria-pressed')).toBe('true')
    returned.unmount()
  })
})
