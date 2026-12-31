<script setup lang="ts">
import { computed, ref } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { useNativeMrMeshObservation } from './nativeMrMeshObservation'
import { wmeshReceivedUtc } from './nativeWmeshHistory'
import NativeMeshBatchPanel from './NativeMeshBatchPanel.vue'
import NativeMeshLatestObservation from './NativeMeshLatestObservation.vue'
import MrReportedSwitchHistory from './MrReportedSwitchHistory.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcStatusTag from '../../components/NcStatusTag.vue'
import { getRuntimeConfig } from '../../platform/runtime'
import NativeMrChannelBusyPanel from './NativeMrChannelBusyPanel.vue'

const props = withDefaults(defineProps<{ nativeOnly?: boolean; nativeStartBlocked?: boolean }>(), { nativeOnly: false, nativeStartBlocked: false })
const switchFenced=ref(false)
const native = useNativeMrMeshObservation(() => props.nativeOnly === true, () => props.nativeStartBlocked === true || switchFenced.value)
const columns = [
  { key: 'peer_name', label: '对端名称', minWidth: 160 }, { key: 'peer_mac', label: '对端 MAC', minWidth: 150 },
  { key: 'bssid', label: 'BSSID', minWidth: 150 }, { key: 'interface', label: '接口', minWidth: 100 },
  { key: 'reported_link_state', label: '报告链路状态', minWidth: 120 }, { key: 'rssi', label: 'RSSI', width: 80 },
  { key: 'radio_mode', label: 'Radio 模式', minWidth: 110 }, { key: 'reported_online_time', label: '报告在线时间', minWidth: 150 },
  { key: 'received_time', label: '接收时间', minWidth: 200 },
]
const channelBusyScope = computed(() => {
  const target = native.target.value
  const binding = getRuntimeConfig().integerPersistentReadOnly
  if (!native.runtimeMode.value || !target || !binding || (target.role !== 'PRIMARY' && target.role !== 'BACKUP')) return undefined
  return { siteId: binding.siteId, launchId: binding.launchId, deviceId: target.deviceId, addressId: target.addressId,
    addressRole: target.role as 'PRIMARY' | 'BACKUP' }
})
</script>

<template>
  <section v-if="nativeOnly" class="mr-mesh-page">
    <div class="page-heading">
      <div><p class="eyebrow">MR / MESH-LINK</p><h2>车载 MR Mesh-Link 采集</h2></div>
      <div class="controller-actions">
        <template v-if="native.runtimeMode.value">
          <el-input v-model="native.search.value" clearable placeholder="搜索 MR" :disabled="native.busy.value || switchFenced" @keyup.enter="native.loadDevices()" />
          <el-button :disabled="native.catalogLoading.value || native.busy.value || switchFenced" @click="native.loadDevices()">查询 MR</el-button>
          <el-button :disabled="native.cursor.value === null || native.catalogLoading.value || native.busy.value || switchFenced" @click="native.loadDevices(true)">下一页</el-button>
          <el-select :model-value="native.deviceId.value" placeholder="选择 MR" :disabled="native.busy.value || switchFenced" @update:model-value="native.selectDevice(String($event || ''))">
            <el-option v-for="item in native.devices.value" :key="String(item.device_id)" :label="item.name" :value="String(item.device_id)" />
          </el-select>
          <el-select v-model="native.addressId.value" placeholder="选择管理地址" :disabled="native.busy.value || native.catalogLoading.value || switchFenced">
            <el-option v-for="item in native.addresses.value" :key="String(item.address_id)" :label="`${item.role} ${item.address}`" :value="String(item.address_id)" />
          </el-select>
        </template>
        <span v-if="native.target.value">{{ native.target.value.name }} · {{ native.target.value.address }} ({{ native.target.value.role }})</span>
        <el-button type="primary" :icon="Refresh" :loading="native.busy.value" :disabled="!native.canCollect.value" @click="native.collect">采集 MR Mesh-Link</el-button>
        <el-button v-if="native.currentTask.value?.individualCancelAvailable" data-testid="mr-mesh-stop" :disabled="native.stopping.value || (native.busy.value && !native.collecting.value) || switchFenced" :loading="native.stopping.value" @click="native.stopCurrentTask">停止当前任务</el-button>
        <el-button v-if="native.recoveryAvailable.value" data-testid="mr-mesh-recover" type="warning" :disabled="native.busy.value" @click="native.recoverCurrent">确认恢复/排空</el-button>
      </div>
    </div>
    <NativeMeshBatchPanel operation="mr-mesh-link" kind="mr" :devices="native.devices.value" :runtime-mode="native.runtimeMode.value" :disabled="native.busy.value || nativeStartBlocked || switchFenced" @finished="native.refreshAfterBatch" />
    <NativeMeshLatestObservation v-if="native.runtimeMode.value" operation="MR_MESH_LINK" :target="native.target.value"
      :refresh-key="native.currentTask.value?[native.currentTask.value.taskId,native.currentTask.value.state,native.currentTask.value.rawReceiptSha256].join('/'):''" />
    <el-alert v-if="native.catalogError.value" :title="native.catalogError.value" type="error" :closable="false" />
    <el-alert v-if="!native.target.value && !native.loading.value" :title="native.runtimeMode.value ? '请选择 MR 与独立管理地址' : '当前局点没有独立批准的 MR Mesh-Link 目标'" type="info" :closable="false" />
    <el-alert v-if="native.error.value" :title="native.error.value" type="error" :closable="false" />
    <el-alert v-if="native.taskError.value" :title="native.taskError.value" type="error" :closable="false" />
    <el-alert v-if="native.rawError.value" :title="native.rawError.value" type="error" :closable="false" />
    <el-alert v-if="native.feedback.value" :title="native.feedback.value" type="info" :closable="false" />
    <div v-if="native.currentTask.value" class="data-bar">
      <span data-testid="mr-mesh-current-task-evidence">Task {{ native.currentTask.value.taskId }} · Session {{ native.currentTask.value.sessionId }} · <NcStatusTag :status="native.currentTask.value.state" /> · Facts {{ native.currentTask.value.factCount ?? '—' }} · Raw receipt SHA-256 {{ native.currentTask.value.rawReceiptSha256 ?? '—' }}</span>
    </div>
    <div v-if="native.target.value" class="controller-actions">
      <label>历史时间范围 <select v-model="native.historyPreset.value" aria-label="MR 历史时间范围">
        <option value="1h">最近 1 小时</option>
        <option value="6h">最近 6 小时</option>
        <option value="24h">最近 24 小时</option>
        <option value="custom">自定义</option>
      </select></label>
      <template v-if="native.historyPreset.value === 'custom'">
        <label>开始 <input v-model="native.historyStart.value" type="datetime-local" aria-label="MR 历史开始" /></label>
        <label>结束（不含） <input v-model="native.historyEnd.value" type="datetime-local" aria-label="MR 历史结束" /></label>
      </template>
      <el-button :disabled="native.busy.value || native.historyLoading.value" @click="native.loadHistory()">读取 History</el-button>
      <el-button v-if="native.historyHasMore.value" data-testid="mr-mesh-history-next" :disabled="native.busy.value || native.historyLoading.value" @click="native.loadMoreHistory">读取更多 History</el-button>
    </div>
    <div v-if="native.historyRangeLabel.value">接收时间 {{ native.historyRangeLabel.value }}（本地时间，结束不含）</div>
    <el-alert v-if="native.historyError.value" :title="native.historyError.value" type="error" :closable="false" />
    <section v-if="native.historyRangeLabel.value" aria-labelledby="mr-mesh-local-observations">
      <h3 id="mr-mesh-local-observations">本机当前采集代的观测</h3>
      <el-empty v-if="!native.historyLoading.value && !native.historyError.value && !native.observations.value?.length" description="此范围暂无已确认 MR Mesh-Link 观测" />
      <NcDataTable v-if="native.observations.value?.length" table-id="ground-mr-v2-observations" route-key="ground-mr" :data="native.observations.value.map(row => ({ ...row, received_time: wmeshReceivedUtc(row.received_ns) }))" :columns="columns" compact />
    </section>
    <MrReportedSwitchHistory :target="native.target.value" :blocked="nativeStartBlocked || native.busy.value" @fence="switchFenced=$event" />
    <NativeMrChannelBusyPanel v-if="channelBusyScope" v-bind="channelBusyScope" :disabled="native.busy.value || switchFenced" />
    <NativeMrChannelBusyPanel v-if="channelBusyScope && getRuntimeConfig().v2RuntimeCollectionOperations?.includes('mr-radio-statistics')"
      v-bind="channelBusyScope" operation="MR_RADIO_STATISTICS" :disabled="native.busy.value || nativeStartBlocked || switchFenced" />
    <section v-if="native.historyItems.value.length" class="history-panel" aria-labelledby="mr-mesh-task-history">
      <h3 id="mr-mesh-task-history">此地址全部来源的采集记录</h3>
      <div v-if="native.taskHistoryHasMore.value" class="history-meta">
        此范围还有未读取的任务 History。
        <el-button data-testid="mr-mesh-task-history-next" size="small" :disabled="native.busy.value || native.taskHistoryLoading.value" @click="native.loadMoreTaskHistory">读取更多任务 History</el-button>
      </div>
      <article v-for="item in native.historyItems.value" :key="item.task_id" class="history-item">
        <div>Task {{ item.task_id }} · <NcStatusTag :status="item.outcome" /> · Facts {{ item.fact_count ?? '—' }} · {{ item.observed_at_ns }}</div>
        <div class="history-meta">来源 ID {{ item.source_id ?? '未登记' }} · 采集代 ID {{ item.generation_id ?? '未登记' }}</div>
        <div class="history-meta">Raw 收据 {{ item.raw_receipt_sha256 ?? '未登记' }}</div>
        <el-button v-if="item.raw_receipt_sha256" data-testid="mr-mesh-history-raw" size="small" :loading="native.rawLoading.value && native.rawEvidence.value?.taskId !== item.task_id" @click="native.loadRaw(item)">读取已验证 Raw</el-button>
        <pre v-if="native.rawEvidence.value?.taskId === item.task_id" class="raw-evidence">{{ native.rawEvidence.value.text }}</pre>
      </article>
    </section>
  </section>
</template>

<style scoped>
.mr-mesh-page{display:flex;flex-direction:column;gap:14px;min-width:0}.page-heading,.controller-actions,.data-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.page-heading{justify-content:space-between}.page-heading h2{margin:3px 0}.eyebrow{margin:0;color:var(--el-color-primary);font-size:12px;font-weight:700}.controller-actions .el-select{width:270px}.data-bar{justify-content:space-between;padding:10px;background:var(--el-fill-color-light);border-radius:6px;font-size:12px;color:var(--el-text-color-secondary)}.history-panel{display:flex;flex-direction:column;gap:8px}.history-panel h3{margin:0}.history-item{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:10px;border:1px solid var(--el-border-color-lighter);border-radius:6px}.history-meta{color:var(--el-text-color-secondary);font-size:12px}.raw-evidence{flex:1 1 100%;max-height:260px;overflow:auto;margin:4px 0 0;padding:10px;background:var(--el-fill-color-light);white-space:pre-wrap}
</style>
