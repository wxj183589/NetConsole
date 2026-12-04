<script setup lang="ts">
import { nextTick, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'

import { calculateNcDataTableContextMenuPosition } from './table/NcDataTableContextMenu'

defineOptions({ inheritAttrs: false })

const props = defineProps<{ x: number; y: number; label?: string; focusOnOpen?: boolean }>()
const emit = defineEmits<{ dismiss: [] }>()
const menu = ref<HTMLElement>()
const position = ref<{ left: number; top: number }>()
let observer: ResizeObserver | undefined
let previousFocus: HTMLElement | null = null

function place(): void {
  const bounds = menu.value?.getBoundingClientRect()
  if (!bounds) return
  position.value = calculateNcDataTableContextMenuPosition({
    anchorX: props.x,
    anchorY: props.y,
    menuWidth: bounds.width,
    menuHeight: bounds.height,
    viewportWidth: document.documentElement.clientWidth || window.innerWidth,
    viewportHeight: document.documentElement.clientHeight || window.innerHeight,
  })
}

function dismiss(): void {
  emit('dismiss')
}

function dismissOutside(event: Event): void {
  if (menu.value && !event.composedPath().includes(menu.value)) dismiss()
}

function menuItems(): HTMLButtonElement[] {
  return Array.from(menu.value?.querySelectorAll<HTMLButtonElement>(':scope > button:not(:disabled)') ?? [])
}

function handleKey(event: KeyboardEvent): void {
  if (event.key === 'Escape' && !event.defaultPrevented) {
    event.preventDefault()
    previousFocus?.focus({ preventScroll: true })
    dismiss()
    return
  }
  const items = menuItems()
  const current = items.indexOf(document.activeElement as HTMLButtonElement)
  if (current < 0) return
  let next: number
  switch (event.key) {
    case 'ArrowDown': next = (current + 1) % items.length; break
    case 'ArrowUp': next = (current - 1 + items.length) % items.length; break
    case 'Home': next = 0; break
    case 'End': next = items.length - 1; break
    default: return
  }
  event.preventDefault()
  items[next]?.focus()
}

watch(() => [props.x, props.y], place, { flush: 'post' })

onMounted(async () => {
  place()
  document.addEventListener('pointerdown', dismissOutside, true)
  document.addEventListener('contextmenu', dismissOutside, true)
  document.addEventListener('keydown', handleKey)
  window.addEventListener('scroll', dismissOutside, true)
  window.addEventListener('resize', dismiss)
  window.addEventListener('blur', dismiss)
  if (typeof ResizeObserver !== 'undefined' && menu.value) {
    observer = new ResizeObserver(place)
    observer.observe(menu.value)
  }
  if (props.focusOnOpen) {
    previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    await nextTick()
    menuItems()[0]?.focus({ preventScroll: true })
  }
})

onDeactivated(dismiss)
onBeforeUnmount(() => {
  observer?.disconnect()
  document.removeEventListener('pointerdown', dismissOutside, true)
  document.removeEventListener('contextmenu', dismissOutside, true)
  document.removeEventListener('keydown', handleKey)
  window.removeEventListener('scroll', dismissOutside, true)
  window.removeEventListener('resize', dismiss)
  window.removeEventListener('blur', dismiss)
})
</script>

<template>
  <Teleport to="body">
    <div ref="menu" v-bind="$attrs" class="nc-context-menu" role="menu" :aria-label="label"
      :style="{ left: (position?.left ?? 0) + 'px', top: (position?.top ?? 0) + 'px', visibility: position ? 'visible' : 'hidden' }"
      @click.stop @contextmenu.prevent.stop>
      <slot />
    </div>
  </Teleport>
</template>

<style>
.nc-context-menu {
  position: fixed;
  z-index: 6000;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  min-inline-size: min(var(--nc-context-menu-min-width, 176px), calc(100vw - 16px));
  max-inline-size: min(320px, calc(100vw - 16px));
  max-block-size: calc(100vh - 16px);
  padding: 4px;
  overflow: auto;
  overscroll-behavior: contain;
  border: 1px solid var(--nc-border);
  border-radius: var(--nc-radius-sm);
  background-color: var(--nc-bg-elevated, #1b2735);
  color: var(--nc-text-primary);
  box-shadow: var(--nc-shadow-floating);
}

.nc-context-menu > button {
  display: block;
  flex: none;
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  min-height: 34px;
  padding: 4px 10px;
  overflow: hidden;
  border: 0;
  border-radius: var(--nc-radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: start;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.nc-context-menu > button > .el-icon {
  margin-inline-end: 8px;
  vertical-align: -2px;
}

.nc-context-menu > button:is(:hover, :focus-visible):not(:disabled) { background: var(--nc-bg-hover); }
.nc-context-menu > button.danger { color: var(--el-color-danger); }
.nc-context-menu > button:disabled { color: var(--nc-text-disabled); cursor: not-allowed; }
.nc-context-menu > [role="separator"] { flex: none; height: 1px; margin: 4px 6px; background: var(--nc-border-light); }
</style>
