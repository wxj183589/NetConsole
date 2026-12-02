<script setup lang="ts">
import { DataBoard, Briefcase, Files, Fold, Monitor, OfficeBuilding, Operation, Setting, Tickets } from '@element-plus/icons-vue'
import { navigationTitle, t } from '../i18n/runtime'
import type { NavigationItem } from '../navigation/registry'

defineProps<{ entries: NavigationItem[]; active?: string; expanded?: string }>()
defineEmits<{ select: [entry: NavigationItem, event: MouseEvent]; hide: [] }>()
const brandLogo = '/branding/netconsole.png'
const icons = { dashboard: DataBoard, devices: Monitor, ac: OfficeBuilding, rail: Monitor, config: Operation, files: Files, network: Operation, tools: Briefcase, tasks: Tickets, system: Setting }
</script>

<template>
  <nav class="rail" :aria-label="t('shell.global_navigation', '全局导航')">
    <img :src="brandLogo" alt="NetConsole">
    <button v-for="entry in entries" :key="entry.navigation_id" type="button"
      :title="navigationTitle(entry.navigation_id, entry.title)" :aria-label="navigationTitle(entry.navigation_id, entry.title)"
      :class="{ active: active === entry.navigation_id }"
      :aria-expanded="expanded === entry.navigation_id" :aria-controls="expanded === entry.navigation_id ? 'module-navigation' : undefined"
      @click="$emit('select', entry, $event)">
      <component :is="icons[entry.icon]" />
    </button>
    <button class="rail-hide" type="button" :title="t('shell.hide_rail', '隐藏全局导航')" :aria-label="t('shell.hide_rail', '隐藏全局导航')" @click="$emit('hide')"><Fold /></button>
  </nav>
</template>

<style scoped>
.rail { width: var(--nc-workspace-rail-width); flex: none; display: flex; align-items: center; flex-direction: column; gap: 5px; padding: 8px 0; overflow: auto; background: var(--nc-bg-code); border-inline-end: 1px solid var(--nc-border-light); }
img { width: 32px; height: 32px; margin-bottom: 8px; object-fit: contain; }
button { width: 38px; min-height: 38px; display: grid; place-items: center; color: var(--nc-text-secondary); border: 0; background: transparent; border-radius: var(--nc-radius-sm); cursor: pointer; }
button:hover { background: var(--nc-bg-sidebar-hover); }
button.active, button[aria-expanded="true"] { color: var(--nc-text-active); background: var(--nc-bg-sidebar-active); box-shadow: inset 3px 0 var(--nc-primary); }
svg { width: 20px; height: 20px; }
.rail-hide { margin-top: auto; }
</style>
