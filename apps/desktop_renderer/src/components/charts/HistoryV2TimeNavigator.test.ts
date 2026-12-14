// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import HistoryV2TimeNavigator from './HistoryV2TimeNavigator.vue'

describe('HistoryV2TimeNavigator live lifecycle controls', () => {
  it('shows pause and resume for an archive-backed live session', () => {
    const wrapper = mount(HistoryV2TimeNavigator, {
      props: {
        fullStart: '2026-12-13T00:00:00.000Z',
        fullEnd: '2026-12-13T00:01:00.000Z',
        viewport: null,
        sourceMode: 'archive-read-only',
        mode: 'live',
      },
    })

    expect(wrapper.text()).toContain('暂停')
    expect(wrapper.text()).not.toContain('播放回放')
    wrapper.unmount()
  })

  it('keeps historical replay controls for an archive session', () => {
    const wrapper = mount(HistoryV2TimeNavigator, {
      props: {
        fullStart: '2026-12-13T00:00:00.000Z',
        fullEnd: '2026-12-13T00:01:00.000Z',
        viewport: null,
        sourceMode: 'archive-read-only',
        mode: 'history',
      },
    })

    expect(wrapper.text()).toContain('播放回放')
    expect(wrapper.text()).not.toContain('继续')
    wrapper.unmount()
  })
})
