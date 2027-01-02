<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getGroundQuickPing, getGroundQuickPingSamples, listGroundQuickPing, startGroundQuickPing, stopGroundQuickPing, stopGroundQuickPingTarget } from '../../api/groundUnattended'
import type { GroundQuickPingRun, GroundQuickPingTarget, GroundTrain } from '../../types/groundUnattended'
import QuickPingChart from '../../components/ground-unattended/QuickPingChart.vue'
import { completeQuickPingProbeChart } from '../../components/ground-unattended/nativeHistoryProbePoints'
import { historyReceiptUtc } from '../../api/v2IntegerHistoryIndex'
import { isFeatureEnabled, isFeatureVisible } from '../../features'
import { t } from '../../i18n/runtime'
import { apiErrorDetail } from '../../api/client'
import {
  getIntegerCatalogDevice, getIntegerQuickPingApprovedTarget, getIntegerQuickPingHistory, getIntegerQuickPingStatus, getIntegerRuntimeReady,
  listIntegerCatalogDevices, registerIntegerQuickPingLocalSource, startIntegerQuickPing, stopIntegerQuickPing, quickPingHistoryTarget, integerQuickPingIdText, type IntegerCatalogDevicePage, type IntegerWireId, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail,
  quickPingDeadlineReceipts, type IntegerQuickPingApprovedTarget, type IntegerQuickPingFact, type IntegerQuickPingRawReceipt, type IntegerQuickPingStatus,
  startIntegerQuickPingBatch, getIntegerQuickPingBatchStatus, stopIntegerQuickPingBatch, getIntegerQuickPingBatchHistory,
  type IntegerQuickPingBatch, type IntegerQuickPingBatchItem,
} from '../../api/v2IntegerCatalog'
import { downloadBackendResource, getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'

const props = defineProps<{ trains: GroundTrain[]; active: boolean; mrId?: string; nativeOnly?: boolean; nativeStartBlocked?: boolean }>()
const nativeRuntimeRevision = ref(0)
const nativeRuntimeAvailable = ref(true)
const nativeAtEntry = Boolean(getRuntimeConfig().integerPersistentReadOnly)
const nativeMode = computed(() => { nativeRuntimeRevision.value; return props.nativeOnly === true || nativeAtEntry || Boolean(getRuntimeConfig().integerPersistentReadOnly) })
const nativeScope = ref<{ siteId: string; launchId: string }>()
const nativeApprovedTarget = ref<IntegerQuickPingApprovedTarget>()
// A selected-target preview is explicitly not a grant/admission.
const nativeRuntimeAdmission = ref(false)
const nativeLocalSourceSetup = ref(false)
const nativeSelectionMode = computed(() => nativeRuntimeAdmission.value || nativeLocalSourceSetup.value)
const nativeStartReady = ref(false)
const nativeRuntimePreview = ref<IntegerQuickPingApprovedTarget>()
const nativePreviewLoading = ref(false)
const nativeDeviceNext = ref<IntegerWireId | null>(null)
const nativeDevices = ref<IntegerCatalogDevice[]>([])
const nativeDevice = ref<IntegerCatalogDeviceDetail>()
const nativeDeviceId = ref('')
const nativeAddressId = ref('')
const nativeFacts = ref<IntegerQuickPingFact[]>([])
const nativeDeadlineRaw = ref<IntegerQuickPingRawReceipt[]>([])
const nativeRawSaving = shallowRef<{ fact: IntegerQuickPingFact | IntegerQuickPingRawReceipt } | null>(null)
const nativeRawNotice = ref('')
const nativeState = ref('未开始')
const nativeError = ref('')
const nativeLoading = ref(false)
const nativeHistoryRange = ref<Date[] | null>([])
const nativeHistoryState = ref<'idle' | 'loading' | 'verified' | 'raw_verified' | 'failed'>('idle')
const nativeCanReadHistory = computed(() => nativeState.value.startsWith('已完成') || nativeState.value === '采集超时')
const nativeCompletionWitness = ref<IntegerQuickPingStatus['completion_witness']>()
const nativeTaskId = ref('')
const nativeSessionId = ref('')
const nativeConfiguration = computed(() => (nativeApprovedTarget.value || nativeRuntimePreview.value)?.configuration)
let nativeController: AbortController | undefined
let nativeStopController: AbortController | undefined
let nativeStopRevision = 0
let nativeDeviceController: AbortController | undefined
let nativeHistoryController: AbortController | undefined
let nativePreviewController: AbortController | undefined
let nativeCatalogController: AbortController | undefined
let nativeGeneration = 0
let nativeDeviceRequest = 0
let nativeHistoryRequest = 0
let removeNativeRuntimeListener: (() => void) | undefined

const nativeAddresses = computed(() => nativeDevice.value?.addresses.items || [])
const nativeSelectedAddress = computed(() => nativeAddresses.value.find((item) => String(item.address_id) === nativeAddressId.value))
const batchSupported = ref(false)
const batchAdmission = ref(false)
const batchSelections = ref<{ target: IntegerQuickPingApprovedTarget; name: string }[]>([])
const batchResult = ref<IntegerQuickPingBatch>()
const batchSubmitting = ref(false)
const batchRequestToken = ref<string>()
const batchStopPending = ref(false)
const batchUnknown = ref(false)
const batchHistory = ref<{ item:IntegerQuickPingBatchItem; facts:IntegerQuickPingFact[]; rawReceipts:IntegerQuickPingRawReceipt[]; address:string; role:'PRIMARY'|'BACKUP' }>()
const batchHistoryLoading = ref(false)
const batchHistoryFailure = ref('')
const batchRawNotice = ref('')
const batchMinimumSequence = ref(0)
let batchController:AbortController|undefined
let batchPollController:AbortController|undefined
let batchHistoryController:AbortController|undefined
let batchPollTimer:ReturnType<typeof setTimeout>|undefined
let batchPollGeneration=0
const batchBusy = computed(() => batchSubmitting.value || batchUnknown.value || ['running','drain_unconfirmed'].includes(batchResult.value?.status || ''))
const batchCanStop = computed(() => !batchStopPending.value && (
  ((batchSubmitting.value || batchUnknown.value) && !!batchRequestToken.value) ||
  (!!batchResult.value && ['running','drain_unconfirmed'].includes(batchResult.value.status)
  && batchResult.value.batch_sequence >= batchMinimumSequence.value)))
const batchCanStart = computed(() => batchAdmission.value && !batchBusy.value && !batchStopPending.value && !nativeLoading.value
  && !props.nativeStartBlocked && nativeState.value === '未开始' && batchSelections.value.length > 0)
const batchChart = computed(() => batchHistory.value ? completeQuickPingProbeChart(batchHistory.value.facts,
  batchHistory.value.role === 'PRIMARY' ? '主用' : '备用',batchHistory.value.address) : undefined)

const nativeCanStart = computed(() => {
  const approved = nativeRuntimeAdmission.value ? nativeRuntimePreview.value : nativeApprovedTarget.value
  const address = nativeSelectedAddress.value
  return Boolean(!batchBusy.value && !props.nativeStartBlocked && !nativePreviewLoading.value && nativeStartReady.value && nativeState.value === '未开始' && nativeScope.value && approved && nativeDeviceId.value === String(approved.device_id)
    && address && nativeAddressId.value === String(approved.address_id)
    && address.role === approved.role && address.address === approved.address)
})
const nativeCanSetup = computed(() => Boolean(nativeLocalSourceSetup.value && !nativeRuntimeAdmission.value && !props.nativeStartBlocked
  && nativeState.value === '未开始' && !nativeLoading.value && !nativePreviewLoading.value && nativeRuntimePreview.value
  && nativeScope.value && targetMatchesSelection(nativeRuntimePreview.value)))
const nativeCanStop = computed(() => Boolean(nativeScope.value && ['检测中', '停止未确认'].includes(nativeState.value)))
const nativeSelectionLocked = computed(() => batchBusy.value || nativeState.value !== '未开始')
const nativeCanPrepareNext = computed(() => !batchBusy.value && nativeRuntimeAdmission.value && !props.nativeStartBlocked && !nativeLoading.value
  && ['已完成', '已完成，结果待确认', '已取消', '失败', '采集超时'].includes(nativeState.value))
const nativeProbeChart = computed(() => nativeHistoryState.value === 'verified' && nativeApprovedTarget.value
  ? completeQuickPingProbeChart(nativeFacts.value, nativeApprovedTarget.value.role === 'PRIMARY' ? '主用' : '备用', nativeApprovedTarget.value.address)
  : undefined)

function nativeErrorText(cause: unknown, fallback: string): string {
  const message = cause instanceof Error ? cause.message : String(cause || '')
  if (/approval|required|authorized|批准|授权/i.test(message)) return '当前工作区尚未授权快速检测。'
  if (/scope|launch|site|lease|局点|范围|不匹配/i.test(message)) return '当前局点已变化，请重新选择设备。'
  return fallback
}

function resetBatchHistory(): void {
  batchHistoryController?.abort()
  batchHistoryController=undefined
  batchHistory.value=undefined;batchHistoryLoading.value=false;batchHistoryFailure.value=''
  batchRawNotice.value = ''
}
function invalidateBatchPoll():void {
  batchPollGeneration+=1
  if(batchPollTimer) clearTimeout(batchPollTimer)
  batchPollTimer=undefined
  batchPollController?.abort()
  batchPollController=undefined
}
function resetBatch(): void {
  resetBatchHistory()
  batchController?.abort();invalidateBatchPoll()
  batchController=undefined
  batchSupported.value=false;batchAdmission.value=false;batchSelections.value=[];batchResult.value=undefined
  batchSubmitting.value=false;batchUnknown.value=false;batchMinimumSequence.value=0
  batchRequestToken.value=undefined;batchStopPending.value=false
}
function resetNative(message = ''): void {
  resetBatch()
  nativeGeneration += 1
  nativeDeviceRequest += 1
  nativeHistoryRequest += 1
  nativeController?.abort()
  nativeStopController?.abort()
  nativeDeviceController?.abort()
  nativeHistoryController?.abort()
  nativePreviewController?.abort(); nativeCatalogController?.abort()
  nativePreviewController = undefined; nativeCatalogController = undefined
  nativeController = undefined
  nativeStopController = undefined
  nativeDeviceController = undefined
  nativeHistoryController = undefined
  nativeScope.value = undefined
  nativeApprovedTarget.value = undefined; nativeRuntimePreview.value = undefined; nativeRuntimeAdmission.value = false; nativeLocalSourceSetup.value = false; nativeStartReady.value = false; nativePreviewLoading.value = false
  nativeDevices.value = []; nativeDeviceNext.value = null
  nativeDevice.value = undefined
  nativeDeviceId.value = ''
  nativeAddressId.value = ''
  nativeFacts.value = []; nativeHistoryState.value = 'idle'; nativeCompletionWitness.value = undefined
  nativeRawNotice.value = ''; nativeRawSaving.value = null
  nativeTaskId.value = ''
  nativeSessionId.value = ''
  nativeHistoryRange.value = []
  nativeLoading.value = false
  nativeState.value = message ? '暂不可用' : '未开始'
  nativeError.value = message
}

function currentNativeScope(): { siteId: string; launchId: string } | undefined {
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!nativeRuntimeAvailable.value || !scope || siteContextState.value === 'switching'
    || (props.nativeOnly && (!site || siteContextState.value !== 'ready' || site.revision !== scope.launchId)) || site && site.siteId !== scope.siteId) return undefined
  return scope
}

function exactNativeScope(scope: { siteId: string; launchId: string }): boolean {
  const current = currentNativeScope()
  return current?.siteId === scope.siteId && current.launchId === scope.launchId
}

function nativeStatusLabel(status: IntegerQuickPingStatus): string {
  if (status.status === 'failed' && status.reason === 'QUICK_PING_NATIVE_DEADLINE') return '采集超时'
  if (status.status === 'running') return '检测中'
  if (status.status === 'completed') return status.completion_witness === 'PERSISTED' ? '已完成' : '已完成，结果待确认'
  if (status.status === 'cancelled') return '已取消'
  if (status.status === 'failed') return '失败'
  if (status.status === 'drain_unconfirmed') return '停止未确认'
  return status.status === 'ready' ? '未开始' : '暂不可用'
}

function nativeOutcomeLabel(outcome: IntegerQuickPingFact['outcome']): string {
  return outcome === 'REPLY' ? '成功' : '未收到回复'
}

function assertNativeTarget(target: IntegerQuickPingApprovedTarget, scope: { siteId: string; launchId: string }): void {
  const config = target?.configuration
  if (target?.model !== 'netconsole-v2-integer' || target.schema_version !== 1
    || String(target.site_id) !== scope.siteId || target.launch_id !== scope.launchId
    || !integerQuickPingIdText(target.device_id) || !integerQuickPingIdText(target.address_id)
    || !['PRIMARY', 'BACKUP'].includes(target.role) || typeof target.address !== 'string' || !target.address
    || !config || config.probe_count !== 3
    || ![config.interval_ms, config.timeout_ms, config.packet_size].every(value => Number.isSafeInteger(value) && value > 0)) {
    throw new Error('当前检测目标与原生局点或配置不匹配')
  }
}
function sameNativeTarget(left: IntegerQuickPingApprovedTarget, right: IntegerQuickPingApprovedTarget): boolean {
  return String(left.device_id) === String(right.device_id) && String(left.address_id) === String(right.address_id)
    && left.role === right.role && left.address === right.address
    && left.configuration.probe_count === right.configuration.probe_count
    && left.configuration.interval_ms === right.configuration.interval_ms
    && left.configuration.timeout_ms === right.configuration.timeout_ms
    && left.configuration.packet_size === right.configuration.packet_size
}
function targetMatchesSelection(target: IntegerQuickPingApprovedTarget, allowRetired = false): boolean {
  const address = nativeSelectedAddress.value
  return Boolean(nativeDevice.value && (allowRetired || !nativeDevice.value.device.retired) && address
    && String(target.device_id) === nativeDeviceId.value && String(target.address_id) === nativeAddressId.value
    && target.role === address.role && target.address === address.address)
}
function clearPreview(): void {
  nativePreviewController?.abort(); nativePreviewController = undefined
  nativeRuntimePreview.value = undefined; nativePreviewLoading.value = false
}
async function previewNativeTarget(): Promise<void> {
  clearPreview()
  const scope = nativeScope.value, address = nativeSelectedAddress.value, device = nativeDevice.value
  if (!nativeSelectionMode.value || nativeSelectionLocked.value || !scope || !exactNativeScope(scope)
    || !device || device.device.retired || !address) return
  const generation = nativeGeneration
  const selection = { deviceId: nativeDeviceId.value, addressId: nativeAddressId.value }
  const request = nativePreviewController = new AbortController()
  nativePreviewLoading.value = true; nativeError.value = ''
  try {
    const target = await getIntegerQuickPingApprovedTarget(scope.siteId, scope.launchId, request.signal, selection)
    if (generation !== nativeGeneration || nativePreviewController !== request || request.signal.aborted || !exactNativeScope(scope)
      || nativeSelectionLocked.value || selection.deviceId !== nativeDeviceId.value || selection.addressId !== nativeAddressId.value) return
    assertNativeTarget(target, scope)
    if (!targetMatchesSelection(target)) throw new Error('当前选定设备地址与原生目录预检不匹配')
    nativeRuntimePreview.value = target
  } catch (cause) {
    if (generation === nativeGeneration && nativePreviewController === request && !request.signal.aborted && exactNativeScope(scope)) {
      nativeError.value = nativeErrorText(cause, '未取得当前设备管理地址的检测预检，请重新选择。')
    }
  } finally {
    if (nativePreviewController === request) { nativePreviewController = undefined; nativePreviewLoading.value = false }
  }
}
function appendNativeDevices(page: IntegerCatalogDevicePage, scope: { siteId: string; launchId: string }, append = false): void {
  if (String(page.site_id) !== scope.siteId || page.launch_id !== scope.launchId || !Array.isArray(page.items)
    || page.items.length > 500 || typeof page.has_more !== 'boolean'
    || page.has_more && (integerQuickPingIdText(page.next_cursor) === null || !page.items.length
      || String(page.next_cursor) !== String(page.items.at(-1)?.device_id))
    || !page.has_more && page.next_cursor !== null) throw new Error('设备目录页或游标无效')
  const items = nativeSelectionMode.value ? page.items.filter(item => !item.retired) : page.items
  if (append) {
    const existing = new Set(nativeDevices.value.map(row => String(row.device_id)))
    nativeDevices.value = [...nativeDevices.value, ...items.filter(row => !existing.has(String(row.device_id)))]
  } else nativeDevices.value = items
  nativeDeviceNext.value = page.next_cursor
}
async function loadMoreNativeDevices(): Promise<void> {
  const scope = nativeScope.value, after = nativeDeviceNext.value
  if (!nativeSelectionMode.value || !scope || !exactNativeScope(scope) || after === null
    || nativeSelectionLocked.value || nativeLoading.value) return
  const generation = nativeGeneration, request = nativeCatalogController = new AbortController()
  nativeLoading.value = true
  try {
    const page = await listIntegerCatalogDevices(scope.siteId, { limit: 500, afterId: after, signal: request.signal })
    if (generation !== nativeGeneration || nativeCatalogController !== request || request.signal.aborted || !exactNativeScope(scope)) return
    if (page.has_more && String(page.next_cursor) === String(after)) throw new Error('设备目录游标未前进')
    appendNativeDevices(page, scope, true)
  } catch (cause) {
    if (generation === nativeGeneration && nativeCatalogController === request && !request.signal.aborted && exactNativeScope(scope))
      nativeError.value = nativeErrorText(cause, '更多设备暂时不可读取。')
  } finally {
    if (nativeCatalogController === request) { nativeCatalogController = undefined; nativeLoading.value = false }
  }
}

async function loadNativeDevice(deviceId: string, restoring = false): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !exactNativeScope(scope) || !deviceId || (!restoring && nativeSelectionLocked.value)
    || nativeSelectionMode.value && !restoring && !nativeDevices.value.some(device => String(device.device_id) === deviceId)) return
  const generation = nativeGeneration
  const request = ++nativeDeviceRequest
  nativeDeviceController?.abort()
  const controller = nativeDeviceController = new AbortController()
  nativeLoading.value = true
  nativeError.value = ''
  clearPreview()
  nativeDevice.value = undefined
  nativeAddressId.value = ''
  if (!restoring) {
    nativeFacts.value = []; nativeHistoryState.value = 'idle'; nativeCompletionWitness.value = undefined
    nativeTaskId.value = ''; nativeSessionId.value = ''
  }
  try {
    const detail = await getIntegerCatalogDevice(scope.siteId, deviceId, { signal: controller.signal })
    if (generation !== nativeGeneration || request !== nativeDeviceRequest || controller.signal.aborted || !exactNativeScope(scope)) return
    if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
      || String(detail.device.device_id) !== deviceId) throw new Error('设备目录与当前局点不匹配')
    nativeDevice.value = detail
    nativeDeviceId.value = deviceId
    nativeAddressId.value = ''
    if (restoring && !nativeDevices.value.some(item => String(item.device_id) === deviceId)) nativeDevices.value = [...nativeDevices.value, detail.device]
  } catch (cause) {
    if (generation === nativeGeneration && request === nativeDeviceRequest && !controller.signal.aborted) {
      nativeError.value = nativeErrorText(cause, '设备信息暂时不可用，请稍后重试。')
    }
  } finally {
    if (nativeDeviceController === controller) nativeDeviceController = undefined
    if (!restoring && generation === nativeGeneration && request === nativeDeviceRequest) nativeLoading.value = false
  }
}

async function initializeNative(): Promise<void> {
  if (!nativeMode.value) { resetNative(); return }
  if (props.nativeOnly && !props.active) { resetNative(); return }
  const scope = currentNativeScope()
  if (!scope) {
    resetNative(siteContextState.value === 'switching' ? '正在切换局点，请稍候。' : '当前局点暂时无法进行快速检测。')
    return
  }
  const generation = ++nativeGeneration
  resetBatch()
  nativeController?.abort()
  const controller = nativeController = new AbortController()
  nativeStopController?.abort(); nativeStopController = undefined
  nativeDeviceController?.abort(); nativeCatalogController?.abort(); nativeCatalogController = undefined
  nativeHistoryController?.abort(); clearPreview()
  nativeDeviceRequest += 1
  nativeHistoryRequest += 1
  nativeScope.value = undefined
  nativeApprovedTarget.value = undefined; nativeRuntimeAdmission.value = false; nativeLocalSourceSetup.value = false; nativeStartReady.value = false
  nativeDevices.value = []; nativeDeviceNext.value = null
  nativeDevice.value = undefined
  nativeDeviceId.value = ''
  nativeAddressId.value = ''
  nativeFacts.value = []; nativeHistoryState.value = 'idle'; nativeCompletionWitness.value = undefined
  nativeTaskId.value = ''
  nativeSessionId.value = ''
  nativeHistoryRange.value = []
  nativeState.value = '未开始'
  nativeLoading.value = true
  nativeError.value = ''
  const current = () => generation === nativeGeneration && !controller.signal.aborted && exactNativeScope(scope)
  const applyStatus = (status: IntegerQuickPingStatus) => {
    if (String(status.site_id) !== scope.siteId || status.launch_id !== scope.launchId) throw new Error('Quick Ping 状态与当前局点不匹配')
    nativeState.value = nativeStatusLabel(status)
    nativeStartReady.value = status.status === 'ready'
    if (status.status === 'completed') nativeCompletionWitness.value = status.completion_witness
    if (status.task_id !== undefined) nativeTaskId.value = String(status.task_id)
    if (status.session_id !== undefined) nativeSessionId.value = String(status.session_id)
  }
  try {
    const [ready, page] = await Promise.all([
      getIntegerRuntimeReady(controller.signal), listIntegerCatalogDevices(scope.siteId, { limit: 500, signal: controller.signal }),
    ])
    if (!current()) return
    if (String(ready.site_id) !== scope.siteId || ready.launch_id !== scope.launchId || ready.status !== 'ready'
      || ready.model !== 'netconsole-v2-integer' || ready.schema_version !== 1) throw new Error('当前局点运行时不匹配')
    nativeScope.value = scope
    nativeRuntimeAdmission.value = ready.quick_ping_runtime_admission === true
    batchSupported.value = ready.quick_ping_batch_supported === true
    batchAdmission.value = ready.quick_ping_batch_admission === true
    nativeLocalSourceSetup.value = !nativeRuntimeAdmission.value && ready.quick_ping_local_source_setup === true
    appendNativeDevices(page, scope)
    if (batchSupported.value) {
      const batch = await getIntegerQuickPingBatchStatus(scope.siteId,scope.launchId,controller.signal)
      if (!current()) return
      assertBatch(batch,scope)
      batchResult.value=batch
      if (batchBusy.value) { scheduleBatchPoll(scope,generation); return }
    }
    if (nativeLocalSourceSetup.value) return // no collection admission until backend registers local provenance
    let status: IntegerQuickPingStatus | undefined
    if (nativeRuntimeAdmission.value) {
      // A normal enrolled runtime exposes status before any per-task grant.
      // A READY runtime has no admitted target: user selects actual Catalog IDs.
      status = await getIntegerQuickPingStatus(scope.siteId, scope.launchId, controller.signal)
      if (!current()) return
      applyStatus(status)
      if (status.status === 'ready') return
    }
    // Existing fixed-scope native tests/owners, or restoring this runtime's
    // actual admitted target. No fallback to old acquisition APIs.
    const admitted = await getIntegerQuickPingApprovedTarget(scope.siteId, scope.launchId, controller.signal)
    if (!current()) return
    assertNativeTarget(admitted, scope)
    nativeApprovedTarget.value = admitted
    const restoringDeviceRequest = nativeDeviceRequest + 1
    await loadNativeDevice(String(admitted.device_id), true)
    if (!current() || nativeDeviceRequest !== restoringDeviceRequest) return
    const admittedAddressId = String(admitted.address_id)
    if (nativeAddresses.value.some(item => String(item.address_id) === admittedAddressId)) {
      nativeAddressId.value = admittedAddressId
      if (!targetMatchesSelection(admitted, true)) {
        nativeDevice.value = undefined; nativeDeviceId.value = ''; nativeAddressId.value = ''
        throw new Error('当前原生目标与设备目录管理地址不匹配')
      }
    } else if (!nativeDevice.value || !nativeRuntimeAdmission.value || status?.status !== 'completed'
      || !integerQuickPingIdText(status.task_id) || !integerQuickPingIdText(status.session_id)) {
      throw new Error('当前设备不包含可用的管理地址')
    }
    if (!status) {
      status = await getIntegerQuickPingStatus(scope.siteId, scope.launchId, controller.signal)
      if (!current()) return
      applyStatus(status)
    }
    if (status.status === 'completed' && nativeTaskId.value && nativeSessionId.value) {
      if (!await readNativeHistory(nativeTaskId.value, nativeSessionId.value, controller.signal) && current()) nativeState.value = '已完成，结果待确认'
    }
  } catch (cause) {
    if (current()) {
      if (nativeState.value.startsWith('已完成')) nativeState.value = '已完成，结果待确认'
      else if (!['检测中', '停止未确认', '已取消', '失败', '采集超时'].includes(nativeState.value)) nativeState.value = '暂不可用'
      nativeError.value = nativeErrorText(cause, '快速检测暂时不可用，请稍后重试。')
    }
  } finally { if (nativeController === controller) nativeLoading.value = false }
}

function nativeReceiveRange(): { receivedFrom?: string; receivedBefore?: string } {
  const values = nativeHistoryRange.value ?? []
  if (Array.isArray(values) && !values.length) return {}
  const [start, end] = Array.isArray(values) ? values : []
  if (values.length !== 2 || !(start instanceof Date) || !(end instanceof Date)
    || !Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || start >= end) {
    throw new Error('请选择完整、有效的起止时间（结束不含）。')
  }
  return { receivedFrom: start.toISOString(), receivedBefore: end.toISOString() }
}
async function readNativeHistory(taskId: string, sessionId: string, parentSignal?: AbortSignal): Promise<boolean> {
  const scope = nativeScope.value, approved = nativeApprovedTarget.value
  if (!scope || !approved || !exactNativeScope(scope)) return false
  const generation = nativeGeneration
  const request = ++nativeHistoryRequest
  nativeHistoryController?.abort()
  const controller = parentSignal ? undefined : nativeHistoryController = new AbortController()
  const signal = parentSignal || controller!.signal
  nativeLoading.value = true; nativeFacts.value = []; nativeDeadlineRaw.value = []; nativeHistoryState.value = 'loading'; nativeError.value = ''
  try {
    const range = nativeReceiveRange()
    const history = await getIntegerQuickPingHistory(scope.siteId, scope.launchId, taskId, sessionId, {
      limit: approved.configuration.probe_count, ...range, signal,
    })
    if (generation !== nativeGeneration || request !== nativeHistoryRequest || signal.aborted || !exactNativeScope(scope)
      || JSON.stringify(range) !== JSON.stringify(nativeReceiveRange())) return false
    const observed = quickPingHistoryTarget(history.target)
    // The current-run Host read proves an exact approved target and an
    // ordered complete three-probe group before applying a receive-time filter.
    // Do not replace that identity with the current selector or infer missing
    // probes, pagination, packet loss, or an empty range from a failed read.
    if (history.model !== 'netconsole-v2-integer' || history.schema_version !== 1
      || String(history.site_id) !== scope.siteId || history.launch_id !== scope.launchId
      || String(history.task_id) !== taskId || String(history.session_id) !== sessionId
      || history.prior_launch_id !== undefined || !observed
      || observed.deviceId !== String(approved.device_id) || observed.addressId !== String(approved.address_id)
      || observed.role !== approved.role || observed.approvedAddress !== approved.address
      || approved.configuration.probe_count !== 3 || history.has_more !== false || history.next_cursor !== null) {
      throw new Error('Quick Ping 历史身份、范围或完整性未通过验证')
    }
    if (nativeState.value === '采集超时') {
      const receipts = quickPingDeadlineReceipts(history)
      if (!receipts || (!range.receivedFrom && (!receipts.length || receipts.some((receipt, index) => receipt.sequence !== index)))
        || receipts.some(receipt => {
          const utc = historyReceiptUtc(receipt.received_at)
          return !utc || (range.receivedFrom !== undefined && (utc < range.receivedFrom || utc >= range.receivedBefore!))
        })) throw new Error('Quick Ping 超时原始证据未通过验证')
      nativeDeadlineRaw.value = receipts
      nativeHistoryState.value = 'raw_verified'
      return true
    }
    if (history.reason !== undefined || history.raw_receipts !== undefined || !Array.isArray(history.facts)
      || history.facts.length > 3 || (!range.receivedFrom && history.facts.length !== 3)) {
      throw new Error('Quick Ping 历史探测事实不完整')
    }
    let previous = -1
    for (const fact of history.facts) {
      const utc = historyReceiptUtc(fact?.received_at)
      if (!fact || typeof fact.probe_sequence !== 'number' || !Number.isInteger(fact.probe_sequence)
        || fact.probe_sequence <= previous || fact.probe_sequence > 2 || !utc
        || (range.receivedFrom !== undefined && (utc < range.receivedFrom || utc >= range.receivedBefore!))
        || (fact.outcome === 'REPLY' ? typeof fact.rtt_ms !== 'number' || !Number.isFinite(fact.rtt_ms) || fact.rtt_ms < 0
          : fact.outcome !== 'NO_REPLY' || fact.rtt_ms !== null)) {
        throw new Error('Quick Ping 探测事实未通过完整性校验')
      }
      previous = fact.probe_sequence
    }
    nativeFacts.value = history.facts; nativeHistoryState.value = 'verified'
    // Readback can recover presentation, not create a completion witness.
    if (nativeState.value.startsWith('已完成') && nativeCompletionWitness.value === 'PERSISTED') nativeState.value = '已完成'
    return true
  } catch (cause) {
    if (generation === nativeGeneration && request === nativeHistoryRequest && !signal.aborted && exactNativeScope(scope)) {
      nativeFacts.value = []; nativeHistoryState.value = 'failed'
      nativeError.value = nativeErrorText(cause, '历史结果暂时不可用，请稍后重试。')
    }
    return false
  } finally {
    if (nativeHistoryController === controller) nativeHistoryController = undefined
    if (generation === nativeGeneration && request === nativeHistoryRequest) nativeLoading.value = false
  }
}

function hasProbeRaw(digest: unknown): digest is string {
  return typeof digest === 'string' && /^[a-f0-9]{64}$/.test(digest)
}

async function saveNativeRaw(fact: IntegerQuickPingFact | IntegerQuickPingRawReceipt, fromBatch = false): Promise<void> {
  const scope = nativeScope.value
  const batch = fromBatch ? batchHistory.value : undefined
  const taskId = batch ? integerQuickPingIdText(batch.item.task_id) : nativeTaskId.value
  const sessionId = batch ? integerQuickPingIdText(batch.item.session_id) : nativeSessionId.value
  const isReceipt = 'sequence' in fact
  const sequence = isReceipt ? fact.sequence : fact.probe_sequence
  const digest = isReceipt ? fact.receipt_sha256 : fact.raw_receipt_sha256
  if (!scope || (fromBatch && !batch) || !taskId || !sessionId || nativeRawSaving.value !== null
    || !/^[1-9][0-9]{0,18}$/.test(taskId) || BigInt(taskId) > 9223372036854775807n
    || !/^[1-9][0-9]{0,18}$/.test(sessionId) || BigInt(sessionId) > 9223372036854775807n
    || typeof sequence !== 'number' || !Number.isInteger(sequence) || sequence < 0 || sequence > 2
    || !hasProbeRaw(digest)) return
  const generation = nativeGeneration
  const current = () => generation === nativeGeneration && exactNativeScope(scope) && (batch
    ? batchHistory.value === batch && batchHistoryReadable(batch.item)
      && (isReceipt ? batch.rawReceipts.includes(fact) : batch.facts.includes(fact))
    : !nativeLoading.value && nativeTaskId.value === taskId && nativeSessionId.value === sessionId
      && (isReceipt ? nativeHistoryState.value === 'raw_verified' && nativeDeadlineRaw.value.includes(fact)
        : nativeHistoryState.value === 'verified' && nativeFacts.value.includes(fact)))
  if (!current()) return
  const request = { fact }
  const notice = batch ? batchRawNotice : nativeRawNotice
  nativeRawSaving.value = request
  notice.value = ''
  try {
    const result = await downloadBackendResource({
      apiPath: `/api/v2/integer/quick-ping/history/${taskId}/raw`,
      query: { site_id: scope.siteId, launch_id: scope.launchId, session_id: sessionId,
        probe_sequence: String(sequence), receipt_sha256: digest },
      suggestedName: `NetConsole-V2-Quick-Ping-${taskId}-probe-${sequence + 1}.raw`,
    })
    if (current()) notice.value = result.status === 'saved' ? '已校验并保存所选探测 Raw'
      : result.status === 'cancelled' ? '已取消保存探测 Raw'
        : result.status === 'started' ? '已开始保存探测 Raw' : result.error || '探测 Raw 保存未确认'
  } catch {
    if (current()) notice.value = '探测 Raw 保存未确认，可重新选择该记录重试'
  } finally {
    if (nativeRawSaving.value === request) nativeRawSaving.value = null
  }
}
async function readRuntimeAdmittedTarget(scope: { siteId: string; launchId: string }, signal: AbortSignal,
  expected?: IntegerQuickPingApprovedTarget): Promise<IntegerQuickPingApprovedTarget> {
  const target = await getIntegerQuickPingApprovedTarget(scope.siteId, scope.launchId, signal)
  assertNativeTarget(target, scope)
  if (expected && !sameNativeTarget(target, expected)) throw new Error('实际接纳设备地址与用户选定预检目标不匹配')
  return target
}
async function retryNativeHistory(): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !exactNativeScope(scope) || nativeLoading.value || !nativeCanReadHistory.value
    || !nativeTaskId.value || !nativeSessionId.value) return
  if (nativeRuntimeAdmission.value && !nativeApprovedTarget.value) {
    const generation = nativeGeneration, request = nativeHistoryController = new AbortController()
    nativeLoading.value = true; nativeHistoryState.value = 'loading'; nativeError.value = ''
    try {
      const admitted = await readRuntimeAdmittedTarget(scope, request.signal, nativeRuntimePreview.value)
      if (generation !== nativeGeneration || nativeHistoryController !== request || request.signal.aborted || !exactNativeScope(scope)) return
      nativeApprovedTarget.value = admitted
    } catch (cause) {
      if (generation === nativeGeneration && nativeHistoryController === request && !request.signal.aborted && exactNativeScope(scope)) {
        nativeHistoryState.value = 'failed'; nativeError.value = nativeErrorText(cause, '实际接纳目标暂不可读取。')
      }
      return
    } finally {
      if (nativeHistoryController === request) { nativeHistoryController = undefined; nativeLoading.value = false }
    }
  }
  if (nativeApprovedTarget.value && exactNativeScope(scope)) await readNativeHistory(nativeTaskId.value, nativeSessionId.value)
}

// Initial local provenance setup is separate from task admission.
async function setupNativeLocalSource(): Promise<void> {
  const scope = nativeScope.value, preview = nativeRuntimePreview.value
  if (!scope || !preview || !exactNativeScope(scope) || !nativeCanSetup.value) return
  const generation = nativeGeneration
  nativeController?.abort()
  const controller = nativeController = new AbortController()
  nativeLoading.value = true; nativeError.value = ''
  const current = () => generation === nativeGeneration && nativeController === controller
    && !controller.signal.aborted && exactNativeScope(scope) && nativeLocalSourceSetup.value
    && nativeRuntimePreview.value === preview && targetMatchesSelection(preview) && !props.nativeStartBlocked
  try {
    try {
      await ElMessageBox.confirm('为此全新局点登记本机采集来源？这只需执行一次，不会启动设备探测或覆盖已有采集历史。', '初始化本机采集身份', {
        confirmButtonText: '确认初始化', cancelButtonText: '取消', type: 'info',
      })
    } catch { return }
    if (!current()) return
    const result = await registerIntegerQuickPingLocalSource(scope.siteId, scope.launchId, {
      deviceId: String(preview.device_id), addressId: String(preview.address_id),
    }, controller.signal)
    if (!current()) return
    if (result.model !== 'netconsole-v2-integer' || result.schema_version !== 1
      || String(result.site_id) !== scope.siteId || result.launch_id !== scope.launchId || result.status !== 'registered') {
      throw new Error('本机采集身份登记结果与当前局点不匹配')
    }
    // A successful write acknowledgement is not runtime authority. Refresh
    // ready from the actual backend and only enable Start if flag is present.
    await initializeNative()
  } catch (cause) {
    if (current()) nativeError.value = nativeErrorText(cause, '本机采集身份尚未确认登记，当前不能启动采集，请重新打开页面核对。')
  } finally {
    if (nativeController === controller) nativeLoading.value = false
  }
}

// Preparing another user-selected detection is a read-only lifecycle check.
// It does not retry or re-submit the old operation, and never clears storage.
async function prepareNextNative(): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !exactNativeScope(scope) || !nativeCanPrepareNext.value) return
  const generation = nativeGeneration, oldTask = nativeTaskId.value, oldSession = nativeSessionId.value
  nativeController?.abort()
  // A terminal stop response may still be reading History. Retire that old
  // observation so it cannot repaint the subsequent user selection.
  nativeStopController?.abort(); nativeStopController = undefined
  nativeHistoryController?.abort(); nativeHistoryRequest += 1
  const controller = nativeController = new AbortController()
  nativeLoading.value = true; nativeError.value = ''
  const current = () => generation === nativeGeneration && nativeController === controller
    && !controller.signal.aborted && exactNativeScope(scope)
  try {
    const status = await getIntegerQuickPingStatus(scope.siteId, scope.launchId, controller.signal)
    if (!current()) return
    if (String(status.site_id) !== scope.siteId || status.launch_id !== scope.launchId
      || status.model !== 'netconsole-v2-integer' || status.schema_version !== 1
      || status.drain_unconfirmed === true || !['completed', 'cancelled', 'failed'].includes(status.status)
      || (oldTask && String(status.task_id) !== oldTask) || (oldSession && String(status.session_id) !== oldSession)) {
      throw new Error('当前快速检测仍未确认排空或任务已经变化。')
    }
    // Only the local display is reset. Earlier Task/History/Raw stay durable.
    nativeApprovedTarget.value = undefined
    clearPreview()
    nativeFacts.value = []; nativeHistoryState.value = 'idle'; nativeCompletionWitness.value = undefined
    nativeTaskId.value = ''; nativeSessionId.value = ''
    nativeState.value = '未开始'
    nativeHistoryRange.value = []
    nativeStartReady.value = true
    // Recheck the retained catalog selection in the new admission cycle.
    await previewNativeTarget()
  } catch (cause) {
    if (current()) nativeError.value = nativeErrorText(cause, '尚未确认上一项检测排空，请重新核对后再开始下一项。')
  } finally {
    if (nativeController === controller) nativeLoading.value = false
  }
}

const batchKey = (deviceId:unknown,addressId:unknown) => `${String(deviceId)}:${String(addressId)}`
function assertBatch(result:IntegerQuickPingBatch,scope:{siteId:string;launchId:string}):void {
  if (result.model!=='netconsole-v2-integer' || result.schema_version!==1 || String(result.site_id)!==scope.siteId
      || result.launch_id!==scope.launchId || !Number.isSafeInteger(result.batch_sequence) || result.batch_sequence<0
      || !['ready','running','completed','partial','cancelled','drain_unconfirmed','failed'].includes(result.status)
      || typeof result.drain_unconfirmed!=='boolean' || !Array.isArray(result.items) || result.items.length>64
      || new Set(result.items.map(r=>batchKey(r.device_id,r.address_id))).size!==result.items.length
      || result.items.some(r=>!integerQuickPingIdText(r.device_id)||!integerQuickPingIdText(r.address_id)
        || !['NOT_STARTED','QUEUED','PREPARING','ADMITTING','RUNNING','COMPLETED','CANCELLED','FAILED','FAILED_UNCONFIRMED','DRAIN_UNCONFIRMED'].includes(r.state)
        || r.state==='NOT_STARTED' && (r.task_id!==null||r.session_id!==null)
        || r.state==='FAILED' && (!integerQuickPingIdText(r.task_id)||!integerQuickPingIdText(r.session_id)||r.persisted_state!=='FAILED'||r.facts!==null)
        || r.raw_receipt_sha256!==undefined && r.raw_receipt_sha256!==null
          && (typeof r.raw_receipt_sha256!=='string' || !/^[0-9a-f]{64}$/i.test(r.raw_receipt_sha256))
        || r.state==='COMPLETED' && (!integerQuickPingIdText(r.task_id)||!integerQuickPingIdText(r.session_id)||r.persisted_state!=='COMPLETED'||r.facts!==3
          || !r.address || !['PRIMARY','BACKUP'].includes(r.role||'')))) throw new Error('批量检测结果范围或证据无效')
}
function addNativeBatchTarget():void {
  const target=nativeRuntimePreview.value
  if(!batchAdmission.value||batchBusy.value||!target||!targetMatchesSelection(target)||batchSelections.value.length>=64) return
  const key=batchKey(target.device_id,target.address_id)
  if(batchSelections.value.some(r=>batchKey(r.target.device_id,r.target.address_id)===key)) return
  batchSelections.value=[...batchSelections.value,{target,name:nativeDevice.value!.device.name}]
}
function batchName(item:IntegerQuickPingBatchItem):string {
  return batchSelections.value.find(r=>batchKey(r.target.device_id,r.target.address_id)===batchKey(item.device_id,item.address_id))?.name
    || nativeDevices.value.find(d=>String(d.device_id)===String(item.device_id))?.name || '已选设备'
}
function batchAddress(item:IntegerQuickPingBatchItem):string {
  const selected=batchSelections.value.find(r=>batchKey(r.target.device_id,r.target.address_id)===batchKey(item.device_id,item.address_id))
  return item.address || selected?.target.address || '尚未核对'
}
function batchStateLabel({state,admission,reason,persisted_state}:IntegerQuickPingBatchItem):string {
  if(state==='NOT_STARTED'&&reason==='WAITING_FOR_SHARED_SLOT') return '等待共享采集资源（尚未接纳）'
  if((state==='CANCELLED'&&!['PREPARATION_ABANDONED','CANCELLED'].includes(persisted_state||''))
    ||(state==='FAILED_UNCONFIRMED'&&reason==='CANCELLATION_TASK_READBACK_UNCONFIRMED')) return '已停止，取消结果未确认'
  if(state==='NOT_STARTED'&&admission==='RESOURCE_STOP') return '未启动：存储资源不足或未确认'
  if(state==='NOT_STARTED'&&admission==='RESOURCE_HOLD') return '未启动：资源暂不可用'
  if(state==='FAILED'&&reason==='QUICK_PING_NATIVE_DEADLINE') return '采集超时'
  const labels:Record<string,string>={NOT_STARTED:'未启动',QUEUED:'等待调度',PREPARING:'准备检测',ADMITTING:'建立任务',RUNNING:'检测中',COMPLETED:'已完成',CANCELLED:'已取消',FAILED:'失败',FAILED_UNCONFIRMED:'失败，待核对',DRAIN_UNCONFIRMED:'停止未确认'}
  return labels[state]||'状态待确认'
}
function scheduleBatchPoll(scope:{siteId:string;launchId:string},generation:number):void {
  if(batchPollTimer) clearTimeout(batchPollTimer)
  const pollGeneration=batchPollGeneration
  batchPollTimer=setTimeout(async()=>{
    batchPollTimer=undefined
    if(pollGeneration!==batchPollGeneration||batchStopPending.value||generation!==nativeGeneration||!exactNativeScope(scope)) return
    batchPollController?.abort()
    const controller=batchPollController=new AbortController()
    try {
      const status=await getIntegerQuickPingBatchStatus(scope.siteId,scope.launchId,controller.signal)
      if(pollGeneration!==batchPollGeneration||batchStopPending.value||generation!==nativeGeneration
        ||batchPollController!==controller||controller.signal.aborted||!exactNativeScope(scope)) return
      assertBatch(status,scope)
      if(status.batch_sequence>=batchMinimumSequence.value) {
        batchResult.value=status;batchUnknown.value=false
        if(!['running','drain_unconfirmed'].includes(status.status)&&!batchAdmission.value) {
          const ready=await getIntegerRuntimeReady(controller.signal)
          if(pollGeneration===batchPollGeneration&&!batchStopPending.value&&generation===nativeGeneration
            &&batchPollController===controller&&!controller.signal.aborted&&exactNativeScope(scope)
            &&String(ready.site_id)===scope.siteId&&ready.launch_id===scope.launchId) {
            batchAdmission.value=ready.quick_ping_batch_admission===true
            nativeRuntimeAdmission.value=ready.quick_ping_runtime_admission===true
            nativeStartReady.value=nativeRuntimeAdmission.value
          }
        }
      }
    } catch {
      if(pollGeneration===batchPollGeneration&&!batchStopPending.value&&generation===nativeGeneration&&exactNativeScope(scope)) nativeError.value='批量检测状态暂未确认，请勿重复启动。'
    } finally {
      if(batchPollController===controller) batchPollController=undefined
      if(pollGeneration===batchPollGeneration&&!batchStopPending.value&&generation===nativeGeneration&&exactNativeScope(scope)&&batchBusy.value) scheduleBatchPoll(scope,generation)
    }
  },300)
}
async function startNativeBatch():Promise<void> {
  const scope=nativeScope.value
  if(!scope||!exactNativeScope(scope)||!batchCanStart.value) return
  const generation=nativeGeneration
  batchController?.abort()
  const controller=batchController=new AbortController()
  resetBatchHistory()
  nativeError.value='';batchUnknown.value=false
  batchMinimumSequence.value=(batchResult.value?.batch_sequence||0)+1
  batchRequestToken.value=Array.from(crypto.getRandomValues(new Uint8Array(16)), value=>value.toString(16).padStart(2,'0')).join('')
  batchSubmitting.value=true
  scheduleBatchPoll(scope,generation)
  const current=()=>generation===nativeGeneration&&batchController===controller&&!controller.signal.aborted&&exactNativeScope(scope)
  try {
    const result=await startIntegerQuickPingBatch(scope.siteId,scope.launchId,batchSelections.value.map(r=>({
      deviceId:String(r.target.device_id),addressId:String(r.target.address_id),
    })),controller.signal,batchRequestToken.value)
    if(!current()) return
    assertBatch(result,scope)
    if(result.batch_sequence<batchMinimumSequence.value) throw new Error('批量响应不是当前检测')
    batchResult.value=result
    if(result.status==='cancelled') nativeError.value=''
  } catch {
    if(current()) {
      batchUnknown.value=true
      nativeError.value='批量操作结果待核对，请刷新状态，勿重复启动。'
      try {
        const status=await getIntegerQuickPingBatchStatus(scope.siteId,scope.launchId,controller.signal)
        if(current()) { assertBatch(status,scope); if(status.batch_sequence>=batchMinimumSequence.value) { batchResult.value=status;batchUnknown.value=false } }
      }catch { /* retain unknown presentation, never assume cancellation */ }
    }
  } finally {
    if(current()) {
      batchSubmitting.value=false
      if(batchBusy.value) scheduleBatchPoll(scope,generation)
    }
  }
}
async function stopNativeBatch():Promise<void> {
  const scope=nativeScope.value,generation=nativeGeneration
  if(!scope||!exactNativeScope(scope)||!batchCanStop.value) return
  const requestToken=(batchSubmitting.value || batchUnknown.value) ? batchRequestToken.value : undefined
  const expected=requestToken ? {requestToken} : {batchSequence:batchResult.value!.batch_sequence}
  batchStopPending.value=true
  invalidateBatchPoll()
  try {
    const status=await stopIntegerQuickPingBatch(scope.siteId,scope.launchId,undefined,expected)
    if(generation!==nativeGeneration||!exactNativeScope(scope)) return
    assertBatch(status,scope)
    if(status.batch_sequence>=batchMinimumSequence.value) batchResult.value=status
    if(batchBusy.value) {
      nativeError.value='已请求停止批量检测，等待实际排空。'
      scheduleBatchPoll(scope,generation)
    }
  }catch {
    if(generation===nativeGeneration&&exactNativeScope(scope)) nativeError.value='批量停止尚未确认，请继续核对实际状态。'
  }finally {
    if(generation===nativeGeneration&&exactNativeScope(scope)) {
      batchStopPending.value=false
      if(batchBusy.value) scheduleBatchPoll(scope,generation)
    }
  }
}
function batchHistoryTerminal(item:IntegerQuickPingBatchItem):boolean {
  return (item.state==='COMPLETED' && item.persisted_state==='COMPLETED' && item.facts===3)
    || (item.state==='FAILED' && item.persisted_state==='FAILED' && item.reason==='QUICK_PING_NATIVE_DEADLINE' && item.facts===null)
}
function batchHistoryReadable(item:IntegerQuickPingBatchItem):boolean {
  return batchHistoryTerminal(item)
    &&!!integerQuickPingIdText(item.task_id)&&!!integerQuickPingIdText(item.session_id)
    &&(batchResult.value?.items||[]).some(row=>batchHistoryTerminal(row)&&row.state===item.state
      &&batchKey(row.device_id,row.address_id)===batchKey(item.device_id,item.address_id)
      &&String(row.task_id)===String(item.task_id)&&String(row.session_id)===String(item.session_id))
}
watch(()=>batchResult.value?.batch_sequence,(sequence,previous)=>{
  if(sequence!==previous)resetBatchHistory()
},{flush:'sync'})
function batchHistoryKey(item:IntegerQuickPingBatchItem):string {
  return JSON.stringify([batchResult.value?.batch_sequence,item.device_id,item.address_id,item.task_id,item.session_id])
}
async function readNativeBatchHistory(item:IntegerQuickPingBatchItem):Promise<void> {
  const scope=nativeScope.value,generation=nativeGeneration
  if(!scope||!exactNativeScope(scope)||batchHistoryLoading.value||!batchHistoryReadable(item)) return
  batchHistoryController?.abort()
  const request=batchHistoryController=new AbortController()
  const sequence=batchResult.value?.batch_sequence
  const key=batchHistoryKey(item)
  const current=()=>generation===nativeGeneration&&batchHistoryController===request&&!request.signal.aborted
    &&exactNativeScope(scope)&&sequence===batchResult.value?.batch_sequence&&batchHistoryReadable(item)
  batchHistoryLoading.value=true;batchHistory.value=undefined;batchHistoryFailure.value=''
  batchRawNotice.value = ''
  try {
    const history=await getIntegerQuickPingBatchHistory(scope.siteId,scope.launchId,String(item.task_id),String(item.session_id),request.signal)
    if(!current()) return
    const target=quickPingHistoryTarget(history.target)
    if(history.model!=='netconsole-v2-integer'||history.schema_version!==1||String(history.site_id)!==scope.siteId
       ||history.launch_id!==scope.launchId||String(history.task_id)!==String(item.task_id)||String(history.session_id)!==String(item.session_id)
       ||!target||target.deviceId!==String(item.device_id)||target.addressId!==String(item.address_id)
       ||target.role!==item.role||target.approvedAddress!==item.address||!target.approvedAddress
       ||history.prior_launch_id!==undefined||history.has_more!==false||history.next_cursor!==null) throw new Error('检测历史范围未确认')
    const receipts=item.state==='FAILED'?quickPingDeadlineReceipts(history):[]
    if(item.state==='FAILED') {
      if(!receipts?.length||receipts.some((receipt,index)=>receipt.sequence!==index||!historyReceiptUtc(receipt.received_at)))
        throw new Error('超时原始证据未确认')
    } else if(history.reason!==undefined||history.raw_receipts!==undefined||!Array.isArray(history.facts)||history.facts.length!==3
       ||history.facts.some((fact,index)=>fact.probe_sequence!==index||!historyReceiptUtc(fact.received_at)
         ||(fact.outcome==='REPLY'?typeof fact.rtt_ms!=='number'||!Number.isFinite(fact.rtt_ms)||fact.rtt_ms<0:fact.outcome!=='NO_REPLY'||fact.rtt_ms!==null))) throw new Error('检测事实未确认')
    batchHistory.value={item,facts:history.facts,rawReceipts:receipts??[],role:target.role,address:target.approvedAddress}
  }catch {
    if(current()) batchHistoryFailure.value=key
  }finally {
    if(batchHistoryController===request) { batchHistoryController=undefined;batchHistoryLoading.value=false }
  }
}

async function startNative(): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !exactNativeScope(scope) || !nativeCanStart.value || nativeLoading.value) {
    nativeError.value = '请选择可用的设备和管理地址。'
    return
  }
  const generation = nativeGeneration, stopRevision = nativeStopRevision
  const preview = nativeRuntimeAdmission.value ? nativeRuntimePreview.value : undefined
  if (nativeRuntimeAdmission.value && (!preview || !targetMatchesSelection(preview))) return
  nativeController?.abort()
  nativeHistoryController?.abort()
  nativeLoading.value = true
  nativeError.value = ''
  nativeState.value = '检测中'; nativeStartReady.value = false
  nativeFacts.value = []; nativeHistoryState.value = 'idle'; nativeCompletionWitness.value = undefined
  nativeTaskId.value = ''
  nativeSessionId.value = ''
  const controller = nativeController = new AbortController()
  // A stop request owns the newer lifecycle observation. Its result must not
  // be overwritten by the older start request (including transport failures).
  const current = () => generation === nativeGeneration && nativeController === controller
    && stopRevision === nativeStopRevision && !controller.signal.aborted && exactNativeScope(scope)
  try {
    // The runtime command carries only selected Catalog identities. The
    // trusted backend allocates the native task/session; preview is read-only.
    const started = preview
      ? await startIntegerQuickPing(scope.siteId, scope.launchId, controller.signal, { deviceId: String(preview.device_id), addressId: String(preview.address_id) })
      : await startIntegerQuickPing(scope.siteId, scope.launchId, controller.signal)
    if (!current()) return
    if (String(started.site_id) !== scope.siteId || started.launch_id !== scope.launchId) {
      throw new Error('Quick Ping 结果与当前局点不匹配')
    }
    if (started.task_id !== undefined) nativeTaskId.value = String(started.task_id)
    if (started.session_id !== undefined) nativeSessionId.value = String(started.session_id)
    if (started.status === 'cancelled') {
      nativeState.value = '已取消'
      nativeError.value = '检测已取消，已保留已经确认的原始证据。'
      return
    }
    if (started.status === 'failed') {
      nativeState.value = nativeStatusLabel(started)
      nativeError.value = started.reason === 'QUICK_PING_NATIVE_DEADLINE' ? '已保留原始证据。' : '检测已结束但未成功完成，结果未确认。'
      return
    }
    if (started.status !== 'completed') throw new Error('Quick Ping 未完成')
    nativeState.value = '已完成，结果待确认'
    nativeCompletionWitness.value = started.completion_witness
    if (!started.task_id || !started.session_id) {
      nativeError.value = '已完成的 Quick Ping 未取得任务或历史证据。'
      return
    }
    const taskId = String(started.task_id), sessionId = String(started.session_id)
    nativeTaskId.value = taskId
    nativeSessionId.value = sessionId
    if (preview) {
      const admitted = await readRuntimeAdmittedTarget(scope, controller.signal, preview)
      if (!current()) return
      nativeApprovedTarget.value = admitted
    }
    if (!await readNativeHistory(taskId, sessionId, controller.signal)) return
    if (current()) nativeState.value = nativeStatusLabel(started)
  } catch (cause) {
    if (current()) {
      // A lost start response may still represent an admitted/running task.
      // Keep the approved native stop action available; never re-submit it.
      const status = apiErrorDetail(cause).status
      if (nativeState.value.startsWith('已完成')) {
        nativeState.value = '已完成，结果待确认'; nativeHistoryState.value = 'failed'
        nativeError.value = nativeErrorText(cause, '已完成任务的实际接纳目标暂不可读取。')
      } else {
        nativeState.value = status === 401 || status === 403 ? '暂不可用' : '停止未确认'
        nativeError.value = nativeErrorText(cause, '快速检测结果未确认，请通过停止检测核对任务状态。')
      }
    }
  } finally { if (nativeController === controller) nativeLoading.value = false }
}

async function stopNative(): Promise<void> {
  const scope = nativeScope.value
  if (!scope || !exactNativeScope(scope) || !nativeCanStop.value || nativeStopController) return
  const generation = nativeGeneration
  ++nativeStopRevision
  // A readback from an earlier start is stale as soon as stop obtains the
  // newer lifecycle observation. Keep the original start POST itself alive.
  nativeHistoryRequest += 1; nativeHistoryController?.abort()
  nativeState.value = '正在停止'
  nativeError.value = ''
  const controller = nativeStopController = new AbortController()
  const current = () => generation === nativeGeneration && nativeStopController === controller
    && !controller.signal.aborted && exactNativeScope(scope)
  try {
    const stopped = await stopIntegerQuickPing(scope.siteId, scope.launchId, controller.signal)
    if (!current()) return
    if (String(stopped.site_id) !== scope.siteId || stopped.launch_id !== scope.launchId) {
      throw new Error('Quick Ping 停止结果与当前局点不匹配')
    }
    if (stopped.task_id !== undefined) nativeTaskId.value = String(stopped.task_id)
    if (stopped.session_id !== undefined) nativeSessionId.value = String(stopped.session_id)
    if (stopped.status === 'cancelled') {
      nativeState.value = '已取消'
      nativeError.value = '检测已取消，已保留已经确认的原始证据。'
    } else if (stopped.status === 'completed') {
      nativeState.value = '已完成，结果待确认'
      nativeCompletionWitness.value = stopped.completion_witness
      if (stopped.task_id !== undefined) nativeTaskId.value = String(stopped.task_id)
      if (stopped.session_id !== undefined) nativeSessionId.value = String(stopped.session_id)
      if (!nativeTaskId.value || !nativeSessionId.value) {
        nativeError.value = '已完成的 Quick Ping 未取得任务或历史证据。'
        return
      }
      if (nativeRuntimeAdmission.value && !nativeApprovedTarget.value) {
        const admitted = await readRuntimeAdmittedTarget(scope, controller.signal, nativeRuntimePreview.value)
        if (!current()) return
        nativeApprovedTarget.value = admitted
      }
      if (await readNativeHistory(nativeTaskId.value, nativeSessionId.value, controller.signal) && current()) {
        nativeState.value = nativeStatusLabel(stopped)
      }
    } else if (stopped.status === 'failed') {
      nativeState.value = nativeStatusLabel(stopped)
      nativeError.value = stopped.reason === 'QUICK_PING_NATIVE_DEADLINE' ? '已保留原始证据。' : '检测已结束但未成功完成，结果未确认。'
    } else {
      nativeState.value = '停止未确认'
      nativeError.value = '停止尚未确认完成，请重试停止检测或使用统一排空。'
    }
  } catch (cause) {
    if (current()) {
      if (nativeState.value.startsWith('已完成')) { nativeHistoryState.value = 'failed'; nativeError.value = nativeErrorText(cause, '已完成任务的实际接纳目标暂不可读取。') }
      else { nativeState.value = '停止未确认'; nativeError.value = nativeErrorText(cause, '停止尚未确认完成，请重试停止检测或使用统一排空。') }
    }
  } finally {
    if (nativeStopController === controller) nativeStopController = undefined
  }
}

onMounted(() => {
  removeNativeRuntimeListener = onPlatformRuntimeStatusChanged((status) => {
    nativeRuntimeRevision.value += 1
    nativeRuntimeAvailable.value = !status || status.state === 'ready'
    if (props.nativeOnly && !nativeRuntimeAvailable.value) { resetNative('当前快速检测运行时暂不可用。'); return }
    void initializeNative()
  })
  void initializeNative()
})
watch([() => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision, siteContextState], () => {
  if (nativeMode.value) void initializeNative()
})
function selectNativeAddress(addressId: unknown): void {
  if (typeof addressId === 'string' && !nativeSelectionLocked.value && !nativeLoading.value
    && nativeAddresses.value.some(address => String(address.address_id) === String(addressId))) nativeAddressId.value = String(addressId)
}
watch(nativeAddressId, () => { if (nativeSelectionMode.value && !nativeSelectionLocked.value) void previewNativeTarget() }, { flush: 'sync' })
watch(nativeHistoryRange, () => {
  if (nativeTaskId.value && nativeSessionId.value && nativeScope.value && nativeCanReadHistory.value) {
    if (nativeApprovedTarget.value) void readNativeHistory(nativeTaskId.value, nativeSessionId.value)
    else void retryNativeHistory()
  }
})
const runs = ref<GroundQuickPingRun[]>([])
const selected = ref<GroundQuickPingRun | null>(null)
const selectedKeys = ref<string[]>([])
const trainFilter = ref('')
const roleFilter = ref('')
const addressFilter = ref('')
const targetQuery = ref('')
const activeIps = ref<Record<string, string>>({})
const historyQuery = ref('')
const historyState = ref('')
const historyRange = ref<Date[]>([])
const historyPage = ref(1)
const historyTotal = ref(0)
const historyPageSize = 50
const sampleTarget = ref('')
const ALL_SAMPLE_TARGET = '__all__'
const MAX_COMPARE_TARGETS = 32
const MAX_EMPTY_HISTORY_SCAN_PAGES = 32
const sampleRange = ref<number | 'all' | 'custom'>(5)
const customSampleRange = ref<Date[]>([])
const sampleRows = ref<Array<Record<string, unknown>>>([])
const sampleSecondLossBuckets = ref<Array<Record<string, unknown>>>([])
const sampleCursor = ref('')
const sampleLoading = ref(false)
const sampleError = ref('')
const sampleBudgetExhausted = ref(false)
const samplePage = ref(1)
let sampleBounds: { start_time?: string; end_time?: string } = {}
const durationMode = ref<number | 'custom' | 'unlimited'>('unlimited')
const customDuration = ref(60)
const loading = ref(false)
const error = ref('')
const config = reactive({ interval_ms: 200, timeout_ms: 1000, packet_size: 64, max_in_flight: 32 })
const isRunning = (run: GroundQuickPingRun | null) => !!run && ['RUNNING', 'STOPPING'].includes(run.state)
const canStop = (run: GroundQuickPingRun | null) => !!run && run.state === 'RUNNING'
const quickPingStateFallbacks: Record<string, string> = {
  RUNNING: '运行中', STOPPING: '正在停止', COMPLETED: '已完成', FAILED: '失败',
  CANCELLED: '已取消', TIME_LIMIT: '已达到时限', INTERRUPTED: '已中断',
}
const quickPingStateLabel = (state: string) => {
  const key = String(state || '').trim()
  return t(`ground.quick.state_${key}`, quickPingStateFallbacks[key] || key || '未知状态')
}
const quickPingStateType = (state: string): 'success' | 'warning' | 'danger' | 'info' => {
  if (state === 'RUNNING' || state === 'COMPLETED') return 'success'
  if (state === 'STOPPING' || state === 'TIME_LIMIT') return 'warning'
  if (state === 'FAILED' || state === 'CANCELLED' || state === 'INTERRUPTED') return 'danger'
  return 'info'
}
const targetKey = (target: GroundQuickPingTarget) => `${target.mr_id}:${target.address_role}:${target.target_ip}`
const targets = computed(() => props.trains.flatMap((train) => train.endpoints.flatMap((endpoint) => {
  const base = { train_id: train.train_id, train_no: train.train_no, mr_id: endpoint.mr_id, mr_name: endpoint.mr_name, mr_role: endpoint.endpoint }
  const result: GroundQuickPingTarget[] = []
  if (endpoint.mr_id && endpoint.management_ip) result.push({ ...base, target_ip: endpoint.management_ip, address_role: 'PRIMARY' })
  if (endpoint.mr_id && endpoint.backup_management_ip) result.push({ ...base, target_ip: endpoint.backup_management_ip, address_role: 'BACKUP' })
  return result
})))
const filteredTargets = computed(() => targets.value.filter((target) =>
  (!trainFilter.value || target.train_id === trainFilter.value)
  && (!roleFilter.value || target.mr_role === roleFilter.value)
  && (!addressFilter.value || target.address_role === addressFilter.value)
  && (!targetQuery.value.trim() || `${target.mr_name} ${target.mr_id} ${target.target_ip}`.toLowerCase().includes(targetQuery.value.trim().toLowerCase()))))
const targetGroups = computed(() => {
  const groups = new Map<string, GroundQuickPingTarget[]>()
  for (const target of filteredTargets.value) {
    const label = `${target.train_no || target.train_id} / ${target.mr_role}`
    groups.set(label, [...(groups.get(label) || []), target])
  }
  return [...groups].map(([label, rows]) => ({ label, rows }))
})
const selectedTargets = computed(() => [...new Map(targets.value
  .filter((target) => selectedKeys.value.includes(targetKey(target)))
  .map((target) => [target.target_ip.trim(), target])).values()])
const occupiedBy = (target: GroundQuickPingTarget) => activeIps.value[target.target_ip.trim()] || ''
const targetDisabled = (target: GroundQuickPingTarget) => !!occupiedBy(target) || selectedTargets.value.some((selected) => selected.target_ip === target.target_ip && targetKey(selected) !== targetKey(target))
function removeTarget(target: GroundQuickPingTarget): void {
  selectedKeys.value = selectedKeys.value.filter((key) => !targets.value.some((item) => targetKey(item) === key && item.target_ip === target.target_ip))
}
const targetState = (ip: string) => selected.value?.target_runtime?.[ip]?.state || selected.value?.state || ''
const targetActive = (ip: string) => ['QUEUED', 'STARTING', 'RUNNING', 'STOPPING'].includes(targetState(ip))
const rtt = (value?: number | null) => value == null ? '—' : `${value.toFixed(2)} ms`
const runDuration = (run: GroundQuickPingRun) => {
  const start = Date.parse(run.started_at), end = Date.parse(run.ended_at || new Date().toISOString())
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return '—'
  const seconds = Math.floor((end - start) / 1000)
  return `${String(Math.floor(seconds / 3600)).padStart(2, '0')}:${String(Math.floor(seconds / 60) % 60).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`
}
const lossEventGroups = computed(() => {
  const groups = new Map<string, Array<Record<string, unknown>>>()
  for (const event of selected.value?.loss_events || []) {
    const targetIp = String(event.target_ip || '').trim() || 'UNKNOWN'
    groups.set(targetIp, [...(groups.get(targetIp) || []), event])
  }
  return [...groups].map(([targetIp, events]) => {
    const target = selected.value?.targets.find((item) => item.target_ip === targetIp)
    return {
      targetIp,
      label: targetIp === 'UNKNOWN' ? '未标注目标' : (target?.mr_role || '目标') + ' · ' + targetIp,
      events,
    }
  })
})
function mergeSecondLossBuckets(pages: Array<Record<string, unknown>>): Array<Record<string, unknown>> {
  const unique = new Map<string, Record<string, unknown>>()
  for (const bucket of pages) {
    const target = String(bucket.target_ip || '')
    const start = String(bucket.start || '')
    if (!start) continue
    unique.set(`${target}|${start}`, bucket)
  }
  return [...unique.values()].sort((left, right) => {
    const targetOrder = String(left.target_ip || '').localeCompare(String(right.target_ip || ''))
    return targetOrder || Date.parse(String(left.start || '')) - Date.parse(String(right.start || ''))
  })
}
let sampleGeneration = 0
let sampleController: AbortController | undefined
let appliedMrId = ''
let generation = 0
let pollGeneration = 0
let disposed = false
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined

async function refresh(showError = false): Promise<void> {
  if (nativeMode.value) return
  const current = ++generation
  controller?.abort()
  const request = new AbortController()
  controller = request
  const selectedId = selected.value?.run_id
  try {
    const [page, detail] = await Promise.all([
      listGroundQuickPing(historyPageSize, { signal: request.signal }, {
        offset: (historyPage.value - 1) * historyPageSize, query: historyQuery.value.trim(), state: historyState.value,
        start_time: historyRange.value?.[0]?.toISOString(), end_time: historyRange.value?.[1]?.toISOString(),
      }),
      selectedId ? getGroundQuickPing(selectedId, { signal: request.signal }) : Promise.resolve(null),
    ])
    if (current !== generation) return
    activeIps.value = page.active_ips ?? {}
    runs.value = page.items
    historyTotal.value = page.total
    selected.value = detail ?? page.items.find(isRunning) ?? page.items[0] ?? null
    error.value = ''
    if (props.active && selectedId === selected.value?.run_id && isRunning(selected.value) && samplePage.value === 1 && !sampleLoading.value && sampleRange.value !== 'all' && sampleRange.value !== 'custom') void loadSamples()
  } catch (reason) {
    if (current === generation && !request.signal.aborted) {
      error.value = reason instanceof Error ? reason.message : String(reason)
      if (showError) ElMessage.error(error.value)
    }
  }
}
async function searchHistory(): Promise<void> { historyPage.value = 1; await refresh(true) }

async function loadSamples(next = false): Promise<void> {
  if (nativeMode.value) return
  const run = selected.value
  if (!run || !sampleTarget.value || (next && (!sampleCursor.value || sampleTarget.value === ALL_SAMPLE_TARGET))) return
  const current = ++sampleGeneration
  sampleController?.abort()
  const request = new AbortController()
  sampleController = request
  if (!next) {
    samplePage.value = 1
    sampleCursor.value = ''
    sampleRows.value = []
    sampleSecondLossBuckets.value = []
    const end = new Date(run.ended_at || Date.now())
    sampleBounds = sampleRange.value === 'custom'
      ? { start_time: customSampleRange.value?.[0]?.toISOString(), end_time: customSampleRange.value?.[1]?.toISOString() }
      : sampleRange.value === 'all' ? {} : { start_time: new Date(end.getTime() - sampleRange.value * 60000).toISOString(), end_time: end.toISOString() }
    if (sampleRange.value === 'custom' && (!sampleBounds.start_time || !sampleBounds.end_time)) {
      sampleError.value = t('ground.quick.select_range', '请选择完整的曲线时间范围')
      sampleLoading.value = false
      return
    }
  }
  sampleLoading.value = true
  try {
    const targetIp = sampleTarget.value
    const bounds = sampleBounds
    const compareTargets = targetIp === ALL_SAMPLE_TARGET ? run.targets.slice(0, MAX_COMPARE_TARGETS) : []
    const fetchSamples = (cursor: string) => getGroundQuickPingSamples(run.run_id, {
      target_ip: targetIp, ...bounds, limit: 1000, cursor,
    }, { signal: request.signal })
    let result = compareTargets.length
      ? await Promise.all(compareTargets.map((target) => getGroundQuickPingSamples(run.run_id, {
        target_ip: target.target_ip, ...bounds, limit: Math.max(1, Math.floor(1000 / compareTargets.length)), cursor: '',
      }, { signal: request.signal })))
      : await fetchSamples(next ? sampleCursor.value : '')
    if (!Array.isArray(result) && targetIp !== ALL_SAMPLE_TARGET && !isRunning(run) && bounds.start_time && bounds.end_time) {
      // A stored segment can spend a scan page reaching the requested window.
      // Keep the first populated page and its cursor for normal pagination.
      const initialCursor = next ? sampleCursor.value : ''
      const visitedCursors = new Set([initialCursor])
      while (current === sampleGeneration && !request.signal.aborted
        && visitedCursors.size < MAX_EMPTY_HISTORY_SCAN_PAGES
        && !result.items.length && result.scan_budget_exhausted && result.next_cursor
        && !visitedCursors.has(result.next_cursor)) {
        const cursor = result.next_cursor
        visitedCursors.add(cursor)
        result = await fetchSamples(cursor)
      }
    }
    if (current !== sampleGeneration || request.signal.aborted) return
    if (Array.isArray(result)) {
      const merged: Array<Record<string, unknown>> = result.flatMap((page, index) => page.items.map((row) => ({
        ...(row as Record<string, unknown>),
        target_ip: compareTargets[index]?.target_ip || '',
      })))
      sampleRows.value = merged.sort((left, right) => Date.parse(String(left.received_at || '')) - Date.parse(String(right.received_at || '')))
      sampleSecondLossBuckets.value = mergeSecondLossBuckets(result.flatMap((page, index) => (page.second_loss_buckets || []).map((bucket) => ({ ...bucket, target_ip: compareTargets[index]?.target_ip || '' }))))
      sampleCursor.value = ''
      sampleBudgetExhausted.value = result.some((page) => page.scan_budget_exhausted) || compareTargets.length < run.targets.length
    } else {
      sampleCursor.value = result.next_cursor
      sampleBudgetExhausted.value = result.scan_budget_exhausted
      if (!next || result.items.length) {
        sampleRows.value = result.items
        sampleSecondLossBuckets.value = mergeSecondLossBuckets(result.second_loss_buckets || [])
        if (next) samplePage.value += 1
      }
    }
    sampleError.value = ''
  } catch (reason) {
    if (current === sampleGeneration && !request.signal.aborted) sampleError.value = reason instanceof Error ? reason.message : String(reason)
  } finally { if (current === sampleGeneration) sampleLoading.value = false }
}
async function selectRun(run: GroundQuickPingRun): Promise<void> {
  selected.value = run
  await refresh(true)
}
async function start(): Promise<void> {
  if (!isFeatureEnabled('capability.ground_unattended.quick_ping')) return
  if (selectedTargets.value.some((target) => occupiedBy(target))) { error.value = t('ground.quick.selection_occupied', '所选 IP 已被活动任务占用，请移除后重试'); return }
  if (!selectedTargets.value.length) { ElMessage.warning(t('ground.quick.select_target', '请至少选择一个 MR 管理地址')); return }
  const duration = durationMode.value === 'unlimited' ? null : durationMode.value === 'custom' ? customDuration.value : durationMode.value
  if (duration != null && (!Number.isFinite(duration) || duration <= 0 || duration > 604800)) { ElMessage.warning(t('ground.quick.invalid_duration', '时长须大于 0 秒且不超过 7 天')); return }
  loading.value = true
  try {
    ++generation
    controller?.abort()
    const run = await startGroundQuickPing({ targets: selectedTargets.value, ...config, duration_seconds: duration })
    if (disposed) return
    selected.value = run
    await refresh(true)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); ElMessage.error(error.value) } finally { loading.value = false }
}
async function stop(): Promise<void> {
  if (!canStop(selected.value)) return
  const runId = selected.value?.run_id
  if (!runId) return
  loading.value = true
  try {
    ++generation
    controller?.abort()
    const run = await stopGroundQuickPing(runId)
    if (disposed) return
    selected.value = run
    await refresh(true)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); ElMessage.error(error.value) } finally { loading.value = false }
}
async function stopTarget(targetIp: string): Promise<void> {
  if (!selected.value || !targetActive(targetIp)) return
  loading.value = true
  try {
    const run = await stopGroundQuickPingTarget(selected.value.run_id, targetIp)
    if (disposed) return
    selected.value = run
    await refresh(true)
  } catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); ElMessage.error(error.value) }
  finally { loading.value = false }
}
async function restartTarget(target: GroundQuickPingTarget): Promise<void> {
  const previous = selected.value
  if (!previous || previous.target_runtime?.[target.target_ip]?.state !== 'CANCELLED' || activeIps.value[target.target_ip]) return
  if (!isFeatureEnabled('capability.ground_unattended.quick_ping')) return
  loading.value = true
  try {
    ++generation
    controller?.abort()
    const run = await startGroundQuickPing({ targets: [target], ...previous.config })
    if (disposed) return
    selected.value = run
    await refresh(true)
    ElMessage.success(t('ground.quick.restarted_as_new_run', '已重新启动该目标（新任务），原任务历史保留'))
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : String(reason)
    ElMessage.error(error.value)
  } finally { loading.value = false }
}
async function poll(): Promise<void> {
  if (!props.active || nativeMode.value) return
  const current = pollGeneration
  if (!loading.value) await refresh()
  if (props.active && current === pollGeneration) timer = setTimeout(poll, 2000)
}
watch(() => props.active, (active, wasActive) => {
  if (nativeMode.value) { if (props.nativeOnly && wasActive !== undefined) { if (active) void initializeNative(); else resetNative() }; return }
  ++pollGeneration
  if (timer) clearTimeout(timer)
  if (active) { void poll(); if (selected.value && sampleTarget.value) void loadSamples() }
  else { ++generation; controller?.abort(); ++sampleGeneration; sampleController?.abort(); sampleLoading.value = false }
}, { immediate: true })
watch([() => props.mrId, targets], ([mrId, available]) => {
  if (!mrId || appliedMrId === mrId) return
  const matches = available.filter((target) => target.mr_id === mrId)
  if (!matches.length) return
  selectedKeys.value = matches.map(targetKey)
  trainFilter.value = matches[0]!.train_id
  roleFilter.value = matches[0]!.mr_role
  addressFilter.value = ''
  appliedMrId = mrId
}, { immediate: true })
watch(() => selected.value?.run_id, () => {
  ++sampleGeneration
  sampleController?.abort()
  sampleRows.value = []
  sampleCursor.value = ''
  sampleTarget.value = selected.value?.targets[0]?.target_ip || ''
  if (props.active && sampleTarget.value) void loadSamples()
})
watch([sampleTarget, sampleRange, customSampleRange], () => { if (props.active) void loadSamples() })
onBeforeUnmount(() => {
  disposed = true
  ++generation; ++pollGeneration; ++sampleGeneration
  controller?.abort(); sampleController?.abort()
  removeNativeRuntimeListener?.()
  resetNative()
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <section v-if="nativeMode" class="quick-ping-page native-quick-ping-page" aria-label="V2 Quick Ping">
    <header class="quick-heading"><div><h2>{{ t('ground.quick.title', '快速 Ping') }}</h2><p>选择设备和管理地址，完成一次有限检测。</p></div><el-tag type="info">{{ nativeState }}</el-tag></header>
    <div class="quick-setup">
      <div class="toolbar">
        <el-select :model-value="nativeDeviceId" placeholder="选择设备" filterable :disabled="nativeSelectionLocked || nativeLoading" :loading="nativeLoading" @update:model-value="loadNativeDevice">
          <el-option v-for="device in nativeDevices" :key="String(device.device_id)" :label="device.name" :value="String(device.device_id)" />
        </el-select>
        <el-button v-if="nativeSelectionMode && nativeDeviceNext !== null" :disabled="nativeSelectionLocked || nativeLoading" @click="loadMoreNativeDevices">更多设备</el-button>
        <el-select :model-value="nativeAddressId" @update:model-value="selectNativeAddress" placeholder="选择管理地址" :disabled="!nativeDevice || nativeSelectionLocked || nativeLoading" :loading="nativeLoading">
          <el-option v-for="address in nativeAddresses" :key="String(address.address_id)" :label="`${address.role === 'PRIMARY' ? '主用' : '备用'} · ${address.address}`" :value="String(address.address_id)" />
        </el-select>
        <el-button v-if="nativeLocalSourceSetup" type="primary" :disabled="!nativeCanSetup" :loading="nativeLoading" data-testid="native-quick-ping-source-setup" @click="setupNativeLocalSource">初始化本机采集身份</el-button>
        <el-button v-else type="primary" :loading="nativeLoading" :disabled="!nativeCanStart" @click="startNative">开始检测</el-button>
        <el-button v-if="batchAdmission" :disabled="!!nativeLocalSourceSetup || !nativeRuntimePreview || nativeSelectionLocked || nativeLoading" data-testid="native-batch-add" @click="addNativeBatchTarget">加入批量</el-button>
        <el-button v-if="batchAdmission" type="primary" :disabled="!batchCanStart" :loading="batchSubmitting" data-testid="native-batch-start" @click="startNativeBatch">开始批量检测</el-button>
        <el-button v-if="batchSupported" type="danger" plain :loading="batchStopPending" :disabled="!batchCanStop" data-testid="native-batch-stop" @click="stopNativeBatch">停止批量</el-button>
        <el-button v-if="nativeCanPrepareNext" data-testid="native-quick-ping-next" @click="prepareNextNative">开始下一次检测</el-button>
        <el-button type="danger" plain :loading="nativeState === '正在停止'" :disabled="!nativeCanStop" @click="stopNative">停止检测</el-button>
      </div>
      <div class="selected-targets">
        <span v-if="nativeDevice && nativeSelectedAddress">{{ nativeDevice.device.name }} · {{ nativeSelectedAddress.address }}</span>
        <span v-else-if="nativeApprovedTarget">已接纳目标 · {{ nativeApprovedTarget.role === 'PRIMARY' ? '主用' : '备用' }} · {{ nativeApprovedTarget.address }}</span>
        <span v-else>请选择设备和管理地址</span>
        <span v-if="nativeSelectionMode && nativePreviewLoading" class="muted">正在核对选定管理地址</span>
        <span v-if="nativeConfiguration" class="muted">{{ nativeConfiguration.probe_count }} 次探测 · 间隔 {{ nativeConfiguration.interval_ms }} ms · 超时 {{ nativeConfiguration.timeout_ms }} ms · 包大小 {{ nativeConfiguration.packet_size }} 字节</span>
      </div>
      <el-alert v-if="nativeLocalSourceSetup" type="info" title="此全新局点尚未登记本机采集来源。完成一次初始化后即可正常发起检测；不会修改设备身份或提交采集任务。" :closable="false" />
      <el-alert v-if="nativeError" :title="nativeError" type="error" :closable="false" />
    </div>
    <div v-if="batchSupported && (batchSelections.length || batchResult?.items.length)" class="detail native-batch-detail" data-testid="native-batch-workspace">
      <div class="toolbar"><span>批量管理地址 · {{ batchSelections.length }} 项待检测</span><span class="muted">按设备顺序有界调度，保留各项实际结果。</span>
        <el-button v-if="batchSelections.length" text :disabled="batchBusy" @click="batchSelections=[]">清空批量选择</el-button>
      </div>
      <div class="selected-targets"><el-tag v-for="(selected,i) in batchSelections" :key="batchKey(selected.target.device_id,selected.target.address_id)" :closable="!batchBusy" @close="batchSelections.splice(i,1)">{{ selected.name }} · {{ selected.target.role==='PRIMARY'?'主用':'备用' }} · {{ selected.target.address }}</el-tag></div>
      <table v-if="batchResult?.items.length" data-testid="native-batch-results"><thead><tr><th>设备</th><th>管理地址</th><th>检测状态</th><th>已确认样本</th><th>Task / Session / Raw receipt</th><th>操作</th></tr></thead>
        <tbody><tr v-for="item in batchResult.items" :key="batchKey(item.device_id,item.address_id)">
          <td>{{ batchName(item) }}</td><td>{{ batchAddress(item) }}</td><td>{{ batchStateLabel(item) }}</td><td>{{ item.state==='COMPLETED' ? item.facts : '—' }}</td>
          <td>Task {{ item.task_id ?? '—' }} · Session {{ item.session_id ?? '—' }} · Raw {{ item.raw_receipt_sha256 ?? '—' }}</td>
          <td>
            <span v-if="batchHistoryFailure === batchHistoryKey(item)" role="alert" data-testid="native-batch-history-error">{{ t('ground.quick.batch_history_failed', '此地址的检测结果暂未确认。') }}</span>
            <el-button text :disabled="!batchHistoryReadable(item) || batchHistoryLoading" data-testid="native-batch-history" @click="readNativeBatchHistory(item)">{{ batchHistoryFailure === batchHistoryKey(item) ? t('common.retry', '重试') : item.state === 'FAILED' ? '查看 Raw' : '查看结果' }}</el-button>
          </td>
        </tr></tbody>
      </table>
      <div v-if="batchHistory" data-testid="native-batch-history-result">
        <h3>{{ batchName(batchHistory.item) }} · {{ batchHistory.address }}</h3>
        <QuickPingChart v-if="batchChart" :rows="batchChart.rows" :interval-ms="0" :active="active" :start="batchChart.start" :end="batchChart.end" discrete-samples />
        <ul v-if="batchHistory.rawReceipts.length" data-testid="native-batch-quick-ping-deadline-raw">
          <li v-for="receipt in batchHistory.rawReceipts" :key="receipt.sequence">
            {{ receipt.received_at }} <el-button text :disabled="nativeRawSaving !== null" :loading="nativeRawSaving?.fact === receipt" :data-testid="`native-batch-quick-ping-raw-${receipt.sequence}`" @click="saveNativeRaw(receipt, true)">保存 Raw {{ receipt.sequence + 1 }}</el-button>
          </li>
        </ul>
        <table v-else><thead><tr><th>探测次数</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>Raw</th></tr></thead>
          <tbody><tr v-for="fact in batchHistory.facts" :key="fact.probe_sequence">
            <td>第 {{ Number(fact.probe_sequence) + 1 }} 次</td><td>{{ fact.received_at }}</td>
            <td>{{ nativeOutcomeLabel(fact.outcome) }}</td><td>{{ fact.rtt_ms ?? '—' }}</td>
            <td><el-button v-if="hasProbeRaw(fact.raw_receipt_sha256)" text :disabled="nativeRawSaving !== null" :loading="nativeRawSaving?.fact === fact" :data-testid="`native-batch-quick-ping-raw-${fact.probe_sequence}`" @click="saveNativeRaw(fact, true)">保存</el-button><span v-else>无可核证 Raw</span></td>
          </tr></tbody>
        </table>
        <p v-if="batchRawNotice" role="status" data-testid="native-batch-quick-ping-raw-status">{{ batchRawNotice }}</p>
      </div>
    </div>
    <div v-if="nativeTaskId" class="detail">
      <div class="metrics"><span>有效样本 <b>{{ nativeHistoryState === 'verified' ? nativeFacts.length : '—' }}</b></span><span>成功 <b>{{ nativeHistoryState === 'verified' ? nativeFacts.filter((fact) => fact.outcome === 'REPLY').length : '—' }}</b></span><span>丢包 <b>{{ nativeHistoryState === 'verified' ? nativeFacts.filter((fact) => fact.outcome === 'NO_REPLY').length : '—' }}</b></span><span>最新 RTT <b>{{ nativeFacts.at(-1)?.rtt_ms ?? '—' }} ms</b></span></div>
      <div class="toolbar"><el-date-picker v-model="nativeHistoryRange" type="datetimerange" :disabled="!nativeCanReadHistory" start-placeholder="历史开始时间" end-placeholder="历史结束时间" /><el-button v-if="nativeCanReadHistory" :disabled="!nativeSessionId || nativeLoading" :loading="nativeHistoryState === 'loading'" data-testid="native-quick-ping-history-retry" @click="retryNativeHistory">{{ nativeState === '采集超时' ? '查看 Raw' : nativeHistoryState === 'failed' ? '重试读取结果' : '刷新检测结果' }}</el-button><span class="muted">按接收时间读取（结束不含）</span></div>
      <QuickPingChart v-if="nativeProbeChart" :rows="nativeProbeChart.rows" :interval-ms="0" :active="active" :start="nativeProbeChart.start" :end="nativeProbeChart.end" discrete-samples />
      <p v-else-if="nativeHistoryState === 'verified' && nativeFacts.length" class="muted">仅显示本范围已确认事实；未构成完整可区分的三点，不绘制推测曲线。</p>
      <table v-if="nativeFacts.length" data-testid="native-quick-ping-facts">
        <thead><tr><th>探测次数</th><th>接收时间</th><th>结果</th><th>RTT (ms)</th><th>Raw</th></tr></thead>
        <tbody><tr v-for="fact in nativeFacts" :key="String(fact.probe_sequence)">
          <td>第 {{ Number(fact.probe_sequence) + 1 }} 次</td><td>{{ fact.received_at }}</td>
          <td>{{ nativeOutcomeLabel(fact.outcome) }}</td><td>{{ fact.rtt_ms ?? '—' }}</td>
          <td><el-button v-if="hasProbeRaw(fact.raw_receipt_sha256)" text :disabled="nativeLoading || nativeRawSaving !== null" :loading="nativeRawSaving?.fact === fact" :data-testid="`native-quick-ping-raw-${fact.probe_sequence}`" @click="saveNativeRaw(fact)">保存</el-button><span v-else>无可核证 Raw</span></td>
        </tr></tbody>
      </table>
      <ul v-if="nativeHistoryState === 'raw_verified' && nativeDeadlineRaw.length" data-testid="native-quick-ping-deadline-raw">
        <li v-for="receipt in nativeDeadlineRaw" :key="receipt.sequence">
          {{ receipt.received_at }} <el-button text :disabled="nativeLoading || nativeRawSaving !== null" :loading="nativeRawSaving?.fact === receipt" :data-testid="`native-quick-ping-raw-${receipt.sequence}`" @click="saveNativeRaw(receipt)">保存 Raw {{ receipt.sequence + 1 }}</el-button>
        </li>
      </ul>
      <p v-if="nativeRawNotice" role="status" data-testid="native-quick-ping-raw-status">{{ nativeRawNotice }}</p>
      <p v-if="nativeHistoryState === 'raw_verified' && !nativeDeadlineRaw.length" class="empty">当前时间范围没有保留的 Raw。</p>
      <p v-else-if="!nativeFacts.length && nativeHistoryState === 'verified'" class="empty">当前时间范围没有已保存探测事实。</p>
      <p v-else-if="!nativeFacts.length && nativeHistoryState !== 'raw_verified'" class="empty">当前历史事实尚未确认；不据此判定丢包或空记录。</p>
    </div>
    <p v-else class="empty">开始后显示检测曲线；当前局点不可用时不会启动检测。</p>
  </section>
  <section v-else class="quick-ping-page">
    <header class="quick-heading"><div><h2>{{ t('ground.quick.title', '快速 Ping') }}</h2><p>{{ t('ground.quick.subtitle', '车载 MR 管理地址批量检测') }}</p></div><span>{{ selectedTargets.length }} {{ t('ground.quick.selected_ips', '已选 IP') }}</span></header>
    <div class="quick-setup">
    <div class="toolbar">
      <el-select v-model="trainFilter" clearable filterable :placeholder="t('ground.quick.all_trains', '全部列车')"><el-option v-for="train in trains" :key="train.train_id" :label="train.train_no || train.train_id" :value="train.train_id" /></el-select>
      <el-select v-model="roleFilter" clearable placeholder="CT / CW"><el-option label="CT" value="CT" /><el-option label="CW" value="CW" /></el-select>
      <el-select v-model="addressFilter" clearable :placeholder="t('ground.quick.address_roles', '主用 / 备用')"><el-option :label="t('ground.quick.primary', '主用')" value="PRIMARY" /><el-option :label="t('ground.quick.backup', '备用')" value="BACKUP" /></el-select>
      <el-input v-model="targetQuery" clearable class="target-search" :placeholder="t('ground.quick.search_mr', '搜索 MR 名称或地址')" />
      <el-select v-model="selectedKeys" multiple collapse-tags collapse-tags-tooltip filterable class="target-select" :placeholder="t('ground.quick.select_addresses', '选择 MR 监测地址')"><el-option-group v-for="group in targetGroups" :key="group.label" :label="group.label"><el-option v-for="target in group.rows" :key="targetKey(target)" :label="`${target.train_no || target.train_id} / ${target.mr_role} / ${target.mr_name || target.mr_id} / ${target.address_role}`" :value="targetKey(target)" :disabled="targetDisabled(target)"><span>{{ target.mr_name || target.mr_id }} / {{ target.address_role }}</span><small v-if="occupiedBy(target)" class="occupied">{{ t('ground.quick.occupied', '占用任务') }}: {{ occupiedBy(target) }}</small></el-option></el-option-group></el-select>
    </div>
    <div class="selected-targets">
      <span>{{ t('ground.quick.selected_targets', '已选目标') }}: {{ selectedTargets.length }}</span>
      <el-tag v-for="target in selectedTargets" :key="target.target_ip" closable :type="occupiedBy(target) ? 'warning' : 'info'" @close="removeTarget(target)">{{ target.mr_name || target.mr_id }} · {{ target.mr_role }} · {{ target.address_role }}</el-tag>
      <el-button v-if="selectedTargets.length" text @click="selectedKeys = []">{{ t('ground.quick.clear_selection', '清空选择') }}</el-button>
    </div>
    <div class="toolbar parameters">
      <label>{{ t('ground.quick.interval', '间隔 ms') }} <el-input-number v-model="config.interval_ms" :min="1" :max="60000" :controls="false" /></label>
      <label>{{ t('ground.quick.timeout', '超时 ms') }} <el-input-number v-model="config.timeout_ms" :min="1" :max="60000" :controls="false" /></label>
      <label>{{ t('ground.quick.packet', '包 Bytes') }} <el-input-number v-model="config.packet_size" :min="1" :max="65507" :controls="false" /></label>
      <el-select v-model="durationMode" :placeholder="t('ground.quick.unlimited', '无限时长')" class="duration-select"><el-option :label="t('ground.quick.unlimited', '无限时长')" value="unlimited" /><el-option :label="t('ground.quick.seconds30', '30 秒')" :value="30" /><el-option :label="t('ground.quick.minute1', '1 分钟')" :value="60" /><el-option :label="t('ground.quick.minutes5', '5 分钟')" :value="300" /><el-option :label="t('ground.quick.minutes10', '10 分钟')" :value="600" /><el-option :label="t('ground.quick.custom', '自定义')" value="custom" /></el-select>
      <label v-if="durationMode === 'custom'">{{ t('ground.quick.duration_seconds', '时长（秒）') }} <el-input-number v-model="customDuration" :min="1" :max="604800" :controls="false" /></label>
      <el-button v-if="isFeatureVisible('capability.ground_unattended.quick_ping')" type="primary" :loading="loading" :disabled="!isFeatureEnabled('capability.ground_unattended.quick_ping')" @click="start">{{ t('ground.quick.start', '开始') }}</el-button>
      <el-button type="danger" plain :loading="loading" :disabled="!canStop(selected)" @click="stop">{{ t('ground.quick.stop', '停止当前任务') }}</el-button>
      <el-button :icon="Refresh" :title="t('ground.quick.refresh', '刷新')" @click="refresh(true)" />
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    </div>
    <div v-if="selected" class="detail">
      <div class="status-line quick-run-status" data-testid="quick-ping-run-status"><b>{{ selected.run_id }}</b><el-tag :type="quickPingStateType(selected.state)">{{ quickPingStateLabel(selected.state) }}</el-tag><span>{{ selected.started_at }} - {{ selected.ended_at || t('ground.quick.running', '运行中') }}</span></div>
      <el-alert v-if="selected.error" :title="selected.error" type="error" :closable="false" />
      <div class="metrics"><span>{{ t('ground.quick.counts', '发送 / 接收 / 丢包') }} <b>{{ selected.stats.sent }} / {{ selected.stats.received }} / {{ selected.stats.lost }}</b></span><span>{{ t('ground.quick.loss', '丢包率') }} <b>{{ selected.stats.loss_rate_percent.toFixed(2) }}%</b></span><span>{{ t('ground.quick.rtt', '最小 / 平均 / 最大 RTT') }} <b>{{ selected.stats.min_rtt_ms?.toFixed(2) ?? '—' }} / {{ selected.stats.avg_rtt_ms?.toFixed(2) ?? '—' }} / {{ selected.stats.max_rtt_ms?.toFixed(2) ?? '—' }} ms</b></span><span>{{ t('ground.quick.jitter', '抖动') }} <b>{{ selected.stats.jitter_ms?.toFixed(2) ?? '—' }} ms</b></span><span>{{ t('ground.quick.consecutive_loss', '连续丢包 当前 / 最大') }} <b>{{ selected.stats.current_consecutive_loss }} / {{ selected.stats.max_consecutive_loss }}</b></span></div>
      <div class="toolbar">
        <el-select v-model="sampleTarget" :placeholder="t('ground.quick.chart_target', '曲线目标')"><el-option v-if="selected.targets.length > 1" :value="ALL_SAMPLE_TARGET" :label="t('ground.quick.compare_targets', `比较目标（最多 ${MAX_COMPARE_TARGETS} 个）`)" /><el-option v-for="target in selected.targets" :key="target.target_ip" :value="target.target_ip" :label="`${target.mr_role} ${target.mr_name || target.mr_id} (${target.address_role})`" /></el-select>
        <el-select v-model="sampleRange"><el-option :value="5" :label="t('ground.quick.last5', '最后 5 分钟')" /><el-option :value="30" :label="t('ground.quick.last30', '最后 30 分钟')" /><el-option :value="60" :label="t('ground.quick.last60', '最后 1 小时')" /><el-option value="all" :label="t('ground.quick.whole_run', '完整任务范围')" /><el-option value="custom" :label="t('ground.quick.custom_range', '自定义时间范围')" /></el-select>
        <el-date-picker v-if="sampleRange === 'custom'" v-model="customSampleRange" type="datetimerange" :start-placeholder="t('ground.quick.chart_start', '曲线开始时间')" :end-placeholder="t('ground.quick.chart_end', '曲线结束时间')" />
        <el-button :loading="sampleLoading" @click="loadSamples()">{{ t('ground.quick.query_chart', '查询曲线') }}</el-button>
        <el-button :loading="sampleLoading" :disabled="!sampleCursor" @click="loadSamples(true)">{{ t('ground.quick.next_samples', '继续加载时间范围') }}</el-button>
        <span>{{ t('ground.quick.page', '页') }} {{ samplePage }} · {{ sampleRows.length }} {{ t('ground.quick.samples', '条曲线样本') }}</span>
      </div>
      <el-alert v-if="sampleError" :title="sampleError" type="error" :closable="false" />
      <el-alert v-if="sampleBudgetExhausted" :title="t('ground.quick.budget', '本页达到读取预算，请继续下一页扫描所选时间范围')" type="info" :closable="false" />
      <QuickPingChart :key="`${selected.run_id}:${sampleTarget}:${sampleRange}`" :rows="sampleRows" :second-loss-buckets="sampleSecondLossBuckets" :interval-ms="selected.config?.interval_ms || 200" :active="active" />
      <details v-for="group in lossEventGroups" :key="group.targetIp" class="loss-events"><summary>{{ t('ground.quick.loss_events_count', `丢包事件 (${group.events.length})`) }} · {{ group.label }}</summary><el-table :data="group.events" size="small" stripe><el-table-column prop="train_id" label="列车" /><el-table-column prop="mr_role" label="CT / CW" /><el-table-column prop="target_ip" label="IP" /><el-table-column prop="started_at" label="开始" /><el-table-column prop="ended_at" label="恢复" /><el-table-column prop="state" label="状态" /><el-table-column prop="loss_count" label="丢包数" /><el-table-column label="AP / 站点"><template #default="scope">{{ scope.row.ap_name || '—' }} / {{ scope.row.station || '—' }} / {{ scope.row.section || '—' }}</template></el-table-column></el-table></details>
      <el-table :data="selected.targets" size="small" stripe><el-table-column prop="train_no" :label="t('ground.quick.train', '列车')" /><el-table-column prop="mr_role" label="CT / CW" /><el-table-column prop="mr_name" label="MR" /><el-table-column prop="current_ap_name" label="AC 参考 AP" /><el-table-column prop="station" label="站点" /><el-table-column prop="section" label="区间" /><el-table-column prop="address_role" :label="t('ground.quick.address_role', '地址角色')" /><el-table-column :label="t('ground.quick.state', '状态')" min-width="110"><template #default="scope"><el-tag>{{ targetState(scope.row.target_ip) }}</el-tag></template></el-table-column><el-table-column :label="t('ground.quick.started', '开始时间')" min-width="190"><template #default="scope">{{ selected.target_runtime?.[scope.row.target_ip]?.started_at || '—' }}</template></el-table-column><el-table-column :label="t('ground.quick.counts', '发送 / 接收 / 丢包')"><template #default="scope">{{ selected.target_stats[scope.row.target_ip]?.sent ?? 0 }} / {{ selected.target_stats[scope.row.target_ip]?.received ?? 0 }} / {{ selected.target_stats[scope.row.target_ip]?.lost ?? 0 }}</template></el-table-column><el-table-column :label="t('ground.quick.loss', '丢包率')"><template #default="scope">{{ selected.target_stats[scope.row.target_ip]?.loss_rate_percent?.toFixed(2) ?? '—' }}%</template></el-table-column><el-table-column :label="t('ground.quick.current_rtt', '当前 RTT')"><template #default="scope">{{ rtt(selected.target_stats[scope.row.target_ip]?.current_rtt_ms) }}</template></el-table-column><el-table-column :label="t('ground.quick.average_rtt', '平均 RTT')"><template #default="scope">{{ rtt(selected.target_stats[scope.row.target_ip]?.avg_rtt_ms) }}</template></el-table-column><el-table-column :label="t('ground.quick.maximum_rtt', '最大 RTT')"><template #default="scope">{{ rtt(selected.target_stats[scope.row.target_ip]?.max_rtt_ms) }}</template></el-table-column><el-table-column :label="t('ground.quick.actions', '操作')"><template #default="scope"><el-button v-if="targetActive(scope.row.target_ip)" text type="danger" :disabled="loading" @click="stopTarget(scope.row.target_ip)">{{ t('ground.quick.stop_ip', '停止此目标') }}</el-button><el-button v-else-if="selected.target_runtime?.[scope.row.target_ip]?.state === 'CANCELLED'" text type="primary" :disabled="loading || !!activeIps[scope.row.target_ip] || !isFeatureEnabled('capability.ground_unattended.quick_ping')" @click="restartTarget(scope.row)">{{ t('ground.quick.restart_ip', '恢复检测（新任务）') }}</el-button></template></el-table-column></el-table>
    </div>
    <section class="history-panel"><h3>{{ t('ground.quick.history', '任务历史') }}</h3>
    <div class="toolbar">
      <el-input v-model="historyQuery" clearable :placeholder="t('ground.quick.history_query', '任务、日期、列车、MR 或 IP')" @keyup.enter="searchHistory" />
      <el-select v-model="historyState" clearable :placeholder="t('ground.quick.all_states', '全部状态')"><el-option v-for="state in ['RUNNING', 'STOPPING', 'COMPLETED', 'FAILED', 'CANCELLED', 'TIME_LIMIT', 'INTERRUPTED']" :key="state" :label="state" :value="state" /></el-select>
      <el-date-picker v-model="historyRange" type="datetimerange" :start-placeholder="t('ground.quick.history_start', '任务开始时间下限')" :end-placeholder="t('ground.quick.history_end', '任务开始时间上限')" />
      <el-button @click="searchHistory">{{ t('ground.quick.query_history', '查询历史') }}</el-button>
    </div>
    <el-table :data="runs" size="small" stripe max-height="300"><el-table-column prop="run_id" :label="t('ground.quick.task', '任务')" min-width="210" /><el-table-column prop="state" :label="t('ground.quick.state', '状态')" width="110" /><el-table-column :label="t('ground.quick.targets', '目标')" width="80"><template #default="scope">{{ scope.row.targets.length }}</template></el-table-column><el-table-column prop="started_at" :label="t('ground.quick.started', '开始时间')" min-width="180" /><el-table-column :label="t('ground.quick.duration', '持续时间')" width="105"><template #default="scope">{{ runDuration(scope.row) }}</template></el-table-column><el-table-column :label="t('ground.quick.average_rtt', '平均 RTT')" width="105"><template #default="scope">{{ rtt(scope.row.stats.avg_rtt_ms) }}</template></el-table-column><el-table-column :label="t('ground.quick.loss', '丢包率')" width="90"><template #default="scope">{{ scope.row.stats.loss_rate_percent.toFixed(2) }}%</template></el-table-column><el-table-column :label="t('ground.quick.actions', '操作')" width="80"><template #default="scope"><el-button text type="primary" @click="selectRun(scope.row)">{{ t('ground.quick.view', '查看') }}</el-button></template></el-table-column></el-table>
    <el-pagination v-model:current-page="historyPage" :page-size="historyPageSize" :total="historyTotal" layout="total, prev, pager, next" @current-change="refresh(true)" />
    </section>
  </section>
</template>

<style scoped>
.quick-ping-page{display:flex;flex-direction:column;gap:12px;min-width:0}.quick-heading{display:flex;justify-content:space-between;align-items:center;gap:12px}.quick-heading h2{margin:0;font-size:20px}.quick-heading p{margin:4px 0 0;color:var(--el-text-color-secondary);font-size:12px}.quick-heading>span{color:var(--el-color-primary);font-size:13px}.quick-setup,.history-panel{display:flex;flex-direction:column;gap:12px;padding:16px;border:1px solid var(--el-border-color-light);border-radius:6px;background:var(--el-bg-color)}.quick-setup{order:1}.history-panel{order:2}.quick-ping-page>.detail{order:3;padding:16px;border-top:1px solid var(--el-border-color)}.toolbar,.status-line{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.toolbar .el-select{width:145px}.toolbar .target-select{width:min(520px,100%)}.toolbar .duration-select{width:130px}.parameters label{display:flex;gap:5px;align-items:center}.parameters .el-input-number{width:90px}.detail{display:flex;flex-direction:column;gap:10px}.metrics{display:flex;flex-wrap:wrap;gap:16px}.metrics span{display:flex;flex-direction:column;gap:4px;color:var(--el-text-color-secondary)}.metrics b{color:var(--el-text-color-primary)}.chart svg{display:block;width:100%;height:140px;background:var(--el-fill-color-light)}.selected-targets{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.occupied{display:block;color:var(--el-color-warning);line-height:18px}.target-search{width:230px}.loss-events summary{cursor:pointer;font-weight:600;padding:8px 0;user-select:none}.loss-events[open] summary{margin-bottom:6px}.quick-ping-page h3{margin:4px 0}.history-panel>.toolbar>.el-input{flex:1 1 220px;max-width:380px}.history-panel>.toolbar>.el-select{width:180px}@media(max-width:800px){.quick-setup,.history-panel{padding:12px}.target-search,.toolbar .target-select{width:100%}.quick-heading{align-items:flex-start}}
</style>
