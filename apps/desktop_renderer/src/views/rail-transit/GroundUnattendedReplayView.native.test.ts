// @vitest-environment happy-dom
import { shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import GroundUnattendedReplayView from './GroundUnattendedReplayView.vue'

const mocks = vi.hoisted(() => ({ legacy: vi.fn(), native: true }))
vi.mock('./useGroundUnattended', () => ({ provideGroundContext: mocks.legacy }))
vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => mocks.native }))
vi.mock('../../components/ground-unattended/GroundNativeHistoryPlayback.vue', () => ({ default: { name: 'GroundNativeHistoryPlayback', template: '<section data-test="native-replay" />' } }))

describe('mature replay route native entry', () => {
  it('selects the actual native history workspace and never initializes the legacy context', () => {
    const wrapper = shallowMount(GroundUnattendedReplayView)
    expect(wrapper.findComponent({ name: 'GroundNativeHistoryPlayback' }).exists() || wrapper.html().includes('ground-native-history-playback-stub')).toBe(true)
    expect(mocks.legacy).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('地面无人值守 · 归档回放')
    expect(wrapper.html()).not.toContain('archive-page-stub')
    wrapper.unmount()
  })
})
