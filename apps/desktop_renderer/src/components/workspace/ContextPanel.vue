<script setup lang="ts">
import { Close, Expand, Fold } from '@element-plus/icons-vue'
import { nextTick, ref } from 'vue'
import { t } from '../../i18n/runtime'

defineProps<{ title: string; mode: 'open' | 'compact' | 'closed'; kind?: 'node' | 'device' | 'ap' | 'task' }>()
const emit = defineEmits<{ 'update:mode': [mode: 'open' | 'compact' | 'closed'] }>()
const panel = ref<HTMLElement | null>(null)

async function resizePanel(event: MouseEvent, mode: 'open' | 'compact'): Promise<void> {
  const moveFocus = document.activeElement === event.currentTarget
  emit('update:mode', mode)
  if (moveFocus) {
    await nextTick()
    panel.value?.querySelector<HTMLButtonElement>('[data-context-resize]')?.focus()
  }
}
</script>

<template>
  <aside v-show="mode !== 'closed'" ref="panel" class="context-panel" :class="{ compact: mode === 'compact' }" :aria-label="title" :data-context-kind="kind">
    <header v-if="mode === 'open'">
      <strong>{{ title }}</strong>
      <el-button text :icon="Fold" data-context-resize :aria-label="t('shell.compact_context', '收缩上下文')" @click="resizePanel($event, 'compact')" />
      <el-button text :icon="Close" :aria-label="t('shell.close_context', '关闭上下文')" @click="$emit('update:mode','closed')" />
    </header>
    <el-button v-else-if="mode === 'compact'" text :icon="Expand" data-context-resize :aria-label="t('shell.open_context', '展开上下文')" @click="resizePanel($event, 'open')" />
    <div v-show="mode === 'open'" class="context-panel-content"><slot /></div>
  </aside>
</template>

<style scoped>
.context-panel { display: flex; flex-direction: column; min-width: 0; min-height: 0; background: var(--nc-bg-sidebar); border-inline-start: 1px solid var(--nc-border-light); }
.context-panel header { flex: none; display: flex; gap: 4px; align-items: center; padding: 4px 8px 4px 12px; border-bottom: 1px solid var(--nc-border-light); }
.context-panel header strong { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.context-panel header :deep(.el-button) { flex: none; }
.context-panel header :deep(.el-button + .el-button) { margin-inline-start: 0; }
.context-panel-content { display: flex; flex: 1; flex-direction: column; min-height: 0; overflow: auto; }
.context-panel.compact > :deep(.el-button) { align-self: center; }
</style>
