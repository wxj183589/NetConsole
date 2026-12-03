<script setup lang="ts">
import { computed, ref } from 'vue'
import { Close, Star, StarFilled } from '@element-plus/icons-vue'
import { isFeatureEnabled } from '../features'
import { navigationTitle, t } from '../i18n/runtime'
import type { NavigationItem } from '../navigation/registry'

const props = defineProps<{ module: NavigationItem; active: string; favorites: string[]; recent: string[] }>()
const emit = defineEmits<{ select: [path: string]; favorite: [path: string]; hide: [] }>()
const menu = computed(() => props.module.children.length ? props.module.children : [props.module])
const search = ref('')
const allowed = (entry: NavigationItem) => Boolean(entry.route_path && (!entry.feature_id || isFeatureEnabled(entry.feature_id)))
const groups = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  const available = menu.value.filter(entry => allowed(entry) && (!query || [
    navigationTitle(entry.navigation_id, entry.title), entry.title, entry.route_path,
  ].some(value => value?.toLocaleLowerCase().includes(query))))
  const favorite = available.filter(entry => props.favorites.includes(entry.route_path!))
  const recent = props.recent.slice(0, 5).flatMap(path => {
    const entry = available.find(item => item.route_path === path)
    return entry && !favorite.includes(entry) ? [entry] : []
  })
  return [
    { label: t('shell.favorites', '收藏'), entries: favorite },
    { label: t('shell.recent', '最近访问'), entries: recent },
    { label: favorite.length || recent.length ? '其他页面' : '', entries: available.filter(entry => !favorite.includes(entry) && !recent.includes(entry)) },
  ].filter(group => group.entries.length)
})
</script>

<template>
  <aside class="module-sidebar" :aria-label="t('shell.module_navigation', '模块导航')">
    <header>
      <strong>{{ navigationTitle(module.navigation_id, module.title) }}</strong>
      <button type="button" :aria-label="t('shell.hide_module', '关闭模块导航')" @click="emit('hide')"><Close /></button>
    </header>
    <el-input v-if="menu.length > 1" v-model="search" class="module-search" placeholder="搜索当前模块" aria-label="搜索当前模块" clearable />
    <p v-if="!groups.length" class="module-empty" role="status">没有匹配的页面</p>
    <el-menu class="app-menu" :default-active="active" :aria-label="t('shell.module_navigation', '模块导航')" @select="emit('select',$event)">
      <template v-for="group in groups" :key="group.label">
        <li v-if="group.label" class="module-group-label" role="presentation">{{ group.label }}</li>
      <el-menu-item v-for="entry in group.entries" :key="entry.navigation_id" :index="entry.route_path" :disabled="!allowed(entry)" :title="navigationTitle(entry.navigation_id, entry.title)">
        <span class="menu-label">{{ navigationTitle(entry.navigation_id, entry.title) }}</span>
        <button v-if="allowed(entry)" type="button" :aria-pressed="favorites.includes(entry.route_path!)" :aria-label="t('shell.favorite', '收藏页面') + ' · ' + navigationTitle(entry.navigation_id, entry.title)" @click.stop="emit('favorite',entry.route_path!)"><component :is="favorites.includes(entry.route_path!) ? StarFilled : Star" /></button>
      </el-menu-item>
      </template>
    </el-menu>
  </aside>
</template>

<style scoped>
.module-sidebar { min-height: 0; overflow: auto; color: var(--nc-text-primary); background: var(--nc-bg-sidebar); border-inline-end: 1px solid var(--nc-border-light); }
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
.module-search { margin: var(--nc-space-2) var(--nc-space-2) 0; width: calc(100% - 2 * var(--nc-space-2)); }
.module-group-label, .module-empty { padding: var(--nc-space-1) var(--nc-space-2); font-size: var(--nc-font-size-xs); color: var(--nc-text-secondary); }
</style>
