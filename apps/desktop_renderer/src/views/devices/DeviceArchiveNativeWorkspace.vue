<script setup lang="ts">
// Integer-native body of the original archive workspace. Reuse its mature
// layout, group tree, table, detail drawer and the same authenticated catalog
// read path as device management; no legacy device/archive API.
import FitApControllerRegistration from './FitApControllerRegistration.vue'
import FitApMacPeriodEditor from './FitApMacPeriodEditor.vue'
import FitApControllerHistory from './FitApControllerHistory.vue'
import DevicePortRegistration from './DevicePortRegistration.vue'
import DeviceOrganizationHistory from './DeviceOrganizationHistory.vue'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Download, Refresh, Search, View, Edit } from '@element-plus/icons-vue'
import { downloadBackendResource } from '../../platform/runtime'
import { exportDefinition } from '../../platform/exportActionRegistry'
import { ApiRequestError } from '../../api/client'
import { getArchiveMetadata, putArchiveMetadata, type DeviceArchiveMetadata } from '../../api/v2DeviceArchiveMetadata'
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { useDeviceInventory } from './useDeviceInventory'
import type { InventoryDevice } from '../../api/v2DeviceInventory'
import { identity, scopedDeviceArchiveRoute, supportsManagementAddressChange } from './deviceInventoryIdentity'
import { useRouter } from 'vue-router'
import DeviceGroupPanel from './DeviceGroupPanel.vue'
import PeerSourceEnrollmentPanel from './PeerSourceEnrollmentPanel.vue'
import SwitchManagementAddressHistory from './SwitchManagementAddressHistory.vue'
import { getV2CollectionHistory, getV2CollectionHistoryRawEvidence, getV2PersistedTaskRawEvidence, type V2CollectionHistoryItem, type V2CollectionHistoryOperation } from '../../api/v2CollectionHistory'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { readPersistedTaskHistory, taskHistoryOperations, taskHistoryStates } from '../../api/v2PersistentTaskHistory'

const props = defineProps<{ expectedSiteId: string; expectedLaunchId: string; siteName: string; focusedDeviceId?:string;archiveEditable?:boolean; enrolledHistoryRead?:boolean;portCreateEnabled?:boolean;fitApControllerCreateEnabled?:boolean;fitApControllerReplaceEnabled?:boolean }>()
const {
  rows, tree, names, group, kind, size, page, next, loading, loaded, error, organizationError, selected, detail, detailLoading, detailError,
  load, loadOrganizations, searchDevices, searchInput, search, selectGroup, previousPage, nextPage, showDetail, closeDetail,
} = useDeviceInventory(props, true)
const router=useRouter()
function closeArchiveDetail(){ if(props.focusedDeviceId) void router.push({name:'device-archives'}); else closeDetail() }
const kinds: Record<string, string> = { switch: '交换机', ac: '无线控制器 AC', fit_ap: 'FIT-AP', mr: 'MR', other: '其他设备' }
const organizationName = (row: InventoryDevice) => row.org_id === null ? '未分组' : names.value.get(identity(row.org_id)) ?? '组织待核实'
const replacementLinks = computed(() => {
  const record = detail.value
  if (!record?.replacements || record.device.kind === 'fit_ap') return []
  try {
    const current = identity(record.device.device_id)
    if (current !== selected.value) return []
    const predecessor = identity(record.replacements.predecessor_id)
    const successor = identity(record.replacements.successor_id)
    if ((predecessor && BigInt(predecessor) >= BigInt(current))
      || (successor && (!record.device.retired || BigInt(successor) <= BigInt(current)))) return []
    return [{ label: '更换前', id: predecessor }, { label: '更换后', id: successor }]
      .filter(link => link.id)
      .map(link => ({ ...link, to: scopedDeviceArchiveRoute(props.expectedSiteId, link.id) }))
  } catch {
    return []
  }
})
const archiveColumns: NcTableColumn<InventoryDevice>[] = [
  { key: 'name', label: '设备名称', valueType: 'name', fixed: 'left', minWidth: 196, stretch: 'priority' },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', minWidth: 142, displayValue: row => row.primary_address ?? '未登记' },
  { key: 'backup_address', label: '备用地址', valueType: 'ip', minWidth: 142, displayValue: row => row.backup_address ?? '未登记' },
  { key: 'kind', label: '设备类型', valueType: 'text', displayValue: row => kinds[row.kind] ?? row.kind },
  { key: 'organization', label: '组织归属', valueType: 'text', displayValue: organizationName },
  { key: 'retired', label: '资源状态', valueType: 'status', cellKind: 'tag' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['查看档案'], width: 108, fixed: 'right' },
]

const archiveMetadata = ref<DeviceArchiveMetadata|null>()
const archiveMetadataBusy = ref(false)
const archiveMetadataSaving = ref(false)
const archiveMetadataError = ref('')
const metadataEditor = ref(false)
const metadataForm = reactive({vendor:'',model:'',serial:''})
let archiveMetadataRead:AbortController|undefined
let archiveMetadataRevision=0
const archiveMetadataKey=computed(()=>[props.expectedSiteId,props.expectedLaunchId,selected.value].join(':'))
const metadataScope=()=>({siteId:props.expectedSiteId,launchId:props.expectedLaunchId,deviceId:selected.value})
function invalidateArchiveMetadata() {
  archiveMetadataRevision++
  archiveMetadataRead?.abort()
  archiveMetadataRead=undefined;archiveMetadata.value=undefined;archiveMetadataError.value=''
  archiveMetadataBusy.value=archiveMetadataSaving.value=metadataEditor.value=false
}
async function loadArchiveMetadata() {
  if (!selected.value) return
  invalidateArchiveMetadata()
  const revision=archiveMetadataRevision, key=archiveMetadataKey.value, scope=metadataScope()
  const request=archiveMetadataRead=new AbortController()
  archiveMetadataBusy.value=true
  try {
    const result=await getArchiveMetadata(scope,request.signal)
    if(!request.signal.aborted && revision===archiveMetadataRevision && key===archiveMetadataKey.value) archiveMetadata.value=result
  } catch {
    if(!request.signal.aborted && revision===archiveMetadataRevision) archiveMetadataError.value='设备资料未能核实，请重试。'
  } finally { if(request===archiveMetadataRead) {archiveMetadataRead=undefined;archiveMetadataBusy.value=false} }
}
watch(archiveMetadataKey,()=>{void loadArchiveMetadata();if(!selected.value)invalidateArchiveMetadata()},{flush:'sync',immediate:true})
onBeforeUnmount(invalidateArchiveMetadata)
const canEditArchiveMetadata=computed(()=>Boolean(props.archiveEditable && detail.value && !detail.value.device.retired
  && identity(detail.value.device.device_id)===selected.value && archiveMetadata.value!==undefined && !archiveMetadataBusy.value && !archiveMetadataSaving.value))
function openMetadataEditor(){
  if(!canEditArchiveMetadata.value) return
  metadataForm.vendor=archiveMetadata.value?.vendor??''
  metadataForm.model=archiveMetadata.value?.model??''
  metadataForm.serial=archiveMetadata.value?.serial??''
  metadataEditor.value=true
}
const metadataDraft=computed(()=>({vendor:metadataForm.vendor.trim()||null,model:metadataForm.model.trim()||null,serial:metadataForm.serial.trim()||null}))
const metadataChanged=computed(()=> ['vendor','model','serial'].some(key=>{
  const field=key as 'vendor'|'model'|'serial'
  return metadataDraft.value[field] !== (archiveMetadata.value?.[field]??null)
}))
async function saveMetadata() {
  if(!canEditArchiveMetadata.value || !metadataEditor.value || !metadataChanged.value) return
  const values=metadataDraft.value
  if(Object.values(values).some(value=>value!==null&&(value.length>255||/[\x00-\x1f\x7f]/.test(value)))) {
    archiveMetadataError.value='请填写不含控制字符、最多255字的真实资料。';return
  }
  const scope=metadataScope(), revision=archiveMetadataRevision, key=archiveMetadataKey.value
  const payload={...values,expected_updated_at_ns:archiveMetadata.value?.updated_at_ns??null}
  archiveMetadataSaving.value=true
  archiveMetadataError.value=''
  try {
    const saved=await putArchiveMetadata(scope,payload)
    if (revision!==archiveMetadataRevision||key!==archiveMetadataKey.value) return
    const current=await getArchiveMetadata(scope)
    if (revision!==archiveMetadataRevision||key!==archiveMetadataKey.value) return
    if(!saved||!current||saved.updated_at_ns!==current.updated_at_ns||Object.entries(values).some(([k,v])=>current[k as keyof typeof values]!==v)) {
      throw new Error('设备档案保存读回不一致')
    }
    archiveMetadata.value=current
    metadataEditor.value=false
  } catch (cause) {
    if(revision===archiveMetadataRevision&&key===archiveMetadataKey.value) {
      if (cause instanceof ApiRequestError && cause.status === 409 && cause.code === 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED') {
        archiveMetadataError.value = '基础资料超过快照容量上限，档案变更未保存。'
        return
      }
      archiveMetadataError.value='设备资料保存未能确认；请重新读取，不要覆盖其他变更。'
      metadataEditor.value=false
      archiveMetadata.value=undefined
    }
  } finally { if(revision===archiveMetadataRevision&&key===archiveMetadataKey.value) archiveMetadataSaving.value=false }
}
const diagnosticHistory = { value: 'DEVICE_DIAGNOSTIC' as const, label: '设备诊断' }
const configHistory = { value: 'CONFIG_SNAPSHOT' as const, label: taskHistoryOperations.CONFIG_SNAPSHOT }
const operations: Record<string, { value: V2CollectionHistoryOperation; label: string }[]> = {
  switch: [{ value: 'SWITCH_PORT_INVENTORY', label: '交换机端口' }, { value: 'SWITCH_LLDP', label: 'LLDP 邻居' }, diagnosticHistory, configHistory],
  ac: [{ value: 'AC_FIT_AP_RESOURCES', label: 'AC/FIT-AP 资源' }, { value: 'AC_MESH_LINK', label: 'AC Mesh-Link' }, diagnosticHistory, configHistory],
  fit_ap: [{ value: 'FIT_AP_OPTICAL', label: 'AP 光衰' }],
  mr: [{ value: 'MR_MESH_LINK', label: 'MR Mesh-Link' }, diagnosticHistory],
}
const historyChoices = computed(() => {
  const deviceOperations = operations[detail.value?.device.kind ?? ''] ?? []
  return [{ value: 'HEARTBEAT' as const, label: 'Heartbeat' },
    ...deviceOperations.filter(({ value }) => value !== 'CONFIG_SNAPSHOT' || props.enrolledHistoryRead)]
})
const historyAddress = ref('')
const historyOperation = ref<V2CollectionHistoryOperation>('HEARTBEAT')
const addressChoices = computed(() => (detail.value?.addresses.items || []).filter(a => ['PRIMARY', 'BACKUP'].includes(a.role)))
interface ArchiveHistoryItem {
  taskId: string
  sessionId: string
  recordedAtNs: string | null
  label: string
  factCount: number | null
  receipt: string | null
}
const historyItems = ref<ArchiveHistoryItem[]>([])
const historyState = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const historyError = ref('')
const historyMore = ref(false)
let persistedCursor: IntegerWireId | null = null
const rawPreview = ref<{ bytes: number; text: string; truncated: boolean }>()
const rawBusy = ref(false)
const savingRaw = ref('')
const rawSaveNotice = ref('')
let historyRequest: AbortController | undefined
let rawRequest: AbortController | undefined
let rawSaveRevision = 0
const historyKey = computed(() => [props.expectedSiteId, props.expectedLaunchId, selected.value, historyAddress.value, historyOperation.value].join(':'))
const outcomeLabels: Record<V2CollectionHistoryItem['outcome'], string> = {
  OBSERVED: '已发布', RAW_ONLY: '原始数据已保存', FAILED: '失败', CANCELLED: '取消', DRAIN_UNCONFIRMED: '结束未确认',
}
function time(value: string): string {
  const text = identity(value)
  const instant = new Date(Number(BigInt(text) / 1000000n))
  return instant.toLocaleString()
}
function resetEvidence(preserveHistory = false) {
  rawSaveRevision++
  savingRaw.value = ''
  historyRequest?.abort()
  rawRequest?.abort()
  historyRequest = rawRequest = undefined
  if (!preserveHistory) historyItems.value = []
  historyState.value = 'idle'
  historyError.value = ''
  historyMore.value = false
  persistedCursor = null
  rawPreview.value = undefined
  rawBusy.value = false
  rawSaveNotice.value = ''
}
watch(() => [props.expectedSiteId, props.expectedLaunchId, selected.value], () => {
  historyAddress.value = ''
  historyOperation.value = 'HEARTBEAT'
  resetEvidence()
}, { flush: 'sync' })
watch(historyKey, () => resetEvidence(), { flush: 'sync' })
watch(addressChoices, choices => {
  if (choices.length === 1 && !historyAddress.value) historyAddress.value = identity(choices[0].address_id)
})
onBeforeUnmount(resetEvidence)
function currentTarget() {
  const device = detail.value?.device
  const address = addressChoices.value.find(item => identity(item.address_id) === historyAddress.value)
  if (!device || !address || identity(device.device_id) !== selected.value
    || !historyChoices.value.some(item => item.value === historyOperation.value)) return undefined
  if (address.role !== 'PRIMARY' && address.role !== 'BACKUP') return undefined
  return {
    collection: { siteId: props.expectedSiteId, launchId: props.expectedLaunchId, deviceId: selected.value,
      addressId: historyAddress.value, operation: historyOperation.value, role: address.role },
    persisted: { deviceId: device.device_id, addressId: address.address_id, role: address.role },
  } as const
}
function refresh() { void loadOrganizations(); void load(true) }
const pendingSearch = computed(() => searchInput.value.trim() !== search.value)
const exportBusy = ref(false)
const exportMessage = ref('')
const exportFilter = computed(() => [props.expectedSiteId, props.expectedLaunchId, group.value, kind.value, search.value].join(':'))
watch(exportFilter, () => { exportMessage.value = '' }, { flush: 'sync' })
async function exportArchive(format: 'csv' | 'xlsx' = 'csv') {
  if (pendingSearch.value || exportBusy.value || loading.value || !loaded.value || error.value || !rows.value.length) return
  const scope = exportFilter.value
  const query: Record<string, string> = { site_id: props.expectedSiteId, requested_launch_id: props.expectedLaunchId }
  if (format === 'xlsx') query.format = format
  if (group.value === '__ungrouped__') query.unassigned = 'true'
  else if (group.value) query.org_id = group.value
  if (kind.value) query.kind = kind.value
  if (search.value) query.search = search.value
  exportBusy.value = true
  exportMessage.value = ''
  try {
    const definition = exportDefinition(format === 'xlsx' ? 'devices.archive_xlsx' : 'devices.csv')
    const result = await downloadBackendResource({ apiPath: '/api/v2/integer/catalog/device-archive/export', query,
      suggestedName: `NetConsole-V2-设备档案.${format}`, filters: definition.filters })
    if (scope !== exportFilter.value) return
    if (result.status === 'saved') exportMessage.value = `已保存当前筛选范围的基础档案 ${format.toUpperCase()}。`
    else if (result.status === 'started') exportMessage.value = '已开始下载当前筛选范围。'
    else if (result.status === 'failed') exportMessage.value = `档案 ${format.toUpperCase()} 导出失败；如范围超过 5000 台，请缩小筛选。`
  } catch { if (scope === exportFilter.value) exportMessage.value = `档案 ${format.toUpperCase()} 导出失败，未确认保存。` }
  finally { exportBusy.value = false }
}


function usesPersistedArchiveHistory(operation: V2CollectionHistoryOperation) {
  return operation === 'SWITCH_LLDP' || operation === 'SWITCH_PORT_INVENTORY' || operation === 'DEVICE_DIAGNOSTIC'
    || props.enrolledHistoryRead && (
      operation === 'AC_FIT_AP_RESOURCES' || operation === 'AC_MESH_LINK'
      || operation === 'MR_MESH_LINK' || operation === 'FIT_AP_OPTICAL' || operation === 'CONFIG_SNAPSHOT'
    )
}

async function loadHistory(nextPage = false) {
  const selection = currentTarget()
  if (!selection || historyState.value === 'loading') return
  const target = selection.collection
  const last = nextPage ? historyItems.value.at(-1) : undefined
  const persisted = usesPersistedArchiveHistory(target.operation)
  const cursor = nextPage ? persistedCursor : null
  if (nextPage && (!historyMore.value || (persisted ? cursor === null : !last?.recordedAtNs))) return
  const previousItems = nextPage ? [...historyItems.value] : []
  const key = historyKey.value
  const retained = nextPage && historyState.value === 'ready'
  const previousCursor = persistedCursor
  const previousMore = historyMore.value
  const previousRaw = rawPreview.value
  resetEvidence(retained)
  const request = historyRequest = new AbortController()
  historyState.value = 'loading'
  const stillCurrent = () => !request.signal.aborted && historyRequest === request && key === historyKey.value
  try {
    if (persisted) {
      const { siteId, launchId } = target
      const page = await readPersistedTaskHistory({ siteId, launchId }, {
        operation: target.operation, state: '', cursor, target: selection.persisted, signal: request.signal,
      })
      if (!stillCurrent()) return
      historyItems.value = [...previousItems, ...page.items.map(row => ({
        taskId: identity(row.task_id), sessionId: identity(row.session_id),
        recordedAtNs: row.completed_at_ns === null ? null : identity(row.completed_at_ns),
        label: row.outcome && Object.hasOwn(outcomeLabels, row.outcome)
          ? outcomeLabels[row.outcome as keyof typeof outcomeLabels] : taskHistoryStates[row.state],
        factCount: row.fact_count, receipt: row.raw_receipt_sha256 ?? null,
      }))]
      persistedCursor = page.next_cursor
      rawPreview.value = undefined
      historyMore.value = persistedCursor !== null
      historyState.value = 'ready'
      return
    }
    const result = await getV2CollectionHistory(target, {
      ...(last?.recordedAtNs ? { afterObservedAtNs: last.recordedAtNs, afterTaskId: last.taskId } : {}), limit: 20, signal: request.signal,
    })
    if (!stillCurrent()) return
    if (identity(result.site_id) !== target.siteId || result.launch_id !== target.launchId || result.operation !== target.operation
      || identity(result.device_id) !== target.deviceId || identity(result.address_id) !== target.addressId
      || result.evidence !== 'COMMITTED_RAW_AND_CURRENT_INDEX' || !Array.isArray(result.items) || result.items.length > 20) throw new Error('档案历史范围已变化')
    let previous = last?.recordedAtNs ? [BigInt(last.recordedAtNs), BigInt(last.taskId)] : [0n, 0n]
    for (const item of result.items) {
      const stamp = BigInt(identity(item.observed_at_ns)), task = BigInt(identity(item.task_id))
        if (identity(item.site_id) !== target.siteId || identity(item.device_id) !== target.deviceId || identity(item.address_id) !== target.addressId
        || item.role !== target.role || item.operation !== target.operation || !outcomeLabels[item.outcome]
        || (item.fact_count !== null && (!Number.isSafeInteger(item.fact_count) || item.fact_count < 0))
        || (item.raw_receipt_sha256 !== null && !/^[0-9a-f]{64}$/.test(item.raw_receipt_sha256))
        || stamp < previous[0] || stamp === previous[0] && task <= previous[1]) throw new Error('档案历史记录身份或时间无效')
      previous = [stamp, task]
    }
    historyItems.value = [...previousItems, ...result.items.map(item => ({
      taskId: identity(item.task_id), sessionId: identity(item.session_id), recordedAtNs: identity(item.observed_at_ns),
      label: outcomeLabels[item.outcome], factCount: item.fact_count, receipt: item.raw_receipt_sha256,
    }))]
    historyMore.value = result.next_cursor !== null && result.next_cursor !== undefined
    persistedCursor = null
    rawPreview.value = undefined
    historyState.value = 'ready'
  } catch {
    if (stillCurrent()) {
      if (retained) {
        persistedCursor = previousCursor
        historyMore.value = previousMore
        rawPreview.value = previousRaw
      }
      historyState.value = retained ? 'ready' : 'error'
      historyError.value = '此设备地址的采集档案不可读取或无法核实。'
    }
  }
}
async function readRaw(item: ArchiveHistoryItem) {
  const target = currentTarget()?.collection
  if (!target || historyState.value === 'loading' || rawBusy.value || !historyItems.value.includes(item) || !item.receipt) return
  const key = historyKey.value
  rawRequest?.abort()
  const request = rawRequest = new AbortController()
  rawBusy.value = true
  rawPreview.value = undefined
  historyError.value = ''
  try {
    const payload = usesPersistedArchiveHistory(target.operation)
      ? await getV2PersistedTaskRawEvidence({ siteId: target.siteId, launchId: target.launchId },
        item.taskId, item.sessionId, item.receipt, request.signal)
      : await getV2CollectionHistoryRawEvidence(target, item.taskId, item.receipt, request.signal)
    if (request.signal.aborted || rawRequest !== request || key !== historyKey.value) return
    rawPreview.value = { bytes: payload.byteLength, text: new TextDecoder().decode(payload.slice(0, 8192)), truncated: payload.byteLength > 8192 }
  } catch {
    if (!request.signal.aborted && rawRequest === request && key === historyKey.value) historyError.value = '原始证据未能核实，未显示。'
  } finally { if (rawRequest === request) { rawRequest = undefined; rawBusy.value = false } }
}
async function saveRaw(item: ArchiveHistoryItem) {
  const target = currentTarget()?.collection
  const { taskId: task, sessionId, receipt } = item
  if (!target || savingRaw.value || historyState.value === 'loading' || !historyItems.value.includes(item) || !receipt) return
  const key = historyKey.value
  const revision = ++rawSaveRevision
  const current = () => key === historyKey.value && historyItems.value.includes(item)
  savingRaw.value = task
  rawSaveNotice.value = ''
  historyError.value = ''
  try {
    const result = await downloadBackendResource({
      apiPath: `/api/v2/integer/tasks/history/${task}/raw`,
      query: { site_id: target.siteId, requested_launch_id: target.launchId, session_id: sessionId, receipt_sha256: receipt },
      suggestedName: `NetConsole-V2-${target.operation}-${task}.raw`,
    })
    if (!current()) return
    if (result.status === 'saved') rawSaveNotice.value = '已核验并保存完整原始证据。'
    else if (result.status === 'started') rawSaveNotice.value = '浏览器已开始下载原始证据。'
    else if (result.status === 'failed') historyError.value = '原始证据保存未确认，请重试。'
  } catch {
    if (current()) historyError.value = '原始证据保存未确认，请重试。'
  } finally { if (revision === rawSaveRevision) savingRaw.value = '' }
}
</script>

<template>
  <div class="archive-workspace" :class="{'archive-focused':focusedDeviceId}" aria-label="V2 原生设备档案">
    <DeviceGroupPanel v-if="!focusedDeviceId" :groups="[]" :counts="[]" :selection="group ? [group] : []" :organization-tree="tree"
      :manage-disabled="true" @select="selectGroup">
      <el-alert v-if="organizationError" type="error" :closable="false" :title="organizationError">
        <el-button link @click="loadOrganizations">重试</el-button>
      </el-alert>
    </DeviceGroupPanel>
    <main v-if="!focusedDeviceId" class="archive-main" :aria-busy="loading">
      <header class="content-card archive-heading">
        <div><h1>设备档案</h1><small>{{ siteName }} · 已登记基础资料与真实采集档案</small></div>
        <div><el-button :icon="Download" :loading="exportBusy" :disabled="pendingSearch || loading || !loaded || !!error || !rows.length"
          @click="exportArchive()">导出筛选范围 CSV</el-button>
        <el-button :icon="Download" :loading="exportBusy" :disabled="pendingSearch || loading || !loaded || !!error || !rows.length"
          @click="exportArchive('xlsx')">导出筛选范围 XLSX</el-button>
        <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button></div>
      </header>
      <div class="content-card archive-filters">
        <form class="archive-filter-row archive-filter-row--core" @submit.prevent="searchDevices">
          <el-input v-model="searchInput" :prefix-icon="Search" clearable aria-label="搜索设备名称或管理 IP"
            placeholder="搜索设备名称或管理 IP" @clear="searchDevices" />
          <el-select v-model="kind" aria-label="档案设备类型" placeholder="全部设备类型" clearable>
            <el-option v-for="(label, value) in kinds" :key="value" :label="label" :value="value" />
          </el-select>
          <el-button native-type="submit">搜索</el-button>
          <RouterLink :to="{ name: 'device-management' }">管理设备基础资料</RouterLink>
        </form>
        <small v-if="pendingSearch" role="status">搜索条件尚未应用，请先搜索再导出。</small>
        <small v-else>CSV 和 XLSX 导出已登记基础资料（当前全部筛选范围，最多 5000 台，不含凭据及采集历史）。</small>
        <p v-if="exportMessage" role="status">{{ exportMessage }}</p>
        <small>档案不推断在线状态；厂商、型号及序列号仅显示 V2 已确认资料，未登记保持缺失。</small>
      </div>
      <el-alert v-if="error" type="error" :title="error" :closable="false" class="archive-alert" />
      <section class="content-card archive-table-card">
        <el-skeleton v-if="loading && !loaded" :rows="6" />
        <NcDataTable v-else v-loading="loading" compact table-id="device-archive-list-v2" route-key="/devices/archive"
          :data="rows" :columns="archiveColumns" row-key="device_id" height="100%" :empty-text="error ? '设备档案读取失败' : '没有符合条件的设备档案'" @row-dblclick="showDetail($event)">
          <template #cell-retired="{ row }"><el-tag :type="row.retired ? 'warning' : 'info'">{{ row.retired ? '已退役' : '在库' }}</el-tag></template>
          <template #cell-actions="{ row }"><el-button link type="primary" :icon="View" @click="showDetail(row)">查看</el-button></template>
        </NcDataTable>
        <div class="archive-heading">
          <span v-if="loading">正在读取档案</span>
          <span v-else-if="error">{{ rows.length ? '保留上次档案结果' : '档案数量未知' }}</span>
          <span v-else>第 {{ page }} 页 · 本页 {{ rows.length }} 台</span>
          <el-select v-model="size" aria-label="档案每页设备数量">
            <el-option v-for="n in [20, 50, 100]" :key="n" :value="n" :label="n + ' 台/页'" />
          </el-select>
          <el-button :disabled="loading || page <= 1" @click="previousPage">上一页</el-button>
          <el-button :disabled="loading || next === null" @click="nextPage">下一页</el-button>
        </div>
      </section>
    </main>
    <div v-if="selected" class="archive-detail-drawer">
      <component :is="focusedDeviceId ? 'section' : ContextPanel" id="archive-detail-panel"
        v-bind="focusedDeviceId ? { class: 'archive-detail-page', 'aria-label': '设备档案详情' } : { title: '设备档案详情', kind: 'device', mode: 'open' }"
        @update:mode="(mode:string) => { if (mode === 'closed') closeArchiveDetail() }">
        <div class="archive-detail-body">
          <div v-if="focusedDeviceId"><RouterLink :to="{name:'device-archives'}">返回档案列表</RouterLink> · {{siteName}}</div>
          <RouterLink v-else-if="detail" :to="scopedDeviceArchiveRoute(expectedSiteId,detail.device.device_id)">独立打开设备档案</RouterLink>
          <el-skeleton v-if="detailLoading && !detail" :rows="9" animated />
          <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" />
          <template v-if="detail">
            <div class="archive-detail-title"><h2>{{ detail.device.name }}</h2><el-tag :type="detail.device.retired ? 'warning' : 'info'">{{ detail.device.retired ? '已退役' : '在库' }}</el-tag></div>
            <section><h3>设备身份</h3><dl>
              <dt>名称</dt><dd>{{ detail.device.name }}</dd>
              <dt>设备类型</dt><dd>{{ kinds[detail.device.kind] ?? detail.device.kind }}</dd>
              <dt>组织归属</dt><dd>{{ detail.device.org_id === null ? '未分组' : names.get(identity(detail.device.org_id)) ?? '组织待核实' }}</dd>
              <dt>所属 AC</dt><dd>{{ detail.device.kind === 'fit_ap' ? detail.controller_name ?? '未登记' : '不适用' }}</dd>
            </dl>
              <DeviceOrganizationHistory v-if="detail.device.kind !== 'fit_ap' && !detailError"
                :site-id="expectedSiteId" :launch-id="expectedLaunchId" :device-id="identity(detail.device.device_id)" />
            </section>
            <section v-if="replacementLinks.length"><h3>设备更换记录</h3><dl>
              <template v-for="link in replacementLinks" :key="link.id">
                <dt>{{ link.label }}</dt><dd><RouterLink :to="link.to">设备 #{{ link.id }}</RouterLink></dd>
              </template>
            </dl></section>
            <PeerSourceEnrollmentPanel v-if="enrolledHistoryRead && !detail.device.retired && !detail.addresses.has_more"
              :site-id="expectedSiteId" :launch-id="expectedLaunchId" :device-id="identity(detail.device.device_id)"
              :name="detail.device.name" :kind="detail.device.kind" :addresses="detail.addresses.items" />
            <section aria-label="设备档案基础资料"><h3>基础档案资料</h3>
              <p v-if="archiveMetadataBusy">正在读取已确认设备资料…</p>
              <el-alert v-if="archiveMetadataError" :title="archiveMetadataError" type="error" :closable="false" />
              <el-button v-if="archiveMetadataError && !archiveMetadataSaving" link @click="loadArchiveMetadata">重新读取</el-button>
              <template v-if="archiveMetadata !== undefined">
                <dl><dt>厂商</dt><dd>{{ archiveMetadata?.vendor ?? '未登记' }}</dd>
                  <dt>型号</dt><dd>{{ archiveMetadata?.model ?? '未登记' }}</dd>
                  <dt>序列号</dt><dd>{{ archiveMetadata?.serial ?? '未登记' }}</dd>
                  <dt>资料来源</dt><dd>{{ archiveMetadata ? '用户确认' : '尚未确认' }}</dd>
                  <dt v-if="archiveMetadata">最近确认时间</dt><dd v-if="archiveMetadata">{{ time(archiveMetadata.updated_at_ns) }}</dd>
                </dl>
                <el-button v-if="canEditArchiveMetadata && !metadataEditor" :icon="Edit" @click="openMetadataEditor">维护基础档案</el-button>
              </template>
              <form v-if="metadataEditor" @submit.prevent="saveMetadata">
                <label>厂商<el-input v-model="metadataForm.vendor" :maxlength="255" aria-label="档案厂商" :disabled="archiveMetadataSaving"/></label>
                <label>型号<el-input v-model="metadataForm.model" :maxlength="255" aria-label="档案型号" :disabled="archiveMetadataSaving"/></label>
                <label>序列号<el-input v-model="metadataForm.serial" :maxlength="255" aria-label="档案序列号" :disabled="archiveMetadataSaving"/></label>
                <p>仅填写已核实的设备铭牌或工程资料；空项表示未登记。保存即确认上述真实基础资料，不执行采集或改变身份。</p>
                <el-button :disabled="archiveMetadataSaving" @click="metadataEditor=false">取消</el-button>
                <el-button type="primary" native-type="submit" :loading="archiveMetadataSaving" :disabled="!metadataChanged">确认并保存</el-button>
              </form>
            </section>
            <section><h3>管理地址</h3><p v-if="!detail.addresses.items.length">暂无已登记管理地址</p>
              <dl><template v-for="address in detail.addresses.items" :key="identity(address.address_id)">
                <dt>{{ address.role === 'PRIMARY' ? '主管理' : '备用' }}</dt><dd>{{ address.address }}</dd>
              </template></dl>
              <el-button v-if="detail.addresses.has_more" :disabled="detailLoading" link @click="showDetail(detail.device, 'addresses')">读取更多地址</el-button>
              <SwitchManagementAddressHistory v-if="enrolledHistoryRead && supportsManagementAddressChange(detail.device.kind) && !detailError"
                :site-id="expectedSiteId" :launch-id="expectedLaunchId" :device-id="identity(detail.device.device_id)"
                :device-kind="detail.device.kind" />
            </section>
            <section v-if="detail.device.kind === 'fit_ap'">
              <h3>所属 AC 工程关联</h3>
              <p>{{ detail.controller_name ?? '未关联' }}</p>
              <FitApControllerRegistration v-if="!detail.device.retired && (detail.controller_id === null ? fitApControllerCreateEnabled : fitApControllerReplaceEnabled)"
                :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail" :names="names" :disabled="detailLoading"
                @saved="()=>detail&&showDetail(detail.device)" @refresh="()=>detail&&showDetail(detail.device)" />
              <FitApMacPeriodEditor v-if="!detail.device.retired && detail.controller_id !== null && fitApControllerReplaceEnabled"
                :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail" :disabled="detailLoading" />
              <FitApControllerHistory v-if="!detailError" :site-id="expectedSiteId" :launch-id="expectedLaunchId"
                :device-id="identity(detail.device.device_id)" />
            </section>
            <section><h3>已登记端口及接口</h3><p v-if="!detail.ports.items.length">暂无已登记端口</p>
              <ul><li v-for="port in detail.ports.items" :key="identity(port.port_id)">{{ port.name }}</li></ul>
              <el-button v-if="detail.ports.has_more" :disabled="detailLoading" link @click="showDetail(detail.device, 'ports')">读取更多端口</el-button>
              <DevicePortRegistration v-if="portCreateEnabled" :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail" :disabled="detailLoading" @created="showDetail(detail.device, 'ports')"/>
            </section>
            <section v-if="detail.device.kind === 'ac'"><h3>所属 FIT-AP 资源</h3><p v-if="!detail.fit_aps.items.length">暂无已登记关联</p>
              <ul><li v-for="ap in detail.fit_aps.items" :key="identity(ap.device_id)">{{ ap.name }} · {{ ap.primary_address ?? '未登记主管理地址' }} · {{ ap.retired ? '已退役' : '在库' }}</li></ul>
              <el-button v-if="detail.fit_aps.has_more" :disabled="detailLoading" link @click="showDetail(detail.device, 'fit_aps')">读取更多 FIT-AP</el-button>
            </section>
            <section><h3>采集档案</h3>
              <p>按实际登记管理地址查询；历史任务与原始数据不代表当前在线。</p>
              <el-select v-model="historyAddress" aria-label="档案管理地址" placeholder="选择地址">
                <el-option v-for="address in addressChoices" :key="identity(address.address_id)" :value="identity(address.address_id)"
                  :label="`${address.role === 'PRIMARY' ? '主管理' : '备用'} · ${address.address}`" />
              </el-select>
              <el-select v-model="historyOperation" aria-label="档案观测类型">
                <el-option v-for="choice in historyChoices" :key="choice.value" :value="choice.value" :label="choice.label" />
              </el-select>
              <el-button :loading="historyState === 'loading'" :disabled="!historyAddress" @click="loadHistory()">读取采集档案</el-button>
              <el-alert v-if="historyError" type="warning" :title="historyError" :closable="false" />
              <p v-if="historyState === 'ready' && !historyItems.length">
                {{ historyMore ? '本页暂无匹配的采集档案，可继续下一页。' : '此范围暂无已索引采集档案。' }}
              </p>
              <ul v-if="historyItems.length" data-testid="archive-history-records">
                <li v-for="item in historyItems" :key="item.taskId">
                  {{ item.recordedAtNs === null ? '完成时间未记录' : time(item.recordedAtNs) }} · {{ item.label }} · 事实 {{ item.factCount ?? '未确认' }} 条
                  <el-button v-if="item.receipt" link :disabled="rawBusy || historyState === 'loading'" @click="readRaw(item)">查看原始证据</el-button>
                  <el-button v-if="item.receipt" link :loading="savingRaw === item.taskId"
                    :disabled="!!savingRaw || historyState === 'loading'" @click="saveRaw(item)">保存完整 Raw</el-button>
                </li>
              </ul>
              <p v-if="rawSaveNotice" role="status">{{ rawSaveNotice }}</p>
              <el-button v-if="historyState === 'ready'" link @click="loadHistory()">返回历史首页</el-button>
              <el-button v-if="historyState === 'ready'" link :disabled="!historyMore" @click="loadHistory(true)">下一页历史</el-button>
              <template v-if="rawPreview">
                <p>已核验原始证据 · {{ rawPreview.bytes }} 字节{{ rawPreview.truncated ? '（仅显示前 8192 字节）' : '' }}</p>
                <pre>{{ rawPreview.text }}</pre>
              </template>
            </section>
          </template>
        </div>
      </component>
    </div>
  </div>
</template>

<style scoped src="./deviceArchiveWorkspace.css"></style>

<style scoped>
.archive-focused{display:flex;width:100%;min-width:0;overflow:auto}.archive-focused .archive-detail-drawer{display:flex;flex:1;width:100%;max-width:none;position:relative}.archive-detail-page{width:100%;min-width:0;overflow:auto}
</style>
