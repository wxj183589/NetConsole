<script setup lang="ts">
import NcFloatingWindow from '../../components/workspace/NcFloatingWindow.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { useGroundContext } from './useGroundUnattended'
import { useNativeAcMeshObservation } from './nativeAcMeshObservation'
import { wmeshReceivedUtc } from './nativeWmeshHistory'
import NativeMeshBatchPanel from './NativeMeshBatchPanel.vue'
import NativeMeshLatestObservation from './NativeMeshLatestObservation.vue'
import { t } from '../../i18n/runtime'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcStatusTag from '../../components/NcStatusTag.vue'
import AcMeshRssiChart from '../../components/ground-unattended/AcMeshRssiChart.vue'
import { getAcMeshMrDetail, getAcMeshRawTail, getAcMeshSnapshot, listAcMeshPeerAps } from '../../api/acMeshLink'
import type { AcMeshAp, AcMeshLinkRecord, AcMeshLinkSummary, AcMeshMrDetail, AcMeshMrStatus, AcMeshRawTail, AcMeshSnapshot, AcMeshSnapshotDetail } from '../../types/acMeshLink'
import type { VehicleMrController } from '../../types/vehicleMrOnline'
const { acMeshQuery, acMeshTotals, loadAcMesh } = useGroundContext()
const props = withDefaults(defineProps<{ nativeOnly?: boolean; nativeStartBlocked?: boolean; summary?: AcMeshLinkSummary | null; links?: AcMeshLinkRecord[]; mrs?: AcMeshMrStatus[]; snapshots?: AcMeshSnapshot[]; rawTail?: AcMeshRawTail | null; controllers?: VehicleMrController[]; selectedControllerId?: string; controllersLoading?: boolean; controllersError?: boolean; loading?: boolean }>(), { summary: null, links: () => [], mrs: () => [], snapshots: () => [], rawTail: null, controllers: () => [], selectedControllerId: "" })
const native = useNativeAcMeshObservation(() => props.nativeOnly === true, () => props.nativeStartBlocked === true)
const emit = defineEmits<{ (event: 'refresh'): void; (event: 'update:selectedControllerId', value: string): void }>()
const view = ref('station'), expanded = ref<string[]>([]), detail = ref<AcMeshMrDetail | null>(null), drawer = ref(false), loadingDetail = ref(false), error = ref('')
const aps = ref<AcMeshAp[]>([]), apTotal = ref(0), apPage = ref(1), selectedAp = ref<AcMeshAp | null>(null)
const selectedSnapshot = ref<AcMeshSnapshotDetail | null>(null), snapshotRaw = ref<AcMeshRawTail | null>(null)
const minutes = ref(60), customRange = ref<[string, string] | null>(null), historyPage = ref(1), peerPage = ref(1)
let request: AbortController | undefined, generation = 0, apRequest: AbortController | undefined
const groups = computed(() => {
  const values = new Map<string, AcMeshMrStatus[]>()
  for (const mr of props.mrs) {
    const station = mr.station || mr.resolved_ap_station || mr.section || mr.resolved_ap_section || '未关联站点'
    const direction = mr.line_side || '方向未知'
    const key = `${station}｜${direction}`
    values.set(key, [...(values.get(key) || []), mr])
  }
  return [...values]
})
const peers = (mr: AcMeshMrStatus) => mr.peer_aps || []
const columns = computed(() => [
  { key: 'peer_ap_name', label: t('ground.acv.peer', '区间 AP'), minWidth: 160 },
  { key: 'bssid', label: 'BSSID', minWidth: 150 }, { key: 'peer_ap_mac', label: 'AP MAC', minWidth: 150 },
  { key: 'rssi', label: 'RSSI', width: 80 }, { key: 'station', label: t('ground.station', '站点'), minWidth: 100 },
  { key: 'section', label: t('ground.section', '区间'), minWidth: 110 }, { key: 'relation_status', label: t('ground.acv.relation_state', '关联状态'), minWidth: 100 },
  { key: 'device_time', label: t('ground.device_time', '设备时间'), minWidth: 180 }, { key: 'received_at', label: t('ground.received_at', '接收时间'), minWidth: 180 },
  { key: 'match_warning', label: t('ground.v2.match_warning', '匹配提示'), minWidth: 180 },
])
const snapshotColumns = computed(() => [{ key: 'id', label: 'ID', width: 80 }, { key: 'device_time', label: t('ground.device_time', '设备时间'), minWidth: 180 }, { key: 'received_at', label: t('ground.received_at', '接收时间'), minWidth: 180 }, { key: 'link_count', label: t('ground.acv.relations', '关联记录'), width: 100 }, { key: 'data_status', label: t('ground.v2.data_state', '数据状态'), width: 100 }, { key: 'parse_status', label: t('ground.v2.parse', '解析'), width: 100 }, { key: 'error_summary', label: t('ground.v2.error', '错误'), minWidth: 200 }])
function stateType(status?: string) { return status === 'fresh' || status === 'current' ? 'success' : status === 'stale' || status === 'recent' ? 'warning' : status === 'error' ? 'danger' : 'info' }
function toggle(group: string) { expanded.value = expanded.value.includes(group) ? expanded.value.filter(item => item !== group) : [...expanded.value, group] }
async function queryMesh() { acMeshQuery.mrPage = acMeshQuery.page = acMeshQuery.snapshotPage = apPage.value = 1; await loadAcMesh(false); if (view.value === 'ap') await loadAps() }
async function loadAps() {
  apRequest?.abort(); const controller = new AbortController(); apRequest = controller
  try { const value = await listAcMeshPeerAps({ query: acMeshQuery.query, station: acMeshQuery.station, section: acMeshQuery.section, page: apPage.value, page_size: acMeshQuery.pageSize }, { signal: controller.signal }); if (apRequest === controller && !controller.signal.aborted) { aps.value = value.items; apTotal.value = value.total } }
  catch (cause) { if (!controller.signal.aborted) error.value = String(cause) }
}
async function openMr(mr: AcMeshMrStatus, reset = true) {
  if (reset) { historyPage.value = peerPage.value = 1; detail.value = null }
  drawer.value = true; loadingDetail.value = true; selectedSnapshot.value = null; selectedAp.value = null; error.value = ''
  request?.abort(); request = new AbortController(); const controller = request, current = ++generation
  const end = new Date(), start = new Date(end.getTime() - minutes.value * 60000)
  const format = (value: Date) => new Date(value.getTime() - value.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
  try { const value = await getAcMeshMrDetail(mr.mr_id, { start_time: customRange.value?.[0] || format(start), end_time: customRange.value?.[1] || format(end), page: historyPage.value, page_size: 100 }, { signal: controller.signal }); if (current === generation && drawer.value) detail.value = value }
  catch (cause) { if (!controller.signal.aborted) error.value = String(cause) }
  finally { if (current === generation) loadingDetail.value = false }
}
async function openSnapshot(snapshot: AcMeshSnapshot) {
  request?.abort(); const controller = new AbortController(); request = controller; const current = ++generation
  drawer.value = true; detail.value = null; selectedAp.value = null; selectedSnapshot.value = null; snapshotRaw.value = null; loadingDetail.value = true
  try { const [value, raw] = await Promise.all([getAcMeshSnapshot(snapshot.id, { signal: controller.signal }), getAcMeshRawTail(snapshot.id, 300, { signal: controller.signal })]); if (current === generation) { selectedSnapshot.value = value; snapshotRaw.value = raw } }
  catch (cause) { if (!controller.signal.aborted) error.value = String(cause) }
  finally { if (current === generation) loadingDetail.value = false }
}
function openAp(ap: AcMeshAp) {
  request?.abort(); generation++
  selectedAp.value = ap; detail.value = null; selectedSnapshot.value = null; snapshotRaw.value = null
  peerPage.value = 1; loadingDetail.value = false; error.value = ''; drawer.value = true
}
function closeDrawer() { drawer.value = false; generation++; request?.abort(); detail.value = null; selectedAp.value = null; selectedSnapshot.value = null; loadingDetail.value = false }
watch(view, value => { if (value === 'ap') void loadAps() })
watch(() => props.mrs, () => { if (view.value === 'ap') void loadAps() })
onBeforeUnmount(() => { generation++; request?.abort(); apRequest?.abort() })
</script>

<template>
<section v-if="nativeOnly" class="mesh-page">
  <div class="page-heading"><div><p class="eyebrow">AC / MESH-LINK</p><h2>{{ t('ground.acv.title', '车载 MR 连接监测') }}</h2></div>
    <div class="controller-actions">
      <template v-if="native.runtimeMode.value">
        <el-input v-model="native.search.value" clearable placeholder="搜索无线控制器" :disabled="native.busy.value" @keyup.enter="native.loadControllers()" />
        <el-button :disabled="native.catalogLoading.value || native.busy.value" @click="native.loadControllers()">查询 AC</el-button>
        <el-button :disabled="native.cursor.value===null || native.catalogLoading.value || native.busy.value" @click="native.loadControllers(true)">下一页</el-button>
        <el-select :model-value="native.controllerId.value" placeholder="选择无线控制器 AC" :disabled="native.busy.value" @update:model-value="native.selectController(String($event || ''))">
          <el-option v-for="item in native.controllers.value" :key="String(item.device_id)" :label="item.name" :value="String(item.device_id)" />
        </el-select>
        <el-select v-model="native.addressId.value" placeholder="选择管理地址" :disabled="native.busy.value || native.catalogLoading.value">
          <el-option v-for="item in native.addresses.value" :key="String(item.address_id)" :label="`${item.role} ${item.address}`" :value="String(item.address_id)" />
        </el-select>
      </template>
      <span v-if="native.target.value">{{ native.target.value.name }} · {{ native.target.value.address }} ({{ native.target.value.role }})</span>
      <el-button type="primary" :icon="Refresh" :loading="native.busy.value" :disabled="!native.canCollect.value" @click="native.collect">{{ t('ground.v2.refresh_mesh', '刷新 Mesh-Link') }}</el-button>
      <el-button :disabled="!native.target.value || native.busy.value || native.historyLoading.value" @click="native.runtimeMode.value ? native.loadHistory() : native.loadObservations()">{{ native.runtimeMode.value ? '读取 History' : '读取已确认观测' }}</el-button>
      <el-button v-if="native.currentTask.value?.individualCancelAvailable" data-testid="ac-mesh-stop" :disabled="native.stopping.value || (native.busy.value && !native.collecting.value)" :loading="native.stopping.value" @click="native.stopCurrentTask">停止当前任务</el-button>
      <el-button v-if="native.recoveryAvailable.value" data-testid="ac-mesh-recover" type="warning" :disabled="native.busy.value" @click="native.recoverCurrent">确认恢复/排空</el-button>
    </div>
  </div>
  <NativeMeshBatchPanel operation="ac-mesh-link" kind="ac" :devices="native.controllers.value" :runtime-mode="native.runtimeMode.value" :disabled="native.busy.value || nativeStartBlocked" @finished="native.refreshAfterBatch" />
  <NativeMeshLatestObservation v-if="native.runtimeMode.value" operation="AC_MESH_LINK" :target="native.target.value"
      :refresh-key="native.currentTask.value?[native.currentTask.value.taskId,native.currentTask.value.state,native.currentTask.value.rawReceiptSha256].join('/'):''" />
  <el-alert v-if="native.catalogError.value" :title="native.catalogError.value" type="error" :closable="false" />
  <el-alert v-if="!native.target.value && !native.loading.value" :title="native.runtimeMode.value ? '请选择 AC 与独立管理地址' : '当前局点没有独立批准的 AC Mesh-Link 目标'" type="info" :closable="false" />
  <el-alert v-if="native.error.value" :title="native.error.value" type="error" :closable="false" />
  <el-alert v-if="native.taskError.value" :title="native.taskError.value" type="error" :closable="false" />
  <el-alert v-if="native.rawError.value" :title="native.rawError.value" type="error" :closable="false" />
  <el-alert v-if="native.feedback.value" :title="native.feedback.value" type="info" :closable="false" />
  <div v-if="native.evidence.value" class="data-bar" data-testid="native-ac-mesh-evidence">Task {{ native.evidence.value.task_id || '—' }} · Session {{ native.evidence.value.session_id || '—' }} · Facts {{ native.evidence.value.fact_count ?? '—' }} · Raw receipt SHA-256 {{ native.evidence.value.raw_receipt_sha256 || '—' }}</div>
  <div class="data-bar">
    <span v-if="native.retainedObservation.value" data-testid="ac-mesh-retained-observation">
      最近有效观测 {{ wmeshReceivedUtc(native.retainedObservation.value.received_ns) }} · {{ native.observations.value?.length }} 条
    </span>
    <span v-else>{{ native.runtimeMode.value ? '本次采集观测' : 'Current / Facts' }} · {{ native.observations.value?.length ?? '—' }} 条</span>
    <span v-if="native.currentTask.value" data-testid="ac-mesh-current-task-evidence">Task {{ native.currentTask.value.taskId }} · Session {{ native.currentTask.value.sessionId }} · <NcStatusTag :status="native.currentTask.value.state" /> · Facts {{ native.currentTask.value.factCount ?? '—' }} · Raw receipt SHA-256 {{ native.currentTask.value.rawReceiptSha256 ?? '—' }}</span>
  </div>
  <el-empty v-if="!native.observations.value?.length" description="暂无已确认 AC 观测" />
  <NcDataTable v-else table-id="ground-ac-v2-observations" route-key="ground-ac" :data="native.observations.value.map(row => ({ ...row, received_time: wmeshReceivedUtc(row.received_ns) }))"
    :columns="[{key:'local_ap_name',label:'区间 AP',minWidth:160},{key:'peer_name',label:'MR / 对端',minWidth:150},{key:'peer_mac',label:'对端 MAC',minWidth:150},{key:'local_mac',label:'本端 MAC',minWidth:150},{key:'reported_state',label:'报告链路状态',minWidth:120},{key:'rssi',label:'RSSI',width:80},{key:'rx_packets',label:'Rx',width:80},{key:'tx_packets',label:'Tx',width:80},{key:'device_clock',label:'设备原始时间',minWidth:120},{key:'received_time',label:'接收时间',minWidth:200}]" compact />
  <section v-if="native.runtimeMode.value && native.target.value" class="history-panel">
    <div class="history-title">AC Mesh-Link 历史命令观察</div>
    <div class="controller-actions">
      <label>时间范围 <select v-model="native.historyPreset.value" aria-label="AC 历史时间范围">
        <option value="1h">最近 1 小时</option><option value="6h">最近 6 小时</option><option value="24h">最近 24 小时</option><option value="custom">自定义时间范围</option>
      </select></label>
      <template v-if="native.historyPreset.value==='custom'">
        <label>开始 <input type="datetime-local" v-model="native.historyStart.value" aria-label="AC 历史开始" /></label>
        <label>结束（不含） <input type="datetime-local" v-model="native.historyEnd.value" aria-label="AC 历史结束" /></label>
      </template>
      <el-button :disabled="native.historyLoading.value" data-testid="ac-history-query" @click="native.loadHistory">查询历史</el-button>
      <el-button data-testid="ac-mesh-history-prev" :disabled="native.historyLoading.value || native.historyPage.value===0" @click="native.previousHistoryPage">上一页</el-button>
      <span>第 {{native.historyPage.value+1}} 页 · 每页最多8次命令观察</span>
      <el-button data-testid="ac-mesh-history-next" :disabled="native.historyLoading.value || !native.historyNext.value" @click="native.nextHistoryPage">下一页</el-button>
    </div>
    <p v-if="native.historyRangeLabel.value">接收时间 {{native.historyRangeLabel.value}}；仅已核证结构化观察，未解析原文与失败任务不计入观察页。</p>
    <el-alert v-if="native.historyError.value" :title="native.historyError.value" type="error" :closable="false"/>
    <el-empty v-if="native.historyRangeLabel.value && !native.historyLoading.value && !native.historyError.value && !native.historyFacts.value.length" description="本页暂无 AC 已核证命令观察" />
    <div v-if="native.historyItems.value.length" class="history-title">当前时间范围 Tasks / Raw 索引（最多100条，独立于观察页）</div>
    <article v-for="item in native.historyItems.value" :key="item.task_id" class="history-item">
      <div>Task {{ item.task_id }} · <NcStatusTag :status="item.outcome" /> · Facts {{ item.fact_count ?? '—' }} · {{ item.observed_at_ns }}</div>
      <div class="history-meta">Raw 收据 {{ item.raw_receipt_sha256 ?? '未登记' }}</div>
      <el-button v-if="item.raw_receipt_sha256" data-testid="ac-mesh-history-raw" size="small" :loading="native.loadingRawTaskId.value === item.task_id" @click="native.loadRaw(item)">读取已验证 Raw</el-button>
      <pre v-if="native.rawEvidence.value?.taskId === item.task_id" class="raw-evidence">{{ native.rawEvidence.value.text }}</pre>
    </article>
    <NcDataTable v-if="native.historyFacts.value.length" table-id="ground-ac-history-facts" route-key="ground-ac" :data="native.historyFacts.value.map(row => ({ ...row, received_time: wmeshReceivedUtc(row.received_ns) }))"
      :columns="[{key:'local_ap_name',label:'区间 AP',minWidth:160},{key:'peer_name',label:'MR / 对端',minWidth:150},{key:'reported_state',label:'报告链路状态',minWidth:120},{key:'rssi',label:'RSSI',width:80},{key:'rx_packets',label:'Rx',width:80},{key:'tx_packets',label:'Tx',width:80},{key:'received_time',label:'接收时间',minWidth:200}]" compact />
  </section>
</section>
<section v-else class="mesh-page">
  <div class="page-heading"><div><p class="eyebrow">AC / MESH-LINK</p><h2>{{ t('ground.acv.title', '车载 MR 连接监测') }}</h2></div><div class="controller-actions"><el-select :model-value="selectedControllerId" :placeholder="t('ground.v2.select_ac', '选择无线控制器 AC')" @update:model-value="emit('update:selectedControllerId', String($event || ''))"><el-option v-for="item in controllers" :key="item.controller_id" :label="`${item.name} (${item.primary_address})`" :value="item.controller_id" :disabled="!item.connection_ready" /></el-select><el-button type="primary" :icon="Refresh" :loading="loading" :disabled="!controllers.some(item => item.controller_id === selectedControllerId && item.connection_ready)" @click="emit('refresh')">{{ t('ground.v2.refresh_mesh', '刷新 Mesh-Link') }}</el-button></div></div>
  <el-alert v-if="controllersError" :title="t('ground.v2.ac_load_failed', '无线控制器 AC 加载失败，无法刷新 Mesh-Link')" type="error" :closable="false" />
  <el-alert v-else-if="!controllersLoading && !controllers.length" :title="t('ground.v2.no_ac', '未配置无线控制器 AC，无法刷新 Mesh-Link')" type="warning" :closable="false" />
  <el-alert v-else-if="!controllersLoading && controllers.length && !selectedControllerId" :title="t('ground.v2.select_ac_to_refresh', '请选择要刷新的无线控制器 AC')" type="info" :closable="false" />
  <el-alert v-if="summary?.message" :title="summary.message" :type="summary.data_status === 'error' ? 'error' : 'info'" :closable="false" />
  <el-alert v-if="error" :title="error" type="error" closable @close="error = ''" />
  <div class="metric-grid">
    <article><span>{{ t('ground.v2.registered_mr', '注册 MR') }}</span><strong>{{ summary?.registered_mrs ?? 0 }}</strong></article>
    <article><span>{{ t('ground.acv.normal', '正常 MR') }}</span><strong class="good">{{ summary?.online_mrs ?? 0 }}</strong></article>
    <article><span>{{ t('ground.acv.abnormal', '异常 MR') }}</span><strong>{{ summary?.abnormal_mrs ?? 0 }}</strong></article>
    <article><span>{{ t('ground.acv.stale', '过期 MR') }}</span><strong>{{ summary?.stale_mrs ?? 0 }}</strong></article>
    <article><span>{{ t('ground.acv.relations', '关联记录') }}</span><strong>{{ summary?.link_total ?? 0 }}</strong></article>
    <article><span>{{ t('ground.acv.unique_ap', '已确认唯一区间 AP') }}</span><strong>{{ summary?.unique_peer_aps ?? 0 }}</strong></article>
  </div>
  <div class="data-bar"><el-tag :type="stateType(summary?.data_status)">{{ summary?.data_status || 'unknown' }}</el-tag><span>{{ t('ground.device_time', '设备时间') }} {{ summary?.device_time || '—' }}</span><span>{{ t('ground.received_at', '接收时间') }} {{ summary?.received_at || summary?.updated_at || '—' }}</span><span>{{ t('ground.acv.age', '数据年龄') }} {{ summary?.age_seconds ?? '—' }} s</span><small>{{ t('ground.acv.ac_only', 'AC 辅助数据状态独立于 Ping 在线状态') }}</small></div>
  <el-radio-group v-model="view" class="view-tabs"><el-radio-button value="station">{{ t('ground.acv.station_view', '车站视图') }}</el-radio-button><el-radio-button value="ap">{{ t('ground.acv.ap_view', '区间 AP 视图') }}</el-radio-button><el-radio-button value="snapshots">{{ t('ground.acv.snapshots', '数据快照') }}</el-radio-button></el-radio-group>
  <div class="mesh-filters"><el-input v-model="acMeshQuery.query" clearable :placeholder="t('ground.acv.search', '列车 / MR / UUID / IP / AP / BSSID')" @keyup.enter="queryMesh" /><el-input v-model="acMeshQuery.station" clearable :placeholder="t('ground.station', '站点')" /><el-input v-model="acMeshQuery.section" clearable :placeholder="t('ground.section', '区间')" /><template v-if="view === 'station'"><el-select v-model="acMeshQuery.carEnd" clearable :placeholder="t('ground.acv.role', '端位')"><el-option label="CT" value="CT" /><el-option label="CW" value="CW" /></el-select><el-select v-model="acMeshQuery.dataStatus" clearable :placeholder="t('ground.v2.data_state', '数据状态')"><el-option v-for="state in ['fresh', 'recent', 'stale', 'unknown', 'error', 'no_data']" :key="state" :label="state" :value="state" /></el-select><el-select v-model="acMeshQuery.matchStatus" clearable :placeholder="t('ground.acv.match', '匹配状态')"><el-option :label="t('ground.acv.matched', '已匹配')" value="matched" /><el-option :label="t('ground.v2.unmatched', '未匹配')" value="unmatched" /><el-option :label="t('ground.acv.conflict', '匹配冲突')" value="conflict" /></el-select><el-checkbox v-model="acMeshQuery.multiplePeers">{{ t('ground.acv.multi', '多个区间 AP') }}</el-checkbox><el-checkbox v-model="acMeshQuery.abnormalOnly">{{ t('ground.acv.only_abnormal', '仅异常') }}</el-checkbox></template><el-button type="primary" @click="queryMesh">{{ t('common.query', '查询') }}</el-button></div>
  <template v-if="view === 'station'">
    <el-empty v-if="!mrs.length" :description="t('ground.acv.empty', '暂无 MR 数据')" />
    <section v-for="[stationDirection, rows] in groups" :key="stationDirection" class="train-group"><button class="train-heading" @click="toggle(stationDirection)">{{ expanded.includes(stationDirection) ? '▾' : '▸' }} {{ stationDirection }} <span>{{ rows.length }} MR</span></button><div v-if="expanded.includes(stationDirection)" class="mr-rows"><article v-for="mr in rows" :key="mr.mr_id" class="mr-row" @click="openMr(mr)"><div class="mr-identity"><el-tag :type="mr.car_end === 'CT' ? 'primary' : 'warning'">{{ mr.car_end || 'MR' }}</el-tag><strong>{{ mr.mr_name }}</strong><small>{{ mr.train_no || '—' }} · {{ mr.resolved_ap || '—' }}</small></div><div><el-tag size="small" :type="stateType(mr.data_status)">{{ mr.data_status }}</el-tag><small>{{ mr.identity_status || 'unresolved' }}</small></div><div class="management"><strong>{{ mr.management_ip || '—' }}</strong><small>{{ (mr.management_ips || []).slice(1).join(' / ') }}</small></div><div class="peer-list"><span class="peer-count">{{ t('ground.acv.peer', '区间 AP') }} · {{ peers(mr).length }}</span><el-tag v-for="peer in peers(mr).slice(0, 2)" :key="peer.id" :type="stateType(peer.relation_status)" size="small">{{ peer.peer_ap_name || peer.peer_ap_mac || peer.bssid || '—' }} · {{ peer.rssi ?? '—' }}</el-tag><el-button v-if="peers(mr).length > 2" link type="primary" @click.stop="openMr(mr)">+{{ peers(mr).length - 2 }}</el-button><small v-if="!peers(mr).length">{{ t('ground.acv.no_peers', '暂无关联数据') }}</small></div><div><span>{{ mr.station || mr.resolved_ap_station || mr.section || '' }}</span><small>{{ mr.device_time || mr.last_seen_at || '—' }}</small></div><el-button link type="primary" @click.stop="openMr(mr)">{{ t('common.details', '详情') }}</el-button></article></div></section>
    <el-pagination v-model:current-page="acMeshQuery.mrPage" :page-size="acMeshQuery.pageSize" :total="acMeshTotals.mrs" layout="total, prev, pager, next" @current-change="loadAcMesh(false)" />
  </template>
  <template v-else-if="view === 'ap'"><el-empty v-if="!aps.length" :description="t('ground.acv.no_peers', '暂无关联数据')" /><article v-for="ap in aps" :key="ap.ap_key" class="ap-card" @click="openAp(ap)"><div><strong>{{ ap.ap_name || ap.mac || ap.ap_key }}</strong><small>{{ ap.mac }} · {{ ap.station || ap.section }}</small></div><el-tag>{{ new Set(ap.relations.map(link => link.mr_id)).size }} MR</el-tag><div class="peer-list"><el-tag v-for="relation in ap.relations.slice(0, 3)" :key="relation.id" :type="stateType(relation.relation_status)">{{ relation.mr_name }} · {{ relation.rssi ?? '—' }}</el-tag><span v-if="ap.relations.length > 3">+{{ ap.relations.length - 3 }}</span></div></article><el-pagination v-model:current-page="apPage" :page-size="acMeshQuery.pageSize" :total="apTotal" layout="total, prev, pager, next" @current-change="loadAps" /></template>
  <template v-else><NcDataTable table-id="ground-ac-snapshots" route-key="ground-ac" :data="snapshots" :columns="snapshotColumns" row-key="id" compact @row-click="openSnapshot" /><el-pagination v-model:current-page="acMeshQuery.snapshotPage" :page-size="acMeshQuery.pageSize" :total="acMeshTotals.snapshots" layout="total, prev, pager, next" @current-change="loadAcMesh(false)" /><pre v-if="rawTail?.available" class="raw-tail">{{ rawTail.lines.join('\n') }}</pre></template>
  <NcFloatingWindow :model-value="drawer" :title="detail?.mr.mr_name || selectedAp?.ap_name || t('ground.acv.details', 'MR / AP 关联详情')" @close="closeDrawer" initial-position="right" window-id="mesh-link-record" route-key="mesh-link-record" :preferred-width="1000"><div class="floating-record-content"><div v-loading="loadingDetail" class="drawer-content"><template v-if="detail"><div class="detail-identity"><el-tag>{{ detail.mr.car_end || 'MR' }}</el-tag><strong>{{ detail.mr.mr_name }}</strong><code>{{ detail.mr.mr_id }}</code><p>{{ (detail.mr.management_ips || [detail.mr.management_ip]).join(' / ') }}</p><p>{{ t('ground.acv.resolved_ap', '解析后 AP') }}：{{ detail.mr.resolved_ap || '—' }} · {{ detail.mr.identity_status }}</p><p>{{ detail.mr.resolved_ap_station || detail.mr.resolved_ap_section || '' }}</p><el-tag :type="stateType(detail.mr.data_status)">{{ detail.mr.data_status }}</el-tag></div><h3>{{ t('ground.acv.current_peers', '当前快照关联') }} ({{ detail.current_links.length }})</h3><NcDataTable table-id="ground-ac-current-peers" route-key="ground-ac" :data="detail.current_links.slice((peerPage-1)*20, peerPage*20)" :columns="columns" row-key="id" compact /><el-pagination v-model:current-page="peerPage" :page-size="20" :total="detail.current_links.length" layout="total, prev, pager, next" /><h3>{{ t('ground.acv.rssi', 'RSSI 观测趋势') }}</h3><div class="mesh-filters"><el-select v-model="minutes" @change="customRange = null; historyPage = 1; openMr(detail.mr, false)"><el-option v-for="count in [10, 30, 60]" :key="count" :value="count" :label="`${count} min`" /></el-select><el-date-picker v-model="customRange" type="datetimerange" value-format="YYYY-MM-DD HH:mm:ss" @change="historyPage = 1; openMr(detail.mr, false)" /></div><AcMeshRssiChart v-if="detail.history_links.length" :rows="detail.history_links" :active="drawer" /><el-empty v-else :description="t('ground.acv.no_history', '所选时间内没有历史观测')" /><p class="muted">{{ detail.history_note }} {{ t('ground.acv.paged_history', '图表仅展示当前历史页的实际观测，切页查看其余记录。') }}</p><h3>{{ t('ground.acv.history', '历史关联观测') }}</h3><NcDataTable table-id="ground-ac-history-peers" route-key="ground-ac" :data="detail.history_links" :columns="columns" row-key="id" compact /><el-pagination v-model:current-page="historyPage" :page-size="100" :total="detail.history_total" layout="total, prev, pager, next" @current-change="openMr(detail.mr, false)" /><h3>{{ t('ground.acv.events', '已有事件记录') }}</h3><pre class="raw-tail">{{ JSON.stringify(detail.recent_events, null, 2) }}</pre><h3>{{ t('ground.acv.raw', '快照与解析结果') }}</h3><el-button v-for="id in [...new Set(detail.current_links.map(link => link.snapshot_id))]" :key="id" @click="openSnapshot({ id } as AcMeshSnapshot)">{{ t('ground.acv.snapshots', '数据快照') }} #{{ id }}</el-button></template><template v-if="selectedAp"><h3>{{ selectedAp.ap_name }}</h3><p>{{ selectedAp.mac }} · {{ selectedAp.station || selectedAp.section }}</p><NcDataTable table-id="ground-ac-reverse-peers" route-key="ground-ac" :data="selectedAp.relations.slice((peerPage-1)*20, peerPage*20)" :columns="[{ key: 'mr_name', label: 'MR', minWidth: 160 }, ...columns]" row-key="id" compact /><el-pagination v-model:current-page="peerPage" :page-size="20" :total="selectedAp.relations.length" layout="total, prev, pager, next" /></template><template v-if="selectedSnapshot"><h3>{{ t('ground.acv.snapshots', '数据快照') }} #{{ selectedSnapshot.snapshot.id }}</h3><pre class="raw-tail">{{ JSON.stringify(selectedSnapshot.snapshot, null, 2) }}</pre><NcDataTable table-id="ground-ac-snapshot-peers" route-key="ground-ac" :data="selectedSnapshot.links" :columns="[{ key: 'mr_name', label: 'MR', minWidth: 160 }, ...columns]" row-key="id" compact /><pre v-if="snapshotRaw?.available" class="raw-tail">{{ snapshotRaw.lines.join('\n') }}</pre><el-empty v-else :description="snapshotRaw?.message || t('ground.v2.ac_no_raw_tail', '暂无原始尾部')" /></template></div></div></NcFloatingWindow>
</section>
</template>
<style scoped>
.mesh-page{display:flex;flex-direction:column;gap:14px;min-width:0}.page-heading,.controller-actions,.data-bar,.mesh-filters{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.page-heading{justify-content:space-between}.page-heading h2{margin:3px 0}.eyebrow{margin:0;color:var(--el-color-primary);font-size:12px;font-weight:700}.controller-actions .el-select{width:270px}.metric-grid{display:grid;grid-template-columns:repeat(6,minmax(110px,1fr));gap:12px}.metric-grid article{border:1px solid var(--el-border-color-lighter);border-radius:8px;padding:14px;background:var(--el-bg-color)}.metric-grid strong{display:block;font-size:25px;margin-top:8px}.metric-grid span,.muted,.data-bar{font-size:12px;color:var(--el-text-color-secondary)}.good{color:var(--el-color-success)}.data-bar{padding:10px;background:var(--el-fill-color-light);border-radius:6px}.mesh-filters .el-input{width:180px}.mesh-filters .el-input:first-child{width:300px}.mesh-filters .el-select{width:130px}.train-group{border:1px solid var(--el-border-color-lighter);border-radius:8px;overflow:hidden}.train-heading{width:100%;border:0;padding:10px 14px;text-align:left;background:var(--el-fill-color-light);color:var(--el-text-color-primary);font-weight:600;cursor:pointer}.train-heading span{margin-left:12px;color:var(--el-text-color-secondary)}.mr-row{display:grid;grid-template-columns:minmax(165px,1.1fr) 95px 150px minmax(230px,2fr) minmax(130px,1fr) 45px;gap:14px;align-items:center;padding:14px;cursor:pointer;background:var(--el-bg-color)}.mr-row+.mr-row{border-top:1px solid var(--el-border-color-lighter)}.mr-row:hover{background:var(--el-fill-color-light)}.mr-identity{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.mr-identity small{flex-basis:100%;padding-left:44px}.mr-row small,.ap-card small{display:block;font-size:12px;color:var(--el-text-color-secondary);margin-top:5px;overflow-wrap:anywhere}.peer-list{display:flex;gap:6px;align-items:center;flex-wrap:wrap;min-width:0}.peer-list .el-tag{max-width:100%;height:auto;white-space:normal}.peer-count{font-size:12px;flex-basis:100%;color:var(--el-text-color-secondary)}.management{font-size:13px}.ap-card{display:flex;gap:20px;align-items:center;padding:16px;border:1px solid var(--el-border-color-lighter);border-radius:8px;cursor:pointer}.drawer-content{min-height:180px}.detail-identity{padding:14px;border-radius:8px;background:var(--el-fill-color-light)}.detail-identity strong{margin:0 10px}.detail-identity code{display:block;margin-top:10px;overflow-wrap:anywhere}.raw-tail{max-height:300px;overflow:auto;background:var(--el-fill-color-light);padding:12px;font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}.history-panel{display:flex;flex-direction:column;gap:8px}.history-title{font-weight:700}.history-item{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:10px;border:1px solid var(--el-border-color-lighter);border-radius:6px}.history-meta{color:var(--el-text-color-secondary);font-size:12px}.raw-evidence{flex:1 1 100%;max-height:260px;overflow:auto;margin:4px 0 0;padding:10px;background:var(--el-fill-color-light);white-space:pre-wrap}:deep(.el-drawer__body){overflow:auto}:deep(.el-pagination){flex-wrap:wrap;margin-top:6px}@media(max-width:1200px){.metric-grid{grid-template-columns:repeat(3,1fr)}.mr-row{grid-template-columns:170px 90px 140px 1fr}.mr-row>div:nth-last-child(2){grid-column:1/4}.mr-row>.el-button{justify-self:end}}@media(max-width:650px){.metric-grid{grid-template-columns:repeat(2,1fr)}.mr-row{grid-template-columns:1fr 1fr}.mr-row>div:nth-last-child(2){grid-column:auto}.controller-actions .el-select,.mesh-filters .el-input:first-child{width:100%}.ap-card{flex-wrap:wrap}}
</style>

<style scoped>
.floating-record-content { flex: 1; min-width: 0; min-height: 0; overflow: auto; }
</style>
