<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import type { HistoryV2Event } from '../../types/historyV2'
const props = defineProps<{event: HistoryV2Event; siteId: string}>()
interface Evidence {
  site_id: string; link_id: number; session_id: string; snapshot_id: number
  train_id: string | null; car_end_label: string | null; ac_time: string | null; resolution: string
  entity_id: string | null; section: string | null; identity_source: string | null; identity_revision: number | null
}
type ArchiveSectionLabelStatus = 'archive_label_only' | 'archive_labels_disagree' | 'archive_label_missing'
interface VehicleApContext extends Evidence {
  source_type: 'AC_MESH_LINK_ARCHIVE'
  section_label_status?: ArchiveSectionLabelStatus
  items: Array<{
    link_id: number; car_end_label: string | null; link_status: string | null; rssi: number | null
    scope_status: 'same_mapping' | 'other_mapping' | 'unlocated'
    section_label?: string | null; section_label_status?: ArchiveSectionLabelStatus
    ap_identity_status?: 'archive_match_without_label'
  }>
  truncated: boolean
}
const scope = computed(() => {
  const d = props.event.details
  if (!props.siteId || d?.archive_site !== props.siteId || !Number.isSafeInteger(d.link_id)
      || !Number.isSafeInteger(d.snapshot_id) || Number(d.link_id) < 1 || Number(d.snapshot_id) < 1
      || typeof d.session_id !== 'string' || !d.session_id) return null
  return { site: props.siteId, link: Number(d.link_id), session: d.session_id, snapshot: Number(d.snapshot_id),
    train: d.observed_train_id, clock: d.ac_time_as_stored }
})
const record = ref<Evidence | null>(null), reason = ref(''), loading = ref(false)
const vehicleContext = ref<VehicleApContext | null>(null)
type ScopeFilter = 'all' | VehicleApContext['items'][number]['scope_status']
const scopeFilter = ref<ScopeFilter>('all')
const vehicleItems = computed(() => vehicleContext.value?.items ?? [])
const scopeCounts = computed(() => {
  const counts: Record<ScopeFilter, number> = {
    all: vehicleItems.value.length, same_mapping: 0, other_mapping: 0, unlocated: 0,
  }
  for (const item of vehicleItems.value) counts[item.scope_status] += 1
  return counts
})
const visibleVehicleItems = computed(() => scopeFilter.value === 'all'
  ? vehicleItems.value
  : vehicleItems.value.filter(item => item.scope_status === scopeFilter.value))
const contextLoading = ref(false)
const contextError = ref('')
let controller: AbortController | null = null
let contextController: AbortController | null = null
function resetVehicleContext() {
  contextController?.abort()
  vehicleContext.value = null
  scopeFilter.value = 'all'
  contextError.value = ''
  contextLoading.value = false
}

watch(scope, () => {
  controller?.abort()
  record.value = null
  reason.value = ''
  loading.value = false
  resetVehicleContext()
}, { flush: 'sync' })
onBeforeUnmount(() => {
  controller?.abort()
  contextController?.abort()
})
async function inspect() {
  const key = scope.value
  if (!key || loading.value) return
  controller?.abort()
  const signal = (controller = new AbortController()).signal
  resetVehicleContext()
  loading.value = true; reason.value = ''; record.value = null
  try {
    const query = new URLSearchParams({expected_site_id: key.site, snapshot_id: String(key.snapshot), session_id: key.session})
    const data = await apiRequest<Evidence>(`/api/ac-management/mesh-links/archive/links/${key.link}/ap-evidence?${query}`, {signal, cache: 'no-store'})
    if (signal.aborted || scope.value !== key) return
    if (data.site_id !== key.site || data.link_id !== key.link || data.session_id !== key.session ||
        data.snapshot_id !== key.snapshot || (data.train_id ?? '') !== key.train || (data.ac_time ?? '') !== key.clock)
      throw new Error('归档记录已变化，请重新查询')
    record.value = data
  } catch (error) {
    if (!signal.aborted) reason.value = error instanceof Error ? error.message : '证据不可用'
  } finally { if (!signal.aborted) loading.value = false }
}
const matched = computed(() => record.value?.resolution === 'matched' && !!record.value.entity_id
  && !!record.value.identity_source && Number.isSafeInteger(record.value.identity_revision) && Number(record.value.identity_revision) > 0)
const canInspectVehicle = computed(() => matched.value && !!record.value?.train_id
  && !!record.value.ac_time && !!record.value.section)
const vehicleScopeLabels: Record<VehicleApContext['items'][number]['scope_status'], string> = {
  same_mapping: '与锚点同一归档 AP 映射及标签',
  other_mapping: '不同归档映射或标签，不计入锚点范围',
  unlocated: '未定位，不归入此 AP 或区间标签',
}

function vehicleScopeEvidence(item: VehicleApContext['items'][number]): string {
  if (item.scope_status === 'unlocated' && item.section_label_status === 'archive_label_missing'
      && item.ap_identity_status === 'archive_match_without_label')
    return '归档 AP 身份已匹配，未记录区间标签；不计入锚点范围'
  return vehicleScopeLabels[item.scope_status]
}

function sectionLabelEvidence(item: VehicleApContext['items'][number]): string {
  const label = typeof item.section_label === 'string' && item.section_label ? item.section_label : ''
  switch (item.section_label_status) {
    case 'archive_labels_disagree': return label ? `${label} · 同一 AP 的归档标签不一致` : '标签证据不足'
    case 'archive_label_only': return label ? `${label} · 仅有归档标签` : '标签证据不足'
    case 'archive_label_missing': return '未记录可用标签'
    default: return '未返回逐行标签证据'
  }
}

async function inspectVehicleContext() {
  const key = scope.value
  const anchor = record.value
  if (!canInspectVehicle.value || !key || !anchor || contextLoading.value) return
  resetVehicleContext()
  const signal = (contextController = new AbortController()).signal
  contextLoading.value = true
  try {
    const query = new URLSearchParams({ expected_site_id: key.site, snapshot_id: String(key.snapshot), session_id: key.session })
    const data = await apiRequest<VehicleApContext>(
      `/api/ac-management/mesh-links/archive/links/${key.link}/vehicle-ap-context?${query}`, { signal, cache: 'no-store' },
    )
    if (signal.aborted || scope.value !== key || record.value !== anchor) return
    if (data.source_type !== 'AC_MESH_LINK_ARCHIVE' || data.site_id !== anchor.site_id || data.link_id !== anchor.link_id
        || data.snapshot_id !== anchor.snapshot_id || data.session_id !== anchor.session_id || data.train_id !== anchor.train_id
        || data.ac_time !== anchor.ac_time || data.resolution !== 'matched' || data.entity_id !== anchor.entity_id
        || data.identity_source !== anchor.identity_source || data.identity_revision !== anchor.identity_revision
        || data.section !== anchor.section || !Array.isArray(data.items) || data.items.length > 100
        || data.items.some(item => !Number.isSafeInteger(item?.link_id) || item.link_id < 1
          || !Object.hasOwn(vehicleScopeLabels, item.scope_status))
        || new Set(data.items.map(item => item.link_id)).size !== data.items.length) {
      throw new Error('车辆链路范围或映射证据已变化，请重新读取此事件')
    }
    vehicleContext.value = data
  } catch (error) {
    if (!signal.aborted) contextError.value = error instanceof Error ? error.message : '车辆链路证据不可用'
  } finally {
    if (!signal.aborted) contextLoading.value = false
  }
}
const labels: Record<string, string> = {ambiguous:'存在多个身份候选', invalid:'标识无效', unresolved:'未匹配', incomplete:'匹配证据不完整', not_recorded:'归档未记录身份映射'}
</script>
<template>
  <section aria-label="归档 AP 身份证据">
    <button v-if="scope" type="button" :disabled="loading" @click="inspect">查看该条链路的 AP 身份证据</button>
    <p v-else>无同局点归档引用，不能确认 AP 身份。</p>
    <p v-if="loading">正在读取该条归档链路…</p><p v-if="reason" role="alert">{{ reason }}</p>
    <template v-if="record">
      <p>归档列车标识：{{ record.train_id || '未记录' }} · 端别：{{ record.car_end_label || '未明确' }}</p>
      <p v-if="matched">AP 实体：{{ record.entity_id }} · 映射来源：{{ record.identity_source }} · 身份修订：{{ record.identity_revision }} · 当时的区间标签：{{ record.section || '未记录' }}</p>
      <p v-else>AP 身份未确认：{{ labels[record.resolution] || '证据不足' }}。</p>
      <button v-if="canInspectVehicle" type="button" :disabled="contextLoading" @click="inspectVehicleContext">查看该车同批链路</button>
      <p v-else>未取得同一条记录的车辆、AP 与区间证据，不能展开车辆链路。</p>
    </template>
    <p v-if="contextLoading">正在读取同一 AC 快照中的车辆记录…</p>
    <p v-if="contextError" role="alert">{{ contextError }}</p>
    <div v-if="vehicleContext" aria-label="同批车辆链路">
      <h4>{{ vehicleContext.train_id }} · {{ vehicleContext.entity_id }}</h4>
      <p>锚点归档标签：{{ vehicleContext.section }} · 工程区间未确认。</p>
      <p v-if="vehicleContext.section_label_status === 'archive_labels_disagree'" role="status">同一 AP 在已返回记录中的归档标签不一致，不能确认工程区间归属。</p>
      <p>AC 原样时间：{{ vehicleContext.ac_time }}。仅比较同快照的链路观测，不代表经过次数、切换或丢包。</p>
      <p v-if="vehicleContext.truncated">只显示前 100 条该车辆记录；筛选不包含未返回的记录。</p>
      <label>链路证据范围
        <select v-model="scopeFilter" aria-label="链路证据范围">
          <option value="all">全部已返回（{{ scopeCounts.all }}）</option>
          <option value="same_mapping">同一归档 AP 映射及标签（{{ scopeCounts.same_mapping }}）</option>
          <option value="other_mapping">其他归档映射或标签（{{ scopeCounts.other_mapping }}）</option>
          <option value="unlocated">未定位（{{ scopeCounts.unlocated }}）</option>
        </select>
      </label>
      <p aria-live="polite">显示 {{ visibleVehicleItems.length }} / {{ scopeCounts.all }} 条已返回链路观测。</p>
      <p v-if="!visibleVehicleItems.length">此范围在已返回记录中没有链路观测。</p>
      <table v-else>
        <thead><tr><th scope="col">归档行</th><th scope="col">端别</th><th scope="col">链路状态</th><th scope="col">RSSI 原值</th><th scope="col">范围证据</th><th scope="col">归档区间标签证据</th></tr></thead>
        <tbody><tr v-for="item in visibleVehicleItems" :key="item.link_id">
          <td>{{ item.link_id }}</td><td>{{ item.car_end_label || '未明确' }}</td><td>{{ item.link_status || '未记录' }}</td>
          <td>{{ item.rssi ?? '未记录' }}</td><td>{{ vehicleScopeEvidence(item) }}</td>
          <td>{{ sectionLabelEvidence(item) }}</td>
        </tr></tbody>
      </table>
    </div>
  </section>
</template>
