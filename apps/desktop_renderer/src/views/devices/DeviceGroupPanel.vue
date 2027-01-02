<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Expand, Fold, FolderOpened, Grid } from '@element-plus/icons-vue'
import { t } from '../../i18n/runtime'
import NcContextMenu from '../../components/NcContextMenu.vue'

interface OrganizationTreeItem { id: string; label: string; children: OrganizationTreeItem[] }

const props = withDefaults(defineProps<{
  groups: { id: number; name: string }[]
  counts: { id: number; device_count: number }[]
  totals?: { total: number; ungrouped: number } | null
  selection: string[]
  organizationTree?: OrganizationTreeItem[]
  manageDisabled?: boolean
  expanded?: boolean
}>(), { expanded: undefined })
const emit = defineEmits<{ select: [groups: string[]]; manage: []; toggle: [] }>()
const localExpanded = ref(true)
const expanded = computed(() => props.expanded ?? localExpanded.value)
const search = ref('')
const organizationTreeRef = ref<{ filter(value: string): void; setCurrentKey(key: string | null): void }>()
watch(search, value => organizationTreeRef.value?.filter(value))
watch(() => props.selection[0], value => organizationTreeRef.value?.setCurrentKey(value ?? null))
function filterOrganization(value: string, node: OrganizationTreeItem): boolean {
  return !value || node.label.toLocaleLowerCase().includes(value.trim().toLocaleLowerCase())
}
function selectOrganization(node: OrganizationTreeItem): void {
  emit('select', [String(node.id)])
}
const menu = ref<{ x: number; y: number; selection: string[] }>()
const filteredGroups = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return props.groups.filter(group => group.name.toLocaleLowerCase().includes(keyword))
})

function toggle(): void {
  menu.value = undefined
  if (props.expanded === undefined) localExpanded.value = !localExpanded.value
  else emit('toggle')
}

function openGroupMenu(event: MouseEvent, selection: string[]): void {
  menu.value = { x: event.clientX, y: event.clientY, selection }
}

function selectMenuGroup(): void {
  if (menu.value) emit('select', menu.value.selection)
  menu.value = undefined
}

function manageGroups(): void {
  menu.value = undefined
  emit('manage')
}
</script>

<template>
  <aside class="content-card device-groups" :class="{ 'is-collapsed': !expanded }" :aria-label="organizationTree ? '组织结构' : t('device_groups.title', '设备分组')">
    <div class="device-groups-heading">
      <strong v-if="expanded">{{ organizationTree ? '组织结构' : t('device_groups.title', '设备分组') }}</strong>
      <el-button v-if="expanded" link type="primary" :disabled="manageDisabled" @click="$emit('manage')">{{ t('device_groups.manage', '管理') }}</el-button>
      <el-button
        text
        :icon="expanded ? Fold : Expand"
        :title="expanded ? t('device_groups.collapse', '折叠') : t('device_groups.expand', '展开')"
        :aria-label="expanded ? t('device_groups.collapse', '折叠') : t('device_groups.expand', '展开')"
        :aria-expanded="expanded"
        @click="toggle"
      />
    </div>
    <template v-if="expanded">
      <el-input v-if="props.expanded !== undefined && (groups.length > 0 || organizationTree?.length)" v-model="search" class="device-groups-search" clearable size="small"
        :aria-label="organizationTree ? '搜索组织' : t('device_groups.search', '搜索分组')" :placeholder="organizationTree ? '搜索组织' : t('device_groups.search', '搜索分组')" />
      <button type="button" :class="{ active: !selection.length }" :aria-pressed="!selection.length" @click="$emit('select', [])" @contextmenu.prevent.stop="openGroupMenu($event, [])"><el-icon><Grid /></el-icon> {{ t('device_groups.all', '全部设备') }} <span v-if="totals">({{ totals.total }})</span></button>
      <button type="button" :class="{ active: selection.length === 1 && selection[0] === '__ungrouped__' }" :aria-pressed="selection.length === 1 && selection[0] === '__ungrouped__'" @click="$emit('select', ['__ungrouped__'])" @contextmenu.prevent.stop="openGroupMenu($event, ['__ungrouped__'])"><el-icon><FolderOpened /></el-icon> {{ t('device_groups.ungrouped', '未分组') }} <span v-if="totals">({{ totals.ungrouped }})</span></button>
      <el-tree v-if="organizationTree" ref="organizationTreeRef" :data="organizationTree"
        node-key="id" :current-node-key="selection[0]" highlight-current :default-expanded-keys="organizationTree.map(node => node.id)"
        :expand-on-click-node="false" :filter-node-method="filterOrganization"
        @node-click="selectOrganization" />
      <button v-for="group in filteredGroups" :key="group.id" type="button" :class="{ active: selection.length === 1 && selection[0] === String(group.id) }" :aria-pressed="selection.length === 1 && selection[0] === String(group.id)" @click="$emit('select', [String(group.id)])" @contextmenu.prevent.stop="openGroupMenu($event, [String(group.id)])"><el-icon><FolderOpened /></el-icon> {{ group.name }} <span v-if="counts.some(item => item.id === group.id)">({{ counts.find(item => item.id === group.id)?.device_count }})</span></button>
      <p v-if="!organizationTree && search.trim() && !filteredGroups.length" class="device-groups-empty">{{ t('device_groups.no_match', '无匹配分组') }}</p>
    </template>
    <slot />
    <NcContextMenu v-if="menu && expanded" :x="menu.x" :y="menu.y" :label="t('device_groups.title', '设备分组')" @dismiss="menu = undefined">
      <button type="button" role="menuitem" @click="selectMenuGroup"><el-icon><FolderOpened /></el-icon>{{ t('device_groups.view_devices', '查看设备') }}</button>
      <button type="button" role="menuitem" :disabled="manageDisabled" @click="manageGroups">{{ t('device_groups.manage', '管理') }}</button>
    </NcContextMenu>
  </aside>
</template>

<style scoped>
.device-groups { flex: 0 0 var(--device-group-width, 200px); overflow: auto; padding: var(--nc-space-3); }
.device-groups.is-collapsed { flex-basis: 44px; padding: 4px; }
.device-groups-heading { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--nc-space-2); }
.device-groups-heading strong { flex: 1; }
.is-collapsed .device-groups-heading { justify-content: center; margin-bottom: 0; }
.is-collapsed .device-groups-heading .el-button { padding-inline: 8px; }
.device-groups > button { display: block; width: 100%; min-height: var(--nc-control-height-compact); padding: var(--nc-space-1) var(--nc-space-2); border: 0; border-radius: var(--nc-radius-sm); text-align: left; background: transparent; color: var(--nc-text-primary); cursor: pointer; overflow-wrap: anywhere; }
.device-groups > button.active { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.device-groups > button .el-icon { color: var(--el-color-primary); vertical-align: middle; }
.device-groups-search { margin-bottom: 8px; }
.device-groups-empty { color: var(--nc-text-secondary); font-size: 13px; }
@media (max-width: 760px) { .device-groups { flex-basis: auto; max-height: 180px; } .device-groups.is-collapsed { flex-basis: auto; align-self: flex-start; } }
</style>
