// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'

import DeviceDetailView from './DeviceDetailView.vue'
import source from './DeviceDetailView.vue?raw'

const replace = vi.hoisted(() => vi.fn())
const routeState = vi.hoisted(() => ({ name: 'device-detail', params: { deviceId: '17' }, query: {} as Record<string, unknown> }))
const runtime = vi.hoisted(() => ({ config: { hostType: 'browser' } as Record<string, unknown> }))

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ replace }),
}))

vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => runtime.config }))

describe('DeviceDetailView layout', () => {
  it('uses the active V2 binding when a detail route has no site query', () => {
    runtime.config = { hostType: 'electron', integerPersistentReadOnly: { siteId: '7', launchId: 'a'.repeat(32) } }
    const view = mount(DeviceDetailView, {
      global: {
        stubs: { DeviceArchiveListView: true, DeviceDetailPanel: true, ElButton: true, RouterLink: true },
      },
    })
    try {
      const archive = view.find('device-archive-list-view-stub')
      expect(archive.exists()).toBe(true)
      expect(archive.attributes()).toMatchObject({ focuseddeviceid: '17', focusedsiteid: '7' })
    } finally {
      view.unmount()
      runtime.config = { hostType: 'browser' }
    }
  })

  it('让完整详情页按可用视口高度伸展', () => {
    expect(source).toContain('display: flex')
    expect(source).toContain('flex-direction: column')
    expect(source).toContain('min-height: calc(100dvh - var(--nc-shell-header-height)')
    expect(source).toContain('.device-detail-page :deep(.device-detail-panel) { flex: 1; min-height: 0; }')
    expect(source).not.toContain('max-width: 1720px')
  })

  it('unmounts details from the previous site when another window commits a switch', async () => {
    const view = mount(DeviceDetailView, {
      global: {
        stubs: { DeviceDetailPanel: true, ElButton: true, RouterLink: true },
      },
    })
    try {
      expect(view.find('device-detail-panel-stub').exists()).toBe(true)
      window.dispatchEvent(new CustomEvent('netconsole:current-site-changed'))
      await nextTick()
      expect(view.find('device-detail-panel-stub').exists()).toBe(false)
      expect(replace).toHaveBeenCalledExactlyOnceWith({ name: 'device-archives' })
    } finally {
      view.unmount()
    }
  })
})
