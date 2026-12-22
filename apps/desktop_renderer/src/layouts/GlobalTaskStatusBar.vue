<script setup lang="ts">
import { ref, watch } from 'vue'
import { getActiveSiteRuntimeDatabaseStatus } from '../api/siteStorage'
import { activeSiteContext } from '../stores/siteContext'
import GlobalTaskCenter from '../task-center/components/GlobalTaskCenter.vue'
import { isFeatureEnabled } from '../features'
import { t } from '../i18n/runtime'
import { useWorkspaceStore } from '../stores/workspace'

const props = withDefaults(defineProps<{
  backendOnline: boolean
  dataRoot: string
  unattendedStatus: string
  v2Product?: boolean
}>(), { v2Product: false })
const workspace = useWorkspaceStore()
const databaseSummary = ref<'not_checked' | 'checking' | 'normal' | 'abnormal' | 'query_failed'>('not_checked')
const databaseLoading = ref(false)
let databaseGeneration = 0

function databaseStatusLabel(status: 'not_checked' | 'checking' | 'normal' | 'abnormal' | 'query_failed'): string {
  return {
    not_checked: '未检查',
    checking: '检查中',
    normal: '正常',
    abnormal: '异常',
    query_failed: '查询失败',
  }[status]
}

watch(() => [activeSiteContext.value?.siteId, props.backendOnline, props.v2Product], () => {
  databaseGeneration++
  databaseLoading.value = false
  databaseSummary.value = 'not_checked'
  if (props.backendOnline && !props.v2Product) void checkDatabaseStatus()
}, { immediate: true })

async function checkDatabaseStatus(): Promise<void> {
  if (!props.backendOnline || databaseLoading.value) return
  const generation = ++databaseGeneration
  databaseLoading.value = true
  try {
    const result = await getActiveSiteRuntimeDatabaseStatus()
    if (generation !== databaseGeneration) return
    databaseSummary.value = result.status
  } catch {
    if (generation === databaseGeneration) databaseSummary.value = 'query_failed'
  } finally {
    if (generation === databaseGeneration) databaseLoading.value = false
  }
}
</script>

<template>
  <footer class="global-status">
    <div class="status-location">
      <div class="status-site"><slot name="site" /></div>
      <span v-if="dataRoot" class="status-data-root" :title="dataRoot">{{ t('shell.data_root', '数据根') }} · {{ dataRoot }}</span>
    </div>
    <div class="status-runtime">
      <GlobalTaskCenter v-if="!props.v2Product" status-bar />
      <button class="status-database" type="button"
        :disabled="props.v2Product || !backendOnline || databaseLoading" @click="checkDatabaseStatus">
        {{ props.v2Product ? 'V2 数据目录 · 已绑定' : `${t('shell.database', '数据库')} · ${databaseLoading ? databaseStatusLabel('checking') : databaseStatusLabel(databaseSummary)}` }}
      </button>
      <slot name="version" />
      <slot />
      <el-popover placement="top-end" :width="300" trigger="click">
        <template #reference>
          <button type="button" class="status-health" :class="{ connected: backendOnline }">
            {{ backendOnline ? t('shell.backend_online', '服务已连接') : t('shell.backend_offline', '服务未连接') }}
          </button>
        </template>
    <div class="runtime">
      <span>{{ t('shell.collection_status', '无人值守采集') }} · {{ backendOnline && unattendedStatus ? unattendedStatus : t('shell.status_unknown', '未确认') }}</span>
      <button v-if="isFeatureEnabled('module.logs')" type="button" @click="workspace.openOrActivateRoute('/logs?tab=logs')">{{ t('shell.runtime_logs', '运行日志') }}</button>
    </div>
      </el-popover>
    </div>
  </footer>
</template>

<style scoped>
.global-status { display: grid; flex: none; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 12px; min-height: 36px; padding: 2px 10px; border-top: 1px solid var(--nc-border-light); background: var(--nc-bg-header); color: var(--nc-text-secondary); font-size: var(--nc-font-size-xs); }
.status-location, .status-runtime { display: flex; align-items: center; gap: 8px; min-width: 0; white-space: nowrap; }
.status-location { justify-content: flex-start; }
.status-site { flex: 0 1 auto; min-width: 0; }
.status-site :deep(.current-site-indicator) { height: 28px; }
.status-data-root { min-width: 0; border-inline-start: 1px solid var(--nc-border-light); padding-inline-start: 8px; overflow: hidden; text-overflow: ellipsis; }
.status-runtime { justify-content: flex-end; }
.status-runtime :deep(.task-status-counts) { flex-wrap: nowrap; }
.status-health { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.status-health::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
@media (max-width: 1200px) {
  .status-runtime :deep(.desktop-runtime-tag) { display: none; }
}
@media (max-width: 950px) {
  .status-runtime :deep(.task-status-counts) { display: none; }
}
.runtime { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.connected { color: var(--nc-success); }
button { color: var(--nc-text-active); font: inherit; border: 0; background: transparent; cursor: pointer; }
</style>
