// @vitest-environment happy-dom

import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ v2: false }))

vi.mock('../../router/v2ProductGuard', () => ({ isV2ProductMode: () => mocks.v2 }))
vi.mock('./V2IntegerTaskCenterView.vue', () => ({
  name: 'V2IntegerTaskCenter',
  __isTeleport: false,
  __isKeepAlive: false,
  __isSuspense: false,
  __v_isVNode: false,
  default: defineComponent({ template: '<div data-testid="v2-task-center" />' }),
}))
vi.mock('./JobCenterView.vue', () => ({
  name: 'MatureTaskCenter',
  __isTeleport: false,
  __isKeepAlive: false,
  __isSuspense: false,
  __v_isVNode: false,
  default: defineComponent({ template: '<div data-testid="mature-task-center" />' }),
}))

import TaskCenterRouteView from './TaskCenterRouteView.vue'

describe('TaskCenterRouteView', () => {
  beforeEach(() => { mocks.v2 = false })

  it('keeps the mature task workspace for the legacy runtime', async () => {
    const wrapper = mount(TaskCenterRouteView)
    await flushPromises()
    expect(wrapper.find('[data-testid="mature-task-center"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="v2-task-center"]').exists()).toBe(false)
  })

  it('uses the V2 task workspace without mounting the legacy API page', async () => {
    mocks.v2 = true
    const wrapper = mount(TaskCenterRouteView)
    await flushPromises()
    expect(wrapper.find('[data-testid="v2-task-center"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mature-task-center"]').exists()).toBe(false)
  })
})
