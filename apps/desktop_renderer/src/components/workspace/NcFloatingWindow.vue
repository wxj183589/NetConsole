<script lang="ts">
import { shallowReactive } from 'vue'

const windowStack = shallowReactive<symbol[]>([])
</script>

<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { Close, FullScreen, ScaleToOriginal } from '@element-plus/icons-vue'

defineOptions({ inheritAttrs: false })

interface WindowRect {
  left: number
  top: number
  width: number
  height: number
}

type ResizeEdge = 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w' | 'nw'

const props = withDefaults(defineProps<{
  active?: boolean
  modelValue: boolean
  title: string
  subtitle?: string
  windowId: string
  routeKey: string
  userKey?: string
  minWidth?: number
  minHeight?: number
  preferredWidth?: number
  preferredHeight?: number
  initialPosition?: 'center' | 'right'
  headerOffset?: number
}>(), {
  active: true,
  subtitle: '',
  userKey: 'local-user',
  minWidth: 760,
  minHeight: 480,
  preferredWidth: 1180,
  preferredHeight: 760,
  initialPosition: 'center',
  headerOffset: 56,
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  close: []
}>()

const source = ref<HTMLElement | null>(null)
const routeActive = ref(true)
const sourceVisible = ref(true)
const visible = computed(() => props.modelValue && props.active && routeActive.value && sourceVisible.value)
const windowToken = Symbol()
const layerStyle = computed(() => ({ zIndex: 1980 + Math.max(0, windowStack.indexOf(windowToken)) }))
let visibilityObserver: MutationObserver | undefined
let boundsObserver: ResizeObserver | undefined

const windowRef = ref<HTMLElement | null>(null)
const rect = reactive<WindowRect>({ left: 0, top: 0, width: 0, height: 0 })
const restoreRect = reactive<WindowRect>({ left: 0, top: 0, width: 0, height: 0 })
const maximized = ref(false)
let pointerSession: {
  mode: 'drag' | 'resize'
  edge?: ResizeEdge
  startX: number
  startY: number
  startRect: WindowRect
} | null = null

const storageKey = computed(() => [
  'netconsole', 'floating-window', 'v1',
  props.userKey, props.routeKey, props.windowId,
].map(encodeURIComponent).join(':'))

const windowStyle = computed(() => ({
  left: `${rect.left}px`,
  top: `${rect.top}px`,
  width: `${rect.width}px`,
  height: `${rect.height}px`,
}))

function shellHeaderHeight(): number {
  if (typeof getComputedStyle === 'undefined') return props.headerOffset
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue('--nc-shell-header-height')
    .trim()
  const parsed = Number.parseFloat(value)
  return Number.isFinite(parsed) ? parsed : props.headerOffset
}

function workspaceHost(): HTMLElement | null {
  return source.value?.closest('.app-main') ?? document.querySelector('.app-shell .app-main')
}

function viewportBounds() {
  const width = document.documentElement.clientWidth || window.innerWidth
  const height = document.documentElement.clientHeight || window.innerHeight
  const workspace = workspaceHost()?.getBoundingClientRect()
  if (workspace && workspace.width > 0 && workspace.height > 0) {
    const left = Math.max(0, workspace.left)
    const top = Math.max(0, workspace.top)
    return {
      left,
      top,
      width: Math.max(0, Math.min(width, workspace.right) - left),
      height: Math.max(0, Math.min(height, workspace.bottom) - top),
    }
  }
  const top = Math.min(height, shellHeaderHeight())
  return { left: 0, top, width, height: height - top }
}

function clampRect(value: WindowRect): WindowRect {
  const viewport = viewportBounds()
  const horizontalGap = Math.min(8, viewport.width / 2)
  const verticalGap = Math.min(8, viewport.height)
  const width = Math.min(Math.max(props.minWidth, value.width), viewport.width - 2 * horizontalGap)
  const height = Math.min(Math.max(props.minHeight, value.height), viewport.height - verticalGap)
  return {
    left: Math.min(Math.max(viewport.left + horizontalGap, value.left), viewport.left + viewport.width - width - horizontalGap),
    top: Math.min(Math.max(viewport.top, value.top), viewport.top + viewport.height - height - verticalGap),
    width,
    height,
  }
}

function assignRect(target: WindowRect, value: WindowRect): void {
  target.left = value.left
  target.top = value.top
  target.width = value.width
  target.height = value.height
}

function defaultRect(): WindowRect {
  const viewport = viewportBounds()
  const width = Math.min(props.preferredWidth, viewport.width * 0.85)
  const height = Math.min(props.preferredHeight, viewport.height * 0.82)
  return clampRect({
    left: viewport.left + (props.initialPosition === 'right' ? viewport.width - width - 24 : (viewport.width - width) / 2),
    top: viewport.top + Math.max(8, (viewport.height - height) / 2),
    width,
    height,
  })
}

function restorePersistedRect(): void {
  let saved: WindowRect | null = null
  try {
    const raw = localStorage.getItem(storageKey.value)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<WindowRect>
      if (['left', 'top', 'width', 'height'].every((key) => Number.isFinite(parsed[key as keyof WindowRect]))) {
        saved = parsed as WindowRect
      }
    }
  } catch {
    saved = null
  }
  const next = clampRect(saved ?? defaultRect())
  assignRect(rect, next)
  assignRect(restoreRect, next)
  maximized.value = false
}

function persistRect(): void {
  if (maximized.value || !rect.width || !rect.height) return
  try {
    localStorage.setItem(storageKey.value, JSON.stringify(clampRect(rect)))
  } catch {
    // localStorage 不可用时仅保留当前会话位置。
  }
}

function close(): void {
  endPointerSession()
  persistRect()
  emit('update:modelValue', false)
  emit('close')
}

function toggleMaximize(): void {
  endPointerSession()
  if (maximized.value) {
    assignRect(rect, clampRect(restoreRect))
    maximized.value = false
    return
  }
  assignRect(restoreRect, clampRect(rect))
  assignRect(rect, viewportBounds())
  maximized.value = true
}

function startDrag(event: PointerEvent): void {
  const target = event.target
  if (
    maximized.value
    || event.button !== 0
    || (target instanceof HTMLElement && target.closest('button'))
  ) return
  beginPointer(event, 'drag')
}

function startResize(event: PointerEvent, edge: ResizeEdge): void {
  if (maximized.value || event.button !== 0) return
  beginPointer(event, 'resize', edge)
}

function beginPointer(event: PointerEvent, mode: 'drag' | 'resize', edge?: ResizeEdge): void {
  event.preventDefault()
  pointerSession = {
    mode,
    edge,
    startX: event.clientX,
    startY: event.clientY,
    startRect: { ...rect },
  }
  document.addEventListener('pointermove', handlePointerMove)
  document.addEventListener('pointerup', endPointerSession)
  document.addEventListener('pointercancel', endPointerSession)
}

function handlePointerMove(event: PointerEvent): void {
  const session = pointerSession
  if (!session) return
  const dx = event.clientX - session.startX
  const dy = event.clientY - session.startY
  if (session.mode === 'drag') {
    assignRect(rect, clampRect({
      ...session.startRect,
      left: session.startRect.left + dx,
      top: session.startRect.top + dy,
    }))
    return
  }
  const edge = session.edge ?? 'se'
  const next = { ...session.startRect }
  if (edge.includes('e')) next.width += dx
  if (edge.includes('s')) next.height += dy
  if (edge.includes('w')) {
    next.left += dx
    next.width -= dx
  }
  if (edge.includes('n')) {
    next.top += dy
    next.height -= dy
  }
  assignRect(rect, clampRect(next))
}

function endPointerSession(): void {
  if (!pointerSession) return
  pointerSession = null
  document.removeEventListener('pointermove', handlePointerMove)
  document.removeEventListener('pointerup', endPointerSession)
  document.removeEventListener('pointercancel', endPointerSession)
  persistRect()
}

function handleViewportResize(): void {
  if (!visible.value) return
  assignRect(rect, maximized.value ? viewportBounds() : clampRect(rect))
}

function removeFromStack(): void {
  const index = windowStack.indexOf(windowToken)
  if (index >= 0) windowStack.splice(index, 1)
}

function raiseWindow(): void {
  if (!visible.value || windowStack.at(-1) === windowToken) return
  removeFromStack()
  windowStack.push(windowToken)
}

function handleEscape(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || event.defaultPrevented || !visible.value || windowStack.at(-1) !== windowToken) return
  const overlays = document.querySelectorAll('.el-overlay [role="dialog"], .el-select__popper, .el-dropdown__popper, .el-picker__popper')
  if (Array.from(overlays).some(element => element.getClientRects().length > 0)) return
  event.preventDefault()
  close()
}

function updateSourceVisibility(): void {
  let element = source.value?.parentElement
  while (element) {
    if (element.hidden || getComputedStyle(element).display === 'none') {
      sourceVisible.value = false
      return
    }
    element = element.parentElement
  }
  sourceVisible.value = true
}

function observeWorkspace(): void {
  visibilityObserver?.disconnect()
  boundsObserver?.disconnect()
  updateSourceVisibility()
  let ancestor = source.value?.parentElement
  while (ancestor && ancestor !== document.body) {
    visibilityObserver?.observe(ancestor, { attributes: true, attributeFilter: ['style', 'hidden', 'class'] })
    ancestor = ancestor.parentElement
  }
  const host = workspaceHost()
  if (host) boundsObserver?.observe(host)
}

watch(() => props.modelValue, open => {
  if (open) restorePersistedRect()
  else endPointerSession()
})
watch(storageKey, () => {
  if (props.modelValue) restorePersistedRect()
})
watch(visible, async show => {
  if (!show) {
    endPointerSession()
    removeFromStack()
    return
  }
  handleViewportResize()
  raiseWindow()
  await nextTick()
  if (visible.value && windowStack.at(-1) === windowToken) windowRef.value?.focus({ preventScroll: true })
})

onMounted(() => {
  if (typeof MutationObserver !== 'undefined') visibilityObserver = new MutationObserver(updateSourceVisibility)
  if (typeof ResizeObserver !== 'undefined') boundsObserver = new ResizeObserver(handleViewportResize)
  observeWorkspace()
  window.addEventListener('resize', handleViewportResize)
  window.addEventListener('keydown', handleEscape)
  if (props.modelValue) {
    restorePersistedRect()
    raiseWindow()
    if (visible.value) windowRef.value?.focus({ preventScroll: true })
  }
})

onActivated(() => {
  observeWorkspace()
  routeActive.value = true
})

onDeactivated(() => {
  routeActive.value = false
  visibilityObserver?.disconnect()
  boundsObserver?.disconnect()
  endPointerSession()
  removeFromStack()
})

onBeforeUnmount(() => {
  endPointerSession()
  persistRect()
  removeFromStack()
  visibilityObserver?.disconnect()
  boundsObserver?.disconnect()
  window.removeEventListener('resize', handleViewportResize)
  window.removeEventListener('keydown', handleEscape)
})

defineExpose({ rect, maximized, startDrag, startResize, toggleMaximize })
</script>

<template>
  <span ref="source" hidden />
  <Teleport to="body">
    <div v-if="modelValue" v-show="visible" class="nc-floating-layer" :style="layerStyle">
      <section
        ref="windowRef"
        v-bind="$attrs"
        @pointerdown.capture="raiseWindow"
        @focusin="raiseWindow"
        class="nc-floating-window"
        :class="{ 'is-maximized': maximized }"
        :style="windowStyle"
        role="region"
        :aria-label="title"
        tabindex="-1"
      >
        <header class="nc-floating-window__header" @pointerdown="startDrag">
          <div class="nc-floating-window__heading">
            <strong>{{ title }}</strong>
            <small v-if="subtitle">{{ subtitle }}</small>
          </div>
          <div class="nc-floating-window__controls">
            <el-button
              :icon="maximized ? ScaleToOriginal : FullScreen"
              text
              circle
              :title="maximized ? '还原' : '最大化'"
              @click="toggleMaximize"
            />
            <el-button :icon="Close" text circle title="关闭" @click="close" />
          </div>
        </header>
        <div class="nc-floating-window__body">
          <slot />
        </div>
        <span
          v-for="edge in (['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw'] as ResizeEdge[])"
          :key="edge"
          :class="['nc-floating-window__resize', `is-${edge}`]"
          :data-resize-edge="edge"
          @pointerdown="startResize($event, edge)"
        />
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.nc-floating-layer { position: fixed; z-index: 1980; inset: 0; pointer-events: none; }
.nc-floating-window { position: fixed; display: flex; min-width: 0; min-height: 0; flex-direction: column; overflow: hidden; pointer-events: auto; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 8px; box-shadow: var(--nc-shadow-floating); }
.nc-floating-window.is-maximized { border-right: 0; border-bottom: 0; border-left: 0; border-radius: 0; }
.nc-floating-window__header { display: flex; min-height: 52px; flex: none; align-items: center; justify-content: space-between; gap: 12px; padding: 7px 8px 7px 14px; background: var(--nc-bg-elevated); border-bottom: 1px solid var(--nc-divider); cursor: move; user-select: none; }
.nc-floating-window__heading { display: flex; min-width: 0; flex-direction: column; gap: 2px; }
.nc-floating-window__heading strong,.nc-floating-window__heading small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nc-floating-window__heading strong { font-size: 15px; letter-spacing: 0; }
.nc-floating-window__heading small { color: var(--nc-text-secondary); font-size: 12px; }
.nc-floating-window__controls { display: flex; flex: none; align-items: center; }
.nc-floating-window__body { display:flex; min-width: 0; min-height: 0; flex: 1; overflow: hidden; overscroll-behavior: contain; padding: 12px 14px 16px; }
.nc-floating-window__resize { position: absolute; z-index: 2; }
.nc-floating-window__resize.is-n,.nc-floating-window__resize.is-s { right: 10px; left: 10px; height: 8px; cursor: ns-resize; }
.nc-floating-window__resize.is-n { top: -4px; }
.nc-floating-window__resize.is-s { bottom: -4px; }
.nc-floating-window__resize.is-e,.nc-floating-window__resize.is-w { top: 10px; bottom: 10px; width: 8px; cursor: ew-resize; }
.nc-floating-window__resize.is-e { right: -4px; }
.nc-floating-window__resize.is-w { left: -4px; }
.nc-floating-window__resize.is-ne,.nc-floating-window__resize.is-nw,.nc-floating-window__resize.is-se,.nc-floating-window__resize.is-sw { width: 14px; height: 14px; }
.nc-floating-window__resize.is-ne { top: -4px; right: -4px; cursor: nesw-resize; }
.nc-floating-window__resize.is-nw { top: -4px; left: -4px; cursor: nwse-resize; }
.nc-floating-window__resize.is-se { right: -4px; bottom: -4px; cursor: nwse-resize; }
.nc-floating-window__resize.is-sw { bottom: -4px; left: -4px; cursor: nesw-resize; }
</style>
