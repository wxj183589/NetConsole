<script setup lang="ts">
import { computed } from 'vue'
import { Fold, Expand, Star, StarFilled, Menu } from '@element-plus/icons-vue'
import { isFeatureEnabled } from '../features'
import { navigationTitle, t } from '../i18n/runtime'
import type { NavigationItem } from '../navigation/registry'

const props = defineProps<{ module: NavigationItem; active: string; compact: boolean; favorites: string[]; recent: string[] }>()
const emit = defineEmits<{ select: [path: string]; favorite: [path: string]; compact: []; hide: [] }>()
const menu = computed(() => props.module.children.length ? props.module.children : [props.module])
const paths = computed(() => new Map(menu.value.map(entry => [entry.route_path, entry])))
const allowed = (entry: NavigationItem) => Boolean(entry.route_path && (!entry.feature_id || isFeatureEnabled(entry.feature_id)))
const groups = computed(() => [
  { label:t('shell.favorites', '收藏'), entries:props.favorites.flatMap(path => paths.value.get(path) ?? []).filter(allowed) },
  { label:t('shell.recent', '最近访问'), entries:props.recent.flatMap(path => paths.value.get(path) ?? []).filter(allowed).slice(0,5) },
])
</script>

<template>
  <aside class="module-sidebar" :class="{ compact }" :aria-label="t('shell.module_navigation', '模块导航')">
    <header>
      <strong v-if="!compact">{{ navigationTitle(module.navigation_id, module.title) }}</strong>
      <button type="button" :aria-expanded="!compact" :aria-label="t('shell.resize_module', '收缩或展开模块导航')" :title="t('shell.resize_module', '收缩或展开模块导航')" @click="emit('compact')"><component :is="compact ? Expand : Fold" /></button>
      <button v-if="!compact" type="button" :aria-label="t('shell.hide_module', '隐藏模块导航')" :title="t('shell.hide_module', '隐藏模块导航')" @click="emit('hide')"><Menu /></button>
    </header>
    <el-menu class="app-menu" :default-active="active" :aria-label="t('shell.module_navigation', '模块导航')" @select="emit('select',$event)">
      <el-menu-item v-for="entry in menu" :key="entry.navigation_id" :index="entry.route_path" :disabled="!allowed(entry)" :title="navigationTitle(entry.navigation_id, entry.title)">
        <component v-if="compact" :is="Menu" class="menu-icon"/>
        <span v-else class="menu-label">{{ navigationTitle(entry.navigation_id, entry.title) }}</span>
        <button v-if="!compact && allowed(entry)" type="button" :aria-pressed="favorites.includes(entry.route_path!)" :aria-label="t('shell.favorite', '收藏页面') + ' · ' + navigationTitle(entry.navigation_id, entry.title)" @click.stop="emit('favorite',entry.route_path!)"><component :is="favorites.includes(entry.route_path!) ? StarFilled : Star" /></button>
      </el-menu-item>
    </el-menu>
    <template v-if="!compact">
      <section v-for="group in groups.filter(group => group.entries.length)" :key="group.label">
        <h2>{{ group.label }}</h2>
        <button v-for="entry in group.entries" :key="entry.navigation_id" type="button" @click="emit('select',entry.route_path!)">{{ navigationTitle(entry.navigation_id, entry.title) }}</button>
      </section>
    </template>
  </aside>
</template>

<style scoped>
.module-sidebar { width: var(--nc-workspace-module-width); flex: none; min-height: 0; overflow: auto; color: var(--nc-text-primary); background: var(--nc-bg-sidebar); border-inline-end: 1px solid var(--nc-border-light); }
.module-sidebar.compact { width: var(--nc-workspace-rail-width); }
header { display: flex; align-items: center; gap: 4px; min-height: 43px; padding: 4px 8px; border-bottom: 1px solid var(--nc-border-light); }
header strong { margin-inline-end: auto; overflow-wrap: anywhere; }
button { border: 0; background: transparent; color: inherit; cursor: pointer; border-radius: var(--nc-radius-sm); }
button:hover { background: var(--nc-bg-sidebar-hover); }
header button, .el-menu-item button { display: grid; place-items: center; width: 28px; height: 28px; flex: none; }
svg { width: 16px; height: 16px; }
.app-menu { border: 0; background: transparent; padding: 5px; }
.app-menu .el-menu-item { min-height: 36px; height: auto; line-height: 1.4; gap: 3px; padding: 4px 8px; border-radius: var(--nc-radius-sm); white-space: normal; }
.app-menu .el-menu-item.is-active { background: var(--nc-bg-sidebar-active); color: var(--nc-text-active); }
.menu-label { flex: 1; }
.menu-icon { margin: auto; }
section { padding: 8px; border-top: 1px solid var(--nc-border-light); }
section h2 { margin: 0 0 5px; font-size: var(--nc-font-size-xs); color: var(--nc-text-secondary); }
section button { display: block; text-align: start; width: 100%; padding: 5px; }
</style>
