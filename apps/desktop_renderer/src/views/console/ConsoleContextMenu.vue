<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { menuPosition } from './terminalContextActions'

defineOptions({ inheritAttrs: false })
const props = defineProps<{ x: number; y: number; label: string }>()
const emit = defineEmits<{ dismiss: [] }>()
const menu = ref<HTMLElement>()
const position = ref({ left: 0, top: 0 })
let observer: ResizeObserver | undefined
function place() {
  const bounds = menu.value?.getBoundingClientRect()
  if (bounds) position.value = menuPosition(props.x, props.y, bounds, document.documentElement.clientWidth, document.documentElement.clientHeight)
}
function escape(event: KeyboardEvent) {
  if (event.key === 'Escape') emit('dismiss')
}
watch(() => [props.x, props.y], place, { flush: 'post' })
onMounted(() => {
  place()
  if (typeof ResizeObserver !== 'undefined' && menu.value) {
    observer = new ResizeObserver(place)
    observer.observe(menu.value)
  }
  window.addEventListener('resize', place)
  window.addEventListener('scroll', place, true)
  window.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  window.removeEventListener('resize', place)
  window.removeEventListener('scroll', place, true)
  window.removeEventListener('keydown', escape)
})
</script>

<template>
  <Teleport to="body">
    <div ref="menu" v-bind="$attrs" class="console-floating-menu" role="menu" :aria-label="label"
      :style="{ left: position.left + 'px', top: position.top + 'px' }"
      @click.stop @pointerdown.stop @contextmenu.prevent.stop>
      <slot />
    </div>
  </Teleport>
</template>

<style scoped>
.console-floating-menu {
  position: fixed;
  z-index: 4000;
  display: grid;
  box-sizing: border-box;
  max-width: calc(100vw - 16px);
  max-height: calc(100vh - 16px);
  overflow: auto;
  color: var(--nc-text-primary);
}
</style>
