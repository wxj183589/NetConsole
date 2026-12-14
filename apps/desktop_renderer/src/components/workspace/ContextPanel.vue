<script setup lang="ts">
import { computed, getCurrentInstance, inject, useAttrs } from 'vue'
import { routeLocationKey } from 'vue-router'
import NcFloatingWindow from './NcFloatingWindow.vue'

defineOptions({ inheritAttrs: false })
const props = defineProps<{ preferredWidth?: number; title: string; mode?: 'open' | 'compact' | 'closed'; modelValue?: boolean; kind?: 'node' | 'device' | 'ap' | 'task' }>()
const emit = defineEmits<{ 'update:mode': [mode: 'open' | 'compact' | 'closed']; 'update:modelValue': [value: boolean] }>()
const attrs = useAttrs()
const owner = getCurrentInstance()?.parent?.type
const route = inject(routeLocationKey, undefined)
const windowId = String(attrs.id || owner?.name || owner?.__name || 'context-detail')
const visible = computed(() => props.mode === undefined ? Boolean(props.modelValue) : props.mode !== 'closed')
function updateVisible(value: boolean): void {
  emit('update:modelValue', value)
  emit('update:mode', value ? 'open' : 'closed')
}
function windowAttrs() {
  // Old workbench classes include absolute positioning rules for the retired sidebar.
  return Object.fromEntries(Object.entries(attrs).filter(([key]) =>
    key === 'id' || key.startsWith('data-') || key.startsWith('aria-')))
}
</script>

<template>
  <NcFloatingWindow
    v-bind="windowAttrs()"
    :model-value="visible"
    :title="title"
    :route-key="route?.path || '/'"
    :window-id="windowId"
    :data-context-kind="kind"
    :min-width="320"
    :min-height="300"
    :preferred-width="preferredWidth || 380"
    :preferred-height="640"
    initial-position="right"
    @update:model-value="updateVisible"
  >
    <div class="context-panel-content"><slot /></div>
  </NcFloatingWindow>
</template>

<style scoped>
.context-panel-content { flex: 1; min-width: 0; min-height: 0; overflow: auto; overscroll-behavior: contain; }
</style>
