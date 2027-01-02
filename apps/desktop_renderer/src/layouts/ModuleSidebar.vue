<script setup lang="ts">
import { computed } from 'vue'
import { Close } from '@element-plus/icons-vue'
import { isFeatureEnabled } from '../features'
import { navigationTitle, t } from '../i18n/runtime'
import type { NavigationItem } from '../navigation/registry'

const props = withDefaults(defineProps<{ module: NavigationItem; active: string; v2Product?: boolean }>(), { v2Product: false })
const emit = defineEmits<{ select: [path: string]; hide: [] }>()
const allowed = (entry: NavigationItem) => Boolean(entry.route_path && (
  props.v2Product || !entry.feature_id || isFeatureEnabled(entry.feature_id)
))
const menu = computed(() => (props.module.children.length ? props.module.children : [props.module]).filter(allowed))
</script>

<template>
  <aside class="module-sidebar" :aria-label="t('shell.module_navigation', '模块导航')">
    <header>
      <strong>{{ navigationTitle(module.navigation_id, module.title) }}</strong>
      <button type="button" :aria-label="t('shell.hide_module', '关闭模块导航')" @click="emit('hide')"><Close /></button>
    </header>
    <el-menu class="app-menu" :default-active="active" :aria-label="t('shell.module_navigation', '模块导航')" @select="emit('select',$event)">
      <el-menu-item v-for="entry in menu" :key="entry.navigation_id" :index="entry.route_path" :title="navigationTitle(entry.navigation_id, entry.title)">
        <span class="menu-label">{{ navigationTitle(entry.navigation_id, entry.title) }}</span>
      </el-menu-item>
    </el-menu>
  </aside>
</template>

<style scoped>
.module-sidebar { min-height: 0; overflow: auto; color: var(--nc-text-primary); background: var(--nc-bg-sidebar); border-inline-end: 1px solid var(--nc-border-light); }
header { display: flex; align-items: center; gap: 4px; min-height: 40px; padding: 4px 8px 4px 12px; border-bottom: 1px solid var(--nc-border-light); }
header strong { margin-inline-end: auto; overflow-wrap: anywhere; }
button { border: 0; background: transparent; color: inherit; cursor: pointer; border-radius: var(--nc-radius-sm); }
button:hover { background: var(--nc-bg-sidebar-hover); }
header button { display: grid; place-items: center; width: 28px; height: 28px; flex: none; }
svg { width: 16px; height: 16px; }
.app-menu { border: 0; background: transparent; padding: 5px; }
.app-menu .el-menu-item { min-height: 34px; height: auto; line-height: 1.4; padding: 4px 10px; border-radius: var(--nc-radius-sm); white-space: normal; }
.app-menu .el-menu-item:hover { background: var(--nc-bg-sidebar-hover); }
.app-menu .el-menu-item.is-active { background: var(--nc-bg-sidebar-active); color: var(--nc-text-active); }
.menu-label { flex: 1; }
</style>
