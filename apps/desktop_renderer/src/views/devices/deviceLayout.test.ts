// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import DevicePaneDivider from './DevicePaneDivider.vue'
import { readDeviceLayout } from './deviceLayout'

function divider(side: 'left' | 'right' = 'left') {
  return mount(DevicePaneDivider, { props: { label: '分组', controls: 'pane', side, width: 232, min: 176, max: 288 } })
}

function pointer(element: Element, type: string, clientX: number) {
  element.dispatchEvent(new PointerEvent(type, { pointerId: 1, button: 0, isPrimary: true, clientX }))
}

describe('device layout preferences', () => {
  it('recovers malformed values and clamps stored widths', () => {
    expect(readDeviceLayout({ groupWidth: 400, contextWidth: 5, density: 'unknown' })).toEqual({
      groupWidth: 288, contextWidth: 300, density: 'standard',
    })
    expect(readDeviceLayout({ groupWidth: Infinity, contextWidth: '320', density: 'compact' })).toEqual({
      groupWidth: null, contextWidth: null, density: 'compact',
    })
    expect(readDeviceLayout(null)).toEqual({ groupWidth: null, contextWidth: null, density: 'standard' })
  })
})

describe('device pane divider', () => {
  it('previews within bounds and commits once on pointer release', () => {
    const view = divider()
    Object.defineProperty(view.element, 'setPointerCapture', { value: vi.fn() })
    pointer(view.element, 'pointerdown', 100)
    pointer(view.element, 'pointermove', 500)
    pointer(view.element, 'pointermove', 600)
    expect(view.emitted('preview')).toEqual([[288]])
    expect(view.emitted('resize')).toBeUndefined()
    pointer(view.element, 'pointerup', 600)
    expect(view.emitted('preview')).toEqual([[288], [null]])
    expect(view.emitted('resize')).toEqual([[288]])
  })

  it('discards the preview on Escape and pointer cancellation', async () => {
    const view = divider()
    Object.defineProperty(view.element, 'setPointerCapture', { value: vi.fn() })
    Object.defineProperty(view.element, 'hasPointerCapture', { value: () => true })
    Object.defineProperty(view.element, 'releasePointerCapture', { value: vi.fn() })
    pointer(view.element, 'pointerdown', 100)
    pointer(view.element, 'pointermove', 80)
    await view.trigger('keydown', { key: 'Escape' })
    pointer(view.element, 'pointerup', 80)
    pointer(view.element, 'pointerdown', 100)
    pointer(view.element, 'pointermove', 110)
    pointer(view.element, 'pointercancel', 110)
    expect(view.emitted('preview')).toEqual([[212], [null], [242], [null]])
    expect(view.emitted('resize')).toBeUndefined()
  })

  it('uses the right divider direction and supports keyboard reset', async () => {
    const view = divider('right')
    await view.trigger('keydown', { key: 'ArrowLeft', shiftKey: true })
    await view.trigger('keydown', { key: 'Home' })
    await view.trigger('keydown', { key: 'End' })
    await view.trigger('keydown', { key: 'Enter' })
    expect(view.emitted('resize')).toEqual([[264], [176], [288], [null]])
  })
})
