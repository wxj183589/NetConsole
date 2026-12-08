// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, KeepAlive, nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import NcFloatingWindow from './NcFloatingWindow.vue'

const global = {
  stubs: {
    ElButton: {
      props: ['title'],
      emits: ['click'],
      template: '<button :title="title" @click="$emit(\'click\')"><slot /></button>',
    },
  },
}

describe('NcFloatingWindow', () => {
  beforeEach(() => {
    localStorage.clear()
    Object.defineProperty(document.documentElement, 'clientWidth', { configurable: true, value: 1_366 })
    Object.defineProperty(document.documentElement, 'clientHeight', { configurable: true, value: 768 })
  })

  afterEach(() => {
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it('renders without a modal mask and leaves the surrounding layer click-through', async () => {
    const wrapper = mount(NcFloatingWindow, {
      props: {
        modelValue: true,
        title: '列车07',
        routeKey: '/rail/ground',
        windowId: 'ping',
      },
      slots: { default: '<button class="content-action">主内容操作</button>' },
      global,
    })
    await flushPromises()

    expect(document.body.querySelector('.el-overlay')).toBeNull()
    expect(document.body.querySelector('.nc-floating-layer')).not.toBeNull()
    expect(document.body.querySelectorAll('[data-resize-edge]')).toHaveLength(8)
    expect(wrapper.html()).not.toContain('el-overlay')
    expect(document.body.querySelector('.nc-floating-layer')?.classList).toContain('nc-floating-layer')
    wrapper.unmount()
  })

  it('clamps dragging, maximizes, restores, and persists the normal rectangle', async () => {
    const wrapper = mount(NcFloatingWindow, {
      props: {
        modelValue: true,
        title: '列车07',
        routeKey: '/rail/ground',
        windowId: 'ping',
      },
      global,
    })
    await flushPromises()
    const view = wrapper.vm as unknown as {
      rect: { left: number; top: number; width: number; height: number }
      maximized: boolean
      startDrag: (event: PointerEvent) => void
      toggleMaximize: () => void
    }
    view.startDrag(new PointerEvent('pointerdown', { button: 0, clientX: 500, clientY: 300 }))
    document.dispatchEvent(new PointerEvent('pointermove', { clientX: -2_000, clientY: -2_000 }))
    document.dispatchEvent(new PointerEvent('pointerup'))
    expect(view.rect.left).toBeGreaterThanOrEqual(8)
    expect(view.rect.top).toBeGreaterThanOrEqual(56)

    const normal = { ...view.rect }
    for (let cycle = 0; cycle < 5; cycle += 1) {
      view.toggleMaximize()
      expect(view.maximized).toBe(true)
      expect(view.rect.top).toBe(56)
      view.toggleMaximize()
      expect(view.maximized).toBe(false)
    }
    expect(view.maximized).toBe(false)
    expect(view.rect).toMatchObject(normal)
    expect(localStorage.length).toBe(1)
    wrapper.unmount()
  })

  it('restores the persisted rectangle for the same user, route, and window', async () => {
    const props = {
      modelValue: true,
      title: '列车07',
      routeKey: '/rail/ground',
      windowId: 'ping',
      userKey: 'operator-a',
    }
    const first = mount(NcFloatingWindow, { props, global })
    await flushPromises()
    const firstView = first.vm as unknown as {
      rect: { left: number; top: number; width: number; height: number }
    }
    Object.assign(firstView.rect, { left: 144, top: 96, width: 920, height: 600 })
    first.unmount()

    const second = mount(NcFloatingWindow, { props, global })
    await flushPromises()
    const secondView = second.vm as unknown as {
      rect: { left: number; top: number; width: number; height: number }
    }
    expect(secondView.rect).toMatchObject({ left: 144, top: 96, width: 920, height: 600 })
    second.unmount()
  })

  it('opens a narrow details panel at the right without changing other windows defaults', async () => {
    const wrapper = mount(NcFloatingWindow, {
      props: {
        modelValue: true, title: '工程属性', routeKey: '/rail/ap-design', windowId: 'properties',
        minWidth: 320, minHeight: 300, preferredWidth: 380, preferredHeight: 640,
        initialPosition: 'right',
      }, global,
    })
    await flushPromises()
    const view = wrapper.vm as unknown as { rect: { left: number; width: number; height: number } }
    expect(view.rect).toMatchObject({ left: 962, width: 380 })
    expect(view.rect.height).toBeCloseTo((768 - 56) * .82)
    wrapper.unmount()
  })

  it('uses the business viewport for maximization and forwards attributes to the window', async () => {
    const host = document.createElement('main')
    host.className = 'app-main'
    vi.spyOn(host, 'getBoundingClientRect').mockReturnValue(new DOMRect(80, 46, 1_200, 672))
    document.body.append(host)
    const wrapper = mount(NcFloatingWindow, {
      attachTo: host,
      props: { modelValue: true, title: '工程属性', routeKey: '/rail/ap-design', windowId: 'properties' },
      attrs: { 'data-testid': 'engineering-window' },
      global,
    })
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-testid="engineering-window"] button[title="最大化"]')!.click()
    await nextTick()
    const section = document.body.querySelector<HTMLElement>('[data-testid="engineering-window"]')!
    expect(section.tagName).toBe('SECTION')
    expect(section.style).toMatchObject({ left: '80px', top: '46px', width: '1200px', height: '672px' })
    wrapper.unmount()
  })

  it('raises the selected window and sends Escape only to the foreground window', async () => {
    const first = mount(NcFloatingWindow, { props: { modelValue: true, title: 'First', routeKey: '/rail', windowId: 'first' }, global })
    const second = mount(NcFloatingWindow, { props: { modelValue: true, title: 'Second', routeKey: '/rail', windowId: 'second' }, global })
    const firstWindow = document.querySelector('[aria-label="First"]')!
    firstWindow.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
    await nextTick()
    const foreground = firstWindow.parentElement!.style.zIndex
    const background = document.querySelector('[aria-label="Second"]')!.parentElement!.style.zIndex
    expect(Number(foreground)).toBeGreaterThan(Number(background))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    expect(first.emitted('close')).toHaveLength(1)
    expect(second.emitted('close')).toBeUndefined()
    first.unmount()
    second.unmount()
  })

  it('hides the teleported layer during KeepAlive deactivation and restores it on return', async () => {
    const active = ref(true)
    const page = defineComponent(() => () => h(NcFloatingWindow, {
      modelValue: true, title: 'Cached', routeKey: '/rail', windowId: 'cached',
    }))
    const otherPage = defineComponent(() => () => h('div'))
    const wrapper = mount(defineComponent(() => () => h(KeepAlive, null, () => h(active.value ? page : otherPage))), {
      attachTo: document.body, global,
    })
    const layer = () => document.querySelector<HTMLElement>('[aria-label="Cached"]')!.parentElement!
    expect(layer().style.display).not.toBe('none')
    active.value = false
    await flushPromises()
    expect(layer().style.display).toBe('none')
    active.value = true
    await flushPromises()
    expect(layer().style.display).not.toBe('none')
    wrapper.unmount()
  })

  it('removes active pointer and viewport listeners on unmount', async () => {
    const addDocument = vi.spyOn(document, 'addEventListener')
    const removeDocument = vi.spyOn(document, 'removeEventListener')
    const addWindow = vi.spyOn(window, 'addEventListener')
    const removeWindow = vi.spyOn(window, 'removeEventListener')
    const wrapper = mount(NcFloatingWindow, {
      props: {
        modelValue: true,
        title: '列车07',
        routeKey: '/rail/ground',
        windowId: 'ping',
      },
      global,
    })
    await flushPromises()
    ;(wrapper.vm as unknown as { startDrag: (event: PointerEvent) => void })
      .startDrag(new PointerEvent('pointerdown', { button: 0, clientX: 400, clientY: 300 }))
    const pointerMove = addDocument.mock.calls.find(([type]) => type === 'pointermove')
    const resize = addWindow.mock.calls.find(([type]) => type === 'resize')
    wrapper.unmount()

    expect(removeDocument).toHaveBeenCalledWith(...pointerMove!)
    expect(removeWindow).toHaveBeenCalledWith(...resize!)
  })
})
