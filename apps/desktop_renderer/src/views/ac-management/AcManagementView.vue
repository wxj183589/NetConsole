<script lang="ts">
import { reactive as reactiveCollectionState } from 'vue'

type FitApOpticalCollection = {
  deviceId: string
  addressId: string
  state: 'collecting' | 'unconfirmed' | 'recovering'
}

// Electron owns the device reservation beyond the lifetime of the detail window.
const pendingFitApOptical = reactiveCollectionState(new Map<string, FitApOpticalCollection>())
</script>

<script setup lang="ts">
import { requestTaskCenterOpen } from '../../task-center/events'
import NcFloatingWindow from '../../components/workspace/NcFloatingWindow.vue'
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { Download, MoreFilled, Refresh, View } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'

import { getAcApCurrentLldp, getAcApRecentChanges } from '../../api/acManagement'
import {
  confirmAcActionPlan,
  createAcActionPlan,
  executeAcActionPlan,
  getAcActionAudit,
  getAcActionPlan,
  acFitApResourceArtifactDownloadRequest,
  startAcFitApResourceExport,
} from '../../api/acWebParity'
import type { AcFitApResourceExportScope } from '../../api/acWebParity'
import { isFeatureEnabled } from '../../features'
import { downloadBackendResource, getPlatformAdapter, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { canRequestV2NativeCollection, fitApOpticalSelection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
import { getFitApOpticalPage } from '../../api/v2FitApOptical'
import type { FitApOpticalPage } from '../../api/v2FitApOpticalScope'
import { getFitApAcWebTarget, getFitApResourceCurrent, getFitApResourceDetail, getFitApUnauthenticatedCurrent, registerDiscoveredFitAp } from '../../api/v2FitApResources'
import type { FitApAcWebSelection, FitApResourceCurrent, FitApResourceDetail, FitApResourceGroupFilter, FitApUnauthenticatedPage } from '../../api/v2FitApResources'
import AcFitApHistoryEvents from './AcFitApHistoryEvents.vue'
import AcFitApConnectionHistory from './AcFitApConnectionHistory.vue'
import AcFitApPointMetadata from './AcFitApPointMetadata.vue'
import AcDeviceNameEditor from './AcDeviceNameEditor.vue'
import { connectionHistoryMac, type AcFitApConnectionHistoryTarget } from '../../api/v2AcFitApConnectionHistory'
import { getAcResourceBatch, stopAcResourceBatch } from '../../api/v2AcResourceBatch'
import type { AcResourceBatchStatus } from '../../api/v2AcResourceBatch'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import { identity, scopedDeviceArchiveRoute } from '../devices/deviceInventoryIdentity'
import NativeApConnectionEvidence from '../rail-transit/NativeApConnectionEvidence.vue'
import AcResourceBatchEvidence from './AcResourceBatchEvidence.vue'
import { acResourceBatchEvidenceLabel } from '../../i18n/acResourceBatchEvidence'
import { getTracksideApBusinessPage } from '../../api/v2TracksideAp'
import type { TracksideApBusinessRow } from '../../api/v2TracksideApScope'
import { getSwitchLldpPage } from '../../api/v2SwitchLldp'
import type { SwitchLldpPage } from '../../api/v2SwitchLldpScope'
import { listIntegerInventory, getIntegerInventoryDetail } from '../../api/v2DeviceInventory'
import type { InventoryDevice, InventoryDetail, InventoryPage } from '../../api/v2DeviceInventory'
import { getIntegerRuntimeReady, integerQuickPingIdText, validIntegerId, listIntegerCatalogOrganizations } from '../../api/v2IntegerCatalog'
import type { IntegerCatalogDevice, IntegerCatalogOrganization, IntegerWireId } from '../../api/v2IntegerCatalog'
import type { MrHistoryTarget } from '../../api/v2NativeMrHistory'
import { useAcManagementStore } from '../../stores/acManagement'
import { useConfirm } from '../../components/feedback/useConfirm'
import { useTaskStore } from '../../stores/tasks'
import { t } from '../../i18n/runtime'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { useExternalTerminalLauncher } from '../../composables/useExternalTerminalLauncher'
import { formatBusinessDateTime } from '../../utils/dateTime'
import NcOpticalEvidence from '../../components/table/NcOpticalEvidence.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import NcMultiValueFilter from '../../components/table/NcMultiValueFilter.vue'
import ConfigDiffViewer from '../../components/config-diff/ConfigDiffViewer.vue'
import type { NcDataTableContextMenuItem } from '../../components/table/NcDataTableContextMenu'
import type { NcColumnValueType, NcTableColumn } from '../../components/table/NcTableColumn'
import AcOmniPeekExportDialog from './AcOmniPeekExportDialog.vue'
import type { AcMeshLinkRecord } from '../../types/acMeshLink'
import type { AcAp, AcApHistoryPage, AcConfigSnapshot, AcCurrentLldp, AcRadio } from '../../types/acManagement'
import type {
  AcActionAudit,
  AcActionPlan,
  AcWebTask,
} from '../../types/acWebParity'
import { displayInterfaceName } from '../../utils/interfaceName'
import { acConfigDiffModel } from './configDiffAdapter'
type V2AcResourceBatchTarget = { readonly ac_id: string; readonly address_id: string; readonly role: 'PRIMARY' | 'BACKUP'; readonly address: string }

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
const activeGroups = computed(() => store.activeAc?.ap_groups)
const selectedGroup = computed(() => activeGroups.value?.groups.find(group => group.name === store.filters.ap_group))
const { confirm } = useConfirm()
const userSelectedExport = useUserSelectedExport()
const {
  busy: terminalLoading,
  fitApTerminalVisible: terminalVisible,
  fitApTerminalType: terminalType,
  fitApTerminalOptions: terminalOptions,
  requestFitApTerminal,
  launchSelectedFitApTerminal,
} = useExternalTerminalLauncher()
const activeTab = ref('aps')
const acDetailsExpanded = ref(false)
const acStatsExpanded = ref(false)
const fitApAdvancedExpanded = ref(false)
const detailVisible = ref(false)
const apContextId = ref('')
let currentLldpRequest = 0
const configVisible = ref(false)
const configSearch = ref('')
const currentMatch = ref(-1)
const selectedApIds = ref(new Set<string>())
const desktopHost = computed(() => getRuntimeConfig().hostType === 'electron')
const pollingConsumer = 'ac-management-view'
const recentVisible = ref(false)
let recentRequest = 0
const recentLoading = ref(false)
const recentError = ref('')
const recentPage = ref<AcApHistoryPage | null>(null)
const recentKind = ref<'radio' | 'lldp' | 'optical' | 'connection'>('radio')
const currentLldpRows = ref<AcCurrentLldp[]>([])
const currentLldpLoading = ref(false)
const currentLldpError = ref('')
const actionPlanStorageKey = 'netconsole.ac-management.action-plan'
const actionPlan = ref<AcActionPlan | null>(null)
const actionAudit = ref<AcActionAudit | null>(null)
const actionDialogVisible = ref(false)
const actionLoading = reactive<Record<'persist_auto_ap' | 'enable_ap_remote_login', boolean>>({ persist_auto_ap: false, enable_ap_remote_login: false })
const omniPeekVisible = ref(false)
const omniPeekScopeIds = ref<string[]>([])
const resourceExportBusy = ref(false)
const resourceExportSaving = ref(false)
const lastResourceExportTask = ref<AcWebTask | null>(null)
const recentInvariantWarnings = new Set<string>()
const recentTitle = computed(() => ({ radio: 'Radio 最近变化', lldp: 'LLDP 最近变化', optical: '光衰最近变化', connection: '连接记录最近变化' }[recentKind.value]))
const fitApAdvancedFilterCount = computed(() => [
  store.displayedApFilters?.models.length,
  store.displayedApFilters?.switches.length,
  store.displayedApFilters?.model,
  store.displayedApFilters?.switch,
].filter(Boolean).length)
const fitApAdvancedFiltersActive = computed(() => fitApAdvancedFilterCount.value > 0)

function recentChangeCount(kind: 'radio' | 'lldp' | 'optical' | 'connection'): number {
  const count = Number(store.selected?.recent_change_counts?.[kind] || 0)
  if (count > 10) {
    const warningKey = `ac:${kind}`
    if (!recentInvariantWarnings.has(warningKey)) {
      recentInvariantWarnings.add(warningKey)
      console.warn(`[RECENT_CHANGE_UI_INVARIANT] ${warningKey} has ${count} recent changes; expected <=10`)
    }
  }
  return Number.isFinite(count) && count > 0 ? count : 0
}

function acColumn<Row extends object>(
  key: string,
  label: string,
  valueType: NcColumnValueType = 'text',
  options: Partial<NcTableColumn<Row>> = {},
): NcTableColumn<Row> {
  return { key, label, valueType, ...options }
}

const columns: NcTableColumn<AcAp>[] = [
  acColumn('selection', '', 'selection', { fixed: 'left', hideable: false }),
  acColumn('name', 'AP 名称', 'name', { sortable: 'custom', fixed: 'left' }),
  acColumn('ip', 'AP IP', 'ip', { sortable: 'custom' }),
  acColumn('mac', 'AP MAC', 'mac'),
  acColumn('status', '状态', 'status', { sortable: 'custom', cellKind: 'tag' }),
  acColumn('model', '型号', 'name'),
  acColumn('desktop_serial_number', t('ac.fit_ap.serial_number', '序列号'), 'text'),
  acColumn('ap_group_name', t('ac.ap.group', 'AP 分组'), 'name'),
  acColumn('radio1_status', 'Radio 1 状态', 'status'),
  acColumn('radio2_status', 'Radio 2 状态', 'status'),
  acColumn('radio1_channel', 'Radio 1 信道', 'number'),
  acColumn('radio2_channel', 'Radio 2 信道', 'number'),
  acColumn('radio1_power', 'Radio 1 功率', 'number'),
  acColumn('radio2_power', 'Radio 2 功率', 'number'),
  acColumn('switch_name', '连接交换机', 'name'),
  acColumn('switch_interface', '连接端口', 'port', { displayValue: (row) => displayColumnValue('switch_interface', row.switch_interface) }),
  acColumn('switch_rx_power', t('optical.switch_rx', '交换机侧收光光衰'), 'number'),
  acColumn('switch_optical_status', t('optical.switch_status', '交换机侧光衰状态'), 'status', { cellKind: 'tag' }),
  acColumn('optical_rx_power', t('optical.ap_rx', 'AP侧收光光衰'), 'number'),
  acColumn('optical_ap_rx_status', t('optical.ap_status', 'AP侧光衰状态'), 'status', { cellKind: 'tag' }),
  acColumn('updated_at', '最近更新时间', 'datetime', { sortable: 'custom' }),
  acColumn('actions', '操作', 'actions', { cellKind: 'actions', actionLabels: ['详情'] }),
]


// Native resources use the same mature AC workspace, navigation and detail
// window. An unavailable V2 runtime never opens the legacy polling path.
const nativeSeen = ref(Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const nativeMode = computed(() => nativeSeen.value || siteContextMode.value === 'v2-product')
const nativeRevision = ref(0)
const nativeReady = ref(true)
const nativeScope = computed(() => {
  nativeRevision.value
  const binding = getRuntimeConfig().integerPersistentReadOnly
  const context = activeSiteContext.value
  return nativeMode.value && nativeReady.value && siteContextState.value === 'ready' && binding
    && context?.siteId === binding.siteId && context.revision === binding.launchId ? binding : undefined
})
const nativeKey = computed(() => nativeScope.value ? `${nativeScope.value.siteId}:${nativeScope.value.launchId}:${nativeRevision.value}` : '')
const nativeHistorySiteId = computed(() => nativeScope.value?.siteId || '')
const nativeHistoryLaunchId = computed(() => nativeScope.value?.launchId || '')
const nativeAcHistoryMode = ref<'persisted' | 'finite' | 'unavailable'>()
watch(nativeKey, async (key, _previous, onCleanup) => {
  nativeAcHistoryMode.value = undefined
  const binding = nativeScope.value
  if (!key || !binding) return
  const request = new AbortController()
  onCleanup(() => request.abort())
  const stillCurrent = () => !request.signal.aborted && key === nativeKey.value
  try {
    const ready = await getIntegerRuntimeReady(request.signal)
    if (!stillCurrent()) return
    if (ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1 || ready.status !== 'ready'
      || ready.profile !== 'persistent-readonly' || identity(ready.site_id) !== binding.siteId
      || ready.launch_id !== binding.launchId) {
      nativeAcHistoryMode.value = 'unavailable'
      return
    }
    nativeAcHistoryMode.value = ready.enrolled_history_read === true ? 'persisted' : 'finite'
  } catch {
    if (stillCurrent()) nativeAcHistoryMode.value = 'unavailable'
  }
}, { immediate: true, flush: 'sync' })
const nativeAcHistoryReady = computed(() => nativeAcHistoryMode.value === 'persisted' || nativeAcHistoryMode.value === 'finite')
const nativeControllers = ref<InventoryPage>()
const nativeController = ref<InventoryDevice>()
const nativeControllerDetail = ref<InventoryDetail>()
const nativeAcResourceAddressId = ref('')
const nativeAcResourceAddress = computed(() => nativeControllerDetail.value?.addresses.items.find(address => String(address.address_id) === nativeAcResourceAddressId.value))
const nativeConnectionHistory = ref<{ target: AcFitApConnectionHistoryTarget; acName: string; apName?: string }>()
const nativeConnectionHistoryMacQuery = ref('')
watch(() => [nativeKey.value, nativeController.value?.device_id, nativeAcResourceAddress.value?.address_id,
  nativeAcResourceAddress.value?.address, nativeAcResourceAddress.value?.role], () => {
  nativeConnectionHistory.value = undefined
  nativeConnectionHistoryMacQuery.value = ''
})

function openNativeConnectionHistory(apMac: string, apName?: string) {
  const scope = nativeScope.value
  const ac = nativeController.value
  const endpoint = nativeAcResourceAddress.value
  const mac = connectionHistoryMac(apMac)
  if (!scope || !ac || !endpoint || !mac || (endpoint.role !== 'PRIMARY' && endpoint.role !== 'BACKUP')) return
  nativeConnectionHistory.value = {
    target: { ...scope, acId: String(ac.device_id), addressId: String(endpoint.address_id),
      role: endpoint.role, address: endpoint.address, apMac: mac }, acName: ac.name, apName,
  }
}
const nativeApConnectionEvidenceTarget = ref<MrHistoryTarget>()
function openNativeApConnectionEvidence(): void {
  const scope = nativeScope.value
  const detail = nativeControllerDetail.value
  const address = nativeAcResourceAddress.value
  if (!scope || !detail || !address || (address.role !== 'PRIMARY' && address.role !== 'BACKUP')) return
  const before = Date.now() + 1
  nativeApConnectionEvidenceTarget.value = {
    siteId: scope.siteId, launchId: scope.launchId, deviceId: String(detail.device.device_id),
    addressId: String(address.address_id), role: address.role,
    from: new Date(before - 24 * 60 * 60 * 1000).toISOString(), before: new Date(before).toISOString(),
  }
}
const nativeAcResourceCursors = ref<(string | undefined)[]>([undefined])
const nativeAcResourceGroupSelection = ref('')
const nativeAcResourceSearch = ref('')
const nativeAcResourceSearchApplied = ref('')
const nativeAcResourceGroupFilter = computed<FitApResourceGroupFilter | undefined>(() => {
  if (nativeAcResourceGroupSelection.value === 'ungrouped') return { ungrouped: true }
  if (nativeAcResourceGroupSelection.value.startsWith('group:')) return { groupName: nativeAcResourceGroupSelection.value.slice(6) }
  return undefined
})
const nativeAcResourceHistoryRevision = ref(0)
const nativeAcResourceCurrent = ref<FitApResourceCurrent>()
const nativeUnauthenticated=ref<FitApUnauthenticatedPage>()
const nativeUnauthenticatedBusy=ref(false)
const nativeUnauthenticatedError=ref('')
let nativeUnauthenticatedRequest:AbortController|undefined
const unauthenticatedReason:Record<string,string>={
  not_captured:'本次资源采集未包含未认证命令，请正常重新采集。',
  unsupported_or_rejected:'设备未支持或拒绝本次未认证命令。',
  unparseable:'本次未认证命令返回无法核实的格式或数量。',
  count_mismatch:'报告数量与可解析记录不一致，不能认定为空。',
  evidence_unavailable:'本次未认证原始证据无法确认。',
  peer_evidence:'这是回传来源的证据，尚不能按本机原始命令读取。',
}
function resetNativeUnauthenticated():void {
  nativeUnauthenticatedRequest?.abort()
  nativeUnauthenticatedRequest=undefined
  nativeUnauthenticated.value=undefined
  nativeUnauthenticatedBusy.value=false
  nativeUnauthenticatedError.value=''
}
async function readNativeUnauthenticated(offset=0):Promise<void> {
  const scope=nativeScope.value,detail=nativeControllerDetail.value,address=nativeAcResourceAddress.value,current=nativeAcResourceCurrent.value
  if (!scope||!detail||!address||!current||current.status!=='observed'||!current.source_id||!current.generation_id
    ||!current.observed_at_ns||!current.evidence||!['PRIMARY','BACKUP'].includes(address.role)) return
  resetNativeUnauthenticated()
  const request=nativeUnauthenticatedRequest=new AbortController()
  const key=nativeKey.value
  nativeUnauthenticatedBusy.value=true
  const stillCurrent=()=>request===nativeUnauthenticatedRequest&&!request.signal.aborted&&key===nativeKey.value
    &&nativeAcResourceCurrent.value===current&&nativeAcResourceAddressId.value===String(address.address_id)
  try {
    const result=await getFitApUnauthenticatedCurrent({...scope,acId:detail.device.device_id,addressId:address.address_id},
      {role:address.role as 'PRIMARY'|'BACKUP',address:address.address,sourceId:current.source_id,
        generationId:current.generation_id,observedAtNs:current.observed_at_ns,evidence:current.evidence},offset,request.signal)
    if (stillCurrent()) nativeUnauthenticated.value=result
  } catch {
    if (stillCurrent()) nativeUnauthenticatedError.value='本次未认证 AP 观测未能核实；请重新读取 AC 资源快照，不代表没有未认证 AP。'
  } finally {
    if (request===nativeUnauthenticatedRequest) {
      nativeUnauthenticatedBusy.value=false
      nativeUnauthenticatedRequest=undefined
    }
  }
}

function nativeReportedField(value:unknown):string {
  return (typeof value==='string'&&value.length||typeof value==='number'&&Number.isFinite(value)||typeof value==='boolean')
    ? String(value) : '—'
}
function nativeReportedRadio(item:Record<string,unknown>,rid:number):string {
  const fields=[['status','状态'],['channel','信道'],['bandwidth','带宽'],['usage','利用率'],['tx_power','发送功率'],['clients','客户端']]
    .map(([key,label])=>({label,value:nativeReportedField(item[`rid${rid}_${key}`])}))
  return fields.every(field=>field.value==='—')?'—':fields.map(field=>`${field.label} ${field.value}`).join(' · ')
}
const nativeAcResourceRows = computed(() => (nativeAcResourceCurrent.value?.status === 'observed'
  ? nativeAcResourceCurrent.value.items
  : []).map((item, index) => ({
  row: index + 1,
  name:nativeReportedField(item.ap_name),
  mac:nativeReportedField(item.ap_mac),
  address:nativeReportedField(item.ap_ip),
  model:nativeReportedField(item.model),
  serial:nativeReportedField(item.serial_number),
  group:nativeReportedField(item.group_name),
  state:nativeReportedField(item.state_raw),
  stateDisplay:nativeReportedField(item.state_display),
  onlineTime:nativeReportedField(item.online_time),
  radio1:nativeReportedRadio(item,1),radio2:nativeReportedRadio(item,2),radio3:nativeReportedRadio(item,3),
})))
const nativeAcResourceBusy = ref(false)
const nativeApRegistrationBusy = ref(false)
const nativeApRegistrationAvailable = computed(() => Boolean(nativeScope.value)
  && getRuntimeConfig().v2RuntimeCollectionOperations?.includes('ac-fit-ap-resources') === true)

async function registerNativeObservedAp(ap: { name: string; address: string; mac: string; serial: string }, replace = false) {
  const scope = nativeScope.value
  const controller = nativeController.value
  const endpoint = nativeAcResourceAddress.value
  const current = nativeAcResourceCurrent.value
  if (!scope || !controller || !endpoint || !current || current.status !== 'observed' || !nativeApRegistrationAvailable.value
    || nativeApRegistrationBusy.value || nativeAcResourceBusy.value || nativeAcResourceCollectionBusy.value
    || (endpoint.role !== 'PRIMARY' && endpoint.role !== 'BACKUP') || !connectionHistoryMac(ap.mac)
    || [ap.name, ap.address, ap.serial].includes('—')) return
  const key = nativeKey.value
  const stillCurrent = () => nativeKey.value === key && nativeController.value === controller
    && nativeAcResourceAddress.value === endpoint && nativeAcResourceCurrent.value === current
  nativeApRegistrationBusy.value = true
  try {
    const selection = [
      { ...scope, acId: controller.device_id, addressId: endpoint.address_id }, current,
      { role: endpoint.role, address: endpoint.address }, ap,
    ] as const
    let retiredId: string | undefined
    if (replace) {
      const chosen = await ElMessageBox.prompt('输入设备档案中的退役 FIT-AP 设备 ID', '选择退役 FIT-AP', {
        inputValidator: value => (validIntegerId(value?.trim()) ? true : '请输入有效的设备 ID'),
        confirmButtonText: '核对', cancelButtonText: '取消',
      }).catch(() => undefined)
      if (!chosen || !stillCurrent()) return
      retiredId = chosen.value.trim()
    } else if (!await confirm({ type: 'WARNING', title: '登记发现的 FIT-AP', confirmText: '确认登记',
      message: '核对当前局点的 AC「' + controller.name + '」及管理地址 ' + endpoint.address
        + '。登记 AP「' + ap.name + '」，管理地址 ' + ap.address + '，物理 MAC ' + ap.mac + '，序列号 ' + ap.serial + '。',
    }) || !stillCurrent()) return
    let result = retiredId ? await registerDiscoveredFitAp(...selection, retiredId) : await registerDiscoveredFitAp(...selection)
    if (!stillCurrent()) return
    if (result.status === 'replacement_confirmation_required') {
      if (!await confirm({ type: 'WARNING', title: '登记替换后的 FIT-AP', confirmText: '确认登记替换',
        message: 'AP「' + ap.name + '」的报告地址为 ' + ap.address + '。退役设备 ID ' + result.retired_device_id
          + '，物理 MAC ' + result.retired_mac + '，序列号 ' + result.retired_serial_number
          + '。新设备物理 MAC ' + ap.mac + '，序列号 ' + ap.serial + '。新档案将承接原设备的名称和位置。',
      }) || !stillCurrent()) return
      result = await registerDiscoveredFitAp(...selection, result)
      if (!stillCurrent()) return
      if (result.status === 'replacement_confirmation_required') throw new Error('FIT-AP 替换登记未确认')
    }
    ElMessage.success(result.status === 'registered' ? 'FIT-AP 已登记' : '此 FIT-AP 已登记')
    await loadNativeAp(controller)
  } catch {
    if (stillCurrent()) ElMessage.warning('登记未确认。请刷新 AC 快照和设备档案，核对该 AP 的地址、MAC 及归属。')
  } finally {
    nativeApRegistrationBusy.value = false
  }
}

const nativeAcResourceError = ref('')
const nativeAcResourceCollectionBusy = ref(false)
const nativeAcResourceCollectionError = ref('')
const nativeAcUncertain = ref<Record<string,string>>({})
const nativeAcPending = ref<Record<string,string>>({})
const nativeAcRecoverBusy = ref(false)
const nativeAcBatchSelection = ref<InventoryDevice[]>([])
type NativeAcBatchAddress = { address_id: IntegerWireId; role: 'PRIMARY' | 'BACKUP'; address: string }
const nativeAcBatchAddresses = ref<Record<string, NativeAcBatchAddress[]>>({})
const nativeAcBatchAddressByDevice = ref<Record<string, string>>({})
const nativeAcBatchAddressRequests = new Map<string, AbortController>()
const nativeAcBatchStatus = ref<AcResourceBatchStatus | null>(null)
const nativeAcBatchEvidenceSelection = ref<{ batchId: string; acId: string; addressId: string; role: 'PRIMARY' | 'BACKUP' }>()
const nativeAcBatchEvidenceTarget = computed(() => {
  const selection = nativeAcBatchEvidenceSelection.value
  const batch = nativeAcBatchStatus.value
  const scope = nativeScope.value
  if (!selection || !batch || selection.batchId !== batch.batch_id || !scope
    || String(batch.site_id) !== scope.siteId || batch.launch_id !== scope.launchId) return undefined
  return batch.items.find(item => String(item.ac_id) === selection.acId && String(item.address_id) === selection.addressId
    && item.role === selection.role)
})
const nativeAcBatchHistoryTarget = ref<AcResourceBatchStatus['items'][number] | null>(null)
const nativeAcBatchHistoryRevision = ref(0)
const nativeAcBatchBusy = ref(false)
const nativeAcBatchError = ref('')
const nativeAcBatchStatusKnown = ref(false)
const nativeAcBatchReading = ref(false)
let nativeAcBatchExpectedId: string | undefined
let nativeAcBatchRequest: AbortController | undefined
let nativeAcBatchTimer: ReturnType<typeof setTimeout> | undefined
let nativeAcBatchGeneration = 0
let nativeAcBatchReadbackKey = ''
const nativeAcOwnerKey = computed(() => nativeScope.value && nativeControllerDetail.value
  ? `${nativeScope.value.siteId}:${nativeScope.value.launchId}:${nativeId(nativeControllerDetail.value.device.device_id)}` : '')
const nativeAcUncertainAddress = computed(() => nativeAcUncertain.value[nativeAcOwnerKey.value] || '')
const nativeAcPendingAddress = computed(() => nativeAcPending.value[nativeAcOwnerKey.value] || '')
function ordinaryAcResources(): boolean { return Boolean(getRuntimeConfig().v2RuntimeCollectionOperations?.includes('ac-fit-ap-resources')) }
const nativeAcBatchSupported = computed(() => nativeMode.value && getRuntimeConfig().v2AcResourceBatch === true
  && typeof getPlatformAdapter().startV2AcResourceBatch === 'function')
const nativeAcBatchActive = computed(() => ['preflight', 'running', 'drain_unconfirmed'].includes(nativeAcBatchStatus.value?.status || ''))
const nativeAcBatchBlocksCollection = computed(() => nativeAcBatchActive.value || nativeAcBatchBusy.value
  || nativeAcBatchSupported.value && !nativeAcBatchStatusKnown.value)
const nativeAcBatchCanStop = computed(() => nativeAcBatchActive.value && !!nativeAcBatchStatus.value?.batch_id && !nativeAcBatchBusy.value)
const nativeAcBatchCanStart = computed(() => nativeAcBatchSupported.value && nativeAcBatchSelection.value.length >= 2
  && !nativeAcBatchActive.value && !nativeAcBatchBusy.value && !!nativeScope.value
  && !nativeAcBatchBlocksCollection.value && !!nativeScope.value
  && nativeAcBatchSelection.value.every(row => !!selectedNativeAcBatchAddress(row)))
let nativeAcResourceRequest: AbortController | undefined
const nativeApDetail = ref<InventoryDetail>()
const nativeApRouteTarget = computed(() => {
  const scope = nativeScope.value
  const controller = nativeController.value
  const detail = nativeApDetail.value
  if (!scope || !controller || !detail || detail.device.kind !== 'fit_ap' || detail.controller_id === null
    || String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
    || nativeId(detail.controller_id) !== nativeId(controller.device_id)) return undefined
  return { ...scope, deviceId: nativeId(detail.device.device_id), acId: nativeId(controller.device_id), retired: detail.device.retired }
})
const nativeApArchiveRoute = computed(() => {
  const target = nativeApRouteTarget.value
  if (target) return scopedDeviceArchiveRoute(target.siteId, target.deviceId)
})
const nativeApPlacementRoute = computed(() => {
  const target = nativeApRouteTarget.value
  if (!target || target.retired) return undefined
  return { name: 'rail-transit-ap-design', query: {
    site_id: target.siteId, requested_launch_id: target.launchId, fit_ap_id: target.deviceId,
  } }
})
const nativeOpticalPage = ref<FitApOpticalPage>()
const nativeOpticalAddress = ref<IntegerWireId>()
const nativeOpticalHistorySelection = ref<IntegerWireId>()
const nativeOpticalHistoryAddress = computed(() => {
  const selected = integerQuickPingIdText(nativeOpticalHistorySelection.value ?? nativeOpticalAddress.value)
  if (selected === null) return undefined
  const addresses = nativeApDetail.value?.addresses.items.filter(address => integerQuickPingIdText(address.address_id) === selected)
  const address = addresses?.length === 1 ? addresses[0] : undefined
  return address && (address.role === 'PRIMARY' || address.role === 'BACKUP') ? address : undefined
})
const nativeOpticalHistoryRevisions = reactive(new Map<string, number>())
const nativeOpticalHistoryRevision = computed(() => nativeOpticalHistoryRevisions.get(String(nativeOpticalHistoryAddress.value?.address_id)) ?? 0)
const nativeOpticalBusy = ref(false)
const nativeOpticalError = ref('')
const nativeCollectionOwner = computed(() => {
  const scope = nativeScope.value
  const detail = nativeApDetail.value
  return nativeApVisible.value && scope && detail && String(detail.site_id) === scope.siteId && detail.launch_id === scope.launchId
    ? JSON.stringify([scope.siteId, scope.launchId, String(detail.device.device_id)]) : ''
})
const nativeOpticalCollection = computed(() => pendingFitApOptical.get(nativeCollectionOwner.value))
const nativeCollectionUnconfirmed = computed(() => nativeOpticalCollection.value && nativeOpticalCollection.value.state !== 'collecting')
const nativeCollectionError = ref('')
let nativeApDetailGeneration = 0
let nativeOpticalReadGeneration = 0
let nativeOpticalRequest: AbortController | undefined
const nativeSwitchAssociation = ref<TracksideApBusinessRow>()
const nativeSwitchAssociationBusy = ref(false)
const nativeSwitchAssociationError = ref('')
let nativeSwitchAssociationRequest: AbortController | undefined
type NativeNeighborProof = SwitchLldpPage['items'][number] & { role: 'PRIMARY' | 'BACKUP'; addressId: IntegerWireId }
const nativeNeighborProof = ref<NativeNeighborProof>()
const nativeNeighborProofBusy = ref(false)
const nativeNeighborProofError = ref('')
let nativeNeighborProofRequest: AbortController | undefined
const nativeApVisible = ref(false)
const nativeAcVisible = ref(false)
const nativeAcWebSelection = computed<FitApAcWebSelection | undefined>(() => {
  const scope = nativeScope.value, detail = nativeControllerDetail.value, controller = nativeController.value
  const address = nativeAcResourceAddress.value
  if (!scope || !nativeAcVisible.value || !desktopHost.value || !controller || controller.retired || !detail || detail.device.retired
    || detail.device.kind !== 'ac' || String(detail.device.device_id) !== String(controller.device_id)
    || String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId || !address
    || (address.role !== 'PRIMARY' && address.role !== 'BACKUP')) return undefined
  return { ...scope, acId: detail.device.device_id, addressId: address.address_id, role: address.role, address: address.address }
})
const nativeAcWebReady = shallowRef<{ selection: FitApAcWebSelection; signal: AbortSignal }>()
const nativeAcWebOpening = ref(false)
watch(nativeAcWebSelection, async (selection, _previous, onCleanup) => {
  nativeAcWebReady.value = undefined
  if (!selection) return
  const request = new AbortController()
  onCleanup(() => request.abort())
  try {
    const url = await getFitApAcWebTarget(selection, request.signal)
    if (url && !request.signal.aborted && nativeAcWebSelection.value === selection) {
      nativeAcWebReady.value = { selection, signal: request.signal }
    }
  } catch { /* Missing or disabled native capability leaves the action unavailable. */ }
})

async function openNativeAcWeb(): Promise<void> {
  const ready = nativeAcWebReady.value
  if (!ready || nativeAcWebOpening.value || ready.selection !== nativeAcWebSelection.value) return
  const current = () => !ready.signal.aborted && ready.selection === nativeAcWebSelection.value
  nativeAcWebOpening.value = true
  try {
    const url = await getFitApAcWebTarget(ready.selection, ready.signal).catch(() => undefined)
    if (!current()) return
    if (!url) {
      nativeAcWebReady.value = undefined
      ElMessage.error(t('ac.web.open_failed', '无法打开 AC Web 管理地址'))
      return
    }
    const result = await getPlatformAdapter().openExternalUrl(url)
    if (!result.success && current()) ElMessage.error(t('ac.web.open_failed', '无法打开 AC Web 管理地址'))
  } catch {
    if (current()) ElMessage.error(t('ac.web.open_failed', '无法打开 AC Web 管理地址'))
  } finally {
    nativeAcWebOpening.value = false
  }
}
const nativeControllerQuery = ref('')
const nativeControllerApplied = ref('')
const nativeApQuery = ref('')
const nativeApSearchApplied = ref('')
const nativeApOrg = ref('')
const nativeApOrgApplied = ref('')
const nativeOrgChoices = ref<{ label: string; value: string }[]>([])
const nativeOrgIncomplete = ref(false)
let nativeOrgRequest: AbortController | undefined
const nativeAcCursors = ref<(IntegerWireId | undefined)[]>([undefined])
const nativeApCursors = ref<(IntegerWireId | undefined)[]>([undefined])
const nativeAcBusy = ref(false)
const nativeApBusy = ref(false)
const nativeDetailBusy = ref(false)
const nativeAcError = ref('')
const nativeApError = ref('')
const nativeDetailError = ref('')
const nativeResourceDetail = ref<FitApResourceDetail>()
const nativeResourceDetailBusy = ref(false)
const nativeResourceDetailError = ref('')
let nativeResourceDetailRequest: AbortController | undefined
const nativeFitApDetailFields = [
  ['ap_mac', 'AP MAC'], ['ap_ip', 'AP IP'], ['model', '型号'], ['serial_number', '序列号'],
  ['group_name', 'AC 分组'], ['state_raw', 'AC 报告状态'], ['state_display', '状态说明'], ['online_time', '在线时长'],
  ['connection_state', '连接记录状态'],
  ['connection_ip', '连接记录 IP'], ['connection_time', '设备建链时间'], ['resolved_time', '解析建链时间'],
  ['rid1_status', 'Radio 1 状态'], ['rid1_channel', 'Radio 1 信道'], ['rid1_bandwidth', 'Radio 1 带宽'],
  ['rid1_usage', 'Radio 1 占用率'], ['rid1_tx_power', 'Radio 1 发射功率'], ['rid1_clients', 'Radio 1 客户端'],
  ['rid2_status', 'Radio 2 状态'], ['rid2_channel', 'Radio 2 信道'], ['rid2_bandwidth', 'Radio 2 带宽'],
  ['rid2_usage', 'Radio 2 占用率'], ['rid2_tx_power', 'Radio 2 发射功率'], ['rid2_clients', 'Radio 2 客户端'],
  ['rid3_status', 'Radio 3 状态'], ['rid3_channel', 'Radio 3 信道'], ['rid3_bandwidth', 'Radio 3 带宽'],
  ['rid3_usage', 'Radio 3 占用率'], ['rid3_tx_power', 'Radio 3 发射功率'], ['rid3_clients', 'Radio 3 客户端'],
] as const
const nativeFitApConnectionStatus = computed(() => {
  const resource = nativeResourceDetail.value?.resource
  switch (resource?.connection_record_status) {
    case 'observed':
      return resource.connection_record_observed === true
        ? '本次回显已匹配连接记录' : '本次回显未匹配到该 AP 的连接记录'
    case 'unsupported_or_rejected': return '连接记录命令不受支持或被拒绝'
    case 'unparseable': return '连接记录回显无法解析'
    case 'not_captured':
    case undefined: return '本次未采集连接记录'
    default: return '连接记录证据状态未知'
  }
})
let nativeAcRequest: AbortController | undefined
let nativeApRequest: AbortController | undefined
let nativeDetailRequest: AbortController | undefined
let removeNativeStatus: (() => void) | undefined
let legacyPolling = false
let viewMounted = false
const nativeApRows = computed(() => nativeControllerDetail.value?.fit_aps.items || [])
const nativeFitApSummary = computed(() => nativeControllerDetail.value?.fit_ap_summary)
const nativeRowKey = (row: IntegerCatalogDevice) => String(row.device_id)
const nativeReportSelection=ref<InventoryDevice[]>([])
const nativeReportBusy=ref(false)
const nativeReportScope=computed(()=>[nativeKey.value,nativeController.value?.device_id,nativeApSearchApplied.value,nativeApOrgApplied.value].join(':'))
watch(nativeReportScope,()=>{nativeReportSelection.value=[]},{flush:'sync'})
async function exportNativeAcObservation(){
  const scope=nativeScope.value,controller=nativeController.value,address=nativeAcResourceAddress.value,current=nativeAcResourceCurrent.value
  if(!scope||!controller||!address||!current||nativeReportBusy.value||nativeAcResourceBusy.value||current.status!=='observed'
      ||current.source_id===null||current.generation_id===null||!current.observed_at_ns||!current.evidence
      ||String(current.site_id)!==scope.siteId||current.launch_id!==scope.launchId||nativeId(current.ac_id)!==nativeId(controller.device_id)
      ||nativeId(current.address_id)!==nativeId(address.address_id))return
  nativeReportBusy.value=true
  const key=nativeKey.value
  // Let the requested save finish. Feedback belongs to the displayed observation.
  const stillCurrent=()=>viewMounted&&key===nativeKey.value&&nativeAcResourceAddress.value===address
    &&nativeAcResourceCurrent.value===current
  try{
    const result=await downloadBackendResource({apiPath:'/api/v2/integer/catalog/ac-fit-ap-resources/export',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,ac_id:nativeId(current.ac_id),address_id:nativeId(current.address_id),
        role:address.role,address:address.address,source_id:nativeId(current.source_id),generation_id:nativeId(current.generation_id),
        observed_at_ns:current.observed_at_ns,evidence:current.evidence},
      suggestedName:'NetConsole-V2-AC采集资源快照-'+exportTimestamp()+'.xlsx',filters:[{name:'Excel 工作簿',extensions:['xlsx']}]})
    if(!stillCurrent())return
    if(result.status==='saved')ElMessage.success('已保存完整 AC 采集快照，非 Static 基础资源。')
    else if(result.status==='started')ElMessage.info('已请求下载所选采集快照。')
    else if(result.status==='failed')ElMessage.error('采集快照可能已更新或导出失败，请刷新后选择新文件名。')
  }catch{if(stillCurrent())ElMessage.error('采集快照导出失败')}
  finally{nativeReportBusy.value=false}
}
async function exportNativeApInventory(mode:'filtered'|'selected'|'all'){
  const scope=nativeScope.value,controller=nativeController.value,detail=nativeControllerDetail.value
  if(!scope||!controller||!detail||nativeReportBusy.value||nativeApBusy.value||nativeId(detail.device.device_id)!==nativeId(controller.device_id))return
  const query:Record<string,string>={site_id:scope.siteId,requested_launch_id:scope.launchId,ac_id:nativeId(controller.device_id),mode}
  if(mode==='filtered'){
    if(nativeApSearchApplied.value)query.search=nativeApSearchApplied.value
    if(nativeApOrgApplied.value==='__unassigned__')query.unassigned='true'
    else if(nativeApOrgApplied.value)query.org_id=nativeApOrgApplied.value
  }else if(mode==='selected'){
    const ids=nativeReportSelection.value.map(row=>nativeId(row.device_id))
    if(!ids.length||ids.length>64||new Set(ids).size!==ids.length||ids.some(id=>!detail.fit_aps.items.some(row=>nativeId(row.device_id)===id)))return
    query.selected_ids=ids.join(',')
  }
  const key=nativeReportScope.value
  nativeReportBusy.value=true
  try{
    const result=await downloadBackendResource({apiPath:'/api/v2/integer/catalog/fit-ap-inventory/export',query,
      suggestedName:'NetConsole-V2-FIT-AP资源-'+exportTimestamp()+'.xlsx',filters:[{name:'Excel 工作簿',extensions:['xlsx']}]})
    if(key!==nativeReportScope.value)return
    if(result.status==='saved')ElMessage.success('已保存所选 AC 的 FIT-AP 资源工作簿；未核验字段保持空白。')
    else if(result.status==='started')ElMessage.info('已请求下载 FIT-AP 工作簿。')
    else if(result.status==='failed')ElMessage.error('FIT-AP 工作簿未确认保存，检查范围及新文件名。')
  }catch{if(key===nativeReportScope.value)ElMessage.error('FIT-AP 资源导出失败')}
  finally{nativeReportBusy.value=false}
}
const nativeApColumns: NcTableColumn<InventoryDevice>[] = [
  {key:'selection',label:'',type:'selection',valueType:'selection',hideable:false},
  acColumn('name', 'AP 名称', 'name', { fixed: 'left' }),
  acColumn('primary_address', '主管理 IP（首条）', 'ip', { displayValue: row => nativeAddressText(row.primary_address) }),
  acColumn('backup_address', '备用 IP（首条）', 'ip', { displayValue: row => nativeAddressText(row.backup_address) }),
  acColumn('organization', '组织', 'name', { displayValue: row => nativeOrganizationLabel(row) }),
  acColumn('resource', '资源状态', 'status', { displayValue: row => row.retired ? '已退役' : '已登记' }),
  acColumn('status', '在线状态', 'status', { displayValue: () => '未知' }),
  acColumn('actions', '操作', 'actions', { actionLabels: ['详情'] }),
]
function nativeAddressText(value: string | null): string {
  return value == null ? '未登记' : value
}
function nativeOrganizationLabel(row: InventoryDevice): string {
  const orgId = row.org_id
  if (orgId === null) return '未归属组织'
  const exact = nativeId(orgId)
  return nativeOrgChoices.value.find(org => org.value === exact)?.label || '组织资料未加载'
}
function nativeSpreadsheetText(value: string): string {
  const text = value.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, ' ')
  return /^\s*[=+\-@"]/u.test(text) ? `'${text}` : text
}
async function copyNativeApPage(): Promise<void> {
  const detail = nativeControllerDetail.value
  const controller = nativeController.value
  const scope = nativeScope.value
  if (!scope || !detail || !controller || nativeApBusy.value || !detail.fit_aps.items.length
    || String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
    || nativeId(detail.device.device_id) !== nativeId(controller.device_id)) return
  const headers = ['AC 名称', 'AP 名称', '主管理 IP（首条）', '备用 IP（首条）', '组织', '资源状态', '在线状态']
  const rows = detail.fit_aps.items.map(row => [
    detail.device.name, row.name, nativeAddressText(row.primary_address), nativeAddressText(row.backup_address),
    nativeOrganizationLabel(row), row.retired ? '已退役' : '已登记', '未知',
  ])
  try {
    const text = [headers, ...rows].map(cells => cells.map(nativeSpreadsheetText).join('\t')).join('\r\n')
    const result = await getPlatformAdapter().writeClipboardText(text)
    if (!result.success) { ElMessage.error(result.error || '复制失败'); return }
    ElMessage.success('已复制本页 FIT-AP 资源')
  } catch { ElMessage.error('本页资源复制失败') }
}
function nativeId(value: IntegerWireId): string {
  const id = String(value)
  if ((typeof value === 'number' && !Number.isSafeInteger(value)) || !validIntegerId(id)) throw new Error('资源身份无效')
  return id
}
async function collectNativeFitApOptical(addressId: IntegerWireId): Promise<void> {
  const detail = nativeApDetail.value
  const controller = nativeController.value
  const owner = nativeCollectionOwner.value
  if (!owner || !detail || detail.device.retired || !controller || controller.retired || pendingFitApOptical.has(owner)
    || detail.controller_id === null || nativeId(detail.controller_id) !== nativeId(controller.device_id)) return
  const deviceId = nativeId(detail.device.device_id)
  const targetAddressId = nativeId(addressId)
  const address = detail.addresses.items.find(address => nativeId(address.address_id) === targetAddressId)
  if (!address || !canRequestV2NativeCollection('fit-ap', deviceId, targetAddressId)) {
    nativeCollectionError.value = '当前 AP/地址不在已批准的一次采集范围内。'
    return
  }
  const detailGeneration = nativeApDetailGeneration
  const opticalGeneration = nativeOpticalReadGeneration
  const isCurrent = () => owner === nativeCollectionOwner.value && controller === nativeController.value
    && detailGeneration === nativeApDetailGeneration && opticalGeneration === nativeOpticalReadGeneration
  const ordinary = getRuntimeConfig().v2RuntimeCollectionOperations?.includes('fit-ap') === true
  const selection = ordinary ? fitApOpticalSelection(detail.controller_id, detail.controller_assignment_period, address) : undefined
  if (ordinary && !selection) {
    nativeCollectionError.value = '无法核实已选 AP 的 AC 归属或地址，请重新打开详情。'
    return
  }
  pendingFitApOptical.set(owner, { deviceId, addressId: targetAddressId, state: 'collecting' })
  nativeCollectionError.value = ''
  try {
    const result = await requestV2NativeCollection({ operation: 'fit-ap', deviceId, addressId: targetAddressId,
      ...(selection ? { opticalSelection: selection } : {}) })
    if (ordinary && result.status === 'unconfirmed') {
      pendingFitApOptical.set(owner, { deviceId, addressId: targetAddressId, state: 'unconfirmed' })
      return
    }
    if (!isCurrent()) return
    if (result.status !== 'unconfirmed') {
      nativeOpticalHistoryRevisions.set(targetAddressId, (nativeOpticalHistoryRevisions.get(targetAddressId) ?? 0) + 1)
    }
    if (result.status === 'observed') ElMessage.success('AP 光衰已采集并发布到 V2 当前事实；原始数据已保存。')
    else if (result.status === 'raw_only') ElMessage.warning('AP 光衰原始数据已保存，但当前事实尚未发布。')
    else throw new Error(result.status === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : 'AP 光衰采集失败，未发布当前事实。')
    await readNativeOptical(addressId)
  } catch (cause) {
    if (isCurrent()) nativeCollectionError.value = cause instanceof Error ? cause.message : 'AP 光衰采集失败。'
  } finally {
    if (pendingFitApOptical.get(owner)?.state === 'collecting') pendingFitApOptical.delete(owner)
  }
}
async function recoverNativeFitApOptical(): Promise<void> {
  const owner = nativeCollectionOwner.value
  const collection = nativeOpticalCollection.value
  const recover = getPlatformAdapter().recoverV2NativeCollection
  if (!owner || collection?.state !== 'unconfirmed' || !recover) return

  const { deviceId, addressId } = collection
  const detailGeneration = nativeApDetailGeneration
  const opticalGeneration = nativeOpticalReadGeneration
  const isCurrent = () => owner === nativeCollectionOwner.value && detailGeneration === nativeApDetailGeneration
    && opticalGeneration === nativeOpticalReadGeneration
  collection.state = 'recovering'
  nativeCollectionError.value = ''
  try {
    const result = await recover({ operation: 'fit-ap', deviceId, addressId })
    if (result.status !== 'drained') return
    pendingFitApOptical.delete(owner)
    if (isCurrent()) {
      nativeOpticalHistoryRevisions.set(addressId, (nativeOpticalHistoryRevisions.get(addressId) ?? 0) + 1)
      ElMessage.success('已确认上次 AP 光衰采集退出。')
    }
  } catch {
    if (isCurrent()) nativeCollectionError.value = '无法确认上次 AP 光衰采集退出，请稍后再试。'
  } finally {
    if (pendingFitApOptical.get(owner) === collection) collection.state = 'unconfirmed'
  }
}
function nativePageValid(page: { items: IntegerCatalogDevice[]; has_more: boolean; next_cursor: IntegerWireId | null }, kind: string, after?: IntegerWireId): boolean {
  let previous = BigInt(after === undefined ? '0' : nativeId(after))
  if (!Array.isArray(page.items) || page.items.length > 100) return false
  for (const row of page.items) {
    if (!row || row.kind !== kind || typeof row.name !== 'string' || !row.name || typeof row.retired !== 'boolean') return false
    const id = BigInt(nativeId(row.device_id))
    if (id <= previous) return false
    previous = id
  }
  return typeof page.has_more === 'boolean' && (page.has_more
    ? page.items.length > 0 && page.next_cursor !== null && nativeId(page.next_cursor) === String(previous)
    : page.next_cursor === null)
}

function resetNativeOrgChoices(): void {
  nativeOrgRequest?.abort()
  nativeOrgRequest = undefined
  nativeOrgChoices.value = []
  nativeOrgIncomplete.value = false
}
async function loadNativeOrgChoices(): Promise<void> {
  const scope = nativeScope.value
  if (!scope) return
  resetNativeOrgChoices()
  const request = nativeOrgRequest = new AbortController()
  const key = nativeKey.value
  const organizations: IntegerCatalogOrganization[] = []
  let after: IntegerWireId | undefined
  try {
    for (let pageNumber = 0; pageNumber < 10; pageNumber++) {
      const page = await listIntegerCatalogOrganizations(scope.siteId, { afterId: after, signal: request.signal })
      if (request !== nativeOrgRequest || request.signal.aborted || key !== nativeKey.value) return
      if (String(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId || !Array.isArray(page.items)
        || page.items.length > 100) throw new Error('组织范围无效')
      let previous = BigInt(after === undefined ? '0' : nativeId(after))
      for (const org of page.items) {
        const id = BigInt(nativeId(org.org_id))
        if (id <= previous || !org.name) throw new Error('组织分页无效')
        previous = id
        organizations.push(org)
      }
      if (!page.has_more) { if (page.next_cursor !== null) throw new Error('组织游标无效'); break }
      if (page.next_cursor === null || !page.items.length || nativeId(page.next_cursor) !== String(previous)) throw new Error('组织游标无效')
      after = page.next_cursor
      if (pageNumber === 9) nativeOrgIncomplete.value = true
    }
    const names = new Map(organizations.map(org => [nativeId(org.org_id), org.name]))
    const kinds: Record<string, string> = { station: '车站', depot: '车辆段', parking_yard: '停车场', line: '线路', group: '分组' }
    const choices = organizations.map(org => ({
      value: nativeId(org.org_id),
      label: `${org.name} · ${kinds[org.kind] || '组织'}${org.parent_org_id === null ? '' : ' / ' + (names.get(nativeId(org.parent_org_id)) || '上级未加载')}`,
    }))
    const occurrence = new Map<string, number>()
    const counts = new Map<string, number>()
    choices.forEach(choice => counts.set(choice.label, (counts.get(choice.label) || 0) + 1))
    nativeOrgChoices.value = choices.map(choice => {
      if ((counts.get(choice.label) || 0) <= 1) return choice
      const position = (occurrence.get(choice.label) || 0) + 1
      occurrence.set(choice.label, position)
      return { ...choice, label: `${choice.label}（同名条目 ${position}）` }
    })
  } catch {
    if (request === nativeOrgRequest && !request.signal.aborted && key === nativeKey.value) nativeOrgIncomplete.value = true
  } finally { if (request === nativeOrgRequest) nativeOrgRequest = undefined }
}
function queryNativeAps(): void {
  if (!nativeController.value || (nativeApOrg.value && nativeApOrg.value !== '__unassigned__'
    && !nativeOrgChoices.value.some(org => org.value === nativeApOrg.value))) return
  nativeApSearchApplied.value = nativeApQuery.value.trim()
  nativeApOrgApplied.value = nativeApOrg.value
  void loadNativeAp(nativeController.value)
}

function resetNativeOptical(): void {
  nativeOpticalRequest?.abort()
  nativeOpticalRequest = undefined
  nativeOpticalPage.value = undefined
  nativeOpticalAddress.value = undefined
  nativeOpticalBusy.value = false
  nativeOpticalError.value = ''
}
async function readNativeOptical(addressId: IntegerWireId, after?: string): Promise<void> {
  const scope = nativeScope.value
  const controller = nativeController.value
  const detail = nativeApDetail.value
  if (!scope || !controller || controller.retired || !detail || detail.device.retired || !nativeApVisible.value
    || !detail.addresses.items.some(address => nativeId(address.address_id) === nativeId(addressId))) return
  nativeOpticalReadGeneration++
  nativeCollectionError.value = ''
  resetNativeOptical()
  nativeOpticalAddress.value = addressId
  nativeOpticalBusy.value = true
  const request = nativeOpticalRequest = new AbortController()
  const key = nativeKey.value
  try {
    const result = await getFitApOpticalPage({
      ...scope, fitApId: detail.device.device_id, addressId,
    }, { after, signal: request.signal })
    if (request !== nativeOpticalRequest || request.signal.aborted || key !== nativeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId
      || nativeId(result.fit_ap_id) !== nativeId(detail.device.device_id) || nativeId(result.address_id) !== nativeId(addressId)
      || result.items.some(item => nativeId(item.ac_id) !== nativeId(controller.device_id))) throw new Error('当前光衰 AP/AC 关联范围无效')
    nativeOpticalPage.value = result
  } catch {
    if (request === nativeOpticalRequest && !request.signal.aborted && key === nativeKey.value) nativeOpticalError.value = '当前光衰无法读取；不代表光衰正常或设备离线。'
  } finally { if (request === nativeOpticalRequest) { nativeOpticalRequest = undefined; nativeOpticalBusy.value = false } }
}
function openNativeOpticalHistory(addressId: IntegerWireId): void {
  const scope = nativeScope.value
  const controller = nativeController.value
  const detail = nativeApDetail.value
  if (!scope || !controller || !detail || !nativeApVisible.value || detail.controller_id == null
    || String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
    || nativeId(detail.controller_id) !== nativeId(controller.device_id)) return
  nativeOpticalHistorySelection.value = addressId
}
function nativeObservationTime(value: string): string {
  if (!validIntegerId(value)) return '未知'
  const stamp = new Date(Number(BigInt(value) / 1000000n))
  return Number.isNaN(stamp.getTime()) ? '未知' : stamp.toLocaleString()
}
function nativePower(value: number | null): string {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '未知'
}
const nativeOpticalColumns: NcTableColumn<FitApOpticalPage['items'][number]>[] = [
  acColumn('interface', '接口', 'port'),
  acColumn('rx_dbm', '接收 (dBm)', 'number', { displayValue: row => nativePower(row.rx_dbm) }),
  acColumn('tx_dbm', '发送 (dBm)', 'number', { displayValue: row => nativePower(row.tx_dbm) }),
  acColumn('observed_at_ns', '观测时间', 'datetime', { displayValue: row => nativeObservationTime(row.observed_at_ns) }),
]
const nativeOpticalRowKey = (row: FitApOpticalPage['items'][number]) => row.interface
function resetNativeNeighborProof(): void {
  nativeNeighborProofRequest?.abort()
  nativeNeighborProofRequest = undefined
  nativeNeighborProof.value = undefined
  nativeNeighborProofBusy.value = false
  nativeNeighborProofError.value = ''
}

function cancelNativeNeighborProof(): void {
  resetNativeNeighborProof()
  nativeNeighborProofError.value = '读取已取消；剩余快照未核对，不表示无邻居。'
}

async function readNativeNeighborProof(): Promise<void> {
  const scope = nativeScope.value
  const summary = nativeSwitchAssociation.value
  const detail = nativeApDetail.value
  const controller = nativeController.value
  if (!scope || !summary || !detail || !controller || controller.retired || detail.device.retired
    || !nativeApVisible.value || summary.association_state !== 'reported_ip_match'
    || summary.switch_device_id == null || summary.switch_address_id == null || !summary.lldp_observed_at_ns
    || summary.ac_id === null || nativeId(summary.ac_id) !== nativeId(controller.device_id)
    || nativeId(summary.fit_ap_id) !== nativeId(detail.device.device_id)) return
  resetNativeNeighborProof()
  const current = nativeNeighborProofRequest = new AbortController()
  const key = nativeKey.value
  const apId = nativeId(detail.device.device_id)
  const acId = nativeId(controller.device_id)
  const switchId = nativeId(summary.switch_device_id)
  const switchAddressId = nativeId(summary.switch_address_id)
  nativeNeighborProofBusy.value = true
  let failure = '当前 LLDP 快照或登记关联已变化，请重新读取关联，不表示设备无邻居。'
  try {
    let cursor: string | undefined
    let match: NativeNeighborProof | undefined
    for (let pageIndex = 0; pageIndex < 25; pageIndex++) {
      const page = await getSwitchLldpPage({ ...scope, deviceId: switchId, addressId: switchAddressId }, {
        cursor, signal: current.signal,
      })
      if (current !== nativeNeighborProofRequest || current.signal.aborted || key !== nativeKey.value) return
      if (String(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId
        || nativeId(page.device_id) !== switchId || nativeId(page.address_id) !== switchAddressId
        || page.status !== 'observed' || page.observed_at_ns !== summary.lldp_observed_at_ns
        || page.association_basis !== 'CURRENT_STATIC_MANAGEMENT_ADDRESS'
        || !page.neighbor_associations || page.neighbor_associations.length !== page.items.length) throw new Error('快照或关联已变化')
      for (const [index, neighbor] of page.items.entries()) {
        const association = page.neighbor_associations[index]
        if (association?.state !== 'MAPPED' || nativeId(association.device_id) !== apId
          || neighbor.local_interface !== summary.interface_name || !neighbor.neighbor_ip
          || (summary.ap_mac !== null && neighbor.neighbor_mac?.toLowerCase() !== summary.ap_mac.toLowerCase())) continue
        if (match) {
          failure = '该快照内对应当前 AP 的邻居记录不唯一，不能选择一条作为证明。'
          throw new Error('邻居证据不唯一')
        }
        match = { ...neighbor, role: association.role, addressId: association.address_id }
      }
      if (page.next_cursor === null) break
      if (pageIndex === 24) {
        failure = '已达本次快照核对上限（1000 条），剩余未覆盖，不能判断是否存在唯一匹配邻居。'
        throw new Error('快照核对不完整')
      }
      // Native cursor is bound to the exact persisted snapshot digest and
      // monotonically increasing 40-row offset, never an unbounded walk.
      const next = /^([a-f0-9]{64}):([1-9][0-9]{0,2})$/.exec(page.next_cursor)
      if (!next || page.items.length !== 40 || Number(next[2]) !== (pageIndex + 1) * 40
        || (cursor !== undefined && cursor.split(':')[0] !== next[1])) throw new Error('快照游标无效')
      cursor = page.next_cursor
    }
    if (!match) {
      failure = '已核对该快照，但未确认唯一对应当前登记 AP 地址的邻居；不表示设备无邻居或离线。'
      throw new Error('无唯一确认')
    }
    // Reopen the exact mapped address, not all AP addresses. The independent
    // native projection determines identity; compare the currently registered
    // literal and role before showing the reported neighbor.
    const addressId = nativeId(match.addressId)
    const predecessor = BigInt(addressId) - 1n
    const actual = await getIntegerInventoryDetail(scope.siteId, apId, {
      afterAddressId: predecessor > 0n ? String(predecessor) : undefined, signal: current.signal,
    })
    if (current !== nativeNeighborProofRequest || current.signal.aborted || key !== nativeKey.value) return
    const address = actual.addresses.items.find(item => nativeId(item.address_id) === addressId)
    let sameAddress = address?.address === match.neighbor_ip
    if (!sameAddress && address?.address.includes(':') && match.neighbor_ip?.includes(':')
      && !address.address.includes('%') && !match.neighbor_ip.includes('%')) {
      try { sameAddress = new URL(`http://[${address.address}]/`).hostname === new URL(`http://[${match.neighbor_ip}]/`).hostname } catch { /* reject malformed literal */ }
    }
    if (String(actual.site_id) !== scope.siteId || actual.launch_id !== scope.launchId
      || nativeId(actual.device.device_id) !== apId || actual.device.kind !== 'fit_ap' || actual.device.retired
      || actual.controller_id === null || nativeId(actual.controller_id) !== acId || !address
      || address.role !== match.role || !sameAddress) throw new Error('当前 AP 地址已变化')
    // Recheck the original business association after completing the pages.
    // A newer observation or differently matched address must not be
    // combined with an earlier saved summary.
    const apPredecessor = BigInt(apId) - 1n
    const checked = await getTracksideApBusinessPage(scope, {
      after: apPredecessor > 0n ? String(apPredecessor) : undefined, signal: current.signal,
    })
    if (current !== nativeNeighborProofRequest || current.signal.aborted || key !== nativeKey.value) return
    const row = checked.items[0]
    if (String(checked.site_id) !== scope.siteId || checked.launch_id !== scope.launchId
      || !row || nativeId(row.fit_ap_id) !== apId || row.ac_id === null || nativeId(row.ac_id) !== acId
      || row.association_state !== 'reported_ip_match' || row.switch_device_id == null || row.switch_address_id == null
      || nativeId(row.switch_device_id) !== switchId || nativeId(row.switch_address_id) !== switchAddressId
      || row.interface_name !== summary.interface_name || row.ap_mac !== summary.ap_mac
      || row.lldp_observed_at_ns !== summary.lldp_observed_at_ns || nativeSwitchAssociation.value !== summary) {
      throw new Error('业务关联已变化')
    }
    nativeNeighborProof.value = match
  } catch {
    if (current === nativeNeighborProofRequest && !current.signal.aborted && key === nativeKey.value) {
      nativeNeighborProofError.value = failure
    }
  } finally {
    if (current === nativeNeighborProofRequest) { nativeNeighborProofRequest = undefined; nativeNeighborProofBusy.value = false }
  }
}

function resetNativeSwitchAssociation(): void {
  resetNativeNeighborProof()
  nativeSwitchAssociationRequest?.abort()
  nativeSwitchAssociationRequest = undefined
  nativeSwitchAssociation.value = undefined
  nativeSwitchAssociationBusy.value = false
  nativeSwitchAssociationError.value = ''
}

async function readNativeSwitchAssociation(): Promise<void> {
  const scope = nativeScope.value
  const controller = nativeController.value
  const detail = nativeApDetail.value
  if (!scope || !controller || controller.retired || !detail || detail.device.retired || !nativeApVisible.value
    || detail.controller_id === null || nativeId(detail.controller_id) !== nativeId(controller.device_id)) return
  resetNativeSwitchAssociation()
  const request = nativeSwitchAssociationRequest = new AbortController()
  nativeSwitchAssociationBusy.value = true
  const key = nativeKey.value
  const apId = nativeId(detail.device.device_id)
  const acId = nativeId(controller.device_id)
  // The trackside endpoint is ordered by exact positive integer AP ID. Start
  // immediately before this AP: never scan other pages or match by name/IP.
  const predecessor = BigInt(apId) - 1n
  try {
    const result = await getTracksideApBusinessPage(scope, {
      after: predecessor > 0n ? String(predecessor) : undefined, signal: request.signal,
    })
    if (request !== nativeSwitchAssociationRequest || request.signal.aborted || key !== nativeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId) throw new Error('交换机关联范围已变化')
    const row = result.items[0]
    if (!row || nativeId(row.fit_ap_id) !== apId) {
      nativeSwitchAssociationError.value = '此登记 AP 暂无可核对的轨旁关联记录；不代表设备离线。'
      return
    }
    if (row.ac_id === null || nativeId(row.ac_id) !== acId) throw new Error('所属 AC 已变化')
    nativeSwitchAssociation.value = row
  } catch {
    if (request === nativeSwitchAssociationRequest && !request.signal.aborted && key === nativeKey.value) {
      nativeSwitchAssociationError.value = '已保存交换机关联无法核对；不代表设备离线。'
    }
  } finally {
    if (request === nativeSwitchAssociationRequest) {
      nativeSwitchAssociationRequest = undefined
      nativeSwitchAssociationBusy.value = false
    }
  }
}

function resetNativeResourceDetail(): void {
  nativeResourceDetailRequest?.abort()
  nativeResourceDetailRequest = undefined
  nativeResourceDetail.value = undefined
  nativeResourceDetailBusy.value = false
  nativeResourceDetailError.value = ''
}

function resetNativeApDetail(): void {
  nativeApDetailGeneration++
  nativeCollectionError.value = ''
  resetNativeOptical()
  nativeOpticalHistorySelection.value = undefined
  nativeOpticalHistoryRevisions.clear()
  resetNativeSwitchAssociation()
  nativeDetailRequest?.abort()
  nativeDetailRequest = undefined
  nativeApDetail.value = undefined
  nativeApVisible.value = false
  nativeDetailBusy.value = false
  nativeDetailError.value = ''
  resetNativeResourceDetail()
}
function resetNativeAp(): void {
  resetNativeUnauthenticated()
  nativeAcResourceRequest?.abort()
  nativeAcResourceRequest = undefined
  nativeAcResourceCurrent.value = undefined
  nativeAcResourceAddressId.value = ''
  nativeAcResourceCursors.value = [undefined]
  nativeAcResourceGroupSelection.value = ''
  nativeAcResourceSearch.value = nativeAcResourceSearchApplied.value = ''
  nativeAcResourceBusy.value = false
  nativeAcResourceError.value = ''
  nativeAcResourceCollectionBusy.value = false
  nativeAcResourceCollectionError.value = ''
  nativeApConnectionEvidenceTarget.value = undefined
  nativeApRequest?.abort()
  nativeApRequest = undefined
  nativeController.value = undefined
  nativeControllerDetail.value = undefined
  nativeAcVisible.value = false
  nativeApCursors.value = [undefined]
  nativeApQuery.value = nativeApSearchApplied.value = nativeApOrg.value = nativeApOrgApplied.value = ''
  nativeApBusy.value = false
  nativeApError.value = ''
  resetNativeApDetail()
}

function clearNativeAcBatchTimer(): void {
  if (nativeAcBatchTimer !== undefined) { clearTimeout(nativeAcBatchTimer); nativeAcBatchTimer = undefined }
}

function resetNativeAcBatch(): void {
  nativeAcBatchGeneration++
  nativeAcBatchRequest?.abort()
  nativeAcBatchRequest = undefined
  clearNativeAcBatchTimer()
  for(const request of nativeAcBatchAddressRequests.values()) request.abort()
  nativeAcBatchAddressRequests.clear()
  nativeAcBatchSelection.value = []
  nativeAcBatchAddresses.value = {}
  nativeAcBatchAddressByDevice.value = {}
  nativeAcBatchStatus.value = null
  nativeAcBatchEvidenceSelection.value = undefined
  nativeAcBatchHistoryTarget.value = null
  nativeAcBatchHistoryRevision.value = 0
  nativeAcBatchBusy.value = false
  nativeAcBatchError.value = ''
  nativeAcBatchStatusKnown.value = false
  nativeAcBatchReading.value = false
  nativeAcBatchExpectedId = undefined
  nativeAcBatchReadbackKey = ''
}

function toggleNativeAcBatchSelection(row: InventoryDevice): void {
  if (nativeAcBatchActive.value || nativeAcBatchBusy.value || row.retired) return
  const id = nativeId(row.device_id)
  const index = nativeAcBatchSelection.value.findIndex(item => nativeId(item.device_id) === id)
  if (index >= 0) {
    nativeAcBatchSelection.value.splice(index, 1)
    nativeAcBatchAddressRequests.get(id)?.abort()
    nativeAcBatchAddressRequests.delete(id)
    const nextAddresses = { ...nativeAcBatchAddresses.value }
    delete nextAddresses[id]
    nativeAcBatchAddresses.value = nextAddresses
    const nextSelected = { ...nativeAcBatchAddressByDevice.value }
    delete nextSelected[id]
    nativeAcBatchAddressByDevice.value = nextSelected
  } else if (nativeAcBatchSelection.value.length < 1000) {
    nativeAcBatchSelection.value.push(row)
    void loadNativeAcBatchAddresses(row)
  }
}

function nativeAcBatchSelected(row: InventoryDevice): boolean {
  const id = nativeId(row.device_id)
  return nativeAcBatchSelection.value.some(item => nativeId(item.device_id) === id)
}

function nativeAcBatchAddressesFor(row: InventoryDevice): readonly NativeAcBatchAddress[] {
  return nativeAcBatchAddresses.value[nativeId(row.device_id)] || []
}

function selectedNativeAcBatchAddress(row: InventoryDevice): NativeAcBatchAddress | undefined {
  const id = nativeAcBatchAddressByDevice.value[nativeId(row.device_id)]
  const matches = nativeAcBatchAddressesFor(row).filter(address => String(address.address_id) === id)
  return matches.length === 1 ? matches[0] : undefined
}

function registeredNativeAcBatchAddresses(detail: InventoryDetail): NativeAcBatchAddress[] {
  const addresses = detail.addresses.items.filter(address => ['PRIMARY', 'BACKUP'].includes(address.role))
    .map(address => {
      if (!validIntegerId(String(address.address_id)) || typeof address.address !== 'string' || !address.address)
        throw new Error('管理地址资料不完整')
      return { address_id: nativeId(address.address_id), role: address.role as NativeAcBatchAddress['role'], address: address.address }
    })
  if (!addresses.length || new Set(addresses.map(item => item.address_id)).size !== addresses.length
    || new Set(addresses.map(item => item.role)).size !== addresses.length)
    throw new Error('没有唯一可核验的管理地址')
  return addresses
}

function setNativeAcBatchAddress(row: InventoryDevice, addressId: string): void {
  if (nativeAcBatchActive.value || nativeAcBatchBusy.value || !nativeAcBatchSelected(row)) return
  const id = nativeId(row.device_id)
  if (nativeAcBatchAddressesFor(row).some(address => String(address.address_id) === addressId)) {
    nativeAcBatchAddressByDevice.value = { ...nativeAcBatchAddressByDevice.value, [id]: addressId }
  }
}

async function loadNativeAcBatchAddresses(row: InventoryDevice): Promise<void> {
  const scope = nativeScope.value
  const id = nativeId(row.device_id)
  if (!scope || !nativeAcBatchSelected(row)) return
  nativeAcBatchAddressRequests.get(id)?.abort()
  const request = new AbortController()
  nativeAcBatchAddressRequests.set(id, request)
  const current = () => !request.signal.aborted && nativeAcBatchAddressRequests.get(id) === request
    && nativeAcBatchSelected(row) && scope === nativeScope.value
  try {
    const detail = await getIntegerInventoryDetail(scope.siteId, id, { signal: request.signal })
    if (!current()) return
    if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId || nativeId(detail.device.device_id) !== id
      || detail.device.kind !== 'ac' || detail.device.retired || detail.addresses.has_more) throw new Error('选定 AC 或管理地址已变化')
    const addresses = registeredNativeAcBatchAddresses(detail)
    nativeAcBatchAddresses.value = { ...nativeAcBatchAddresses.value, [id]: addresses }
    // Initial selection only. A fresh validation conflict never silently selects a replacement.
    const preferred = addresses.find(address => address.role === 'PRIMARY') || addresses[0]!
    nativeAcBatchAddressByDevice.value = { ...nativeAcBatchAddressByDevice.value, [id]: String(preferred.address_id) }
  } catch (cause) {
    if (current()) nativeAcBatchError.value = `AC ${row.name}：${cause instanceof Error ? cause.message : '管理地址读取失败'}，批量采集未启动`
  } finally {
    if (nativeAcBatchAddressRequests.get(id) === request) nativeAcBatchAddressRequests.delete(id)
  }
}

function nativeAcBatchStateLabel(state: AcResourceBatchStatus['items'][number]['state']): string {
  return ({ waiting: '等待', ready: '预检通过', blocked: '预检阻断', queued: '排队', preparing: '准备中', running: '采集中',
    observed: '已确认', raw_only: '仅 Raw', failed: '失败', cancelled: '已取消', not_submitted: '未提交',
    readback_unconfirmed: '回读未确认', drain_unconfirmed: '排空未确认' } as Record<string, string>)[state] || state
}

function nativeAcBatchStatusLabel(status: AcResourceBatchStatus['status']): string {
  return ({ idle: '未启动', preflight: '预检中', running: '采集中', completed: '已完成', cancelled: '已停止',
    partial: '部分完成', failed: '失败', drain_unconfirmed: '排空未确认' } as Record<string, string>)[status] || status
}

function openNativeAcBatchHistory(item: AcResourceBatchStatus['items'][number]): void {
  if (['observed', 'raw_only', 'readback_unconfirmed'].includes(item.state) && item.task_id && item.session_id) {
    nativeAcBatchHistoryTarget.value = item
  }
}

function openNativeAcBatchEvidence(item: AcResourceBatchStatus['items'][number]): void {
  const batchId = nativeAcBatchStatus.value?.batch_id
  if (!batchId) return
  nativeAcBatchEvidenceSelection.value = { batchId, acId: String(item.ac_id), addressId: String(item.address_id), role: item.role }
}

function refreshNativeAcCurrentAfterBatch(result: AcResourceBatchStatus): void {
  if (!['completed', 'cancelled', 'partial', 'failed'].includes(result.status)) return
  const successful = result.items.filter(item => item.state === 'observed' || item.state === 'raw_only')
  if (!successful.length) return
  const readbackKey = `${result.batch_id || 'terminal'}:${result.status}:${successful.map(item => `${item.ac_id}:${item.address_id}:${item.state}`).join(',')}`
  if (readbackKey === nativeAcBatchReadbackKey) return
  nativeAcBatchReadbackKey = readbackKey
  if (!nativeAcBatchHistoryTarget.value) {
    nativeAcBatchHistoryTarget.value = successful[0] || null
    if (nativeAcBatchHistoryTarget.value) nativeAcBatchHistoryRevision.value += 1
  }
  const detail = nativeControllerDetail.value
  const addressId = nativeAcResourceAddressId.value
  const current = detail && addressId ? successful.find(item => item.state === 'observed'
    && String(item.ac_id) === nativeId(detail.device.device_id)
    && String(item.address_id) === addressId) : undefined
  if (detail && addressId && current) {
    nativeAcResourceHistoryRevision.value += 1
    void readNativeAcResource(detail)
  }
}

async function refreshNativeAcBatch(expectedBatchId = nativeAcBatchExpectedId): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !nativeAcBatchSupported.value) return
  nativeAcBatchExpectedId = expectedBatchId
  clearNativeAcBatchTimer()
  nativeAcBatchRequest?.abort()
  const request = nativeAcBatchRequest = new AbortController()
  const generation = nativeAcBatchGeneration
  nativeAcBatchReading.value = true
  try {
    const result = await getAcResourceBatch(scope, request.signal, expectedBatchId)
    if (request !== nativeAcBatchRequest || request.signal.aborted || generation !== nativeAcBatchGeneration || scope !== nativeScope.value) return
    nativeAcBatchStatus.value = result
    nativeAcBatchStatusKnown.value = true
    nativeAcBatchExpectedId = undefined
    nativeAcBatchError.value = ''
    refreshNativeAcCurrentAfterBatch(result)
    if (['preflight', 'running', 'drain_unconfirmed'].includes(result.status) && result.batch_id !== null) {
      nativeAcBatchTimer = setTimeout(() => { void refreshNativeAcBatch(result.batch_id || undefined) }, 1000)
    }
  } catch (cause) {
    if (request === nativeAcBatchRequest && !request.signal.aborted && generation === nativeAcBatchGeneration) {
      nativeAcBatchStatusKnown.value = false
      nativeAcBatchError.value = cause instanceof Error ? cause.message : 'AC/FIT-AP 批量状态读取失败。'
    }
  } finally {
    if (request === nativeAcBatchRequest) {
      nativeAcBatchRequest = undefined
      nativeAcBatchReading.value = false
    }
  }
}

function retryNativeAcBatchStatus(): void {
  if (nativeAcBatchBusy.value || nativeAcBatchReading.value) return
  void refreshNativeAcBatch()
}

async function startNativeAcResourceBatch(): Promise<void> {
  const scope = nativeScope.value
  const adapter = getPlatformAdapter()
  const selected = [...nativeAcBatchSelection.value]
  if (!scope || !adapter.startV2AcResourceBatch || !nativeAcBatchCanStart.value) return
  // Freeze the visible selection before any asynchronous verification.
  const expected = selected.map(row => ({ ...selectedNativeAcBatchAddress(row)! }))
  nativeAcBatchBusy.value = true
  nativeAcBatchError.value = ''
  nativeAcBatchEvidenceSelection.value = undefined
  nativeAcBatchHistoryTarget.value = null
  nativeAcBatchHistoryRevision.value = 0
  nativeAcBatchReadbackKey = ''
  nativeAcBatchGeneration++
  nativeAcBatchRequest?.abort()
  nativeAcBatchReading.value = false
  const request = nativeAcBatchRequest = new AbortController()
  const key = nativeKey.value
  try {
    const details = await Promise.all(selected.map(row => getIntegerInventoryDetail(scope.siteId, nativeId(row.device_id), { signal: request.signal })))
    if (request.signal.aborted || key !== nativeKey.value || scope !== nativeScope.value) return
    const targets: V2AcResourceBatchTarget[] = []
    const conflicts: string[] = []
    details.forEach((detail, index) => {
      const selectedRow = selected[index]!
      const id = nativeId(selectedRow.device_id)
      const previous = expected[index]!
      let registered: NativeAcBatchAddress[] = []
      try {
        if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
          || nativeId(detail.device.device_id) !== id || detail.device.kind !== 'ac'
          || detail.device.retired || detail.addresses.has_more) throw new Error('设备或范围已变化')
        registered = registeredNativeAcBatchAddresses(detail)
        const address = registered.find(item => item.address_id === previous.address_id)
        if (!address || address.role !== previous.role || address.address !== previous.address) throw new Error('原管理地址已变化')
        targets.push({ ac_id: id, address_id: nativeId(previous.address_id), role: previous.role, address: previous.address })
      } catch {
        // Publish only authenticated fresh options for that row, never a replacement selection.
        nativeAcBatchAddresses.value = { ...nativeAcBatchAddresses.value, [id]: registered }
        const next = { ...nativeAcBatchAddressByDevice.value }
        delete next[id]
        nativeAcBatchAddressByDevice.value = next
        conflicts.push(selectedRow.name)
      }
    })
    if (conflicts.length) throw new Error(`AC ${conflicts.join('、')} 管理地址或设备范围已变化，请重新选择冲突目标；本次批量采集未启动`)
    nativeAcBatchStatusKnown.value = false
    nativeAcBatchExpectedId = undefined
    const result = await adapter.startV2AcResourceBatch(targets)
    if (request.signal.aborted || key !== nativeKey.value || scope !== nativeScope.value) return
    if (result.status === 'accepted') {
      if (nativeAcBatchRequest === request) nativeAcBatchRequest = undefined
      await refreshNativeAcBatch(result.batchId)
      if (!nativeAcBatchError.value) ElMessage.info(`已提交 ${targets.length} 个 AC 的批量资源采集`)
    } else if (result.status === 'cancelled') {
      nativeAcBatchStatusKnown.value = true
      nativeAcBatchError.value = 'AC/FIT-AP 批量采集已取消，未自动重试。'
    } else if (result.status === 'unconfirmed') {
      nativeAcBatchStatus.value = null
      nativeAcBatchError.value = 'AC/FIT-AP 批量采集结果未确认，正在读取正式批次状态。'
      // The IPC start result is not the ownership authority. Re-read the
      // scoped backend batch before exposing stop/recovery to the operator.
      await refreshNativeAcBatch(result.batchId)
    } else {
      nativeAcBatchStatusKnown.value = true
      nativeAcBatchError.value = 'AC/FIT-AP 批量采集未启动，未提交任何目标。'
    }
  } catch (cause) {
    if (request.signal.aborted || key !== nativeKey.value) return
    if (!nativeAcBatchStatusKnown.value) {
      nativeAcBatchStatus.value = null
      await refreshNativeAcBatch()
    } else {
      nativeAcBatchError.value = cause instanceof Error ? cause.message : 'AC/FIT-AP 批量采集未启动。'
    }
  } finally {
    if (request === nativeAcBatchRequest) nativeAcBatchRequest = undefined
    if (key === nativeKey.value) nativeAcBatchBusy.value = false
  }
}

async function stopNativeAcResourceBatch(): Promise<void> {
  const scope = nativeScope.value
  const batchId = nativeAcBatchStatus.value?.batch_id
  if (!scope || !batchId || !nativeAcBatchCanStop.value) return
  nativeAcBatchBusy.value = true
  nativeAcBatchExpectedId = batchId
  nativeAcBatchError.value = ''
  clearNativeAcBatchTimer()
  nativeAcBatchRequest?.abort()
  nativeAcBatchReading.value = false
  const request = nativeAcBatchRequest = new AbortController()
  try {
    const result = await stopAcResourceBatch(scope, batchId, request.signal)
    if (request.signal.aborted || scope !== nativeScope.value) return
    nativeAcBatchStatus.value = result
    if (result.status === 'drain_unconfirmed') nativeAcBatchError.value = '批量采集已请求停止，但排空未确认；已锁定再次启动，请稍后读取状态。'
    else ElMessage.info('AC/FIT-AP 批量采集已请求停止并回读状态。')
    if (nativeAcBatchRequest === request) nativeAcBatchRequest = undefined
    await refreshNativeAcBatch(batchId)
  } catch (cause) {
    if (!request.signal.aborted) {
      nativeAcBatchStatusKnown.value = false
      nativeAcBatchError.value = cause instanceof Error ? cause.message : 'AC/FIT-AP 批量停止失败。'
    }
  } finally {
    if (request === nativeAcBatchRequest) nativeAcBatchRequest = undefined
    if (scope === nativeScope.value) nativeAcBatchBusy.value = false
  }
}

async function readNativeAcResource(detail: InventoryDetail, cursors: (string | undefined)[] = [undefined]): Promise<void> {
  const scope = nativeScope.value
  const controller = nativeController.value
  const address = detail.addresses.items.find(item => String(item.address_id) === nativeAcResourceAddressId.value)
  if (!scope || !controller || !address || nativeId(detail.device.device_id) !== nativeId(controller.device_id)) return
  resetNativeUnauthenticated()
  resetNativeResourceDetail()
  nativeAcResourceRequest?.abort()
  const request = nativeAcResourceRequest = new AbortController()
  const key = nativeKey.value
  nativeAcResourceBusy.value = true
  nativeAcResourceCurrent.value = undefined
  nativeAcResourceError.value = ''
  try {
    const target = { ...scope, acId: detail.device.device_id, addressId: address.address_id }
    const cursor = cursors[cursors.length - 1]
    const groupFilter = nativeAcResourceGroupFilter.value
    const search = nativeAcResourceSearchApplied.value
    const result = await getFitApResourceCurrent(target, request.signal, cursor, groupFilter, search)
    if (request !== nativeAcResourceRequest || request.signal.aborted || key !== nativeKey.value
      || nativeAcResourceAddressId.value !== String(address.address_id)) return
    nativeAcResourceCurrent.value = result
    nativeAcResourceCursors.value = cursors
    if (nativeApDetail.value) void readNativeFitApDetail(nativeApDetail.value)
  } catch {
    if (request === nativeAcResourceRequest && !request.signal.aborted && key === nativeKey.value) {
      nativeAcResourceError.value = 'AC/FIT-AP 资源快照暂不可读取或观测已变化；未知不代表没有资源。请重新读取首页。'
      nativeAcResourceCursors.value = [undefined]
    }
  } finally {
    if (request === nativeAcResourceRequest) { nativeAcResourceRequest = undefined; nativeAcResourceBusy.value = false }
  }
}
function selectNativeAcResourceGroup(value: string): void {
  if (nativeAcResourceGroupSelection.value === value) return
  nativeAcResourceGroupSelection.value = value
  nativeAcResourceCursors.value = [undefined]
  const detail = nativeControllerDetail.value
  if (detail) void readNativeAcResource(detail)
}
function applyNativeAcResourceSearch(): void {
  const search = nativeAcResourceSearch.value.trim()
  if (nativeAcResourceSearchApplied.value === search && !nativeAcResourceError.value) return
  nativeAcResourceSearchApplied.value = search
  nativeAcResourceCursors.value = [undefined]
  const detail = nativeControllerDetail.value
  if (detail) void readNativeAcResource(detail)
}
function selectNativeAcResourceAddress(addressId: string): void {
  const detail = nativeControllerDetail.value
  if (!detail || nativeAcBatchActive.value || nativeAcResourceCollectionBusy.value || !detail.addresses.items.some(item => String(item.address_id) === addressId)) return
  nativeAcResourceAddressId.value = addressId
  nativeAcResourceGroupSelection.value = ''
  nativeAcResourceSearch.value = nativeAcResourceSearchApplied.value = ''
  nativeApConnectionEvidenceTarget.value = undefined
  nativeAcResourceCursors.value = [undefined]
  nativeAcResourceCollectionError.value = ''
  void readNativeAcResource(detail)
}
async function collectNativeAcFitApResources(addressId: IntegerWireId): Promise<void> {
  const scope = nativeScope.value
  const detail = nativeControllerDetail.value
  if (!scope || nativeAcBatchBlocksCollection.value || !detail || detail.device.retired || !nativeController.value || nativeController.value.retired || nativeAcResourceCollectionBusy.value || nativeAcUncertainAddress.value || nativeAcPendingAddress.value) return
  const deviceId = nativeId(detail.device.device_id)
  const targetAddressId = nativeId(addressId)
  if (nativeAcResourceAddressId.value !== targetAddressId || !canRequestV2NativeCollection('ac-fit-ap-resources', deviceId, targetAddressId)) {
    nativeAcResourceCollectionError.value = '当前 AC/地址不在已批准的一次资源采集范围内。'
    return
  }
  const key = nativeKey.value
  const stillCurrent = () => key === nativeKey.value && nativeController.value !== undefined
    && nativeId(nativeController.value.device_id) === deviceId && nativeAcResourceAddressId.value === targetAddressId
  const ownerKey=nativeAcOwnerKey.value
  const ordinary=ordinaryAcResources()
  if(ordinary)nativeAcPending.value[ownerKey]=targetAddressId
  nativeAcResourceCollectionBusy.value = true
  nativeAcResourceCollectionError.value = ''
  try {
    const result = await requestV2NativeCollection({ operation: 'ac-fit-ap-resources', deviceId, addressId: targetAddressId }).catch(cause=>{
      if(ordinary)nativeAcUncertain.value[ownerKey]=targetAddressId
      throw cause
    })
    if(ordinary&&result.status==='unconfirmed')nativeAcUncertain.value[ownerKey]=targetAddressId
    if (!stillCurrent()) return
    if (ordinary && result.status !== 'unconfirmed') nativeAcResourceHistoryRevision.value += 1
    if (result.status === 'observed') ElMessage.success('AC/FIT-AP 资源已采集并发布到 V2 当前事实；原始数据已保存。')
    else if (result.status === 'raw_only') ElMessage.warning('AC/FIT-AP 资源原始数据已保存，但当前事实尚未发布。')
    else throw new Error(result.status === 'unconfirmed' ? '采集结果尚未确认，请勿重复操作。' : 'AC/FIT-AP 资源采集失败，未发布当前事实。')
    await readNativeAcResource(detail)
  } catch (cause) {
    if (stillCurrent()) nativeAcResourceCollectionError.value = cause instanceof Error ? cause.message : 'AC/FIT-AP 资源采集失败。'
  } finally {
    if(ordinary&&nativeAcPending.value[ownerKey]===targetAddressId)delete nativeAcPending.value[ownerKey]
    if (stillCurrent()) nativeAcResourceCollectionBusy.value = false
  }
}
async function recoverNativeAcResources(): Promise<void> {
  const key=nativeAcOwnerKey.value, scope=nativeScope.value, detail=nativeControllerDetail.value
  const address=nativeAcUncertainAddress.value
  if(!scope||!detail||!address||address!==nativeAcResourceAddressId.value||nativeAcRecoverBusy.value||!ordinaryAcResources())return
  const adapter=getPlatformAdapter()
  if(!adapter.recoverV2NativeCollection)return
  nativeAcRecoverBusy.value=true
  try {
    const proof=await adapter.recoverV2NativeCollection({operation:'ac-fit-ap-resources',deviceId:nativeId(detail.device.device_id),addressId:address})
    if(proof.status==='drained'&&nativeAcUncertain.value[key]===address){
      delete nativeAcUncertain.value[key]
      if(nativeAcOwnerKey.value===key){
        nativeAcResourceCollectionError.value='已确认上次原生采集退出；原失败结果保持不变，可重新发起采集。'
        nativeAcResourceHistoryRevision.value+=1
        await readNativeAcResource(detail)
      }
    }else if(nativeAcOwnerKey.value===key)nativeAcResourceCollectionError.value='原生退出仍未确认，不会重新启动采集。'
  }catch{if(nativeAcOwnerKey.value===key)nativeAcResourceCollectionError.value='原生退出确认失败，请稍后再试。'}
  finally{nativeAcRecoverBusy.value=false}
}
function invalidateNativeAc(): void {
  nativeAcRequest?.abort()
  nativeAcRequest = undefined
  nativeControllers.value = undefined
  nativeAcBusy.value = false
  nativeAcError.value = ''
  nativeAcCursors.value = [undefined]
  for(const request of nativeAcBatchAddressRequests.values()) request.abort()
  nativeAcBatchAddressRequests.clear()
  nativeAcBatchSelection.value = []
  nativeAcBatchAddresses.value = {}
  nativeAcBatchAddressByDevice.value = {}
  resetNativeAp()
}
async function loadNativeControllers(cursors: (IntegerWireId | undefined)[] = [undefined]): Promise<void> {
  const scope = nativeScope.value
  if (!scope || nativeAcBatchBusy.value) return
  invalidateNativeAc()
  const request = nativeAcRequest = new AbortController()
  const key = nativeKey.value
  nativeAcBusy.value = true
  const after = cursors[cursors.length - 1]
  try {
    const result = await listIntegerInventory(scope.siteId, { search: nativeControllerApplied.value, organization: '', kind: 'ac' }, { limit: 100, afterId: after, signal: request.signal })
    if (request.signal.aborted || request !== nativeAcRequest || key !== nativeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId || !nativePageValid(result, 'ac', after)) throw new Error('控制器范围无效')
    nativeControllers.value = result
    nativeAcCursors.value = cursors
  } catch {
    if (request === nativeAcRequest && !request.signal.aborted && key === nativeKey.value) nativeAcError.value = '控制器资源暂不可读取，请刷新。'
  } finally { if (request === nativeAcRequest) { nativeAcRequest = undefined; nativeAcBusy.value = false } }
}
function queryNativeControllers(): void {
  nativeControllerApplied.value = nativeControllerQuery.value.trim()
  void loadNativeControllers()
}
async function loadNativeAp(row: InventoryDevice, cursors: (IntegerWireId | undefined)[] = [undefined]): Promise<void> {
  nativeReportSelection.value=[]
  const scope = nativeScope.value
  if (!scope || !nativeControllers.value?.items.some(ac => ac.device_id === row.device_id)) return
  nativeApRequest?.abort()
  resetNativeUnauthenticated()
  nativeAcResourceRequest?.abort()
  nativeAcResourceRequest = undefined
  nativeAcResourceCurrent.value = undefined
  nativeAcResourceBusy.value = false
  nativeAcResourceError.value = ''
  nativeAcResourceCursors.value = [undefined]
  resetNativeApDetail()
  nativeController.value = row
  nativeControllerDetail.value = undefined
  nativeApError.value = ''
  nativeApBusy.value = true
  const request = nativeApRequest = new AbortController()
  const key = nativeKey.value
  const after = cursors[cursors.length - 1]
  try {
    const result = await getIntegerInventoryDetail(scope.siteId, nativeId(row.device_id), { afterFitApId: after, fitApOrganization: nativeApOrgApplied.value, fitApSearch: nativeApSearchApplied.value, signal: request.signal })
    if (request.signal.aborted || request !== nativeApRequest || key !== nativeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId
      || nativeId(result.device.device_id) !== nativeId(row.device_id) || result.device.kind !== 'ac'
      || result.device.retired !== row.retired || !nativePageValid(result.fit_aps, 'fit_ap', after)) throw new Error('AP 关联范围无效')
    const summary = result.fit_ap_summary
    if (!summary || !Number.isSafeInteger(summary.total) || summary.total < result.fit_aps.items.length
      || ![summary.retired, summary.unassigned, summary.segment_unrecorded].every(value => Number.isSafeInteger(value) && value >= 0 && value <= summary.total)) throw new Error('关联资源统计无效')
    if (nativeApOrgApplied.value && result.fit_aps.items.some(item =>
      nativeApOrgApplied.value === '__unassigned__' ? item.org_id !== null : item.org_id === null || nativeId(item.org_id) !== nativeApOrgApplied.value
    )) throw new Error('关联资源组织范围无效')
    nativeControllerDetail.value = result
    nativeApCursors.value = cursors
    if (!result.addresses.items.some(item => String(item.address_id) === nativeAcResourceAddressId.value)) {
      const approved = result.addresses.items.find(item =>
        canRequestV2NativeCollection('ac-fit-ap-resources', nativeId(result.device.device_id), nativeId(item.address_id)))
      const selected = approved || result.addresses.items.find(item => item.role === 'PRIMARY') || result.addresses.items[0]
      nativeAcResourceAddressId.value = selected ? String(selected.address_id) : ''
    }
    nativeAcResourceCursors.value = [undefined]
    void readNativeAcResource(result)
  } catch {
    if (request === nativeApRequest && !request.signal.aborted && key === nativeKey.value) nativeApError.value = '该控制器关联资源暂不可读取；未知不代表无 AP。'
  } finally { if (request === nativeApRequest) { nativeApRequest = undefined; nativeApBusy.value = false } }
}
async function selectNativeAc(row: InventoryDevice): Promise<void> {
  resetNativeAp()
  await loadNativeAp(row)
}
async function reloadNativeAcName(expectedName: string): Promise<boolean> {
  const scope = nativeScope.value
  const row = nativeController.value
  const key = nativeKey.value
  if (!scope || !row) return false
  // Keep the editor mounted until its writer has completed its final scope check.
  // Only the independently read-back device metadata is replaced, not AP pages.
  const result = await getIntegerInventoryDetail(scope.siteId, nativeId(row.device_id))
  if (key !== nativeKey.value || nativeController.value !== row || !nativeControllerDetail.value
    || String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId
    || nativeId(result.device.device_id) !== nativeId(row.device_id) || result.device.kind !== 'ac' || result.device.retired
    || result.device.name !== expectedName) return false
  nativeControllerDetail.value = { ...nativeControllerDetail.value, device: result.device }
  if (nativeControllers.value) nativeControllers.value = { ...nativeControllers.value,
    items: nativeControllers.value.items.map(item => nativeId(item.device_id) === nativeId(row.device_id)
      ? { ...item, ...result.device } : item) }
  nativeController.value = { ...row, ...result.device }
  return true
}
async function openNativeAp(row: IntegerCatalogDevice): Promise<void> {
  const scope = nativeScope.value
  const controller = nativeController.value
  if (!scope || !controller || !nativeControllerDetail.value?.fit_aps.items.some(item => item.device_id === row.device_id)) return
  resetNativeApDetail()
  nativeApVisible.value = true
  nativeDetailBusy.value = true
  const request = nativeDetailRequest = new AbortController()
  const key = nativeKey.value
  try {
    const result = await getIntegerInventoryDetail(scope.siteId, nativeId(row.device_id), { signal: request.signal })
    if (request.signal.aborted || request !== nativeDetailRequest || key !== nativeKey.value) return
    if (String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId
      || nativeId(result.device.device_id) !== nativeId(row.device_id) || result.device.kind !== 'fit_ap'
      || result.controller_id === null || nativeId(result.controller_id) !== nativeId(controller.device_id)) throw new Error('AP 关联已变化')
    nativeApDetail.value = result
    await readNativeFitApDetail(result)
  } catch {
    if (request === nativeDetailRequest && !request.signal.aborted && key === nativeKey.value) nativeDetailError.value = 'AP 资料或所属 AC 已变化，请刷新。'
  } finally { if (request === nativeDetailRequest) { nativeDetailRequest = undefined; nativeDetailBusy.value = false } }
}
async function readNativeFitApDetail(detail = nativeApDetail.value): Promise<void> {
  const scope = nativeScope.value
  const controller = nativeController.value
  const address = nativeAcResourceAddress.value
  const current = nativeAcResourceCurrent.value
  if (!scope || !controller || !address || !detail || detail.controller_id == null
    || nativeId(detail.controller_id) !== nativeId(controller.device_id)) return
  resetNativeResourceDetail()
  const request = nativeResourceDetailRequest = new AbortController()
  nativeResourceDetailBusy.value = true
  const key = nativeKey.value
  try {
    const result = await getFitApResourceDetail({
      ...scope, acId: controller.device_id, addressId: address.address_id, fitApId: detail.device.device_id,
    }, current, request.signal)
    if (request.signal.aborted || request !== nativeResourceDetailRequest || key !== nativeKey.value
      || nativeApDetail.value?.device.device_id !== detail.device.device_id) return
    nativeResourceDetail.value = result
  } catch {
    if (request === nativeResourceDetailRequest && !request.signal.aborted && key === nativeKey.value) {
      nativeResourceDetail.value = undefined
      nativeResourceDetailError.value = '本次 AC 资源观测已变化或详情暂不可读，请重新读取当前观测。'
    }
  } finally {
    if (request === nativeResourceDetailRequest) { nativeResourceDetailRequest = undefined; nativeResourceDetailBusy.value = false }
  }
}
watch(nativeApVisible, visible => { if (!visible) resetNativeApDetail() })
watch(nativeKey, () => {
  if (!viewMounted || !nativeMode.value) return
  nativeControllerQuery.value = nativeControllerApplied.value = ''
  resetNativeAcBatch()
  invalidateNativeAc()
  resetNativeOrgChoices()
  if (nativeScope.value) { void loadNativeControllers(); void loadNativeOrgChoices(); void refreshNativeAcBatch() }
}, { flush: 'sync' })
watch(nativeMode, native => {
  if (!native) return
  nativeSeen.value = true
  if (!legacyPolling) return
  document.removeEventListener('visibilitychange', handleVisibility)
  store.stopPolling()
  taskStore.releasePolling(pollingConsumer)
  legacyPolling = false
}, { flush: 'sync' })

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

const radioColumns: NcTableColumn<AcRadio>[] = [
  acColumn('radio_id', 'Radio ID', 'number'), acColumn('status', '状态', 'status'),
  acColumn('mode', '模式'), acColumn('band', '频段'), acColumn('channel', '信道', 'number'),
  acColumn('bandwidth', '带宽', 'rate'), acColumn('usage', '利用率 (%)', 'percentage'),
  acColumn('tx_power', '功率', 'number'), acColumn('clients', '客户端', 'number'), acColumn('bssid', 'BSSID', 'mac'),
]
const currentLldpColumns: NcTableColumn<AcCurrentLldp>[] = [
  acColumn('collected_at', '采集时间', 'datetime'),
  acColumn('local_interface', '本地接口', 'port', { displayValue: (row) => displayColumnValue('local_interface', row.local_interface) }),
  acColumn('lldp_neighbor', 'LLDP 邻居', 'name'),
  acColumn('neighbor_device_name', '交换机', 'name'),
  acColumn('neighbor_interface', '交换机端口', 'port', { displayValue: (row) => displayColumnValue('neighbor_interface', row.neighbor_interface) }),
  acColumn('neighbor_mac', '邻居 MAC', 'mac'),
  acColumn('source', '来源'),
]
const meshColumns: NcTableColumn<AcMeshLinkRecord>[] = [
  acColumn('mr_name', t('ac.fit_ap.mesh_mr', '对端 MR'), 'name'),
  acColumn('mr_mac', t('ac.fit_ap.mesh_mr_mac', '对端 MAC'), 'mac'),
  acColumn('peer_radio', 'Radio'),
  acColumn('mesh_interface', t('ac.fit_ap.mesh_interface', 'MESH 接口'), 'port'),
  acColumn('rssi', 'RSSI (dBm)', 'number'),
  acColumn('last_seen_at', t('ac.fit_ap.mesh_last_seen', '最近观测时间'), 'datetime', { displayValue: (row) => formatTime(row.last_seen_at) }),
]
const detailRadios = computed(() => store.selected?.radios || [])
const configLines = computed(() => (store.configContent?.content || '').split('\n'))
const sharedConfigDiff = computed(() => store.configDiff ? acConfigDiffModel(store.configDiff) : null)
function taskActiveFor(action: string, target = ''): boolean {
  return store.isRefreshTaskActive(action, store.filters.ac_id, target)
}
function taskStartingFor(action: string, target = ''): boolean {
  return store.isRefreshStarting(action, store.filters.ac_id, target)
}
const groupCollecting = computed(() => taskActiveFor('ac_fit_ap_resources_refresh'))
const actionTaskActive = computed(() => !!store.actionTask && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(store.actionTask.status))
const acActionConflict = computed(() => actionTaskActive.value && store.actionTask?.target_id === store.filters.ac_id)
const currentActionLoading = computed(() => {
  const actionId = actionPlan.value?.action_id
  return actionId === 'persist_auto_ap' || actionId === 'enable_ap_remote_login' ? actionLoading[actionId] : false
})
const recentColumns = computed<NcTableColumn<Record<string, unknown>>[]>(() => ({
  radio: [
    ['collected_at', '采集时间'], ['ap_name', 'AP 名称'], ['rid', 'Radio ID'], ['status', '状态'], ['mode', '模式'], ['band', '频段'],
    ['channel', '信道'], ['bandwidth', '带宽'], ['usage', '利用率'], ['tx_power', '功率'], ['clients', '客户端'], ['bbssid', 'BSSID'],
  ],
  lldp: [
    ['collected_at', '采集时间'], ['source', '来源'], ['is_changed', '是否变化'], ['conflict_flag', '冲突'],
    ['local_interface', '本地接口'], ['lldp_neighbor', 'LLDP 邻居'], ['neighbor_interface', '邻居接口'],
    ['neighbor_mac', '邻居 MAC'], ['neighbor_device_name', '邻居设备'], ['neighbor_name', '邻居名称'],
  ],
  optical: [
    ['collected_at', '采集时间'], ['interface_name', '接口'], ['optical_alarm_status', '告警'], ['temperature', '温度'],
    ['voltage', '电压'], ['bias_current', '偏置电流'], ['tx_power', 'Tx Power'], ['rx_power', 'Rx Power'],
    ['rx_low_alarm', 'Rx 低告警'], ['rx_high_alarm', 'Rx 高告警'], ['tx_low_alarm', 'Tx 低告警'], ['tx_high_alarm', 'Tx 高告警'],
    ['rx_low_warning', 'Rx 低预警'], ['rx_high_warning', 'Rx 高预警'], ['tx_low_warning', 'Tx 低预警'], ['tx_high_warning', 'Tx 高预警'],
    ['module_model', '模块型号'], ['module_vendor', '厂商'],
    ['wavelength', '波长'], ['transmission_distance', '传输距离'], ['connector_type', '连接器'], ['status', '状态'], ['error_message', '错误'],
  ],
  connection: [
    ['collected_at', '采集时间'], ['connection_state', '连接状态'], ['connection_ip', '连接 IP'],
    ['connection_time', '设备时间'], ['raw_time', '原始时间'], ['resolved_time', '解析时间'],
  ],
}[recentKind.value] as string[][]).map(([key, label]) => acColumn(key, label, key === 'collected_at' ? 'datetime' : key.includes('interface') ? 'port' : key.includes('mac') || key === 'bbssid' ? 'mac' : key.includes('error') ? 'error' : 'text', {
  displayValue: (row) => displayColumnValue(key, row[key]),
  ...(key.includes('error') ? { align: 'left' as const, alignmentReason: 'long-text' } : {}),
})))
const matchingLines = computed(() => {
  const needle = configSearch.value.trim().toLowerCase()
  if (!needle) return []
  return configLines.value.flatMap((line, index) => (line.toLowerCase().includes(needle) ? [index] : []))
})
const fitApContextMenuItems = computed<NcDataTableContextMenuItem<AcAp>[]>(() => [
  { key: 'detail', label: t('ac.context.detail', '查看详情'), action: ({ row }) => openDetail(row) },
  {
    key: 'external-terminal',
    label: t('ac.context.external_terminal', '打开外部终端'),
    action: ({ row }) => requestExternalTerminal(row),
    disabled: ({ row }) => Boolean(externalTerminalDisabledReason(row)),
    disabledReason: ({ row }) => externalTerminalDisabledReason(row),
  },
  { key: 'copy-cell', label: t('ac.context.copy_cell', '复制单元格'), separatorBefore: true, action: ({ cellValue }) => copyText(String(cellValue ?? '')) },
  { key: 'copy-row', label: t('ac.context.copy_row', '复制整行'), action: ({ row }) => copyApRow(row) },
])

async function openRouteApDetail(): Promise<void> {
  if (nativeMode.value) return
  const acId = typeof route.query.ac_id === 'string' ? route.query.ac_id : ''
  const apId = typeof route.query.ap === 'string' ? route.query.ap : ''
  const group = typeof route.query.ap_group === 'string' ? route.query.ap_group : ''
  const model = typeof route.query.ap_group_model === 'string' ? route.query.ap_group_model : ''
  if (acId && (
    store.filters.ac_id !== acId || store.filters.ap_group !== group || store.filters.ap_group_model !== model
  )) {
    store.setAcId(acId, group, model)
    selectedApIds.value = new Set()
  }
  if (!apId) {
    recentRequest++
    recentVisible.value = false
    currentLldpRequest++
    apContextId.value = ''
    detailVisible.value = false
    return
  }
  await openDetailById(apId)
}

watch(() => [route.query.ac_id, route.query.ap, route.query.ap_group, route.query.ap_group_model], () => { void openRouteApDetail() })

function selectApGroup(acId: string, group = '', model = ''): void {
  if (store.filters.ac_id === acId && store.filters.ap_group === group && store.filters.ap_group_model === model) return
  void router.replace({
    query: {
      ...route.query,
      ac_id: acId,
      ap: undefined,
      ap_group: group || undefined,
      ap_group_model: model || undefined,
    },
  })
}

onMounted(() => {
  viewMounted = true
  removeNativeStatus = onPlatformRuntimeStatusChanged((status) => {
    if (getRuntimeConfig().integerPersistentReadOnly || siteContextMode.value === 'v2-product') nativeSeen.value = true
    nativeReady.value = status.state === 'ready'
    nativeRevision.value++
  })
  if (nativeMode.value) { if (nativeScope.value) { void loadNativeControllers(); void loadNativeOrgChoices(); void refreshNativeAcBatch() } return }
  legacyPolling = true
  document.addEventListener('visibilitychange', handleVisibility)
  store.startPolling()
  taskStore.acquirePolling(pollingConsumer)
  void openRouteApDetail()
  void recoverActionPlan()
})

onBeforeUnmount(() => {
  viewMounted = false
  removeNativeStatus?.()
  resetNativeOrgChoices()
  invalidateNativeAc()
  resetNativeAcBatch()
  if (!legacyPolling) return
  currentLldpRequest++
  recentRequest++
  document.removeEventListener('visibilitychange', handleVisibility)
  store.stopPolling()
  taskStore.releasePolling(pollingConsumer)
})

function handleVisibility(): void {
  if (nativeMode.value) return
  if (document.hidden) {
    store.stopPolling()
    taskStore.releasePolling(pollingConsumer)
  } else {
    store.startPolling()
    taskStore.acquirePolling(pollingConsumer)
  }
}

function clearFilters(): void {
  Object.assign(store.filters, {
    query: '',
    radio_status: '',
    status: '',
    model: '',
    switch: '',
    optical_status: '',
    sort_by: 'topology',
    sort_order: 'asc',
  })
  for (const key of Object.keys(store.multiFilters) as Array<keyof typeof store.multiFilters>) {
    store.multiFilters[key] = []
  }
  store.applyFilters()
}

function clearFitApAdvancedFilters(): void {
  store.filters.model = ''
  store.filters.switch = ''
  store.multiFilters.models = []
  store.multiFilters.switches = []
  store.applyFilters()
}

function setApSelected(apId: string, selected: boolean): void {
  const next = new Set(selectedApIds.value)
  if (selected) next.add(apId)
  else next.delete(apId)
  selectedApIds.value = next
}

function selectCurrentPage(): void {
  const next = new Set(selectedApIds.value)
  for (const ap of store.aps) next.add(ap.id)
  selectedApIds.value = next
}

function invertCurrentPage(): void {
  const next = new Set(selectedApIds.value)
  for (const ap of store.aps) {
    if (next.has(ap.id)) next.delete(ap.id)
    else next.add(ap.id)
  }
  selectedApIds.value = next
}

async function exportFitApResources(command: string): Promise<void> {
  if (!['filtered', 'selected', 'all'].includes(command)) return
  const scope = command as AcFitApResourceExportScope
  if (!store.filters.ac_id) {
    ElMessage.warning(t('ac.fit_ap_resource.select_ac', '请先选择 AC'))
    return
  }
  if (scope === 'selected' && !selectedApIds.value.size) {
    ElMessage.warning(t('ac.fit_ap_resource.select_ap', '请先选择要导出的 FIT-AP'))
    return
  }
  if (resourceExportBusy.value) return
  resourceExportBusy.value = true
  try {
    const acId = store.filters.ac_id
    const apIds = scope === 'selected' ? [...selectedApIds.value] : []
    const exportFilters = scope === 'filtered' ? store.displayedApFilters : {}
    if (!exportFilters) return
    const result = await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'ac.fit_ap_resources',
      suggestedName: `${safeExportPart(store.activeAc?.name || 'AC')}-FIT-AP资源-${exportTimestamp()}.xlsx`,
      context: { acId, scope, selectedCount: apIds.length },
      submit: () => startAcFitApResourceExport(acId, scope, apIds, exportFilters),
    })
    if (result.status === 'cancelled') return
    lastResourceExportTask.value = result.task
    ElMessage.success('FIT-AP 资源导出任务已创建，完成后将写入所选位置')
    await taskStore.refresh()
  } catch (cause) {
    ElMessage.error(safeError(cause, t('ac.fit_ap_resource.failed', 'FIT-AP 资源导出失败')))
  } finally {
    resourceExportBusy.value = false
    void taskStore.refresh()
  }
}

async function saveResourceExportArtifact(): Promise<void> {
  const task = lastResourceExportTask.value
  if (!task?.available || !task.artifact_id || resourceExportSaving.value) return
  resourceExportSaving.value = true
  try {
    const result = await downloadBackendResource(acFitApResourceArtifactDownloadRequest(task))
    if (result.status === 'saved') {
      ElMessage.success(resourceExportText(
        'ac.fit_ap_resource.saved',
        'FIT-AP 资源已保存：{fileName}',
        { fileName: result.fileName || task.artifact_name || '' },
      ))
    } else if (result.status === 'started') {
      ElMessage.success(t('ac.fit_ap_resource.browser_started', 'FIT-AP 资源已交给浏览器下载'))
    } else if (result.status === 'cancelled') {
      ElMessage.info(t('ac.fit_ap_resource.save_cancelled', '已取消保存，导出文件仍保留在任务中心'))
    } else {
      ElMessage.error(result.error || t(
        'ac.fit_ap_resource.save_failed_retry',
        '本地保存失败，导出文件仍保留在任务中心，可再次保存',
      ))
    }
  } catch (cause) {
    ElMessage.error(resourceExportText(
      'ac.fit_ap_resource.save_failed_detail',
      '{error}；导出文件仍保留在任务中心，可再次保存',
      { error: safeError(cause, t('ac.fit_ap_resource.save_failed', '本地保存失败')) },
    ))
  } finally {
    resourceExportSaving.value = false
  }
}

async function deleteSelectedAps(): Promise<void> {
  const apIds = [...selectedApIds.value]
  if (!apIds.length) return
  try {
    if (!await confirm({ type: 'DESTRUCTIVE', title: '批量删除 FIT-AP', message: `确认从当前 AC 资源库删除选中的 ${apIds.length} 个 FIT-AP 及其关联光衰/元数据？`, confirmText: '确认删除' })) return
  } catch {
    return
  }
  await store.startFitApDelete(apIds)
  if (store.refreshTask?.action === 'ac_fit_ap_delete_many') selectedApIds.value = new Set()
}

async function openAcWeb(): Promise<void> {
  const url = store.activeAc?.web_url || ''
  if (!url || !desktopHost.value) return
  const result = await getPlatformAdapter().openExternalUrl(url)
  if (!result.success) ElMessage.error(result.error || '无法打开 AC Web 管理地址')
}

async function startVerboseRefresh(scope: 'all' | 'selected'): Promise<void> {
  const ids = scope === 'selected' ? [...selectedApIds.value] : []
  if (scope === 'selected' && !ids.length) {
    ElMessage.warning('请先选择要获取详细信息的 FIT-AP')
    return
  }
  if (scope === 'all') {
    try {
      if (!await confirm({ type: 'WARNING', title: '获取全部 AP 详细信息', message: `当前 AC 约有 ${store.activeAc?.ap_total || store.total} 台 AP，详细回显较大且可能耗时较长，确认继续？`, confirmText: '开始获取' })) return
    } catch {
      return
    }
  }
  await store.startFitApVerbose(scope, ids)
}

async function openRecentChanges(kind: 'radio' | 'lldp' | 'optical' | 'connection'): Promise<void> {
  if (!store.selected) return
  if (recentChangeCount(kind) <= 0) return
  const request = ++recentRequest
  const acId = store.filters.ac_id
  const isCurrent = () => request === recentRequest && acId === store.filters.ac_id
  recentKind.value = kind
  recentPage.value = null
  recentVisible.value = true
  recentLoading.value = true
  recentError.value = ''
  try {
    const page = await getAcApRecentChanges(store.selected.ap.id, kind)
    if (isCurrent()) recentPage.value = page
  } catch (cause) {
    if (isCurrent()) recentError.value = cause instanceof Error ? cause.message : 'FIT-AP 最近变化加载失败'
  } finally {
    if (isCurrent()) recentLoading.value = false
  }
}

function handleSort(event: { prop: string; order: 'ascending' | 'descending' | null }): void {
  const sortMap: Record<string, string> = {
    name: 'name',
    ip: 'ip',
    status: 'status',
    updated_at: 'updated_at',
  }
  store.filters.sort_by = event.order ? (sortMap[event.prop] || 'topology') : 'topology'
  store.filters.sort_order = event.order === 'descending' ? 'desc' : 'asc'
  store.applyFilters()
}

async function openDetail(row: AcAp): Promise<void> {
  const { ac_id: acId, id: apId } = row
  if (route.query.ap === apId) {
    await openDetailById(apId)
    return
  }
  await router.replace({ query: { ...route.query, ac_id: acId, ap: apId } })
}

function closeApDetail(): void {
  if (route.query.ap) {
    void router.replace({ query: { ...route.query, ap: undefined } })
  }
}

async function openDetailById(apId: string): Promise<void> {
  if (apContextId.value !== apId) {
    recentRequest++
    recentVisible.value = false
    currentLldpRequest++
    currentLldpRows.value = []
    currentLldpError.value = ''
    currentLldpLoading.value = false
  }
  apContextId.value = apId
  detailVisible.value = true
  if (store.selected?.ap.id !== apId || store.selected.ap.ac_id !== store.filters.ac_id) await store.selectAp(apId)
}

watch(() => store.selected, (detail) => {
  if (!nativeMode.value && detail?.ap.id === apContextId.value) void refreshCurrentLldp(detail.ap.id)
})

async function refreshCurrentLldp(apId: string): Promise<void> {
  const request = ++currentLldpRequest
  const acId = store.filters.ac_id
  const isCurrent = () => request === currentLldpRequest && acId === store.filters.ac_id
  currentLldpLoading.value = true
  try {
    const rows = await getAcApCurrentLldp(apId)
    if (isCurrent()) {
      currentLldpRows.value = rows
      currentLldpError.value = ''
    }
  } catch (cause) {
    if (isCurrent()) currentLldpError.value = cause instanceof Error ? cause.message : '当前 LLDP 加载失败'
  } finally {
    if (isCurrent()) currentLldpLoading.value = false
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

async function openOmniPeekPreview(): Promise<void> {
  if (!store.filters.ac_id) return
  omniPeekScopeIds.value = [...selectedApIds.value]
  omniPeekVisible.value = true
}

function externalTerminalDisabledReason(row: AcAp): string {
  if (!desktopHost.value) return t('ac.terminal.desktop_only', '仅桌面版支持打开外部终端')
  if (!isFeatureEnabled('capability.ac.external_terminal') || !isFeatureEnabled('capability.desktop_native_integration')) return '当前功能配置未启用外部终端'
  if (!row.ip) return t('ac.terminal.no_ip', '当前 AP 没有 IP，无法打开外部终端')
  if (row.status !== 'online') return t('ac.terminal.offline', '当前 AP 离线或状态异常，无法打开外部终端')
  return ''
}

async function copyText(value: string): Promise<void> {
  await navigator.clipboard.writeText(value)
  ElMessage.success(t('common.copied', '已复制'))
}

async function copyApRow(row: AcAp): Promise<void> {
  await copyText([row.name, row.ip, row.mac, statusLabel(row.status), row.model, row.switch_name, row.switch_interface].join('\t'))
}

async function requestExternalTerminal(row: AcAp): Promise<void> {
  const disabledReason = externalTerminalDisabledReason(row)
  if (disabledReason) return void ElMessage.warning(disabledReason)
  await requestFitApTerminal({ apId: row.id, acId: store.filters.ac_id })
}

function safeError(cause: unknown, fallback: string): string {
  const message = cause instanceof Error ? cause.message : fallback
  return message
    .replace(/(password|token)\s*[:=]\s*[^,;\s]+/gi, '$1=***')
    .replace(/[A-Za-z]:\\[^\r\n]+/g, '<本机路径>')
}

function resourceExportText(
  key: string,
  fallback: string,
  values: Record<string, string | number>,
): string {
  return Object.entries(values).reduce(
    (message, [name, value]) => message.replaceAll(`{${name}}`, String(value)),
    t(key, fallback),
  )
}

const interfaceValueKeys = new Set(['switch_interface', 'interface_name', 'local_interface', 'neighbor_interface'])

function displayColumnValue(key: string, value: unknown): string {
  return interfaceValueKeys.has(key) ? display(displayInterfaceName(value)) : display(value)
}

function statusLabel(value: string): string {
  return { online: '在线', offline: '离线', unauthenticated: '未认证', unknown: '无数据' }[value] || value || '无数据'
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

function statusType(value: string): 'success' | 'warning' | 'danger' | 'info' {
  if (value === 'online' || value === 'normal') return 'success'
  if (value === 'unauthenticated' || value === 'warning') return 'warning'
  if (value === 'offline' || value === 'critical') return 'danger'
  return 'info'
}

function formatTime(value: string): string {
  return formatBusinessDateTime(value)
}

function formatBytes(value: number): string {
  if (!value) return '0 B'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`
  return `${(value / 1024 / 1024).toFixed(1)} MiB`
}

</script>

<template>

  <section v-if="nativeMode" class="ac-management">
    <aside class="ac-resource-navigation" aria-label="控制器">
      <el-input v-model="nativeControllerQuery" maxlength="100" clearable placeholder="搜索控制器名称或管理 IP" :disabled="!nativeScope" @keyup.enter="queryNativeControllers" />
      <el-button :disabled="!nativeScope || nativeAcBusy || nativeAcBatchBusy" @click="queryNativeControllers">搜索控制器</el-button>
      <details open>
        <summary>控制器 · 本页 {{ nativeControllers?.items.length ?? '—' }}</summary>
        <p v-if="nativeAcBusy">正在读取控制器资料…</p>
        <div v-for="ac in nativeControllers?.items" :key="nativeRowKey(ac)" class="ac-controller-row">
          <input type="checkbox" :checked="nativeAcBatchSelected(ac)" :disabled="nativeAcBatchActive || nativeAcBatchBusy || ac.retired"
            :aria-label="`选择批量 AC ${ac.name}`" @click.stop @change="toggleNativeAcBatchSelection(ac)">
          <button type="button" class="ac-controller-entry"
            :aria-pressed="nativeController?.device_id === ac.device_id" :title="[ac.primary_address, ac.backup_address].filter(Boolean).join(' / ')"
            @click="selectNativeAc(ac)">{{ ac.name }}{{ ac.retired ? '（已退役）' : '' }}</button>
        </div>
        <p v-if="nativeControllers && !nativeControllers.items.length">此范围暂无控制器。</p>
        <el-button :disabled="nativeAcBusy || nativeAcBatchBusy || nativeAcCursors.length <= 1" @click="loadNativeControllers(nativeAcCursors.slice(0,-1))">上一页</el-button>
        <el-button :disabled="nativeAcBusy || nativeAcBatchBusy || nativeControllers?.next_cursor == null" @click="nativeControllers?.next_cursor != null && loadNativeControllers([...nativeAcCursors,nativeControllers.next_cursor])">下一页</el-button>
      </details>
    </aside>
    <div class="ac-work-area">
      <div class="page-toolbar page-toolbar--compact">
        <div><h2>{{ nativeController?.name || 'AC 管理' }}</h2><p>{{ activeSiteContext?.displayName || '当前局点' }} · 已登记基础资源</p></div>
        <div class="toolbar-actions"><el-button :disabled="!nativeScope || nativeAcBusy || nativeAcBatchBusy" @click="queryNativeControllers">刷新已有数据</el-button></div>
      </div>
      <section v-if="nativeAcBatchSupported" class="content-card native-ac-batch" data-testid="native-ac-resource-batch">
        <div class="toolbar">
          <strong>AC/FIT-AP 批量资源采集</strong>
          <span class="muted">已选 {{ nativeAcBatchSelection.length }} 个 AC；每个 AC 使用唯一可核验管理地址，一次提交。</span>
          <el-button type="primary" data-testid="native-ac-resource-batch-start" :loading="nativeAcBatchBusy" :disabled="!nativeAcBatchCanStart" @click="startNativeAcResourceBatch">开始批量采集</el-button>
          <el-button v-if="nativeAcBatchCanStop" type="danger" plain data-testid="native-ac-resource-batch-stop" :disabled="nativeAcBatchBusy" @click="stopNativeAcResourceBatch">停止批量</el-button>
          <el-button v-if="!nativeAcBatchStatusKnown" data-testid="native-ac-resource-batch-retry-status"
            :disabled="nativeAcBatchBusy || nativeAcBatchReading" @click="retryNativeAcBatchStatus">{{ t('ac.batch.retry_status', '重新读取批次状态') }}</el-button>
          <span v-if="!nativeAcBatchStatusKnown && !nativeAcBatchBusy && !nativeAcBatchReading" role="status">{{ t('ac.batch.unknown_status', '批次状态未确认，暂不能开始新采集。') }}</span>
          <span v-if="nativeAcBatchStatus">{{ nativeAcBatchStatusKnown ? '状态' : t('ac.batch.last_known_status', '最近确认状态') }}：{{ nativeAcBatchStatusLabel(nativeAcBatchStatus.status) }}</span>
          <span v-if="nativeAcBatchStatus?.batch_id">批次 {{ nativeAcBatchStatus.batch_id }}</span>
        </div>
        <div v-if="nativeAcBatchSelection.length" class="selected-targets">
          <el-tag v-for="ac in nativeAcBatchSelection" :key="nativeRowKey(ac)" :closable="!nativeAcBatchActive && !nativeAcBatchBusy" @close="toggleNativeAcBatchSelection(ac)">
            {{ ac.name }} · {{ selectedNativeAcBatchAddress(ac)?.address || '待选择管理地址' }}
          </el-tag>
          <div v-for="ac in nativeAcBatchSelection" :key="`batch-address-${nativeRowKey(ac)}`" class="native-ac-batch-address">
            <label :for="`native-ac-batch-address-${nativeRowKey(ac)}`">{{ ac.name }} 管理地址</label>
            <select :id="`native-ac-batch-address-${nativeRowKey(ac)}`" :data-testid="`native-ac-batch-address-${nativeRowKey(ac)}`"
              :value="nativeAcBatchAddressByDevice[nativeId(ac.device_id)] || ''" :disabled="nativeAcBatchActive || nativeAcBatchBusy || !nativeAcBatchAddressesFor(ac).length"
              @change="setNativeAcBatchAddress(ac, ($event.target as HTMLSelectElement).value)">
              <option v-if="!selectedNativeAcBatchAddress(ac)" value="" disabled>{{ nativeAcBatchAddressesFor(ac).length ? '请重新选择管理地址' : '管理地址未确认，请移除后重新选择 AC' }}</option>
              <option v-for="address in nativeAcBatchAddressesFor(ac)" :key="String(address.address_id)" :value="String(address.address_id)">
                {{ address.role === 'PRIMARY' ? 'PRIMARY 主用' : 'BACKUP 备用' }} · {{ address.address }}
              </option>
            </select>
          </div>
        </div>
        <el-alert v-if="nativeAcBatchError" :title="nativeAcBatchError" type="warning" :closable="false" />
        <table v-if="nativeAcBatchStatus?.items.length" data-testid="native-ac-resource-batch-results">
          <thead><tr><th>AC</th><th>地址</th><th>状态</th><th>任务</th><th>Session</th><th>Facts</th><th>Raw receipt SHA-256</th><th>原因</th><th>证据</th></tr></thead>
          <tbody><tr v-for="item in nativeAcBatchStatus.items" :key="item.ac_id">
            <td>{{ item.name || item.ac_id }}</td><td>{{ item.address }} · {{ item.role === 'PRIMARY' ? '主管理' : '备用' }}</td>
            <td>{{ nativeAcBatchStateLabel(item.state) }}</td><td>{{ item.task_id || '—' }}</td><td>{{ item.session_id || '—' }}</td><td>{{ item.fact_count ?? '—' }}</td><td>{{ item.raw_receipt_sha256 || '—' }}</td><td>{{ item.reason || '—' }}</td>
            <td>
              <button v-if="['observed', 'raw_only', 'failed', 'cancelled', 'blocked', 'not_submitted', 'readback_unconfirmed', 'drain_unconfirmed'].includes(item.state)"
                type="button" data-testid="native-ac-resource-batch-evidence" @click="openNativeAcBatchEvidence(item)">{{ acResourceBatchEvidenceLabel('open') }}</button>
              <button v-if="['observed', 'raw_only', 'readback_unconfirmed'].includes(item.state)" type="button"
                data-testid="native-ac-resource-batch-history" @click="openNativeAcBatchHistory(item)">{{ acResourceBatchEvidenceLabel('history') }}</button>
            </td>
          </tr></tbody>
        </table>
        <AcResourceBatchEvidence v-if="nativeAcBatchEvidenceTarget && nativeAcBatchEvidenceSelection"
          :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" :batch-id="nativeAcBatchEvidenceSelection.batchId"
          :item="nativeAcBatchEvidenceTarget" :state-label="nativeAcBatchStateLabel(nativeAcBatchEvidenceTarget.state)"
          @close="nativeAcBatchEvidenceSelection = undefined" />
        <V2CollectionHistoryPanel
          v-if="nativeAcBatchHistoryTarget && nativeHistorySiteId && nativeAcHistoryReady"
          :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="AC_FIT_AP_RESOURCES"
          :device-id="nativeAcBatchHistoryTarget.ac_id" :address-id="nativeAcBatchHistoryTarget.address_id"
          :address-role="nativeAcBatchHistoryTarget.role" :key="`ac-batch-history-${nativeAcBatchHistoryTarget.ac_id}-${nativeAcBatchHistoryTarget.address_id}-${nativeAcBatchHistoryRevision}`"
          :persisted-ac-resources="nativeAcHistoryMode === 'persisted'"
          :auto-load="nativeAcBatchHistoryRevision > 0" />
        <p v-if="nativeAcBatchHistoryTarget && nativeAcHistoryMode === 'unavailable'" role="alert">当前局点的 AC 资源历史读取能力无法核实。</p>
      </section>
      <el-alert v-if="!nativeScope" title="当前局点尚未就绪" type="warning" :closable="false" />
      <el-alert v-else-if="nativeAcError" :title="nativeAcError" type="error" :closable="false" />
      <div v-if="nativeController" class="ac-info-strip">
        <div class="ac-info-summary"><span>主管理地址 {{ nativeController.primary_address || '未登记' }} · 备用 {{ nativeController.backup_address || '未登记' }}</span>
          <el-button link type="primary" :disabled="!nativeControllerDetail" @click="nativeAcVisible = true">AC 详情</el-button></div>
        <NcFloatingWindow v-if="nativeControllerDetail" v-model="nativeAcVisible" title="AC 详情" initial-position="right" window-id="ac-detail" route-key="/ac-management">
          <div class="ac-info-details"><p>{{ nativeControllerDetail.device.name }}</p>
            <AcDeviceNameEditor v-if="nativeScope && nativeAcVisible"
              :key="nativeKey + '-' + nativeControllerDetail.device.device_id"
              :site-id="nativeScope.siteId" :launch-id="nativeScope.launchId"
              :device="nativeController" :reload="reloadNativeAcName" />
            <p v-for="address in nativeControllerDetail.addresses.items" :key="String(address.address_id)">{{ address.role === 'PRIMARY' ? '主管理' : '备用' }} · {{ address.address }}</p>
            <el-select :model-value="nativeAcResourceAddressId" placeholder="选择 AC 资源管理地址" :disabled="nativeAcBatchActive || nativeAcResourceCollectionBusy"
              @update:model-value="selectNativeAcResourceAddress">
              <el-option v-for="address in nativeControllerDetail.addresses.items" :key="String(address.address_id)"
                :value="String(address.address_id)" :label="`${address.role === 'PRIMARY' ? '主管理' : '备用'} · ${address.address}`" />
            </el-select>
            <el-button v-if="nativeAcWebReady && nativeAcWebReady.selection === nativeAcWebSelection"
              link type="primary" data-testid="native-ac-open-web" :loading="nativeAcWebOpening" :disabled="nativeAcWebOpening"
              :title="t('ac.web.https_port', '在浏览器打开所选管理地址的 HTTPS 443 端口')" @click="openNativeAcWeb"
            >{{ t('ac.web.open', '打开 AC Web') }}</el-button>
            <el-button v-if="nativeAcResourceAddress" :disabled="nativeAcBatchActive || nativeAcResourceBusy || nativeAcResourceCollectionBusy"
              @click="readNativeAcResource(nativeControllerDetail)">重新读取 AC 资源首页</el-button>
            <el-button
              v-if="nativeAcResourceAddress && !nativeAcBatchBlocksCollection && !nativeAcUncertainAddress && !nativeAcPendingAddress && canRequestV2NativeCollection('ac-fit-ap-resources', nativeId(nativeControllerDetail.device.device_id), nativeId(nativeAcResourceAddress.address_id))"
              link type="primary" :loading="nativeAcResourceCollectionBusy" :disabled="nativeAcResourceCollectionBusy"
              @click="collectNativeAcFitApResources(nativeAcResourceAddress.address_id)"
            >采集 AC/FIT-AP 资源</el-button>
            <el-button v-if="nativeAcUncertainAddress && nativeAcUncertainAddress===nativeAcResourceAddressId"
              :disabled="nativeAcRecoverBusy" @click="recoverNativeAcResources">确认上次 AC 采集退出</el-button>
            <p v-if="nativeAcUncertainAddress && nativeAcUncertainAddress!==nativeAcResourceAddressId">请切回原采集地址确认退出。</p>
            <p v-if="nativeControllerDetail.addresses.has_more">首批地址已显示，更多地址尚未读取。</p>
            <el-alert v-if="nativeAcResourceCollectionError" :title="nativeAcResourceCollectionError" type="warning" :closable="false" />
            <V2CollectionHistoryPanel
              v-if="nativeHistorySiteId && nativeAcResourceAddress && nativeAcHistoryReady"
              :key="`ac-resource-${nativeAcResourceAddressId}-${nativeAcResourceHistoryRevision}`"
              :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="AC_FIT_AP_RESOURCES"
              :device-id="nativeControllerDetail.device.device_id" :address-id="nativeAcResourceAddress.address_id"
              :address-role="nativeAcResourceAddress.role" :persisted-ac-resources="nativeAcHistoryMode === 'persisted'"
              :auto-load="nativeAcResourceHistoryRevision > 0" />
            <p v-if="nativeAcResourceAddress && nativeAcHistoryMode === 'unavailable'" role="alert">当前局点的 AC 资源历史读取能力无法核实。</p>
            <V2CollectionHistoryPanel
              v-if="nativeHistorySiteId && nativeAcResourceAddress"
              :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="AC_MESH_LINK"
              :device-id="nativeControllerDetail.device.device_id" :address-id="nativeAcResourceAddress.address_id" :address-role="nativeAcResourceAddress.role" />
            <el-button v-if="nativeHistorySiteId && nativeAcResourceAddress" data-testid="native-ac-ap-connection-open"
              @click="openNativeApConnectionEvidence">查询近 24 小时 AP 连接事件</el-button>
            <AcFitApHistoryEvents
              v-if="nativeHistorySiteId && nativeAcResourceAddress"
              :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId"
              :ac-id="nativeControllerDetail.device.device_id" :address-id="nativeAcResourceAddress.address_id" />
            <form v-if="nativeHistorySiteId && nativeAcResourceAddress" class="native-ac-connection-history-query"
              data-testid="native-ac-connection-history-query"
              @submit.prevent="openNativeConnectionHistory(nativeConnectionHistoryMacQuery)">
              <label for="native-ac-connection-history-mac">AP MAC</label>
              <input id="native-ac-connection-history-mac" v-model.trim="nativeConnectionHistoryMacQuery"
                type="search" maxlength="24" placeholder="0011-2233-4455" />
              <el-button native-type="submit" :disabled="!connectionHistoryMac(nativeConnectionHistoryMacQuery)">查询连接记录</el-button>
            </form>
            <NativeApConnectionEvidence v-if="nativeApConnectionEvidenceTarget"
              :target="nativeApConnectionEvidenceTarget" />
          </div>
        </NcFloatingWindow>
      </div>
      <el-alert v-if="nativeAcResourceError" :title="nativeAcResourceError" type="warning" :closable="false" />
      <form v-if="nativeAcResourceAddress && (nativeAcResourceCurrent?.status === 'observed' || nativeAcResourceBusy || nativeAcResourceError)"
        class="native-ac-resource-search" @submit.prevent="applyNativeAcResourceSearch">
        <label for="native-ac-resource-search">搜索快照</label>
        <input id="native-ac-resource-search" v-model="nativeAcResourceSearch" type="search" maxlength="200"
          :disabled="nativeAcResourceBusy || nativeAcResourceCollectionBusy" placeholder="名称、IP 或 MAC" />
        <el-button native-type="submit" :disabled="nativeAcResourceBusy || nativeAcResourceCollectionBusy">搜索</el-button>
      </form>
      <div v-if="nativeAcResourceCurrent || nativeAcResourceBusy" class="ac-info-details" data-testid="native-ac-resource-current">
        <span v-if="nativeAcResourceBusy">正在读取 AC 资源快照…</span>
        <template v-else-if="nativeAcResourceCurrent?.status === 'observed'">
          <span v-if="nativeAcResourceSearchApplied">当前筛选匹配 {{ nativeAcResourceCurrent.filtered_total_count }} / {{ nativeAcResourceCurrent.total_count }} 条 · 本页 {{ nativeAcResourceCurrent.items.length }} 条 · 第 {{ nativeAcResourceCursors.length }} 页 · </span>
          <span v-else-if="!nativeAcResourceGroupSelection && nativeAcResourceCurrent.items.length === nativeAcResourceCurrent.total_count">
            最近完整 AC/FIT-AP 资源快照：{{ nativeAcResourceCurrent.total_count }} 条 ·
          </span>
          <span v-else-if="nativeAcResourceGroupSelection">当前分组匹配 {{ nativeAcResourceCurrent.filtered_total_count }} / {{ nativeAcResourceCurrent.total_count }} 条 · 本页 {{ nativeAcResourceCurrent.items.length }} 条 · 第 {{ nativeAcResourceCursors.length }} 页 · </span>
          <span v-else>当前 AC/FIT-AP 资源快照：本页 {{ nativeAcResourceCurrent.items.length }} / {{ nativeAcResourceCurrent.total_count }} 条 · 第 {{ nativeAcResourceCursors.length }} 页 · </span>
          {{ nativeObservationTime(nativeAcResourceCurrent.observed_at_ns || '') }}
          <span v-if="nativeAcResourceAddress"> · {{ nativeAcResourceAddress.role === 'PRIMARY' ? '主管理' : '备用' }} {{ nativeAcResourceAddress.address }}</span>
          <label class="native-ac-group-filter">
            AP 分组
            <select :value="nativeAcResourceGroupSelection" :disabled="nativeAcResourceBusy || nativeAcResourceCollectionBusy"
              aria-label="筛选 AC 报告 AP 分组" @change="selectNativeAcResourceGroup(($event.target as HTMLSelectElement).value)">
              <option value="">全部分组</option>
              <option value="ungrouped">未分组</option>
              <option v-for="group in nativeAcResourceCurrent.group_names" :key="group" :value="'group:' + group">{{ group }}</option>
            </select>
          </label>
          <p v-if="nativeAcResourceCurrent.reported_states" data-testid="native-ac-reported-states">
            本次资源快照的 AC 报告状态（全部已保存记录，非本页）：运行 {{ nativeAcResourceCurrent.reported_states.running }} ·
            明确离线 {{ nativeAcResourceCurrent.reported_states.offline }} ·
            其他已知非运行状态 {{ nativeAcResourceCurrent.reported_states.other_known }} ·
            状态未知 {{ nativeAcResourceCurrent.reported_states.unknown }}。
            未认证 AP 请单独读取本次原始报告；非实时在线率，非 Static 登记总数。
          </p>
          <el-button :disabled="nativeReportBusy||nativeAcResourceBusy||!nativeAcResourceAddress" @click="exportNativeAcObservation">导出本次完整采集快照 Excel</el-button>
          <el-button :disabled="nativeAcResourceBusy||nativeAcResourceCollectionBusy||nativeUnauthenticatedBusy||!nativeAcResourceAddress"
            @click="readNativeUnauthenticated()">查看本次未认证 AP</el-button>
          <el-button v-if="nativeAcResourceCursors.length > 1" :disabled="nativeAcResourceCollectionBusy"
            @click="nativeControllerDetail && readNativeAcResource(nativeControllerDetail, nativeAcResourceCursors.slice(0,-1))">上一页资源</el-button>
          <el-button v-if="nativeAcResourceCurrent.next_cursor !== null" :disabled="nativeAcResourceCollectionBusy"
            @click="nativeControllerDetail && nativeAcResourceCurrent.next_cursor !== null && readNativeAcResource(nativeControllerDetail, [...nativeAcResourceCursors, nativeAcResourceCurrent.next_cursor])">下一页资源</el-button>
        </template>
        <span v-else>尚无完整 AC/FIT-AP 资源快照。</span>
      </div>
      <section v-if="nativeUnauthenticatedBusy||nativeUnauthenticatedError||nativeUnauthenticated" class="content-card" data-testid="native-ac-unauthenticated">
        <h3>本次 AC 原始报告 · 未认证 AP</h3>
        <p>仅显示 AC 原始观测中可核实的未认证 AP；不会登记为设备，也不混入常规 FIT-AP 资源。</p>
        <p v-if="nativeUnauthenticatedBusy">正在核对原始报告…</p>
        <el-alert v-if="nativeUnauthenticatedError" :title="nativeUnauthenticatedError" type="warning" :closable="false" />
        <template v-if="nativeUnauthenticated">
          <p>{{ nativeObservationTime(nativeUnauthenticated.observed_at_ns) }} · {{ nativeUnauthenticated.role==='PRIMARY'?'主管理':'备用' }} {{ nativeUnauthenticated.address }}</p>
          <p v-if="nativeUnauthenticated.status==='unknown'">数量未知：{{ unauthenticatedReason[nativeUnauthenticated.reason||''] }}</p>
          <template v-else>
            <p>原始报告未认证 AP：{{ nativeUnauthenticated.total_count }} 条 · 本页 {{ nativeUnauthenticated.items.length }} 条（非实时状态）。</p>
            <table v-if="nativeUnauthenticated.items.length" class="nc-native-resource-table">
              <thead><tr><th>AP 名称</th><th>APID</th><th>MAC</th><th>状态</th><th>型号</th><th>序列号</th><th>设备类型</th><th>工作模式</th></tr></thead>
              <tbody><tr v-for="(item,index) in nativeUnauthenticated.items" :key="index">
                <td>{{ item.ap_name }}</td><td>{{ item.apid }}</td><td>{{ item.ap_mac||'—' }}</td><td>{{ item.state_raw }}</td>
                <td>{{ item.model }}</td><td>{{ item.serial_number }}</td><td>{{ item.dev_type }}</td><td>{{ item.work_mode }}</td>
              </tr></tbody>
            </table>
            <el-button @click="readNativeUnauthenticated()">返回未认证首页</el-button>
            <el-button :disabled="nativeUnauthenticated.next_offset===null" @click="nativeUnauthenticated.next_offset!==null&&readNativeUnauthenticated(nativeUnauthenticated.next_offset)">下一页未认证 AP</el-button>
          </template>
        </template>
      </section>
      <div v-if="nativeAcResourceRows.length" class="content-card" data-testid="native-ac-resource-snapshot">
        <p>以下均为所选 AC 地址本次原始观测已解析的字段，不是 Static 登记资料；缺失保持空缺。</p>
        <div class="native-ac-observation-scroll">
          <table class="nc-native-resource-table">
            <thead><tr><th>FIT-AP</th><th>MAC</th><th>报告 IP</th><th>型号</th><th>序列号</th><th>报告分组</th><th>报告状态</th><th>报告在线时长</th><th>Radio 1</th><th>Radio 2</th><th>Radio 3</th></tr></thead>
            <tbody>
              <tr v-for="item in nativeAcResourceRows" :key="item.row">
                <td>
                  {{ item.name }}
                  <el-button v-if="connectionHistoryMac(item.mac) && nativeAcResourceAddress" link type="primary"
                    data-testid="native-ac-fit-ap-connection-history-open" :aria-label="item.name + ' 连接记录历史'"
                    @click="openNativeConnectionHistory(item.mac, item.name)">连接记录历史</el-button>
                  <el-button v-if="nativeApRegistrationAvailable && connectionHistoryMac(item.mac) && item.address !== '—' && item.serial !== '—'" link type="primary"
                    :disabled="nativeApRegistrationBusy || nativeAcResourceBusy || nativeAcResourceCollectionBusy"
                    data-testid="native-ac-fit-ap-register" :aria-label="item.name + ' 登记 FIT-AP'"
                    @click="registerNativeObservedAp(item)">登记 FIT-AP</el-button>
                  <el-button v-if="nativeApRegistrationAvailable && connectionHistoryMac(item.mac) && item.address !== '—' && item.serial !== '—'" link type="primary"
                    :disabled="nativeApRegistrationBusy || nativeAcResourceBusy || nativeAcResourceCollectionBusy"
                    data-testid="native-ac-fit-ap-replace" :aria-label="item.name + ' 登记替换'"
                    @click="registerNativeObservedAp(item, true)">登记替换</el-button>
                </td><td>{{ item.mac }}</td><td>{{ item.address }}</td><td>{{ item.model }}</td><td>{{ item.serial }}</td><td>{{ item.group }}</td>
                <td>{{ item.state }}<template v-if="item.stateDisplay!=='—'&&item.stateDisplay!==item.state"> · {{ item.stateDisplay }}</template></td><td>{{ item.onlineTime }}</td>
                <td>{{ item.radio1 }}</td><td>{{ item.radio2 }}</td><td>{{ item.radio3 }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <AcFitApConnectionHistory v-if="nativeConnectionHistory" v-bind="nativeConnectionHistory"
        @close="nativeConnectionHistory = undefined" />
      <div v-if="nativeFitApSummary" class="summary-grid summary-grid--compact">
        <article><span>筛选关联记录总数</span><strong>{{ nativeFitApSummary.total }}</strong></article>
        <article><span>已登记（非退役）</span><strong>{{ nativeFitApSummary.total - nativeFitApSummary.retired }}</strong></article>
        <article><span>已退役</span><strong>{{ nativeFitApSummary.retired }}</strong></article>
        <article><span>未归属组织</span><strong>{{ nativeFitApSummary.unassigned }}</strong></article>
        <article><span>未登记区间</span><strong>{{ nativeFitApSummary.segment_unrecorded }}</strong></article>
        <article><span>在线 / 离线</span><strong>未知</strong></article>
      </div>
      <div class="content-card">
        <el-alert v-if="nativeApError" :title="nativeApError" type="error" :closable="false" />
        <div class="filter-bar filter-bar--compact">
          <el-input v-model="nativeApQuery" maxlength="100" clearable placeholder="关联 AP 名称或管理 IP" :disabled="!nativeController" @keyup.enter="queryNativeAps" />
          <el-select v-model="nativeApOrg" filterable clearable placeholder="全部组织（非 AC 配置分组）" :disabled="!nativeController">
            <el-option value="" label="全部组织" />
            <el-option value="__unassigned__" label="未归属组织" />
            <el-option v-for="org in nativeOrgChoices" :key="org.value" :value="org.value" :label="org.label" />
          </el-select>
          <el-button :disabled="!nativeController || nativeApBusy" @click="queryNativeAps">应用筛选</el-button>
          <small v-if="nativeOrgIncomplete">部分组织可能尚未加载。</small>
          <span>FIT-AP 资源 · 此列表仅登记关联，不代表在线率；采集后的分组、Radio 和状态在上方独立观测快照中显示，不猜测合并。</span>
        </div>
        <NcDataTable v-loading="nativeApBusy" table-id="ac-fit-ap-resources" route-key="/ac-management"
          :data="nativeApRows" :columns="nativeApColumns" :row-key="nativeRowKey" height="calc(100vh - 365px)"
          :empty-text="nativeControllerDetail ? '当前页暂无关联 FIT-AP' : '请选择控制器以读取资源'" @selection-change="nativeReportSelection=$event">
          <template #cell-name="{ row }"><el-button link type="primary" @click="openNativeAp(row)">{{ row.name }}</el-button></template>
          <template #cell-actions="{ row }"><el-button link type="primary" @click="openNativeAp(row)">详情</el-button></template>
        </NcDataTable>
        <div class="pagination-row">
          <span>第 {{ nativeApCursors.length }} 页 · 本页 {{ nativeControllerDetail?.fit_aps.items.length ?? '—' }} 条</span>
          <el-button :disabled="!nativeControllerDetail?.fit_aps.items.length || nativeApBusy" @click="copyNativeApPage">复制本页 FIT-AP 资源</el-button>
          <el-button :disabled="!nativeControllerDetail||nativeApBusy||nativeReportBusy" @click="exportNativeApInventory('filtered')">导出当前筛选 Excel</el-button>
          <el-button :disabled="!nativeReportSelection.length||nativeReportSelection.length>64||nativeApBusy||nativeReportBusy" @click="exportNativeApInventory('selected')">导出本页勾选（{{nativeReportSelection.length}}）</el-button>
          <el-button :disabled="!nativeControllerDetail||nativeApBusy||nativeReportBusy" @click="exportNativeApInventory('all')">导出当前 AC 全部 Excel</el-button>

          <el-button :disabled="nativeApBusy || !nativeController || nativeApCursors.length <= 1" @click="nativeController && loadNativeAp(nativeController,nativeApCursors.slice(0,-1))">上一页 AP</el-button>
          <el-button :disabled="nativeApBusy || !nativeController || nativeControllerDetail?.fit_aps.next_cursor == null" @click="nativeController && nativeControllerDetail?.fit_aps.next_cursor != null && loadNativeAp(nativeController,[...nativeApCursors,nativeControllerDetail.fit_aps.next_cursor])">下一页 AP</el-button>
        </div>
      </div>
      <NcFloatingWindow v-if="nativeApVisible" v-model="nativeApVisible" title="FIT-AP 详情" initial-position="right" window-id="fit-ap-detail" route-key="/ac-management">
        <p v-if="nativeDetailBusy">正在读取 AP 资料…</p>
        <el-alert v-if="nativeDetailError" :title="nativeDetailError" type="warning" :closable="false" />
        <template v-if="nativeApDetail"><h3>{{ nativeApDetail.device.name }}</h3>
          <p>所属 AC：{{ nativeApDetail.controller_name || nativeController?.name || '未知' }} · {{ nativeApDetail.device.retired ? '已退役' : '已登记' }}</p>
          <RouterLink v-if="nativeApArchiveRoute" :to="nativeApArchiveRoute">查看 FIT-AP 档案</RouterLink>
          <el-divider v-if="nativeApPlacementRoute" direction="vertical" />
          <RouterLink v-if="nativeApPlacementRoute" :to="nativeApPlacementRoute">区间布点</RouterLink>
          <AcFitApPointMetadata v-if="nativeApRouteTarget && !nativeApRouteTarget.retired && !nativeController?.retired"
            :key="nativeKey + ':' + nativeApRouteTarget.acId + ':' + nativeApRouteTarget.deviceId" :target="nativeApRouteTarget" />
          <p v-for="address in nativeApDetail.addresses.items" :key="String(address.address_id)">
            {{ address.role === 'PRIMARY' ? '主管理' : '备用' }} · {{ address.address }}
            <el-button v-if="address.role === 'PRIMARY' || address.role === 'BACKUP'" link type="primary"
              :aria-pressed="nativeOpticalHistoryAddress?.address_id === address.address_id"
              @click="openNativeOpticalHistory(address.address_id)">查看光衰历史</el-button>
            <el-button v-if="!nativeApDetail.device.retired && !nativeController?.retired" link type="primary" :disabled="nativeOpticalBusy" @click="readNativeOptical(address.address_id)">查看已保存光衰</el-button>
            <el-button v-if="!nativeApDetail.device.retired && !nativeController?.retired && canRequestV2NativeCollection('fit-ap', nativeId(nativeApDetail.device.device_id), nativeId(address.address_id))" link type="primary" :loading="nativeOpticalCollection?.state === 'collecting'" :disabled="!!nativeOpticalCollection" @click="collectNativeFitApOptical(address.address_id)">采集当前光衰</el-button>
          </p>
          <p v-if="!nativeApDetail.addresses.items.length">无已登记管理地址</p>
          <p v-if="nativeApDetail.addresses.has_more">首批地址已显示，更多地址尚未读取。</p>
          <template v-if="nativeCollectionUnconfirmed">
            <el-alert :title="nativeCollectionError || '上次 AP 光衰采集退出尚未确认。'" type="warning" :closable="false" />
            <el-button :loading="nativeOpticalCollection?.state === 'recovering'" :disabled="nativeOpticalCollection?.state === 'recovering'"
              @click="recoverNativeFitApOptical">确认上次光衰采集退出</el-button>
          </template>
          <section v-if="nativeHistorySiteId && nativeOpticalHistoryAddress">
            <h4>光衰历史 · {{ nativeOpticalHistoryAddress.role === 'PRIMARY' ? '主管理' : '备用' }} · {{ nativeOpticalHistoryAddress.address }}</h4>
            <V2CollectionHistoryPanel
              :key="`fit-ap-optical-history-${nativeOpticalHistorySelection ?? ''}-${nativeOpticalHistoryAddress.address_id}-${nativeOpticalHistoryRevision}`"
              :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="FIT_AP_OPTICAL"
              :device-id="nativeApDetail.device.device_id" :address-id="nativeOpticalHistoryAddress.address_id"
              :address-role="nativeOpticalHistoryAddress.role"
              :auto-load="nativeOpticalHistorySelection !== undefined || nativeOpticalHistoryRevision > 0" />
          </section>
          <p>在线状态：未知</p>
          <section class="content-card" data-testid="native-fit-ap-resource-detail">
            <h4>当前 AC 资源观测</h4>
            <p v-if="nativeResourceDetailBusy">正在读取本次 AC 资源详情…</p>
            <el-alert v-if="nativeResourceDetailError" :title="nativeResourceDetailError" type="warning" :closable="false" />
            <template v-if="nativeResourceDetail">
              <p v-if="nativeAcResourceAddress">AC 地址：{{ nativeAcResourceAddress.role === 'PRIMARY' ? '主管理' : '备用' }} · {{ nativeAcResourceAddress.address }}</p>
              <p v-if="nativeResourceDetail.status === 'unknown'">
                详情未知：<template v-if="nativeResourceDetail.reason === 'current_absent'">当前 AC 尚无完整资源观测</template>
                <template v-else-if="nativeResourceDetail.reason === 'ap_assignment_unconfirmed'">当前归属尚无已核验的 AP 观测</template>
                <template v-else>资源详情不可用</template>
              </p>
              <p v-else-if="nativeResourceDetail.status === 'ambiguous'">该 AP 名称在当前 AC 的登记或采集记录中不唯一，无法显示资源详情。</p>
              <template v-else-if="nativeResourceDetail.resource">
                <p>观测时间：{{ nativeObservationTime(nativeResourceDetail.observed_at_ns || '') }}</p>
                <dl class="native-fit-ap-detail-fields">
                  <dt>连接记录证据状态</dt>
                  <dd data-testid="native-fit-ap-connection-status">{{ nativeFitApConnectionStatus }}</dd>
                  <template v-for="[field,label] in nativeFitApDetailFields" :key="field">
                    <template v-if="nativeResourceDetail.resource[field] != null && nativeResourceDetail.resource[field] !== ''">
                      <dt>{{ label }}</dt><dd>{{ nativeResourceDetail.resource[field] }}</dd>
                    </template>
                  </template>
                </dl>
              </template>
            </template>
            <el-button :disabled="nativeResourceDetailBusy || nativeAcResourceBusy || !nativeAcResourceAddress" @click="readNativeFitApDetail()">读取当前 AC 资源详情</el-button>
            <el-button v-if="nativeControllerDetail && nativeAcResourceAddress && canRequestV2NativeCollection('ac-fit-ap-resources', nativeId(nativeControllerDetail.device.device_id), nativeId(nativeAcResourceAddress.address_id))" :disabled="nativeAcResourceCollectionBusy" :loading="nativeAcResourceCollectionBusy" @click="collectNativeAcFitApResources(nativeAcResourceAddress.address_id)">刷新 AC 资源观测</el-button>
          </section>
          <el-button v-if="!nativeApDetail.device.retired && !nativeController?.retired" link type="primary"
            :disabled="nativeSwitchAssociationBusy" @click="readNativeSwitchAssociation">查看已保存交换机关联</el-button>
          <p v-if="nativeSwitchAssociationBusy">正在读取已保存的 LLDP 关联…</p>
          <el-alert v-if="nativeSwitchAssociationError" :title="nativeSwitchAssociationError" type="warning" :closable="false" />
          <div v-if="nativeSwitchAssociation" class="ac-info-details" data-testid="native-switch-association">
            <h4>已保存的交换机关联</h4>
            <template v-if="nativeSwitchAssociation.association_state === 'reported_ip_match'">
              <p>关联依据：已保存 LLDP 邻居 IP 唯一匹配（非在线状态）</p>
              <p>交换机：{{ nativeSwitchAssociation.device_name }} · 端口：{{ nativeSwitchAssociation.interface_name }}</p>
              <p>邻居报告 MAC：{{ nativeSwitchAssociation.ap_mac || '未报告' }}</p>
              <p>LLDP 观测时间：{{ nativeSwitchAssociation.lldp_observed_at_ns ? nativeObservationTime(nativeSwitchAssociation.lldp_observed_at_ns) : '未知' }}</p>
              <el-button v-if="nativeSwitchAssociation.switch_device_id != null && nativeSwitchAssociation.switch_address_id != null"
                link type="primary" :disabled="nativeNeighborProofBusy" @click="readNativeNeighborProof">核对该 AP 的 LLDP 邻居</el-button>
              <p v-else>未确认唯一交换机观测地址，不能核对此 LLDP 快照。</p>
              <template v-if="nativeNeighborProofBusy">
                <p>正在核对同一已保存快照内的 AP 邻居…</p>
                <el-button link @click="cancelNativeNeighborProof">取消 LLDP 核对</el-button>
              </template>
              <el-alert v-if="nativeNeighborProofError" :title="nativeNeighborProofError" type="warning" :closable="false" />
              <div v-if="nativeNeighborProof" data-testid="native-neighbor-proof">
                <p>已确认唯一登记邻居 · {{ nativeNeighborProof.role === 'PRIMARY' ? '主管理' : '备用' }}</p>
                <p>邻居报告 IP：{{ nativeNeighborProof.neighbor_ip }} · 邻居接口：{{ nativeNeighborProof.neighbor_interface || '未报告' }}</p>
                <p>邻居报告名称：{{ nativeNeighborProof.neighbor_sysname || '未报告' }}</p>
              </div>
            </template>
            <p v-else-if="nativeSwitchAssociation.association_state === 'ambiguous'">关联存在歧义，不显示猜测交换机或端口。</p>
            <p v-else-if="nativeSwitchAssociation.association_state === 'not_observed'">尚无已验证的当前 LLDP 关联，不代表设备离线。</p>
            <p v-else>LLDP 事实不可用，不代表无关联或设备离线。</p>
            <p v-if="nativeSwitchAssociation.ap_optical_state === 'observed'">
              AP 已保存收光观测：{{ nativePower(nativeSwitchAssociation.ap_rx_power) }} dBm ·
              {{ nativeSwitchAssociation.ap_optical_observed_at_ns ? nativeObservationTime(nativeSwitchAssociation.ap_optical_observed_at_ns) : '未知' }}（业务汇总，未指定主备地址）
            </p>
            <p v-else-if="nativeSwitchAssociation.ap_optical_state === 'rx_unavailable'">AP 光衰有观测但未报告收光值。</p>
            <p v-else-if="nativeSwitchAssociation.ap_optical_state === 'ambiguous'">AP 光衰观测存在歧义，不选择读数。</p>
            <p v-else-if="nativeSwitchAssociation.ap_optical_state === 'not_observed'">尚无已验证 AP 收光观测。</p>
            <p v-else>AP 光衰事实不可用。</p>
          </div>
          <el-alert v-if="nativeOpticalError" :title="nativeOpticalError" type="warning" :closable="false" />
          <el-alert v-if="nativeCollectionError && !nativeCollectionUnconfirmed" :title="nativeCollectionError" type="warning" :closable="false" />
          <p v-if="nativeOpticalBusy">正在读取已保存的当前光衰…</p>
          <template v-if="nativeOpticalPage">
            <h4>当前 AP 光衰 · {{ nativeApDetail.addresses.items.find(address => String(address.address_id) === String(nativeOpticalAddress))?.address || '未知地址' }}</h4>
            <NcDataTable table-id="ac-fit-ap-native-optical" route-key="/ac-management" :data="nativeOpticalPage.items" :columns="nativeOpticalColumns" :row-key="nativeOpticalRowKey" :show-column-settings="false" height="240" empty-text="没有已验证的当前光衰记录" />
            <el-button :disabled="nativeOpticalAddress == null" @click="nativeOpticalAddress != null && readNativeOptical(nativeOpticalAddress)">返回光衰首页</el-button>
            <el-button :disabled="nativeOpticalPage.next_cursor === null" @click="nativeOpticalAddress != null && nativeOpticalPage.next_cursor !== null && readNativeOptical(nativeOpticalAddress,nativeOpticalPage.next_cursor)">下一页光衰</el-button>
          </template>
          <V2CollectionHistoryPanel
            v-if="nativeHistorySiteId && nativeSwitchAssociation?.switch_device_id != null && nativeSwitchAssociation.switch_address_id != null"
            :site-id="nativeHistorySiteId" :launch-id="nativeHistoryLaunchId" operation="SWITCH_LLDP"
            :device-id="nativeSwitchAssociation.switch_device_id" :address-id="nativeSwitchAssociation.switch_address_id" />
        </template>
      </NcFloatingWindow>
    </div>
  </section>
  <section v-else class="ac-management">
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
          @click="selectApGroup(ac.id)"
        >{{ ac.name }}</button>
      </details>
      <details v-if="store.activeAc" open :key="store.activeAc.id">
        <summary>{{ store.activeAc.name }} · {{ t('ac.ap.group', 'AP 分组') }}</summary>
        <p v-if="groupCollecting" class="ac-group-note" role="status">{{ t('ac.ap_group.collecting', '正在更新 AP 分组…') }}</p>
        <p v-else-if="!activeGroups" class="ac-group-note">{{ t('ac.ap_group.status_missing', '后端未返回 AP 分组状态') }}</p>
        <p v-else-if="!activeGroups?.attempted_at" class="ac-group-note">{{ t('ac.ap_group.not_collected', '尚未采集 AP 分组') }}</p>
        <p v-else-if="activeGroups.status === 'PARTIAL' || activeGroups.status === 'FAILED' || activeGroups.status === 'UNAVAILABLE'" class="ac-group-note" :title="activeGroups.message" role="status">
          {{ activeGroups.status === 'PARTIAL' ? '分组信息部分可用' : activeGroups.status === 'FAILED' ? t('ac.ap_group.failed', '分组采集失败') : t('ac.ap_group.unavailable', '分组信息暂不可用') }}
          <span v-if="activeGroups.message">：{{ activeGroups.message }}</span>
          <el-button link type="primary" :disabled="taskActiveFor('ac_fit_ap_resources_refresh') || taskStartingFor('ac_fit_ap_resources_refresh')" @click="store.startFitApRefresh">{{ t('common.retry', '重试') }}</el-button>
        </p>
        <p v-if="activeGroups?.collected_at" class="ac-group-note">
          {{ activeGroups.status === 'SUCCESS' || activeGroups.status === 'EMPTY' ? t('ac.ap_group.updated_at', '分组更新') : t('ac.ap_group.cached', '上次成功快照') }} · {{ formatTime(activeGroups.collected_at) }}
        </p>
        <p v-if="activeGroups?.status === 'EMPTY'" class="ac-group-note">控制器未配置分组</p>
        <button type="button" class="ac-controller-entry"
          :aria-pressed="!store.filters.ap_group"
          @click="selectApGroup(store.filters.ac_id)"
        >{{ t('ac.ap_group.all', '全部分组') }}</button>
        <div v-for="group in activeGroups?.groups" :key="group.name" class="ac-group-entry">
          <button
            type="button"
            class="ac-controller-entry"
            :aria-pressed="store.filters.ap_group === group.name && !store.filters.ap_group_model"
            :title="group.member_count == null ? '成员信息未知' : group.description || group.name"
            @click="selectApGroup(store.filters.ac_id, group.name)"
          >
            {{ group.name }}
          </button>
          <p v-if="group.description" class="ac-group-note ac-model-entry">{{ t('ac.ap_group.description', '描述') }}：{{ group.description }}</p>
          <button
            v-for="model in group.models"
            :key="model"
            type="button"
            class="ac-controller-entry ac-model-entry"
            :aria-pressed="store.filters.ap_group === group.name && store.filters.ap_group_model === model"
            @click="selectApGroup(store.filters.ac_id, group.name, model)"
          >{{ model }}</button>
        </div>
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
        <el-button type="primary" :icon="Refresh" :loading="taskStartingFor('ac_fit_ap_resources_refresh')" :disabled="!store.filters.ac_id || taskActiveFor('ac_fit_ap_resources_refresh')" @click="store.startFitApRefresh">更新 FIT-AP 资源</el-button>
        <el-dropdown trigger="click">
          <el-button :icon="MoreFilled">更多操作</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="controllerDirectoryVisible = true">{{ t('ac.controller.directory', '控制器与部署关系') }}</el-dropdown-item>
              <el-dropdown-item v-if="isFeatureEnabled('capability.ac.open_management')" :disabled="!desktopHost || !store.activeAc?.web_url" @click="openAcWeb">打开 AC Web</el-dropdown-item>
              <el-dropdown-item :disabled="!store.filters.ac_id || taskActiveFor('ac_info_refresh')" @click="store.startAcInfoRefresh">更新 AC 信息</el-dropdown-item>
              <el-dropdown-item :disabled="!store.filters.ac_id || taskActiveFor('ac_fit_ap_verbose_all_refresh')" @click="startVerboseRefresh('all')">获取全部 AP 详细信息</el-dropdown-item>
              <el-dropdown-item :disabled="!selectedApIds.size || taskActiveFor('ac_fit_ap_verbose_selected_refresh')" @click="startVerboseRefresh('selected')">获取已选择 AP 详细信息</el-dropdown-item>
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
      <div class="ac-info-summary"><span>管理地址 {{ display(store.activeAc.management_ip) }}:{{ display(store.activeAc.https_port) }}</span><el-button link type="primary" @click="acDetailsExpanded = true">AC 详情</el-button></div>
      <NcFloatingWindow v-model="acDetailsExpanded" title="AC 详情" initial-position="right" window-id="ac-detail" route-key="/ac-management" :preferred-width="920" :preferred-height="550">
      <div style="width: 100%; min-width: 0; overflow: auto">
        <el-descriptions :column="4" border class="ac-info-details">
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
      </NcFloatingWindow>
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
      <el-tabs v-model="activeTab" class="ac-tabs">
        <el-tab-pane label="FIT-AP 资源" name="aps">
          <div class="filter-bar filter-bar--compact">
            <el-input v-model="store.filters.query" clearable :placeholder="t('ac.fit_ap.search', 'AP 名称 / IP / MAC / 序列号')" @keyup.enter="store.applyFilters" />
            <NcMultiValueFilter v-model="store.multiFilters.statuses" :options="['online', 'offline', 'unauthenticated']" :labels="{ online: '在线', offline: '离线', unauthenticated: '未认证' }" placeholder="全部 AP 状态" />
            <NcMultiValueFilter v-model="store.multiFilters.optical_statuses" :options="['normal', 'abnormal', 'no_data']" :labels="{ normal: '正常', abnormal: '光衰大', no_data: '无数据' }" placeholder="全部光衰状态" />
            <el-select v-model="store.filters.radio_status" :aria-label="t('ac.fit_ap.radio_status', 'Radio 状态')">
              <el-option :label="t('ac.fit_ap.all_radio_statuses', '全部 Radio 状态')" value="" />
              <el-option :label="t('ac.fit_ap.radio_up', '至少一个 Radio 启用')" value="up" />
              <el-option :label="t('ac.fit_ap.radio_down', '至少一个 Radio 停用')" value="down" />
              <el-option :label="t('ac.fit_ap.radio_unknown', '至少一个 Radio 状态未知')" value="unknown" />
            </el-select>
            <el-button type="primary" @click="store.applyFilters">应用筛选</el-button>
            <el-button :type="fitApAdvancedFiltersActive ? 'primary' : undefined" plain @click="fitApAdvancedExpanded = !fitApAdvancedExpanded">更多筛选<span v-if="fitApAdvancedFilterCount">（{{ fitApAdvancedFilterCount }}）</span></el-button>
            <el-button @click="clearFilters">清除</el-button>
          </div>
          <div v-if="fitApAdvancedExpanded" class="advanced-filter-panel">
            <NcMultiValueFilter v-model="store.multiFilters.models" :options="store.filterOptions.models" placeholder="全部型号" />
            <NcMultiValueFilter v-model="store.multiFilters.switches" :options="store.filterOptions.switches" placeholder="全部交换机" />
            <el-button v-if="fitApAdvancedFiltersActive" link type="primary" @click="clearFitApAdvancedFilters">清除高级筛选</el-button>
          </div>
          <div v-if="fitApAdvancedFiltersActive" class="filter-active-note">高级筛选已生效；筛选、导出与分页保持同一范围。</div>
          <div class="filter-actions">
            <el-button @click="selectCurrentPage">选择本页</el-button>
            <el-button @click="invertCurrentPage">反选本页</el-button>
            <el-button :disabled="!selectedApIds.size" @click="selectedApIds = new Set()">清空选择</el-button>
            <el-button
              v-if="isFeatureEnabled('ac.omnipeek_name_table_export')"
              :disabled="!store.filters.ac_id"
              @click="openOmniPeekPreview"
            >{{ t('ac.omnipeek.export', '导出 OmniPeek 名称表') }}</el-button>
            <el-dropdown
              v-if="isFeatureEnabled('capability.ac.fit_ap.resource_export')"
              trigger="click"
              :disabled="!store.filters.ac_id || resourceExportBusy"
              @command="exportFitApResources"
            >
              <el-button
                :icon="Download"
                :loading="resourceExportBusy"
                :disabled="!store.filters.ac_id"
              >{{ t('ac.fit_ap_resource.export', '导出 AP 资源') }}</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="filtered" :disabled="!store.displayedApFilters">{{ resourceExportText('ac.fit_ap_resource.scope_filtered', '导出当前筛选结果（{count}）', { count: store.total }) }}</el-dropdown-item>
                  <el-dropdown-item command="selected" :disabled="!selectedApIds.size">{{ resourceExportText('ac.fit_ap_resource.scope_selected', '导出已选择 AP（{count}）', { count: selectedApIds.size }) }}</el-dropdown-item>
                  <el-dropdown-item command="all">{{ resourceExportText('ac.fit_ap_resource.scope_all', '导出当前 AC 全部 AP（{count}）', { count: store.activeAc?.ap_total || 0 }) }}</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <el-button
              v-if="lastResourceExportTask?.available"
              :icon="Download"
              :loading="resourceExportSaving"
              @click="saveResourceExportArtifact"
            >{{ t('ac.fit_ap_resource.save_again', '再次保存') }}</el-button>
            <el-button
              v-if="isFeatureEnabled('capability.ac.fit_ap.delete')"
              type="danger"
              plain
              :loading="taskStartingFor('ac_fit_ap_delete_many')"
              :disabled="!selectedApIds.size || taskActiveFor('ac_fit_ap_delete_many')"
              @click="deleteSelectedAps"
            >批量删除（{{ selectedApIds.size }}）</el-button>
          </div>

          <NcDataTable
            v-loading="store.loading"
            table-id="ac-fit-ap-resources"
            route-key="/ac-management"
            :data="store.aps"
            :columns="columns"
            :context-menu-items="fitApContextMenuItems"
            height="calc(100vh - 455px)"
            :empty-text="selectedGroup && selectedGroup.member_count == null ? '当前分组成员信息未知' : '暂无 FIT-AP 资源数据'"
            @sort-change="handleSort"
          >
            <template #cell-selection="{ row }"><el-checkbox :model-value="selectedApIds.has(row.id)" @change="setApSelected(row.id, Boolean($event))" /></template>
            <template #cell-status="{ row }"><el-tag :type="statusType(row.status)" effect="light">{{ statusLabel(row.status) }}</el-tag></template>
            <template #cell-switch_rx_power="{ row }"><NcOpticalEvidence :evidence="row.switch_optical" /></template>
            <template #cell-switch_optical_status="{ row }"><NcOpticalEvidence :evidence="row.switch_optical" status-only /></template>
            <template #cell-optical_rx_power="{ row }"><NcOpticalEvidence :evidence="row.ap_optical" /></template>
            <template #cell-optical_ap_rx_status="{ row }"><NcOpticalEvidence :evidence="row.ap_optical" status-only /></template>
            <template #cell-actions="{ row }"><el-button link type="primary" :icon="View" @click="openDetail(row)">详情</el-button></template>
          </NcDataTable>
          <div class="pagination-row">
            <span>共 {{ store.total }} 条</span>
            <el-pagination
              :current-page="store.filters.page"
              :page-size="store.filters.page_size"
              :page-sizes="[20, 50, 100, 200]"
              layout="sizes, prev, pager, next"
              :total="store.total"
              @current-change="store.setPage"
              @size-change="store.setPageSize"
            />
          </div>
        </el-tab-pane>

        <el-tab-pane label="配置采集与对比" name="config">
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
        </el-tab-pane>

      </el-tabs>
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
      :ap-ids="omniPeekScopeIds"
      @task-submitted="taskStore.refresh"
    />

    <el-dialog v-model="terminalVisible" :title="t('ac.terminal.select', '选择外部终端')" width="420px">
      <el-select v-model="terminalType" style="width: 100%"><el-option v-for="option in terminalOptions" :key="option.terminal_type" :label="option.label" :value="option.terminal_type" /></el-select>
      <template #footer><el-button @click="terminalVisible = false">{{ t('common.cancel', '取消') }}</el-button><el-button type="primary" :loading="terminalLoading" @click="launchSelectedFitApTerminal">{{ t('ac.terminal.open', '打开终端') }}</el-button></template>
    </el-dialog>

    <NcFloatingWindow v-model="detailVisible" title="FIT-AP 详情" initial-position="right" window-id="fit-ap-detail" route-key="/ac-management"
      :preferred-width="920" :preferred-height="780" @close="closeApDetail">
      <div style="width: 100%; min-width: 0; overflow: auto">
        <div v-loading="store.detailLoading">
          <template v-if="store.selected">
            <div class="detail-heading">
              <div><h2>{{ store.selected.ap.name }}</h2><p>{{ store.selected.ap.ip || '--' }} · {{ store.selected.ap.mac || '--' }}</p></div>
              <div class="toolbar-actions">
                <el-tag :type="statusType(store.selected.ap.status)" size="large">{{ statusLabel(store.selected.ap.status) }}</el-tag>
                <el-button type="primary" :icon="Refresh" :loading="taskStartingFor('ac_fit_ap_detail_refresh', store.selected.ap.id)" :disabled="taskActiveFor('ac_fit_ap_detail_refresh', store.selected.ap.id)" @click="store.startFitApDetailRefresh">更新当前 AP 详细信息</el-button>
              </div>
            </div>
            <el-descriptions :column="2" border>
              <el-descriptions-item label="型号">{{ display(store.selected.ap.model) }}</el-descriptions-item>
              <el-descriptions-item :label="t('ac.fit_ap.serial_number', '序列号')">{{ display(store.selected.serial_number || store.selected.ap.desktop_serial_number) }}</el-descriptions-item>
              <el-descriptions-item :label="t('ac.ap.group', 'AP 分组')">{{ display(store.selected.ap.ap_group_name || store.selected.detail?.ap_group_name) }}</el-descriptions-item>
              <el-descriptions-item label="软件版本">{{ display(store.selected.ap.software_version) }}</el-descriptions-item>
              <el-descriptions-item label="硬件版本">{{ display(store.selected.ap.hardware_version) }}</el-descriptions-item>
              <el-descriptions-item label="Boot 版本">{{ display(store.selected.ap.boot_version) }}</el-descriptions-item>
              <el-descriptions-item label="详细信息更新时间">{{ formatTime(store.selected.ap.detail_updated_at) }}</el-descriptions-item>
              <el-descriptions-item label="上线时长">{{ display(store.selected.ap.online_time) }}</el-descriptions-item>
            </el-descriptions>

            <RouterLink :to="{ name: 'rail-trackside-ap-business', query: { engineering_ap: store.selected.ap.id } }">在轨交中编辑工程关联</RouterLink>

            <div class="section-heading"><h3>AC 连接记录</h3><el-button v-if="isFeatureEnabled('capability.ac.fit_ap.history') && recentChangeCount('connection') > 0" link type="primary" @click="openRecentChanges('connection')">最近变化 ({{ recentChangeCount('connection') }})</el-button><span v-else-if="isFeatureEnabled('capability.ac.fit_ap.history')" class="recent-change-empty">最近变化：暂无</span></div>
            <el-descriptions :column="2" border>
              <el-descriptions-item label="连接状态">{{ display(store.selected.connection.state) }}</el-descriptions-item>
              <el-descriptions-item label="连接 IP">{{ display(store.selected.connection.ip_address) }}</el-descriptions-item>
              <el-descriptions-item label="最近建链时间">{{ display(store.selected.connection.connected_at) }}</el-descriptions-item>
              <el-descriptions-item label="数据更新时间">{{ formatTime(store.selected.connection.updated_at) }}</el-descriptions-item>
            </el-descriptions>

            <h3 class="detail-section-title">WLAN</h3>
            <el-descriptions :column="2" border>
              <el-descriptions-item :label="t('ac.fit_ap.forwarding_mode', '转发模式')">{{ display(store.selected.detail?.forwarding_mode) }}</el-descriptions-item>
              <el-descriptions-item :label="t('ac.fit_ap.capwap_status', 'CAPWAP 数据隧道')">{{ display(store.selected.detail?.capwap_data_tunnel_status) }}</el-descriptions-item>
              <el-descriptions-item :label="t('ac.fit_ap.detail_collected_at', '详情采集时间')">{{ formatTime(store.selected.detail?.collected_at || '') }}</el-descriptions-item>
            </el-descriptions>

            <div class="section-heading"><h3>Radio</h3><el-button v-if="isFeatureEnabled('capability.ac.fit_ap.history') && recentChangeCount('radio') > 0" link type="primary" @click="openRecentChanges('radio')">最近变化 ({{ recentChangeCount('radio') }})</el-button><span v-else-if="isFeatureEnabled('capability.ac.fit_ap.history')" class="recent-change-empty">最近变化：暂无</span></div>
            <NcDataTable table-id="ac-fit-ap-radios" route-key="/ac-management" :data="detailRadios" :columns="radioColumns" :show-column-settings="false" border />

            <h3 class="detail-section-title">MESH</h3>
            <NcDataTable table-id="ac-fit-ap-mesh" route-key="/ac-management" :data="store.selected.mesh_links ?? []" :columns="meshColumns" :show-column-settings="false" border :empty-text="t('ac.fit_ap.mesh_empty', '暂无当前 MESH 观测')" />

            <div class="section-heading"><h3>当前 LLDP 关系（最多 10 条）</h3><el-button v-if="isFeatureEnabled('capability.ac.fit_ap.history') && recentChangeCount('lldp') > 0" link type="primary" @click="openRecentChanges('lldp')">最近变化 ({{ recentChangeCount('lldp') }})</el-button><span v-else-if="isFeatureEnabled('capability.ac.fit_ap.history')" class="recent-change-empty">最近变化：暂无</span></div>
            <el-alert v-if="currentLldpError" :title="currentLldpError" type="error" :closable="false" show-icon />
            <NcDataTable v-loading="currentLldpLoading" table-id="ac-fit-ap-current-lldp" route-key="/ac-management" :data="currentLldpRows" :columns="currentLldpColumns" :show-column-settings="false" border empty-text="暂无有效 LLDP 关系" />

            <h3 class="detail-section-title">{{ t('ac.fit_ap.collection_tasks', 'AP 采集任务') }}</h3>
            <ul v-if="store.selected.collection_tasks?.length">
              <li v-for="task in store.selected.collection_tasks" :key="task.id">
                <el-button link type="primary" @click="requestTaskCenterOpen({ taskId: task.id })">{{ task.name }}</el-button>
                <span>{{ task.status }}</span>
              </li>
            </ul>
            <p v-else>{{ t('ac.fit_ap.no_collection_tasks', '暂无可确认的 AP 采集任务') }}</p>

            <div class="section-heading"><h3>光衰台账</h3></div>
            <el-descriptions :column="2" border class="optical-detail">
              <el-descriptions-item :label="t('optical.switch_rx', '交换机侧收光光衰')"><NcOpticalEvidence :evidence="store.selected.optical.switch_optical" /></el-descriptions-item>
              <el-descriptions-item :label="t('optical.switch_status', '交换机侧光衰状态')"><NcOpticalEvidence :evidence="store.selected.optical.switch_optical" status-only /></el-descriptions-item>
              <el-descriptions-item :label="t('optical.ap_rx', 'AP侧收光光衰')"><NcOpticalEvidence :evidence="store.selected.optical.ap_optical" /></el-descriptions-item>
              <el-descriptions-item :label="t('optical.ap_status', 'AP侧光衰状态')"><NcOpticalEvidence :evidence="store.selected.optical.ap_optical" status-only /></el-descriptions-item>
            </el-descriptions>
          </template>
        </div>
      </div>
    </NcFloatingWindow>

    <NcFloatingWindow v-model="recentVisible" :title="recentTitle" initial-position="right" window-id="fit-ap-recent-changes" route-key="/ac-management" :preferred-width="1100">
      <div style="width: 100%; min-width: 0; overflow: auto">
        <div v-loading="recentLoading">
          <el-alert v-if="recentError" :title="recentError" type="error" :closable="false" show-icon />
          <NcDataTable table-id="ac-fit-ap-recent-changes" route-key="/ac-management" :preference-scope="recentKind" :data="recentPage?.items || []" :columns="recentColumns" empty-text="暂无变化记录" height="calc(100vh - 190px)" />
          <div class="pagination-row">
            <span>共 {{ recentPage?.total || 0 }} 条最近变化</span>
          </div>
        </div>
      </div>
    </NcFloatingWindow>

    <NcFloatingWindow v-model="configVisible" title="AC 配置只读查看" initial-position="right" window-id="ac-config-viewer" route-key="/ac-management" :preferred-width="1100">
      <div style="width: 100%; min-width: 0; overflow: auto">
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
      </div>
    </NcFloatingWindow>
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
.ac-group-entry small, .ac-group-note { color: var(--nc-text-secondary); }
.ac-group-note { padding-inline: 6px; font-size: 12px; }
.ac-model-entry { padding-inline-start: 24px; }
@media (max-width: 800px) {
  .ac-management { grid-template-columns: minmax(0, 1fr); }
}
.ac-utilization { display: flex; align-items: center; gap: 8px; font-variant-numeric: tabular-nums; }
.ac-utilization meter { width: 90px; }
.ac-utilization meter::-webkit-meter-optimum-value { background: var(--nc-info); }
.page-error { margin-bottom: 16px; }
.page-toolbar, .config-toolbar, .detail-heading, .config-searchbar, .pagination-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.page-toolbar { margin-bottom: 16px; }
.page-toolbar--compact { margin-bottom: 10px; }
.page-toolbar h2, .config-toolbar h3, .detail-heading h2 { margin: 0; }
.page-toolbar p, .config-toolbar p, .detail-heading p { margin: 5px 0 0; color: var(--nc-text-secondary); font-size: 12px; }
.toolbar-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 10px; min-width: 0; }
.toolbar-separator { width: 1px; height: 24px; background: var(--nc-divider); }
.ac-info-strip { margin-bottom: 10px; padding: 8px 12px; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 8px; }
.ac-info-summary { display: flex; align-items: center; gap: 16px; min-width: 0; color: var(--nc-text-secondary); font-size: 12px; }
.ac-info-summary span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ac-info-summary .el-button { margin-left: auto; flex: 0 0 auto; }
.ac-info-details { margin-top: 8px; }
.native-ac-resource-search, .native-ac-connection-history-query { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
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
.stats-detail, .filter-active-note { margin: -4px 0 10px; padding: 6px 10px; color: var(--nc-text-secondary); background: var(--nc-bg-page); border-left: 3px solid var(--nc-primary); font-size: 12px; }
.content-card { overflow: hidden; background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 10px; }
.ac-tabs :deep(.el-tabs__header) { margin: 0; padding: 0 18px; }
.filter-bar { display: grid; grid-template-columns: minmax(220px, 1.5fr) repeat(6, minmax(115px, 1fr)) auto auto auto; gap: 8px; padding: 14px; border-bottom: 1px solid var(--nc-divider); }
.filter-bar--compact { grid-template-columns: minmax(220px, 1.5fr) repeat(3, minmax(120px, 1fr)) auto auto auto; padding: 10px 12px 8px; }
.advanced-filter-panel, .filter-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 8px 12px; border-bottom: 1px solid var(--nc-divider); }
.advanced-filter-panel > .nc-multi-value-filter { flex: 0 1 180px; min-width: 150px; }
.filter-actions { padding-top: 6px; padding-bottom: 8px; }
.column-picker :deep(.el-checkbox) { margin-right: 8px; }
.pagination-row { padding: 12px 16px; color: var(--nc-text-secondary); font-size: 12px; }
.config-toolbar { padding: 15px 18px; border-bottom: 1px solid var(--nc-divider); }
.detail-section-title { margin: 23px 0 10px; }
.metadata-editor { margin-top: 18px; padding: 14px 16px 2px; border: 1px solid var(--nc-border); border-radius: 8px; }
.metadata-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.metadata-field { width: 100%; }
.metadata-field small { display: block; margin-top: 4px; color: var(--el-color-info); line-height: 1.4; }
.section-heading { display: flex; align-items: center; justify-content: space-between; margin: 23px 0 10px; }
.recent-change-empty { color: var(--el-text-color-secondary); font-size: 12px; }
.section-heading h3, .metadata-editor .section-heading { margin: 0; }
.optical-detail { margin-top: 12px; }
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
  .filter-bar { grid-template-columns: repeat(4, minmax(150px, 1fr)); }
  .filter-bar--compact { grid-template-columns: minmax(180px, 1.5fr) repeat(3, minmax(130px, 1fr)) auto auto auto; }
}
@media (max-width: 900px) {
  .page-toolbar, .config-toolbar { align-items: flex-start; flex-direction: column; }
  .summary-grid { grid-template-columns: repeat(2, 1fr); }
  .filter-bar { grid-template-columns: 1fr 1fr; }
  .toolbar-actions { justify-content: flex-start; }
  .toolbar-separator { display: none; }
}

.native-ac-observation-scroll { max-width: 100%; max-height: 55vh; overflow: auto; }
.native-ac-observation-scroll .nc-native-resource-table { min-width: max-content; }
.native-ac-observation-scroll th { position: sticky; top: 0; background: var(--nc-table-header-bg); }
.native-ac-observation-scroll td { max-width: 440px; overflow-wrap: anywhere; }
</style>
