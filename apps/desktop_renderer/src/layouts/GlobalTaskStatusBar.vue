<script setup lang="ts">
import { ref, watch } from 'vue'
import { getDatabaseUpgradeSnapshot } from '../api/databaseUpgrades'
import { activeSiteContext } from '../stores/siteContext'
import GlobalTaskCenter from '../task-center/components/GlobalTaskCenter.vue'
import { isFeatureEnabled } from '../features'
import { t } from '../i18n/runtime'
import { useWorkspaceStore } from '../stores/workspace'

const props = defineProps<{ backendOnline: boolean; dataRoot: string; unattendedStatus: string }>()
const workspace = useWorkspaceStore()
const databaseSummary = ref('')
const databaseLoading = ref(false)
let databaseGeneration = 0

watch(() => [activeSiteContext.value?.siteId, props.backendOnline], () => {
  databaseGeneration++
  databaseLoading.value = false
  databaseSummary.value = ''
})

async function checkDatabaseStatus(): Promise<void> {
  if (!props.backendOnline || databaseLoading.value) return
  const generation = ++databaseGeneration
  databaseLoading.value = true
  try {
    const { databases } = await getDatabaseUpgradeSnapshot()
    if (generation !== databaseGeneration) return
    const healthy = databases.filter(database => database.health_status === 'healthy').length
    databaseSummary.value = healthy + '/' + databases.length + ' ' + t('shell.database_healthy', '正常')
  } catch {
    if (generation === databaseGeneration) databaseSummary.value = t('shell.database_unavailable', '查询失败')
  } finally {
    if (generation === databaseGeneration) databaseLoading.value = false
  }
}
</script>

<template>
  <footer class="global-status">
    <GlobalTaskCenter status-bar />
    <div class="runtime">
      <slot />
      <span :class="{ connected: backendOnline }">{{ backendOnline ? t('shell.backend_online', '服务已连接') : t('shell.backend_offline', '服务未连接') }}</span>
      <span>{{ t('shell.collection_status', '无人值守采集') }} · {{ backendOnline && unattendedStatus ? unattendedStatus : t('shell.status_unknown', '未确认') }}</span>
      <button v-if="isFeatureEnabled('module.database_upgrade')" type="button" :title="dataRoot" :disabled="!backendOnline || databaseLoading" @click="checkDatabaseStatus">
        {{ t('shell.database', '数据库') }} · {{ databaseLoading ? '…' : databaseSummary || t('shell.database_check', '查看状态') }}
      </button>
      <span v-else>{{ t('shell.database', '数据库') }} · {{ t('shell.status_unknown', '未确认') }}</span>
      <button v-if="isFeatureEnabled('module.logs')" type="button" @click="workspace.openOrActivateRoute('/logs?tab=logs')">{{ t('shell.runtime_logs', '运行日志') }}</button>
    </div>
  </footer>
</template>

<style scoped>
.global-status { display: flex; flex: none; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 2px 8px; min-height: 34px; padding: 2px 10px; border-top: 1px solid var(--nc-border-light); background: var(--nc-bg-header); color: var(--nc-text-secondary); font-size: var(--nc-font-size-xs); }
.runtime { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.connected { color: var(--nc-success); }
button { color: var(--nc-text-active); font: inherit; border: 0; background: transparent; cursor: pointer; }
</style>
