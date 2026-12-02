<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'

const props = defineProps<{
  label: string
  controls: string
  width: number
  min: number
  max: number
  side: 'left' | 'right'
}>()
const emit = defineEmits<{ preview: [width: number | null]; resize: [width: number | null] }>()
const dragging = ref(false)
let drag: { id: number; x: number; width: number; last: number | null } | undefined

function bounded(value: number): number {
  return Math.min(props.max, Math.max(props.min, Math.round(value)))
}

function resize(value: number): void {
  emit('resize', bounded(value))
}

function start(event: PointerEvent): void {
  if (drag || event.button !== 0 || !event.isPrimary) return
  const handle = event.currentTarget as HTMLElement
  handle.focus()
  handle.setPointerCapture(event.pointerId)
  drag = { id: event.pointerId, x: event.clientX, width: props.width, last: null }
  dragging.value = true
  event.preventDefault()
}

function move(event: PointerEvent): void {
  if (drag?.id !== event.pointerId) return
  const delta = event.clientX - drag.x
  const width = bounded(drag.width + (props.side === 'left' ? delta : -delta))
  if (width === (drag.last ?? drag.width)) return
  drag.last = width
  emit('preview', width)
}

function finish(commit: boolean): void {
  if (!drag) return
  const { last, width } = drag
  drag = undefined
  dragging.value = false
  emit('preview', null)
  if (commit && last !== null && last !== width) resize(last)
}

function stop(event: PointerEvent): void {
  if (drag?.id === event.pointerId) finish(event.type === 'pointerup')
}

onBeforeUnmount(() => finish(false))

function onKeydown(event: KeyboardEvent): void {
  if (drag) {
    if (event.key === 'Escape') {
      const handle = event.currentTarget as HTMLElement
      const { id } = drag
      finish(false)
      if (handle.hasPointerCapture(id)) handle.releasePointerCapture(id)
    }
    event.preventDefault()
    return
  }
  switch (event.key) {
    case 'ArrowLeft':
    case 'ArrowRight': {
      const direction = event.key === 'ArrowRight' ? 1 : -1
      resize(props.width + direction * (props.side === 'left' ? 1 : -1) * (event.shiftKey ? 32 : 8))
      break
    }
    case 'Home': resize(props.min); break
    case 'End': resize(props.max); break
    case 'Enter': emit('resize', null); break
    default: return
  }
  event.preventDefault()
}
</script>

<template>
  <div
    class="device-pane-divider"
    :class="{ 'is-dragging': dragging }"
    role="separator"
    tabindex="0"
    aria-orientation="vertical"
    :aria-label="label"
    :aria-controls="controls"
    :aria-valuemin="min"
    :aria-valuemax="max"
    :aria-valuenow="width"
    :title="`${label} · 方向键调整，Esc 取消拖动，Enter 或双击重置`"
    @pointerdown="start"
    @pointermove="move"
    @pointerup="stop"
    @lostpointercapture="stop"
    @pointercancel="stop"
    @keydown="onKeydown"
    @dblclick="emit('resize', null)"
  />
</template>

<style scoped>
.device-pane-divider {
  position: relative;
  flex: 0 0 10px;
  align-self: stretch;
  min-height: 32px;
  margin-inline: -2px;
  border-radius: 3px;
  cursor: col-resize;
  touch-action: none;
}
.device-pane-divider.is-dragging,
.device-pane-divider:hover,
.device-pane-divider:focus-visible { background: var(--nc-primary); }
.device-pane-divider:focus-visible { outline: 2px solid var(--nc-primary); outline-offset: 2px; }
</style>
