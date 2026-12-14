// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ContextPanel from './ContextPanel.vue'
import NcFloatingWindow from './NcFloatingWindow.vue'

describe('workspace detail adapter', () => {
  it('uses the engineering properties window and preserves close and content contracts', async () => {
    const wrapper = mount(ContextPanel, {
      props: { title: 'AP 详情', mode: 'open', kind: 'ap' },
      slots: { default: '<p>Radio 1</p>' },
      global: { stubs: { NcFloatingWindow: { props: ['modelValue', 'title', 'preferredWidth', 'preferredHeight'], template: '<section><slot /></section>' } } },
    })
    const window = wrapper.getComponent(NcFloatingWindow)
    expect(window.props()).toMatchObject({ title: 'AP 详情', modelValue: true, preferredWidth: 380, preferredHeight: 640 })
    expect(wrapper.text()).toContain('Radio 1')
    window.vm.$emit('update:modelValue', false)
    expect(wrapper.emitted('update:mode')).toEqual([['closed']])
    await wrapper.setProps({ mode: 'closed' })
    expect(window.props('modelValue')).toBe(false)
    wrapper.unmount()
  })

  it('also exposes a boolean detail-panel contract for log records', async () => {
    const wrapper = mount(ContextPanel, {
      props: { title: 'Syslog 详情', modelValue: true },
      slots: { default: '<p>raw record</p>' },
      global: { stubs: { NcFloatingWindow: { props: ['modelValue'], template: '<section><slot /></section>' } } },
    })
    const window = wrapper.getComponent(NcFloatingWindow)
    expect(window.props('modelValue')).toBe(true)
    window.vm.$emit('update:modelValue', false)
    expect(wrapper.emitted('update:modelValue')).toEqual([[false]])
    expect(wrapper.emitted('update:mode')).toEqual([['closed']])
  })
})
