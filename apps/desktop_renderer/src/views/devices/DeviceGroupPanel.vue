<script setup lang="ts">
import { ref } from 'vue'
import { FolderOpened, Grid } from '@element-plus/icons-vue'
import { t } from '../../i18n/runtime'

defineProps<{
  groups: { id: number; name: string }[]
  counts: { id: number; device_count: number }[]
  totals?: { total: number; ungrouped: number } | null
  selection: string[]
  manageDisabled?: boolean
}>()
defineEmits<{ select: [groups: string[]]; manage: [] }>()
const expanded = ref(true)
</script>

<template>
  <aside class="content-card device-groups" :aria-label="t('device_groups.title', '设备分组')">
    <div class="device-groups-heading">
      <strong>{{ t('device_groups.title', '设备分组') }}</strong>
      <el-button link :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? t('device_groups.collapse', '折叠') : t('device_groups.expand', '展开') }}</el-button>
      <el-button link type="primary" :disabled="manageDisabled" @click="$emit('manage')">{{ t('device_groups.manage', '管理') }}</el-button>
    </div>
    <button type="button" :class="{ active: !selection.length }" :aria-pressed="!selection.length" @click="$emit('select', [])"><el-icon><Grid /></el-icon> {{ t('device_groups.all', '全部设备') }} <span v-if="totals">({{ totals.total }})</span></button>
    <template v-if="expanded">
      <button type="button" :class="{ active: selection.length === 1 && selection[0] === '__ungrouped__' }" :aria-pressed="selection.length === 1 && selection[0] === '__ungrouped__'" @click="$emit('select', ['__ungrouped__'])"><el-icon><FolderOpened /></el-icon> {{ t('device_groups.ungrouped', '未分组') }} <span v-if="totals">({{ totals.ungrouped }})</span></button>
      <button v-for="group in groups" :key="group.id" type="button" :class="{ active: selection.length === 1 && selection[0] === String(group.id) }" :aria-pressed="selection.length === 1 && selection[0] === String(group.id)" @click="$emit('select', [String(group.id)])"><el-icon><FolderOpened /></el-icon> {{ group.name }} <span v-if="counts.some(item => item.id === group.id)">({{ counts.find(item => item.id === group.id)?.device_count }})</span></button>
    </template>
    <slot />
  </aside>
</template>

<style scoped>
.device-groups { flex: 0 0 200px; overflow: auto; padding: 12px; }
.device-groups-heading { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.device-groups > button { display: block; width: 100%; padding: 8px 10px; border: 0; border-radius: 4px; text-align: left; background: transparent; color: var(--nc-text-primary); cursor: pointer; overflow-wrap: anywhere; }
.device-groups > button.active { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.device-groups > button .el-icon { color: var(--el-color-primary); vertical-align: middle; }
@media (max-width: 760px) { .device-groups { flex-basis: auto; max-height: 180px; } }
</style>
