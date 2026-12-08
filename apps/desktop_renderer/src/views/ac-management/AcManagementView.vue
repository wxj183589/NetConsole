<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { MoreFilled, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'

import {
  confirmAcActionPlan,
  createAcActionPlan,
  executeAcActionPlan,
  getAcActionAudit,
  getAcActionPlan,
  startAcFitApResourceExport,
} from '../../api/acWebParity'
import { isFeatureEnabled } from '../../features'
import { getPlatformAdapter, getRuntimeConfig } from '../../platform/runtime'
import { useAcManagementStore } from '../../stores/acManagement'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { useConfirm } from '../../components/feedback/useConfirm'
import { useTaskStore } from '../../stores/tasks'
import { t } from '../../i18n/runtime'
import NcDataTable from '../../components/table/NcDataTable.vue'
import ConfigDiffViewer from '../../components/config-diff/ConfigDiffViewer.vue'
import type { NcColumnValueType, NcTableColumn } from '../../components/table/NcTableColumn'
import AcOmniPeekExportDialog from './AcOmniPeekExportDialog.vue'
import type { AcConfigSnapshot } from '../../types/acManagement'
import type {
  AcActionAudit,
  AcActionPlan,
} from '../../types/acWebParity'
import { acConfigDiffModel } from './configDiffAdapter'

const store = useAcManagementStore()
const AcControllersView = defineAsyncComponent(() => import('./AcControllersView.vue'))
const controllerDirectoryVisible = ref(false)
const controllerSearch = ref('')
const visibleControllers = computed(() => {
  const query = controllerSearch.value.trim().toLowerCase()
  return (store.summary?.acs ?? []).filter(ac =>
    `${ac.name} ${ac.management_ip}`.toLowerCase().includes(query),
  )
})
const taskStore = useTaskStore()
const route = useRoute()
const router = useRouter()
const { confirm } = useConfirm()
const userSelectedExport = useUserSelectedExport()
const exportingResources = ref(false)
const acDetailsExpanded = ref(false)
const acStatsExpanded = ref(false)
const configVisible = ref(false)
const configSearch = ref('')
const currentMatch = ref(-1)
const desktopHost = computed(() => getRuntimeConfig().hostType === 'electron')
const pollingConsumer = 'ac-management-view'
const actionPlanStorageKey = 'netconsole.ac-management.action-plan'
const actionPlan = ref<AcActionPlan | null>(null)
const actionAudit = ref<AcActionAudit | null>(null)
const actionDialogVisible = ref(false)
const actionLoading = reactive<Record<'persist_auto_ap' | 'enable_ap_remote_login', boolean>>({ persist_auto_ap: false, enable_ap_remote_login: false })
const omniPeekVisible = ref(false)
function acColumn<Row extends object>(
  key: string,
  label: string,
  valueType: NcColumnValueType = 'text',
  options: Partial<NcTableColumn<Row>> = {},
): NcTableColumn<Row> {
  return { key, label, valueType, ...options }
}

const snapshotColumns: NcTableColumn<AcConfigSnapshot>[] = [
  acColumn('timestamp', '采集时间', 'datetime', { displayValue: (row) => formatTime(row.timestamp) }),
  acColumn('ac_name', 'AC 名称', 'name'),
  acColumn('type', '配置类型'),
  acColumn('status', '状态', 'status', { cellKind: 'tag' }),
  acColumn('size_bytes', '文件大小', 'number', { displayValue: (row) => formatBytes(row.size_bytes) }),
  acColumn('path_id', '路径标识'),
  acColumn('error_summary', '错误摘要', 'error', { align: 'left', alignmentReason: 'long-text' }),
  acColumn('actions', '只读操作', 'actions', { cellKind: 'actions', actionLabels: ['查看', '对比'] }),
]
const configLines = computed(() => (store.configContent?.content || '').split('\n'))
const sharedConfigDiff = computed(() => store.configDiff ? acConfigDiffModel(store.configDiff) : null)
const taskActive = computed(() => !!store.refreshTask && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(store.refreshTask.status))
const actionTaskActive = computed(() => !!store.actionTask && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(store.actionTask.status))
const acActionConflict = computed(() => actionTaskActive.value && store.actionTask?.target_id === store.filters.ac_id)
const currentActionLoading = computed(() => {
  const actionId = actionPlan.value?.action_id
  return actionId === 'persist_auto_ap' || actionId === 'enable_ap_remote_login' ? actionLoading[actionId] : false
})
const matchingLines = computed(() => {
  const needle = configSearch.value.trim().toLowerCase()
  if (!needle) return []
  return configLines.value.flatMap((line, index) => (line.toLowerCase().includes(needle) ? [index] : []))
})

function selectController(acId: string): void {
  if (acId === store.filters.ac_id) return
  void router.replace({ query: { ...route.query, ac_id: acId, ap: undefined, ap_group: undefined, ap_group_model: undefined } })
}

watch(() => route.query.ac_id, (acId) => {
  if (typeof acId === 'string' && acId && acId !== store.filters.ac_id) store.setAcId(acId)
}, { immediate: true })

onMounted(() => {
  document.addEventListener('visibilitychange', handleVisibility)
  store.startPolling()
  taskStore.acquirePolling(pollingConsumer)
  void recoverActionPlan()
})

onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', handleVisibility)
  store.stopPolling()
  taskStore.releasePolling(pollingConsumer)
})

function handleVisibility(): void {
  if (document.hidden) {
    store.stopPolling()
    taskStore.releasePolling(pollingConsumer)
  } else {
    store.startPolling()
    taskStore.acquirePolling(pollingConsumer)
  }
}

async function openAcWeb(): Promise<void> {
  const url = store.activeAc?.web_url || ''
  if (!url || !desktopHost.value) return
  const result = await getPlatformAdapter().openExternalUrl(url)
  if (!result.success) ElMessage.error(result.error || '无法打开 AC Web 管理地址')
}


async function collectApDetails(): Promise<void> {
  const count = store.activeAc?.ap_total || 0
  if (await confirm({ type: 'WARNING', title: '获取全部 AP 详细信息', message: `当前 AC 约有 ${count} 台 AP，详细回显较大且可能耗时较长，确认继续？`, confirmText: '开始获取' })) {
    await store.startFitApVerbose('all', [])
  }
}

async function openConfig(snapshot: AcConfigSnapshot): Promise<void> {
  configVisible.value = true
  configSearch.value = ''
  currentMatch.value = -1
  await store.loadConfig(snapshot.id)
}

async function openDiff(snapshot: AcConfigSnapshot): Promise<void> {
  if (snapshot.status !== 'AVAILABLE' || snapshot.size_bytes <= 0) {
    ElMessage.warning(snapshot.status === 'MISSING' ? '配置快照文件缺失，无法对比' : '配置快照不可读取或内容为空，无法对比')
    return
  }
  configVisible.value = true
  configSearch.value = ''
  currentMatch.value = -1
  await store.loadDiff(snapshot.id)
}

async function nextConfigMatch(): Promise<void> {
  if (!matchingLines.value.length) return
  currentMatch.value = (currentMatch.value + 1) % matchingLines.value.length
  await nextTick()
  document.querySelector(`[data-config-line="${matchingLines.value[currentMatch.value]}"]`)?.scrollIntoView({ block: 'center' })
}

function utilization(value?: string): number | undefined {
  const text = value?.trim()
  if (!text || !/^\d+(\.\d+)?\s*%?$/.test(text)) return undefined
  const percent = Number.parseFloat(text)
  return percent <= 100 ? percent : undefined
}

function display(value: unknown): string {
  return value === null || value === undefined || value === '' ? '--' : String(value)
}

function safeExportPart(value: string): string {
  // Windows filenames cannot contain ASCII control characters.
  // eslint-disable-next-line no-control-regex
  return value.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').trim() || 'AC'
}

function exportTimestamp(now = new Date()): string {
  const part = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}${part(now.getMonth() + 1)}${part(now.getDate())}_${part(now.getHours())}${part(now.getMinutes())}${part(now.getSeconds())}`
}

async function exportAcResources(): Promise<void> {
  const acId = store.filters.ac_id
  if (!acId || exportingResources.value) return
  exportingResources.value = true
  try {
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'ac.fit_ap_resources',
      suggestedName: `${safeExportPart(store.activeAc?.name || 'AC')}-FIT-AP资源-${exportTimestamp()}.xlsx`,
      context: { acId, scope: 'all', selectedCount: 0 },
      submit: () => startAcFitApResourceExport(acId, 'all', [], {}),
    })
    if (result.status !== 'cancelled') await taskStore.refresh()
  } catch (cause) {
    ElMessage.error(safeError(cause, t('ac.fit_ap_resource.failed', 'FIT-AP 资源导出失败')))
  } finally {
    exportingResources.value = false
  }
}

async function recoverActionPlan(): Promise<void> {
  const planId = window.localStorage?.getItem(actionPlanStorageKey) || ''
  if (!planId || !isFeatureEnabled('capability.ac.dangerous_actions')) return
  try {
    actionPlan.value = await getAcActionPlan(planId)
    actionAudit.value = await getAcActionAudit(planId)
    if (actionPlan.value.task_id) await store.trackActionTask(actionPlan.value.task_id)
  } catch {
    window.localStorage?.removeItem(actionPlanStorageKey)
  }
}

async function prepareAcAction(actionId: 'persist_auto_ap' | 'enable_ap_remote_login'): Promise<void> {
  if (!store.filters.ac_id || acActionConflict.value) return
  actionLoading[actionId] = true
  try {
    actionPlan.value = await createAcActionPlan(store.filters.ac_id, actionId)
    actionAudit.value = null
    window.localStorage?.setItem(actionPlanStorageKey, actionPlan.value.plan_id)
    actionDialogVisible.value = true
  } catch (cause) {
    ElMessage.error(safeError(cause, t('ac.action.plan_failed', 'AC 动作计划创建失败')))
  } finally {
    actionLoading[actionId] = false
  }
}

async function confirmAndExecuteAcAction(): Promise<void> {
  const plan = actionPlan.value
  if (!plan) return
  actionLoading[plan.action_id as 'persist_auto_ap' | 'enable_ap_remote_login'] = true
  try {
    const confirmed = await confirmAcActionPlan(plan)
    actionPlan.value = await executeAcActionPlan(confirmed.plan_id)
    actionAudit.value = await getAcActionAudit(confirmed.plan_id)
    if (actionPlan.value.task_id) {
      await store.trackActionTask(actionPlan.value.task_id)
      await taskStore.refresh()
    }
    actionDialogVisible.value = false
    ElMessage.success(t('ac.action.task_submitted', 'AC 配置动作任务已提交'))
  } catch (cause) {
    ElMessage.error(safeError(cause, t('ac.action.execute_failed', 'AC 配置动作执行失败')))
  } finally {
    actionLoading[plan.action_id as 'persist_auto_ap' | 'enable_ap_remote_login'] = false
  }
}

function safeError(cause: unknown, fallback: string): string {
  const message = cause instanceof Error ? cause.message : fallback
  return message
    .replace(/(password|token)\s*[:=]\s*[^,;\s]+/gi, '$1=***')
    .replace(/[A-Za-z]:\\[^\r\n]+/g, '<本机路径>')
}

function unauthenticatedCountLabel(ac: { unauthenticated_aps: number; unauthenticated_status?: string } | undefined): string | number {
  if (!ac) return '—'
  return ac.unauthenticated_status === 'UNKNOWN' ? '未知' : ac.unauthenticated_aps
}

function unauthenticatedCountTitle(ac: { unauthenticated_status?: string } | undefined): string {
  const status = ac?.unauthenticated_status
  if (status === 'UNKNOWN') {
    return '来源：display wlan ap unauthenticated；本次采集失败，当前未认证状态未知。'
  }
  return '来源：display wlan ap unauthenticated；命令成功且没有记录时为 0。'
}

function formatTime(value: string): string {
  if (!value) return '--'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

function formatBytes(value: number): string {
  if (!value) return '0 B'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`
  return `${(value / 1024 / 1024).toFixed(1)} MiB`
}

</script>

<template>
  <section class="ac-management">
    <aside class="ac-resource-navigation" :aria-label="t('ac.controllers', '控制器')">
      <el-input v-model="controllerSearch" clearable :placeholder="t('ac.controller.search', '搜索控制器')" />
      <details open>
        <summary>{{ t('ac.controllers', '控制器') }} · {{ visibleControllers.length }}</summary>
        <button
          v-for="ac in visibleControllers"
          :key="ac.id"
          type="button"
          class="ac-controller-entry"
          :aria-pressed="store.filters.ac_id === ac.id"
          :title="`${ac.name} · ${ac.management_ip}`"
          @click="selectController(ac.id)"
        >{{ ac.name }}</button>
      </details>
    </aside>
    <div class="ac-work-area">
    <div class="page-toolbar page-toolbar--compact">
      <div>
        <h2>{{ store.activeAc?.name || 'AC 管理' }}</h2>
        <p>{{ store.summary?.site_id || '--' }} · 数据源：{{ store.activeAc?.data_source || 'SQLite 已采集数据' }} · 更新于 {{ formatTime(store.summary?.updated_at || '') }}</p>
      </div>
      <div class="toolbar-actions">
        <el-button :icon="Refresh" :loading="store.loading" @click="store.manualRefresh">刷新已有数据</el-button>
        <el-button type="primary" :icon="Refresh" :loading="store.refreshStarting" :disabled="!store.filters.ac_id || taskActive" @click="store.startFitApRefresh">更新 FIT-AP 资源</el-button>
        <el-dropdown trigger="click">
          <el-button :icon="MoreFilled">更多操作</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="controllerDirectoryVisible = true">{{ t('ac.controller.directory', '控制器与部署关系') }}</el-dropdown-item>
              <el-dropdown-item v-if="isFeatureEnabled('capability.ac.open_management')" :disabled="!desktopHost || !store.activeAc?.web_url" @click="openAcWeb">打开 AC Web</el-dropdown-item>
              <el-dropdown-item :disabled="!store.filters.ac_id || taskActive" @click="store.startAcInfoRefresh">更新 AC 信息</el-dropdown-item>
              <el-dropdown-item :disabled="!store.filters.ac_id || taskActive" @click="collectApDetails">获取全部 AP 详细信息</el-dropdown-item>
              <el-dropdown-item :disabled="!store.filters.ac_id || taskActive" @click="store.startOpticalRefresh">更新光衰</el-dropdown-item>
              <el-dropdown-item v-if="isFeatureEnabled('capability.ac.fit_ap.resource_export')" :disabled="!store.filters.ac_id || exportingResources" @click="exportAcResources">导出当前 AC 全部 AP</el-dropdown-item>
              <el-dropdown-item v-if="isFeatureEnabled('ac.omnipeek_name_table_export')" :disabled="!store.filters.ac_id" @click="omniPeekVisible = true">{{ t('ac.omnipeek.export', '导出 OmniPeek 名称表') }}</el-dropdown-item>
              <el-dropdown-item v-if="isFeatureEnabled('capability.ac.dangerous_actions')" :disabled="!store.filters.ac_id || acActionConflict" @click="prepareAcAction('persist_auto_ap')">{{ t('ac.action.persist_auto_ap', '一键固化新上线 AP') }}</el-dropdown-item>
              <el-dropdown-item v-if="isFeatureEnabled('capability.ac.dangerous_actions')" :disabled="!store.filters.ac_id || acActionConflict" @click="prepareAcAction('enable_ap_remote_login')">{{ t('ac.action.enable_remote_login', '一键开启 AP 远程登入') }}</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <details v-if="store.error" class="page-error"><summary>无线数据加载失败</summary><pre>{{ store.error }}</pre></details>
    <el-empty v-if="store.summary?.message && !store.summary.acs.length" :description="store.summary.message" />

    <div v-else-if="store.activeAc" class="ac-info-strip">
      <div class="ac-info-summary"><span>管理地址 {{ display(store.activeAc.management_ip) }}:{{ display(store.activeAc.https_port) }}</span><el-button link type="primary" :aria-expanded="acDetailsExpanded" @click="acDetailsExpanded = !acDetailsExpanded">{{ acDetailsExpanded ? '收起 AC 详情' : '展开 AC 详情' }}</el-button></div>
      <el-descriptions v-if="acDetailsExpanded" :column="4" border class="ac-info-details">
        <el-descriptions-item label="AC 型号">{{ display(store.activeAc.model) }}</el-descriptions-item>
        <el-descriptions-item label="软件版本">{{ display(store.activeAc.software_version) }}</el-descriptions-item>
        <el-descriptions-item label="CPU 使用率">
          <div class="ac-utilization"><meter v-if="utilization(store.activeAc.cpu_usage) !== undefined" :value="utilization(store.activeAc.cpu_usage)" max="100" aria-label="CPU 使用率" /><span>{{ display(store.activeAc.cpu_usage) }}</span></div>
        </el-descriptions-item>
        <el-descriptions-item label="内存使用率">
          <div class="ac-utilization"><meter v-if="utilization(store.activeAc.memory_usage) !== undefined" :value="utilization(store.activeAc.memory_usage)" max="100" aria-label="内存使用率" /><span>{{ display(store.activeAc.memory_usage) }}</span></div>
        </el-descriptions-item>
        <el-descriptions-item label="管理地址">{{ display(store.activeAc.management_ip) }}</el-descriptions-item>
        <el-descriptions-item label="HTTPS 端口">{{ display(store.activeAc.https_port) }}</el-descriptions-item>
      </el-descriptions>
    </div>

    <div v-if="store.activeAc" class="summary-grid summary-grid--compact">
      <article><span>AP 总数</span><strong>{{ store.activeAc?.ap_total || 0 }}</strong></article>
      <article class="success"><span>在线</span><strong>{{ store.activeAc?.online_aps || 0 }}</strong></article>
      <article class="danger"><span>离线</span><strong>{{ store.activeAc?.offline_aps || 0 }}</strong></article>
      <article class="warning" :title="unauthenticatedCountTitle(store.activeAc)"><span>未认证</span><strong>{{ unauthenticatedCountLabel(store.activeAc) }}</strong></article>
      <article><span>Radio</span><strong>{{ store.activeAc?.radio_total || 0 }}</strong></article>
      <article class="danger"><span>光衰异常</span><strong>{{ store.activeAc?.optical_anomalies || 0 }}</strong></article>
      <el-button class="stats-expand-button" link type="primary" @click="acStatsExpanded = !acStatsExpanded">{{ acStatsExpanded ? '收起统计详情' : '统计详情' }}</el-button>
    </div>
    <div v-if="store.activeAc && acStatsExpanded" class="stats-detail">在线 AP {{ store.activeAc.online_aps || 0 }} / 离线 AP {{ store.activeAc.offline_aps || 0 }} · 未认证 AP {{ unauthenticatedCountLabel(store.activeAc) }} · 关联光衰异常 {{ store.activeAc.optical_anomalies || 0 }}</div>

    <div class="content-card">
          <div class="config-toolbar">
            <div><h3>配置快照</h3><p>只读取当前局点受控目录；配置正文和差异按选择加载，不轮询大文本。</p></div>
            <div class="toolbar-actions">
              <el-select :model-value="store.snapshotType" clearable placeholder="配置类型" style="width: 145px" @change="store.setSnapshotType">
                <el-option label="运行配置" value="running" /><el-option label="保存配置" value="saved" /><el-option label="差异" value="diff" />
              </el-select>
              <el-button :icon="Refresh" @click="store.refreshSnapshots">刷新历史</el-button>
            </div>
          </div>
          <NcDataTable table-id="ac-config-snapshots" route-key="/ac-management" :data="store.snapshots" :columns="snapshotColumns" empty-text="暂无 AC 配置快照" height="calc(100vh - 405px)">
            <template #cell-status="{ row }"><el-tag :type="row.status === 'AVAILABLE' ? 'success' : row.status === 'FAILED' ? 'danger' : 'info'">{{ row.status }}</el-tag></template>
            <template #cell-actions="{ row }"><el-button link type="primary" :disabled="row.status !== 'AVAILABLE'" @click="openConfig(row)">查看</el-button><el-button link type="primary" :disabled="row.status !== 'AVAILABLE' || row.size_bytes <= 0" @click="openDiff(row)">对比</el-button></template>
          </NcDataTable>
          <div class="pagination-row">
            <span>共 {{ store.snapshotTotal }} 条</span>
            <el-pagination :current-page="store.snapshotPage" :page-size="store.snapshotPageSize" layout="prev, pager, next" :total="store.snapshotTotal" @current-change="store.setSnapshotPage" />
          </div>
    </div>

    <el-dialog v-model="actionDialogVisible" :title="t('ac.action.confirm_title', '确认 AC 配置动作')" width="min(680px, 94vw)" :close-on-click-modal="false">
      <template v-if="actionPlan && store.activeAc">
        <el-alert type="error" :title="t('ac.action.real_device_warning', '该操作将修改真实 AC 配置')" show-icon :closable="false" />
        <el-descriptions :column="1" border class="action-summary">
          <el-descriptions-item :label="t('ac.action.target', '当前 AC')">{{ store.activeAc.name }}（{{ store.activeAc.management_ip || '--' }}）</el-descriptions-item>
          <el-descriptions-item :label="t('ac.action.name', '动作名称')">{{ actionPlan.action_label }}</el-descriptions-item>
        </el-descriptions>
        <pre class="command-preview">{{ actionPlan.command_summary.join('\n') }}</pre>
      </template>
      <template #footer>
        <el-button @click="actionDialogVisible = false">{{ t('common.cancel', '取消') }}</el-button>
        <el-button type="danger" :loading="currentActionLoading" @click="confirmAndExecuteAcAction">{{ t('ac.action.confirm_execute', '确认并执行真实配置') }}</el-button>
      </template>
    </el-dialog>

    <AcOmniPeekExportDialog
      v-if="store.filters.ac_id"
      v-model="omniPeekVisible"
      :ac-id="store.filters.ac_id"
      :ap-ids="[]"
      @task-submitted="taskStore.refresh"
    />

    <el-drawer v-model="configVisible" title="AC 配置只读查看" size="min(1100px, 96vw)">
      <div v-loading="store.configLoading" class="config-viewer">
        <template v-if="store.configContent">
          <div class="config-searchbar">
            <el-input v-model="configSearch" clearable placeholder="搜索配置文本" />
            <el-button @click="nextConfigMatch">下一个匹配（{{ matchingLines.length }}）</el-button>
            <span>{{ store.configContent.snapshot.path_id }} · {{ store.configContent.total_chars }} 字符</span>
          </div>
          <div class="code-panel">
            <div
              v-for="(line, index) in configLines"
              :key="index"
              :data-config-line="index"
              :class="['config-line', { matched: matchingLines.includes(index), current: matchingLines[currentMatch] === index }]"
            ><span>{{ index + 1 }}</span><code>{{ line || ' ' }}</code></div>
          </div>
          <el-button v-if="store.configContent.next_offset" class="load-more" @click="store.loadMoreConfig">加载下一块</el-button>
        </template>
        <ConfigDiffViewer v-else-if="sharedConfigDiff" :model="sharedConfigDiff" />
      </div>
    </el-drawer>
    </div>
    <el-dialog v-model="controllerDirectoryVisible" :title="t('ac.controller.directory', '控制器与部署关系')" width="min(1040px, 94vw)" destroy-on-close>
      <AcControllersView v-if="controllerDirectoryVisible" />
    </el-dialog>
  </section>
</template>

<style scoped>
.ac-management { width: 100%; max-width: none; margin: 0; }
.ac-management { display: grid; grid-template-columns: clamp(168px, 15vw, 240px) minmax(0, 1fr); gap: 12px; }
.ac-work-area { position: relative; min-width: 0; }
.ac-resource-navigation { min-width: 0; padding: 10px; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 8px; }
.ac-resource-navigation details { margin-top: 10px; }
.ac-resource-navigation summary { cursor: pointer; padding: 6px; }
.ac-controller-entry { display: block; width: 100%; text-align: start; padding: 8px 10px; border: 0; border-radius: 6px; background: transparent; color: inherit; cursor: pointer; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.ac-controller-entry:hover, .ac-controller-entry[aria-pressed="true"] { color: var(--nc-primary); background: var(--nc-bg-page); }
@media (max-width: 800px) {
  .ac-management { grid-template-columns: minmax(0, 1fr); }
}
.ac-utilization { display: flex; align-items: center; gap: 8px; font-variant-numeric: tabular-nums; }
.ac-utilization meter { width: 90px; }
.ac-utilization meter::-webkit-meter-optimum-value { background: var(--nc-info); }
.page-error { margin-bottom: 16px; }
.page-toolbar, .config-toolbar, .config-searchbar, .pagination-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.page-toolbar { margin-bottom: 16px; }
.page-toolbar--compact { margin-bottom: 10px; }
.page-toolbar h2, .config-toolbar h3 { margin: 0; }
.page-toolbar p, .config-toolbar p { margin: 5px 0 0; color: var(--nc-text-secondary); font-size: 12px; }
.toolbar-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 10px; min-width: 0; }
.ac-info-strip { margin-bottom: 10px; padding: 8px 12px; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 8px; }
.ac-info-summary { display: flex; align-items: center; gap: 16px; min-width: 0; color: var(--nc-text-secondary); font-size: 12px; }
.ac-info-summary span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ac-info-summary .el-button { margin-left: auto; flex: 0 0 auto; }
.ac-info-details { margin-top: 8px; }
.summary-grid { display: grid; grid-template-columns: repeat(6, minmax(125px, 1fr)); gap: 12px; margin-bottom: 16px; }
.summary-grid article { padding: 15px 17px; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-top: 3px solid var(--nc-border-strong); border-radius: 10px; }
.summary-grid article.success { border-top-color: var(--nc-success); }
.summary-grid article.warning { border-top-color: var(--nc-warning); }
.summary-grid article.danger { border-top-color: var(--nc-danger); }
.summary-grid span { display: block; color: var(--nc-text-secondary); font-size: 12px; }
.summary-grid strong { display: block; margin-top: 6px; color: var(--nc-text-primary); font-size: 24px; }
.summary-grid--compact { display: flex; align-items: stretch; gap: 8px; margin-bottom: 10px; overflow-x: auto; }
.summary-grid--compact article { display: flex; min-width: 118px; flex: 1 0 118px; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 10px; border-top-width: 2px; border-radius: 7px; }
.summary-grid--compact article span { white-space: nowrap; }
.summary-grid--compact article strong { margin-top: 0; font-size: 17px; }
.stats-expand-button { align-self: center; flex: 0 0 auto; white-space: nowrap; }
.stats-detail { margin: -4px 0 10px; padding: 6px 10px; color: var(--nc-text-secondary); background: var(--nc-bg-page); border-left: 3px solid var(--nc-primary); font-size: 12px; }
.content-card { overflow: hidden; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 10px; }
.pagination-row { padding: 12px 16px; color: var(--nc-text-secondary); font-size: 12px; }
.config-toolbar { padding: 15px 18px; border-bottom: 1px solid var(--nc-divider); }
.config-viewer { min-height: 360px; }
.config-searchbar { position: sticky; top: 0; z-index: 2; padding: 10px 0; background: var(--nc-bg-panel); }
.config-searchbar .el-input { max-width: 360px; }
.config-searchbar span { color: var(--nc-text-secondary); font-size: 12px; }
.code-panel { max-height: calc(100vh - 190px); overflow: auto; background: var(--nc-bg-code); border-radius: 8px; color: var(--nc-text-code); font: 12px/1.55 Consolas, "Microsoft YaHei", monospace; }
.config-line { display: grid; grid-template-columns: 58px minmax(max-content, 1fr); min-width: max-content; border-bottom: 1px solid var(--nc-border-code); }
.config-line > span { padding: 2px 10px; color: var(--nc-text-code-muted); text-align: right; border-right: 1px solid var(--nc-border-code); user-select: none; }
.config-line code { padding: 2px 12px; white-space: pre; }
.config-line.matched { background: var(--nc-bg-code-match); }
.config-line.current { background: var(--nc-bg-code-current); }
.load-more { display: block; margin: 12px auto 0; }
.action-summary { margin-top: 14px; }
.command-preview { max-height: 260px; overflow: auto; padding: 14px; background: var(--nc-bg-code); border-radius: 8px; color: var(--nc-text-code); font: 13px/1.6 Consolas, "Microsoft YaHei", monospace; }
@media (max-width: 1400px) {
  .summary-grid { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 900px) {
  .page-toolbar, .config-toolbar { align-items: flex-start; flex-direction: column; }
  .summary-grid { grid-template-columns: repeat(2, 1fr); }
  .toolbar-actions { justify-content: flex-start; }
}
</style>
