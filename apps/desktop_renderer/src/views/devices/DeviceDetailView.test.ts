// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'

import DeviceDetailView from './DeviceDetailView.vue'
import source from './DeviceDetailView.vue?raw'

const replace = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => ({ name: 'device-detail', params: { deviceId: 'old-device' }, query: {} }),
  useRouter: () => ({ replace }),
}))

describe('DeviceDetailView layout', () => {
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
