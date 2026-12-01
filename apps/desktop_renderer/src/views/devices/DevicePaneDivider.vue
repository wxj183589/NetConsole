<script setup lang="ts">
const props = defineProps<{
  label: string
  controls: string
  width: number
  min: number
  max: number
  side: 'left' | 'right'
}>()
const emit = defineEmits<{ resize: [width: number | null] }>()
let drag: { id: number; x: number; width: number } | undefined

function resize(value: number): void {
  emit('resize', Math.min(props.max, Math.max(props.min, Math.round(value))))
}

function start(event: PointerEvent): void {
  if (event.button !== 0 || !event.isPrimary) return
  const handle = event.currentTarget as HTMLElement
  handle.focus()
  handle.setPointerCapture(event.pointerId)
  drag = { id: event.pointerId, x: event.clientX, width: props.width }
  event.preventDefault()
}

function move(event: PointerEvent): void {
  if (drag?.id !== event.pointerId) return
  const delta = event.clientX - drag.x
  resize(drag.width + (props.side === 'left' ? delta : -delta))
}

function stop(event: PointerEvent): void {
  if (drag?.id === event.pointerId) drag = undefined
}

function onKeydown(event: KeyboardEvent): void {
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
    role="separator"
    tabindex="0"
    aria-orientation="vertical"
    :aria-label="label"
    :aria-controls="controls"
    :aria-valuemin="min"
    :aria-valuemax="max"
    :aria-valuenow="width"
    :title="`${label} · 方向键调整，Enter 或双击重置`"
    @pointerdown="start"
    @pointermove="move"
    @lostpointercapture="stop"
    @pointercancel="stop"
    @keydown="onKeydown"
    @dblclick="emit('resize', null)"
  />
</template>

<style scoped>
.device-pane-divider {
  position: relative;
  flex: 0 0 6px;
  align-self: stretch;
  min-height: 32px;
  margin-inline: -2px;
  border-radius: 3px;
  cursor: col-resize;
  touch-action: none;
}
.device-pane-divider:hover,
.device-pane-divider:focus-visible { background: var(--nc-primary); }
.device-pane-divider:focus-visible { outline: 2px solid var(--nc-primary); outline-offset: 2px; }
</style>
