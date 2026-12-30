<script setup lang="ts">
import { activeSiteContext } from '../../stores/siteContext'
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'

import { getDeviceTaskResult, retryDeviceTask, startDeviceTaskResultExport, type DeviceExecution, type DeviceTaskResult } from '../../api/deviceOperations'
import { t } from '../../i18n/runtime'
import { isFeatureEnabled } from '../../features'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { canRetryDeviceTaskResult } from './deviceTaskRetry'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ taskId: string }>()
const emit = defineEmits<{ submitted: [id: string] }>()
const labels = { success: '成功', failed: '失败', partial: '部分成功', skipped: '已跳过' }
const commandLabels: Record<string, string> = { success: '成功', failed: '设备拒绝查询', unavailable: '未取得回显' }
const items = ref<DeviceExecution[]>([])
const search = ref('')
const groupFilter = ref('')
const unassociated = '__unassociated__'
const ungrouped = '__ungrouped__'
function groupKey(item: DeviceExecution): string {
  if (!item.current_device_group) return unassociated
  return item.current_device_group.id === null ? ungrouped : String(item.current_device_group.id)
}
function groupLabel(item: DeviceExecution): string {
  if (!item.current_device_group) return t('device_groups.unassociated', '未关联设备')
  return item.current_device_group.name || t('device_groups.ungrouped', '未分组')
}
const groupOptions = computed(() => new Map(items.value.map(item => [groupKey(item), groupLabel(item)])))
const filteredItems = computed(() => {
  const term = search.value.trim().toLocaleLowerCase()
  return items.value.filter(item =>
    (!groupFilter.value || groupKey(item) === groupFilter.value)
    && (!term || [item.device_name, item.management_address].some(value => value?.toLocaleLowerCase().includes(term))),
  )
})
const lifecycle = ref<DeviceTaskResult['lifecycle']>()
const phaseLabels = { CREATED: '已创建', QUEUED: '排队中', RUNNING: '执行中', RETRYING: '重试中', CANCELLED: '已取消', FAILED: '执行失败', SUCCEEDED: '执行成功', PARTIAL_SUCCESS: '部分成功' }
const generatedConfig = ref(false)
const error = ref('')
const busy = ref(false)
const exporting = ref(false)
const userSelectedExport = useUserSelectedExport()
const hasRetry = computed(() => canRetryDeviceTaskResult(lifecycle.value, generatedConfig.value, items.value))
const canSaveGeneratedConfig = computed(() => generatedConfig.value && lifecycle.value === 'SUCCEEDED')
function resultSummary(item: DeviceExecution): string {
  if (item.status === 'success') return '执行完成'
  if (item.status === 'partial') return '部分操作未取得结果'
  if (item.status === 'skipped') return '设备未执行此任务'
  const message = String(item.message || '')
  if (/认证失败|authentication/i.test(message)) return '认证失败，请检查设备凭据'
  if (/超时|timeout/i.test(message)) return '设备响应超时'
  if (/断开|connection reset/i.test(message)) return '设备连接中断'
  if (/连接失败|connection refused/i.test(message)) return '设备连接失败，请检查管理地址和网络'
  return '执行失败，请查看错误详情'
}
let loadGeneration = 0
let resultSite = ''

async function load(): Promise<void> {
  const generation = ++loadGeneration
  const site = activeSiteContext.value?.siteId || ''
  resultSite = site
  items.value = []
  lifecycle.value = undefined
  busy.value = true
  error.value = ''
  try {
    if (!site) return
    const result = await getDeviceTaskResult(props.taskId, site)
    if (generation === loadGeneration && site === activeSiteContext.value?.siteId) {
      items.value = result.items ?? []
      lifecycle.value = result.lifecycle
      generatedConfig.value = result.kind === 'config_generate'
    }
  } catch (cause) {
    if (generation === loadGeneration) error.value = cause instanceof Error ? cause.message : '读取执行结果失败'
  } finally {
    if (generation === loadGeneration) busy.value = false
  }
}

async function retry(deviceUuid?: string): Promise<void> {
  if (busy.value || !hasRetry.value || !resultSite || resultSite !== activeSiteContext.value?.siteId) return
  const generation = loadGeneration
  busy.value = true
  error.value = ''
  try {
    const result = await retryDeviceTask(props.taskId, resultSite, deviceUuid)
    if (generation !== loadGeneration || resultSite !== activeSiteContext.value?.siteId) return
    open.value = false
    emit('submitted', result.task_id)
  } catch (cause) {
    if (generation === loadGeneration) error.value = cause instanceof Error ? cause.message : '任务重试失败'
  } finally {
    if (generation === loadGeneration) busy.value = false
  }
}

const resultExportActions = {
  xlsx: 'devices.task_results',
  csv: 'devices.task_results_csv',
  json: 'devices.task_results_json',
  txt: 'devices.generated_config',
} as const

async function exportResults(format: keyof typeof resultExportActions): Promise<void> {
  if (exporting.value || busy.value || !resultSite || resultSite !== activeSiteContext.value?.siteId) return
  if (format === 'txt' && !canSaveGeneratedConfig.value) return
  const taskId = props.taskId
  const site = resultSite
  exporting.value = true
  error.value = ''
  try {
    await userSelectedExport.submitExportAfterDestinationSelected({
      action: resultExportActions[format],
      suggestedName: format === 'txt' ? '待审阅配置.txt' : `设备任务结果.${format}`,
      submit: () => startDeviceTaskResultExport(taskId, format, site), taskId: (task) => task.task_id,
    })
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '结果导出失败'
  } finally {
    exporting.value = false
  }
}

watch(() => activeSiteContext.value?.siteId, (site) => {
  if (open.value && site !== resultSite) open.value = false
})

watch([open, () => props.taskId], ([visible, id]) => {
  loadGeneration += 1
  busy.value = false
  error.value = ''
  items.value = []
  lifecycle.value = undefined
  generatedConfig.value = false
  search.value = ''
  groupFilter.value = ''
  if (visible && id) void load()
}, { immediate: true })
</script>

<template>
  <el-dialog v-model="open" :title="lifecycle ? `逐设备结果 · ${phaseLabels[lifecycle]}` : '逐设备结果'" width="min(880px, 94vw)">
    <div v-loading="busy" class="results">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <div v-if="items.length" class="result-filters">
        <el-input v-model="search" clearable :aria-label="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" :placeholder="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" />
        <el-select v-model="groupFilter" clearable :aria-label="t('device_archive.group', '设备分组')" :placeholder="t('device_groups.all', '全部设备分组')">
          <el-option v-for="[key, label] in groupOptions" :key="key" :value="key" :label="label" />
        </el-select>
      </div>
      <el-empty v-if="!filteredItems.length && !busy && !error" :description="t('device_archive.empty', '没有匹配的设备')" />
      <el-collapse v-if="filteredItems.length">
        <el-collapse-item
          v-for="item in filteredItems" :key="item.device_uuid" :name="item.device_uuid"
        >
          <template #title>
            <span class="result-row">
              <strong>{{ item.device_name || '设备名称不可用' }}</strong>
              <span>{{ item.management_address || '—' }}</span>
              <span class="result-group" :title="groupLabel(item)">{{ groupLabel(item) }}</span>
              <span :title="item.identity_from_current_inventory ? '地址与类型来自当前设备台账' : undefined">{{ item.device_type || '—' }}</span>
              <span>{{ labels[item.status] }}</span>
              <span>{{ item.elapsed_ms === undefined ? '—' : `${(item.elapsed_ms / 1000).toFixed(2)} 秒` }}</span>
              <span>{{ resultSummary(item) }}</span>
            </span>
          </template>
          <el-button v-if="hasRetry && item.status === 'failed' && isFeatureEnabled('module.devices')" :disabled="busy" @click="retry(item.device_uuid)">重试此设备</el-button>
          <RouterLink v-if="isFeatureEnabled('module.logs')" :to="{ name: 'logs', query: { tab: 'task-logs', task_id: taskId, device_id: item.device_uuid } }" @click="open = false">设备日志</RouterLink>
          <details v-if="item.message || item.warning_message">
            <summary>错误与告警详情</summary>
            <pre>{{ [item.message, item.warning_message].filter(Boolean).join('\n') }}</pre>
          </details>
          <pre v-if="item.deployment">{{ item.deployment.diff }}</pre>
          <p v-if="item.deployment?.verified">运行配置已验证</p>
          <p v-if="item.deployment?.restored">原运行配置已恢复</p>
          <p v-if="item.deployment?.rollback_status">{{ item.deployment.rollback_status }}</p>
          <dl>
            <template v-if="item.identity_from_current_inventory"><dt>设备信息来源</dt><dd>当前设备台账</dd></template>
            <dt>设备 UUID</dt><dd>{{ item.device_uuid }}</dd>
            <dt>设备档案</dt><dd><RouterLink v-if="item.current_device_group && isFeatureEnabled('module.devices')" :to="{ name: 'device-detail', params: { deviceId: item.device_uuid } }" @click="open = false">打开设备档案</RouterLink></dd>
            <dt>开始时间</dt><dd>{{ item.started_at }}</dd>
            <dt>完成时间</dt><dd>{{ item.finished_at }}</dd>
            <template v-if="item.elapsed_ms !== undefined"><dt>耗时</dt><dd>{{ (item.elapsed_ms / 1000).toFixed(2) }} 秒</dd></template>
            <template v-if="item.software_version"><dt>软件版本</dt><dd>{{ item.software_version }}</dd></template>
            <template v-if="item.previous_version"><dt>升级前版本</dt><dd>{{ item.previous_version }}</dd></template>
            <template v-if="item.upgrade_status"><dt>升级结果</dt><dd>{{ { verified: '版本核验通过', rolled_back: '已回滚', already_current: '已是目标版本' }[item.upgrade_status] }}</dd></template>
            <template v-if="item.device_model"><dt>设备型号</dt><dd>{{ item.device_model }}</dd></template>
            <template v-if="item.collect_run_uuid"><dt>采集 ID</dt><dd>{{ item.collect_run_uuid }}</dd></template>
            <template v-if="item.snapshot_versions?.length">
              <dt>配置版本</dt><dd>{{ item.snapshot_versions.map((version) => `#${version.id} ${version.type} · ${version.timestamp}`).join('、') }}</dd>
            </template>
            <template v-else-if="item.snapshot_ids?.length"><dt>配置快照</dt><dd>{{ item.snapshot_ids.join('、') }}</dd></template>
            <template v-if="item.record_count !== undefined"><dt>采集记录</dt><dd>{{ item.record_count }}</dd></template>
            <template v-if="item.ac_time"><dt>AC 时间</dt><dd>{{ item.ac_time }}</dd></template>
          </dl>
          <template v-for="(line, attempt) in item.command_results" :key="attempt">
            <h4>{{ line.command }} · {{ commandLabels[line.status] || line.status }}<small v-if="line.elapsed_ms !== undefined"> · {{ line.elapsed_ms }} ms</small></h4>
            <pre v-if="line.output">{{ line.output }}</pre>
          </template>
          <details v-if="item.records?.length || item.wireless_summary">
            <summary>查看原始采集内容</summary>
            <pre v-if="item.records?.length">{{ JSON.stringify(item.records, null, 2) }}</pre>
            <pre v-if="item.wireless_summary">{{ JSON.stringify(item.wireless_summary, null, 2) }}</pre>
          </details>
          <p v-if="item.records_truncated">结果保留前 128 条解析记录，共 {{ item.record_count }} 条。</p>
        </el-collapse-item>
      </el-collapse>
    </div>
    <template #footer>
      <div class="actions">
        <RouterLink v-if="isFeatureEnabled('module.logs')" :to="{ name: 'logs', query: { tab: 'task-logs', task_id: taskId } }" @click="open = false">任务日志</RouterLink>
        <el-button @click="load">刷新结果</el-button>
        <el-button v-if="generatedConfig" :disabled="!canSaveGeneratedConfig || busy" :loading="exporting" @click="exportResults('txt')">另存待审阅配置</el-button>
        <el-dropdown v-else :disabled="!items.length || busy || exporting" @command="exportResults">
          <el-button :disabled="!items.length || busy" :loading="exporting">导出结果</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="xlsx">Excel</el-dropdown-item>
              <el-dropdown-item command="csv">CSV</el-dropdown-item>
              <el-dropdown-item command="json">JSON</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button v-if="hasRetry && isFeatureEnabled('module.devices')" type="primary" :loading="busy" @click="retry()">重试失败设备</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.results { max-height: 58vh; overflow: auto; }
.result-filters { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }
.result-filters > * { width: min(240px, 100%); }
.result-group { min-width: 0; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.result-row { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; line-height: 1.4; }
dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; }
dd { margin: 0; overflow-wrap: anywhere; }
h4 { margin-bottom: 4px; }
pre { max-height: 240px; padding: 8px; overflow: auto; background: var(--el-fill-color-light); white-space: pre-wrap; overflow-wrap: anywhere; }
.actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; }
</style>
