<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { apiErrorDetail } from '../../api/client'
import {
  createIntegerCatalogDevice, getIntegerCatalogDevice, getIntegerCatalogSiteProfile, getIntegerQuickPingHistory, listIntegerCatalogDevices, listIntegerCatalogOrganizations,
  integerQuickPingIdText, quickPingScopeMatches, validIntegerId, startIntegerQuickPing, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail, type IntegerCatalogOrganization,
  formatQuickPingCorrelation, parseQuickPingCorrelation, quickPingHistoryTarget, retireIntegerCatalogDevice, type IntegerDeviceWritePayload,
  type IntegerQuickPingFact, type IntegerWireId, type IntegerDeviceUpdatePayload, updateIntegerCatalogDevice,
} from '../../api/v2IntegerCatalog'
import V2IntegerSyslogView from './V2IntegerSyslogView.vue'
import V2QuickPingHistorySummary from './V2QuickPingHistorySummary.vue'
import { validateQuickPingHistoryFacts } from './v2QuickPingHistoryChart'
import V2SwitchLldpPanel from './V2SwitchLldpPanel.vue'
import V2SwitchBatchPanel from './V2SwitchBatchPanel.vue'
import type { V2SwitchBatchResult } from '../../api/v2SwitchBatch'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import type { IntegerSyslogHistoryScope } from '../../api/v2IntegerSyslog'
import { activeSiteContext } from '../../stores/siteContext'

interface IntegerDeviceRow {
  device_id: string
  name: string
  kind: string
  org_id: string
  state: string
}

const props = defineProps<{
  expectedSiteId: string
  expectedLaunchId: string
  persistentReadOnly?: boolean
  productSurface?: boolean
  approvedSyslogHistoryScope?: IntegerSyslogHistoryScope
}>()
type ProductView = 'catalog' | 'syslog'
const productView = ref<ProductView>('catalog')
const productSurfaceReady = computed(() => Boolean(props.productSurface))

function selectProductView(view: ProductView): void {
  if (productSurfaceReady.value) productView.value = view
}

const rows = ref<IntegerDeviceRow[]>([])
const nextCursor = ref<IntegerWireId | null>(null)
const pageSize = 100
const loading = ref(true)
const loaded = ref(false)
const error = ref('')
const siteName = ref('')
const siteId = ref('')
type SiteProfileState = 'idle' | 'loading' | 'ready' | 'missing' | 'unavailable'
const siteProfileState = ref<SiteProfileState>(productSurfaceReady.value ? 'loading' : 'idle')
const siteProfile = ref<{ displayName: string; siteId: string }>()
let siteProfileRequest: AbortController | undefined
let siteProfileGeneration = 0
const organizations = ref<IntegerCatalogOrganization[]>([])
const nextOrganization = ref<IntegerWireId | null>(null)
const organizationError = ref('')
const organizationLoading = ref(false)
let organizationRequest: AbortController | undefined
const organizationLabels = computed(() => {
  const counts = new Map<string, number>()
  for (const organization of organizations.value) {
    const key = organization.name + '\0' + organization.kind
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  return new Map(organizations.value.map(organization => {
    const id = String(organization.org_id)
    const label = organization.name + ' · ' + organization.kind
    const key = organization.name + '\0' + organization.kind
    return [id, (counts.get(key) ?? 0) > 1 ? label + ' (#' + id + ')' : label]
  }))
})
const detail = ref<IntegerCatalogDeviceDetail>()
const selectedDevice = ref('')
const detailError = ref('')
const detailLoading = ref(false)
const switchBatchRefreshToken = ref(0)
const editorOpen = ref(false)
const editorDeviceId = ref('')
const editorName = ref('')
const editorKind = ref('other')
const editorOrganization = ref('')
const editorPrimaryAddress = ref('')
const editorBackupAddress = ref('')
const editorBaseline = ref<{ name: string; kind: string; org_id: string | null; primary_address: string | null; backup_address: string | null } | null>(null)
const editorError = ref('')
const editorSaving = ref(false)
const searchField = ref<'name' | 'device_id'>('name')
const searchInput = ref('')
const activeSearch = ref<{ field: 'name' | 'device_id'; value: string }>()
const searchError = ref('')
let detailRequest: AbortController | undefined
let quickPingRequest: AbortController | undefined
let requestGeneration = 0
let requestController: AbortController | undefined
type QuickPingState = 'idle' | 'starting' | 'loading-history' | 'completed' | 'unauthorized' | 'failed' | 'unfinished'
const quickPingState = ref<QuickPingState>('idle')
const quickPingError = ref('')
const quickPingLaunchId = ref('')
const quickPingTaskId = ref('')
const quickPingSessionId = ref('')
const quickPingCorrelationStatus = ref('')
const quickPingWitness = ref<'PERSISTED' | 'UNCONFIRMED' | 'NOT_REQUESTED'>()
const quickPingFacts = ref<IntegerQuickPingFact[]>([])
const quickPingTarget = ref<ReturnType<typeof quickPingHistoryTarget>>()
const quickPingStarted = ref(false)
type PriorQuickPingHistoryState = 'idle' | 'loading' | 'loaded' | 'unauthorized' | 'failed'
interface PriorQuickPingHistoryScope {
  priorLaunchId: string; taskId: string; sessionId: string
  receivedFrom?: string; receivedBefore?: string
}
const priorHistoryPageSize = 1
const priorHistoryCorrelationInput = ref('')
const priorHistoryCorrelationStatus = ref('')
const priorHistoryPriorLaunchId = ref('')
const priorHistoryTaskId = ref('')
const priorHistorySessionId = ref('')
const priorHistoryReceivedFrom = ref('')
const priorHistoryReceivedBefore = ref('')
const priorHistoryState = ref<PriorQuickPingHistoryState>('idle')
const priorHistoryError = ref('')
const priorHistoryFacts = ref<IntegerQuickPingFact[]>([])
const priorHistoryTarget = ref<ReturnType<typeof quickPingHistoryTarget>>()
const priorHistoryHasMore = ref(false)
const priorHistoryNextCursor = ref<number | null>(null)
const priorHistoryPageCount = ref(0)
const priorHistoryScope = ref<PriorQuickPingHistoryScope>()
let priorHistoryRequest: AbortController | undefined
let priorHistoryGeneration = 0

const columns: NcTableColumn<IntegerDeviceRow>[] = [
  { key: 'device_id', label: '设备 ID', valueType: 'text', minWidth: 180, stretch: 'none' },
  { key: 'name', label: '设备名称', valueType: 'name', minWidth: 220, stretch: 'priority' },
  { key: 'kind', label: '类型', valueType: 'text', minWidth: 140, stretch: 'normal' },
  { key: 'org_id', label: '组织 ID', valueType: 'text', minWidth: 180, stretch: 'none' },
  { key: 'state', label: '状态', valueType: 'status', width: 120, stretch: 'none' },
]

const emptyText = computed(() => loaded.value ? (activeSearch.value ? '没有匹配的设备' : '当前局点暂无设备') : '')

function asWireId(value: IntegerWireId | null): string {
  return value == null ? '' : String(value)
}

function toRow(item: IntegerCatalogDevice): IntegerDeviceRow {
  return {
    device_id: asWireId(item.device_id),
    name: item.name,
    kind: item.kind,
    org_id: asWireId(item.org_id),
    state: item.retired ? '已退役' : '当前',
  }
}

async function loadSiteProfile(): Promise<void> {
  if (!productSurfaceReady.value) return
  siteProfileRequest?.abort()
  const generation = ++siteProfileGeneration
  const request = new AbortController()
  siteProfileRequest = request
  const requestedSiteId = props.expectedSiteId
  const requestedLaunchId = props.expectedLaunchId
  siteProfile.value = undefined
  siteProfileState.value = 'loading'
  const current = () => (
    siteProfileRequest === request && !request.signal.aborted && generation === siteProfileGeneration
    && productSurfaceReady.value
    && props.expectedSiteId === requestedSiteId && props.expectedLaunchId === requestedLaunchId
  )
  try {
    const result = await getIntegerCatalogSiteProfile(requestedSiteId, { signal: request.signal })
    if (!current()) return
    const profile = result.site_profile
    if (
      String(result.site_id) !== requestedSiteId || result.launch_id !== requestedLaunchId
      || !profile || String(profile.site_id) !== requestedSiteId
      || typeof profile.display_name !== 'string' || !profile.display_name.trim()
    ) throw new Error('权威局点资料与当前局点不匹配')
    siteProfile.value = { displayName: profile.display_name, siteId: requestedSiteId }
    siteProfileState.value = 'ready'
  } catch (cause) {
    if (!current()) return
    siteProfileState.value = apiErrorDetail(cause).status === 404 ? 'missing' : 'unavailable'
  } finally {
    if (siteProfileRequest === request) siteProfileRequest = undefined
  }
}

async function load(afterId?: IntegerWireId): Promise<void> {
  closeDetail()
  const generation = ++requestGeneration
  requestController?.abort()
  const controller = new AbortController()
  requestController = controller
  loading.value = true
  error.value = ''

  try {
    const requestedSiteId = props.expectedSiteId
    const requestedLaunchId = props.expectedLaunchId
    const current = () => generation === requestGeneration && !controller.signal.aborted
      && props.expectedSiteId === requestedSiteId && props.expectedLaunchId === requestedLaunchId
    const visible: IntegerCatalogDevice[] = []
    let cursor = afterId
    let hasMore = true
    while (hasMore && visible.length < pageSize) {
      const page = await listIntegerCatalogDevices(requestedSiteId, {
        limit: pageSize,
        ...(cursor === undefined ? {} : { afterId: cursor }),
        ...(activeSearch.value ? { search: { ...activeSearch.value } } : {}),
        signal: controller.signal,
      })
      if (!current()) return
      if (String(page.site_id) !== requestedSiteId || page.launch_id !== requestedLaunchId) {
        throw new Error('设备目录绑定与当前局点不匹配')
      }
      if (page.has_more && (page.next_cursor == null
          || BigInt(String(page.next_cursor)) <= BigInt(String(cursor ?? 0)))) {
        throw new Error('设备目录分页游标未推进')
      }
      const available = page.items.filter(item => item.kind !== 'fit_ap')
      const remaining = pageSize - visible.length
      const truncated = available.length > remaining
      visible.push(...available.slice(0, remaining))
      hasMore = truncated || page.has_more
      cursor = truncated ? String(available[remaining - 1].device_id) : page.next_cursor ?? undefined
    }
    siteId.value = requestedSiteId
    if (!productSurfaceReady.value) {
      const context = activeSiteContext.value
      siteName.value = context?.siteId === requestedSiteId ? context.displayName || requestedSiteId : requestedSiteId
    }
    rows.value = visible.map(toRow)
    nextCursor.value = hasMore ? cursor ?? null : null
    loaded.value = true
  } catch (cause) {
    if (generation !== requestGeneration || controller.signal.aborted) return
    const detail = apiErrorDetail(cause)
    error.value = detail.status === 409 ? '局点已切换，请重新加载设备目录' : detail.message
  } finally {
    if (generation === requestGeneration) loading.value = false
  }
}

async function loadOrganizations(afterId?: IntegerWireId): Promise<void> {
  organizationRequest?.abort()
  const request = new AbortController()
  organizationRequest = request
  organizationLoading.value = true
  organizationError.value = ''
  const selectedSite = props.expectedSiteId
  const selectedLaunch = props.expectedLaunchId
  try {
    const result = await listIntegerCatalogOrganizations(selectedSite, {
      ...(afterId === undefined ? {} : { afterId }), signal: request.signal,
    })
    if (request.signal.aborted || props.expectedSiteId !== selectedSite || props.expectedLaunchId !== selectedLaunch) return
    if (String(result.site_id) !== selectedSite || result.launch_id !== selectedLaunch) {
      throw new Error('组织目录绑定与当前局点不匹配')
    }
    organizations.value = afterId === undefined ? result.items : [...organizations.value, ...result.items]
    nextOrganization.value = result.has_more ? result.next_cursor : null
  } catch (cause) {
    if (!request.signal.aborted) organizationError.value = apiErrorDetail(cause).message
  } finally {
    if (organizationRequest === request) organizationLoading.value = false
  }
}

function closeDetail(): void {
  detailRequest?.abort()
  detailRequest = undefined
  selectedDevice.value = ''
  detail.value = undefined
  detailError.value = ''
  detailLoading.value = false
}

async function loadDetail(deviceId: string, page?: 'addresses' | 'ports'): Promise<void> {
  if (loading.value || !rows.value.some(row => row.device_id === deviceId)) return
  const previous = detail.value
  const cursor = page && previous?.[page].has_more ? previous[page].next_cursor : null
  if (page && cursor == null) return
  if (!page) closeDetail()
  detailRequest?.abort()
  const request = new AbortController()
  detailRequest = request
  selectedDevice.value = deviceId
  detailLoading.value = true
  detailError.value = ''
  const requestedSite = props.expectedSiteId
  const requestedLaunch = props.expectedLaunchId
  const current = () => detailRequest === request && !request.signal.aborted
    && props.expectedSiteId === requestedSite && props.expectedLaunchId === requestedLaunch
    && selectedDevice.value === deviceId
  try {
    const result = await getIntegerCatalogDevice(requestedSite, deviceId, {
      signal: request.signal,
      ...(page === 'addresses' && cursor != null ? { afterAddressId: cursor } : {}),
      ...(page === 'ports' && cursor != null ? { afterPortId: cursor } : {}),
    })
    if (!current()) return
    if (String(result.site_id) !== requestedSite || result.launch_id !== requestedLaunch
        || String(result.device.device_id) !== deviceId || result.device.kind === 'fit_ap') {
      throw new Error('设备详情与当前局点或设备不匹配')
    }
    detail.value = page && previous ? { ...previous, [page]: result[page] } : result
  } catch (cause) {
    if (current()) detailError.value = apiErrorDetail(cause).message
  } finally {
    if (current()) detailLoading.value = false
  }
}

function refreshSwitchCurrentAfterBatch(result: V2SwitchBatchResult): void {
  if (!selectedDevice.value || !result.items.some(item => String(item.device_id) === selectedDevice.value
    && (item.status === 'observed' || item.status === 'raw_only'))) return
  switchBatchRefreshToken.value += 1
}

function resetEditor(): void {
  editorBaseline.value = null
  editorOpen.value = false
  editorDeviceId.value = ''
  editorName.value = ''
  editorKind.value = 'other'
  editorOrganization.value = ''
  editorPrimaryAddress.value = ''
  editorBackupAddress.value = ''
  editorError.value = ''
}

function openCreateEditor(): void {
  if (props.persistentReadOnly) return
  resetEditor()
  editorOpen.value = true
}

function openEditEditor(): void {
  if (props.persistentReadOnly || !detail.value) return
  editorDeviceId.value = String(detail.value.device.device_id)
  editorName.value = detail.value.device.name
  editorKind.value = detail.value.device.kind
  editorOrganization.value = detail.value.device.org_id == null ? '' : String(detail.value.device.org_id)
  editorPrimaryAddress.value = detail.value.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? ''
  editorBackupAddress.value = detail.value.addresses.items.find(item => item.role === 'BACKUP')?.address ?? ''
  editorBaseline.value = {
    name: detail.value.device.name, kind: detail.value.device.kind,
    org_id: detail.value.device.org_id == null ? null : String(detail.value.device.org_id),
    primary_address: detail.value.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null,
    backup_address: detail.value.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null,
  }
  editorError.value = ''
  editorOpen.value = true
}

function editorPayload(): IntegerDeviceWritePayload {
  return {
    name: editorName.value.trim(),
    kind: editorKind.value,
    org_id: editorOrganization.value || null,
    primary_address: editorPrimaryAddress.value.trim() || null,
    backup_address: editorBackupAddress.value.trim() || null,
  }
}

function editorMetadataPayload(): IntegerDeviceUpdatePayload {
  const payload = editorPayload()
  const baseline = editorBaseline.value
  if (!baseline) throw new Error('设备编辑资料已失效，请重新打开编辑器')
  return { name: payload.name, kind: payload.kind, org_id: payload.org_id,
    expected_name: baseline.name, expected_kind: baseline.kind, expected_org_id: baseline.org_id }
}

async function saveEditor(): Promise<void> {
  if (props.persistentReadOnly) return
  const requestedSiteId = props.expectedSiteId
  const requestedLaunchId = props.expectedLaunchId
  const requestedDeviceId = editorDeviceId.value
  const payload = editorPayload()
  if (!payload.name) {
    editorError.value = '设备名称不能为空'
    return
  }
  editorSaving.value = true
  editorError.value = ''
  try {
    const result = requestedDeviceId
      ? await updateIntegerCatalogDevice(requestedSiteId, requestedDeviceId, editorMetadataPayload())
      : await createIntegerCatalogDevice(requestedSiteId, payload)
    if (props.expectedSiteId !== requestedSiteId || props.expectedLaunchId !== requestedLaunchId) return
    if (String(result.site_id) !== requestedSiteId || result.launch_id !== requestedLaunchId) {
      throw new Error('设备保存结果与当前局点不匹配')
    }
    const savedId = String(result.device_id)
    if (requestedDeviceId) {
      const readback = await getIntegerCatalogDevice(requestedSiteId, requestedDeviceId)
      if (props.expectedSiteId !== requestedSiteId || props.expectedLaunchId !== requestedLaunchId) return
      if (String(readback.site_id) !== requestedSiteId || readback.launch_id !== requestedLaunchId
          || String(readback.device.device_id) !== requestedDeviceId
          || readback.device.name !== payload.name || readback.device.kind !== payload.kind
          || (readback.device.org_id == null ? null : String(readback.device.org_id)) !== payload.org_id) {
        throw new Error('设备组织关联读回与目标不一致，编辑内容已保留。请刷新后核对。')
      }
    }
    resetEditor()
    await load()
    await loadDetail(savedId)
  } catch (cause) {
    if (props.expectedSiteId === requestedSiteId && props.expectedLaunchId === requestedLaunchId
        && editorDeviceId.value === requestedDeviceId) editorError.value = apiErrorDetail(cause).message
  } finally {
    editorSaving.value = false
  }
}

async function retireSelectedDevice(): Promise<void> {
  if (props.persistentReadOnly || !selectedDevice.value) return
  editorSaving.value = true
  editorError.value = ''
  try {
    const result = await retireIntegerCatalogDevice(props.expectedSiteId, selectedDevice.value)
    if (String(result.site_id) !== props.expectedSiteId || result.launch_id !== props.expectedLaunchId) {
      throw new Error('设备退休结果与当前局点不匹配')
    }
    resetEditor()
    await load()
  } catch (cause) {
    editorError.value = apiErrorDetail(cause).message
  } finally {
    editorSaving.value = false
  }
}

function loadNextOrganization(): void {
  if (nextOrganization.value !== null) void loadOrganizations(nextOrganization.value)
}

function submitSearch(): void {
  if (!props.persistentReadOnly) return
  const value = searchInput.value.trim()
  searchError.value = ''
  if (value && searchField.value === 'device_id'
      && (!/^[1-9][0-9]{0,18}$/.test(value) || BigInt(value) > 9223372036854775807n)) {
    searchError.value = '请输入有效的正整数设备 ID'
    return
  }
  activeSearch.value = value ? { field: searchField.value, value } : undefined
  rows.value = []
  loaded.value = false
  nextCursor.value = null
  void load()
}

function clearSearch(): void {
  searchInput.value = ''
  submitSearch()
}

function resetQuickPing(): void {
  quickPingRequest?.abort()
  quickPingRequest = undefined
  quickPingState.value = 'idle'
  quickPingError.value = ''
  quickPingLaunchId.value = ''
  quickPingTaskId.value = ''
  quickPingSessionId.value = ''
  quickPingCorrelationStatus.value = ''
  quickPingWitness.value = undefined
  quickPingFacts.value = []
  quickPingTarget.value = undefined
  quickPingStarted.value = false
}

const quickPingStateLabel = computed(() => ({
  idle: '未开始', starting: '启动中', 'loading-history': '读取历史', completed: '已完成',
  unauthorized: '未授权', failed: '失败', unfinished: '未完成',
}[quickPingState.value]))
const quickPingCanStart = computed(() => props.productSurface && props.persistentReadOnly
  && !quickPingStarted.value && quickPingState.value === 'idle')
const quickPingCorrelation = computed(() => formatQuickPingCorrelation(
  quickPingLaunchId.value, quickPingTaskId.value, quickPingSessionId.value,
))
const priorHistoryStateLabel = computed(() => ({
  idle: '未查询', loading: '读取中', loaded: '已读取持久历史', unauthorized: '授权不可用', failed: '读取失败',
}[priorHistoryState.value]))
const priorHistoryCanQuery = computed(() => props.productSurface && props.persistentReadOnly
  && priorHistoryState.value !== 'loading')
const priorHistoryCanNext = computed(() => priorHistoryState.value === 'loaded'
  && priorHistoryHasMore.value && priorHistoryNextCursor.value !== null
  && priorHistoryPageCount.value < 3 && Boolean(priorHistoryScope.value))


function targetLabel(target: ReturnType<typeof quickPingHistoryTarget>): string | undefined {
  if (!target) return undefined
  return `${target.role === 'PRIMARY' ? '主管理地址 PRIMARY' : '备用管理地址 BACKUP'} · 设备 ID ${target.deviceId} · 地址 ID ${target.addressId} · ${target.approvedAddress ?? '原始 IP 未保留'}`
}

async function copyQuickPingCorrelation(): Promise<void> {
  const correlation = quickPingCorrelation.value
  if (!correlation) return
  let status: string
  try {
    await navigator.clipboard.writeText(correlation)
    status = '已复制关联编号（不含授权）'
  } catch {
    status = '剪贴板不可用，请手工选择并复制关联编号'
  }
  if (quickPingCorrelation.value === correlation) quickPingCorrelationStatus.value = status
}

function fillPriorQuickPingCorrelation(): void {
  if (!priorHistoryCanQuery.value) return
  const correlation = parseQuickPingCorrelation(priorHistoryCorrelationInput.value.trim())
  if (!correlation) {
    priorHistoryCorrelationStatus.value = '关联编号格式无效，原查询字段保持不变'
    return
  }
  priorHistoryPriorLaunchId.value = correlation.priorLaunchId
  priorHistoryTaskId.value = correlation.taskId
  priorHistorySessionId.value = correlation.sessionId
  priorHistoryCorrelationStatus.value = '已填入原始 Launch / Task / Session ID；请另行点击查询，仍需 Host 独立授权。'
}

function resetPriorQuickPingHistory(): void {
  priorHistoryRequest?.abort()
  priorHistoryRequest = undefined
  priorHistoryGeneration += 1
  priorHistoryCorrelationInput.value = ''
  priorHistoryCorrelationStatus.value = ''
  priorHistoryPriorLaunchId.value = ''
  priorHistoryTaskId.value = ''
  priorHistorySessionId.value = ''
  priorHistoryReceivedFrom.value = ''
  priorHistoryReceivedBefore.value = ''
  priorHistoryState.value = 'idle'
  priorHistoryError.value = ''
  priorHistoryFacts.value = []
  priorHistoryTarget.value = undefined
  priorHistoryHasMore.value = false
  priorHistoryNextCursor.value = null
  priorHistoryPageCount.value = 0
  priorHistoryScope.value = undefined
}

function readPriorQuickPingHistoryScope(): PriorQuickPingHistoryScope | undefined {
  const priorLaunchId = priorHistoryPriorLaunchId.value.trim()
  const taskId = priorHistoryTaskId.value.trim()
  const sessionId = priorHistorySessionId.value.trim()
  if (!/^[0-9a-f]{32}$/.test(priorLaunchId)) {
    priorHistoryError.value = '请输入 Host 已提供的 32 位 prior launch ID'
    return undefined
  }
  if (!validIntegerId(taskId) || !validIntegerId(sessionId)) {
    priorHistoryError.value = '请输入 Host 已提供的正整数 task ID 和 session ID'
    return undefined
  }
  const receivedFrom = priorHistoryReceivedFrom.value.trim()
  const receivedBefore = priorHistoryReceivedBefore.value.trim()
  if (Boolean(receivedFrom) !== Boolean(receivedBefore)) {
    priorHistoryError.value = '接收时间起止必须成对填写，或全部留空'
    return undefined
  }
  // Preserve explicit offsets and full precision. The Host alone validates
  // absolute time order and filters the fully verified approved run.
  return { priorLaunchId, taskId, sessionId, ...(receivedFrom && receivedBefore ? { receivedFrom, receivedBefore } : {}) }
}

async function queryPriorQuickPingHistory(afterProbeSequence?: number, requestedScope?: PriorQuickPingHistoryScope): Promise<void> {
  if (!props.productSurface || !props.persistentReadOnly) return
  const scope = requestedScope ?? readPriorQuickPingHistoryScope()
  if (!scope || (afterProbeSequence !== undefined && priorHistoryPageCount.value >= 3)) return
  if (afterProbeSequence === undefined) {
    priorHistoryScope.value = scope
    priorHistoryFacts.value = []
    priorHistoryTarget.value = undefined
    priorHistoryHasMore.value = false
    priorHistoryNextCursor.value = null
    priorHistoryPageCount.value = 0
  }
  priorHistoryRequest?.abort()
  const generation = ++priorHistoryGeneration
  const request = new AbortController()
  priorHistoryRequest = request
  const requestedSiteId = props.expectedSiteId
  const requestedLaunchId = props.expectedLaunchId
  priorHistoryState.value = 'loading'
  priorHistoryError.value = ''
  let responseReceived = false
  try {
    const history = await getIntegerQuickPingHistory(
      requestedSiteId, requestedLaunchId, scope.taskId, scope.sessionId, {
        priorLaunchId: scope.priorLaunchId,
        afterProbeSequence,
        limit: priorHistoryPageSize,
        ...(scope.receivedFrom && scope.receivedBefore ? {
          receivedFrom: scope.receivedFrom, receivedBefore: scope.receivedBefore,
        } : {}),
        signal: request.signal,
      },
    )
    responseReceived = true
    if (
      request.signal.aborted || generation !== priorHistoryGeneration || priorHistoryRequest !== request
      || props.expectedSiteId !== requestedSiteId || props.expectedLaunchId !== requestedLaunchId
    ) return
    const nextCursor = history.next_cursor
    if (
      !quickPingScopeMatches(history, requestedSiteId, requestedLaunchId) || history.prior_launch_id !== scope.priorLaunchId
      || integerQuickPingIdText(history.task_id) !== scope.taskId || integerQuickPingIdText(history.session_id) !== scope.sessionId
      || typeof history.has_more !== 'boolean' || (nextCursor !== null && nextCursor !== undefined
        && (!Number.isInteger(nextCursor) || nextCursor < 0 || nextCursor > 2))
      || nextCursor === undefined || history.has_more !== (nextCursor !== null)
      || history.reason !== undefined || !validateQuickPingHistoryFacts(history.facts, afterProbeSequence ?? -1, true)
      || history.facts.length > priorHistoryPageSize
      || priorHistoryFacts.value.length + history.facts.length > 3
      || (history.has_more && (history.facts.length !== 1 || Number(history.facts[0]?.probe_sequence) !== nextCursor || nextCursor === 2))
    ) {
      throw new Error('Host 返回的 prior-run History scope 或分页元数据不匹配，未显示结果')
    }
    const returnedTarget = quickPingHistoryTarget(history.target)
    if (afterProbeSequence !== undefined && JSON.stringify(returnedTarget) !== JSON.stringify(priorHistoryTarget.value)) {
      throw new Error('Host 返回的 prior-run 地址身份与上一页不一致，未显示混合结果')
    }
    priorHistoryTarget.value = returnedTarget
    priorHistoryFacts.value = afterProbeSequence === undefined
      ? history.facts : [...priorHistoryFacts.value, ...history.facts]
    priorHistoryHasMore.value = history.has_more
    priorHistoryNextCursor.value = nextCursor
    priorHistoryPageCount.value += 1
    priorHistoryState.value = 'loaded'
  } catch (cause) {
    if (request.signal.aborted || generation !== priorHistoryGeneration || priorHistoryRequest !== request) return
    const detail = apiErrorDetail(cause)
    const rejectedScope = detail.status >= 400 && detail.status < 500 && detail.status !== 429
    // A returned but invalid page invalidates the sequence. Transport failures keep the last verified page retryable.
    const discardHistory = responseReceived || rejectedScope || afterProbeSequence === undefined
    priorHistoryState.value = detail.status === 403 ? 'unauthorized'
      : !discardHistory && priorHistoryFacts.value.length > 0 ? 'loaded' : 'failed'
    if (discardHistory) {
      priorHistoryFacts.value = []
      priorHistoryTarget.value = undefined
      priorHistoryHasMore.value = false
      priorHistoryNextCursor.value = null
      priorHistoryPageCount.value = 0
    }
    priorHistoryError.value = detail.status === 403
      ? 'Host 未批准或已撤销 prior-run Quick Ping History，未读取持久历史'
      : detail.message
  } finally {
    if (priorHistoryRequest === request) priorHistoryRequest = undefined
  }
}

function loadNextPriorQuickPingHistory(): void {
  const cursor = priorHistoryNextCursor.value
  const scope = priorHistoryScope.value
  if (cursor === null || !scope || !priorHistoryCanNext.value) return
  void queryPriorQuickPingHistory(cursor, scope)
}

async function startQuickPing(): Promise<void> {
  if (!quickPingCanStart.value) return
  quickPingStarted.value = true
  quickPingState.value = 'starting'
  quickPingError.value = ''
  quickPingFacts.value = []
  quickPingTarget.value = undefined
  quickPingLaunchId.value = ''
  quickPingTaskId.value = ''
  quickPingSessionId.value = ''
  quickPingCorrelationStatus.value = ''
  quickPingWitness.value = undefined
  quickPingRequest?.abort()
  const request = new AbortController()
  quickPingRequest = request
  let startAccepted = false
  try {
    const started = await startIntegerQuickPing(props.expectedSiteId, props.expectedLaunchId, request.signal)
    if (request.signal.aborted) return
    if (!quickPingScopeMatches(started, props.expectedSiteId, props.expectedLaunchId) || started.status !== 'completed') {
      quickPingState.value = 'unfinished'
      quickPingError.value = 'Host 未返回已完成的 Quick Ping 结果'
      return
    }
    const taskId = integerQuickPingIdText(started.task_id)
    const sessionId = integerQuickPingIdText(started.session_id)
    if (taskId == null || sessionId == null) {
      quickPingState.value = 'unfinished'
      quickPingError.value = 'Host 未返回受信 task_id/session_id，未读取历史'
      return
    }
    quickPingLaunchId.value = started.launch_id
    quickPingTaskId.value = taskId
    quickPingSessionId.value = sessionId
    if (started.completion_witness === 'PERSISTED' || started.completion_witness === 'UNCONFIRMED'
      || started.completion_witness === 'NOT_REQUESTED') quickPingWitness.value = started.completion_witness
    startAccepted = true
    quickPingState.value = 'loading-history'
    const history = await getIntegerQuickPingHistory(
      props.expectedSiteId, props.expectedLaunchId, taskId, sessionId, { signal: request.signal },
    )
    if (request.signal.aborted) return
    if (!quickPingScopeMatches(history, props.expectedSiteId, props.expectedLaunchId) || integerQuickPingIdText(history.task_id) !== taskId || integerQuickPingIdText(history.session_id) !== sessionId || history.reason !== undefined || !validateQuickPingHistoryFacts(history.facts, -1, true)) {
      quickPingState.value = 'unfinished'
      quickPingError.value = 'Quick Ping History 与本次受信任务不匹配'
      return
    }
    quickPingTarget.value = quickPingHistoryTarget(history.target)
    quickPingFacts.value = history.facts
    quickPingState.value = 'completed'
  } catch (cause) {
    if (request.signal.aborted) return
    const detail = apiErrorDetail(cause)
    quickPingState.value = detail.status === 403 ? 'unauthorized' : detail.status === 409 ? 'unfinished' : 'failed'
    quickPingError.value = detail.status === 403
      ? startAccepted ? 'Quick Ping History 未授权，结果未完成' : 'Host 未批准 Quick Ping capability，未发送数据包'
      : detail.message
  } finally {
    if (quickPingRequest === request) quickPingRequest = undefined
  }
}

function reset(): void {
  productView.value = 'catalog'
  resetEditor()
  siteProfileRequest?.abort()
  siteProfileRequest = undefined
  siteProfileGeneration += 1
  siteProfile.value = undefined
  siteProfileState.value = productSurfaceReady.value ? 'loading' : 'idle'
  resetQuickPing()
  resetPriorQuickPingHistory()
  rows.value = []
  loaded.value = false
  nextCursor.value = null
  searchField.value = 'name'
  searchInput.value = ''
  searchError.value = ''
  activeSearch.value = undefined
  siteId.value = ''
  siteName.value = ''
  organizationRequest?.abort()
  organizations.value = []
  nextOrganization.value = null
  organizationError.value = ''
  void load()
  void loadOrganizations()
  void loadSiteProfile()
}

function loadNext(): void {
  if (nextCursor.value !== null) void load(nextCursor.value)
}

onMounted(reset)
watch(() => [props.expectedSiteId, props.expectedLaunchId, props.persistentReadOnly], reset)
onBeforeUnmount(() => {
  requestGeneration += 1
  requestController?.abort()
  organizationRequest?.abort()
  siteProfileGeneration += 1
  siteProfileRequest?.abort()
  quickPingRequest?.abort()
  resetPriorQuickPingHistory()
  closeDetail()
})
</script>

<template>
  <section class="v2-integer-device-management" data-testid="v2-integer-device-management">
    <header class="heading">
      <div>
        <h1>设备管理</h1>
        <span v-if="persistentReadOnly" class="site">
          {{ productSurface ? 'NetConsole V2 · 基础资料切片' : 'NetConsole V2 · 只读' }}
        </span>
        <span v-if="!productSurfaceReady && siteName" class="site">{{ siteName }} · {{ siteId }}</span>
        <span v-if="productSurfaceReady" class="site" data-testid="integer-product-site-profile" role="status">
          <template v-if="siteProfileState === 'ready' && siteProfile">{{ siteProfile.displayName }} · {{ siteProfile.siteId }}</template>
          <template v-else-if="siteProfileState === 'loading'">正在读取权威局点资料…</template>
          <template v-else-if="siteProfileState === 'missing'">未找到权威局点资料 · ID {{ expectedSiteId }}</template>
          <template v-else>权威局点资料不可用 · ID {{ expectedSiteId }}</template>
        </span>
      </div>
    </header>
    <nav v-if="productSurfaceReady" class="product-navigation" aria-label="NetConsole V2 产品视图" role="tablist">
      <button type="button" role="tab" data-testid="integer-product-catalog-tab"
        :aria-selected="productView === 'catalog'" @click="selectProductView('catalog')">设备目录</button>
      <button type="button" role="tab" data-testid="integer-product-syslog-tab"
        :aria-selected="productView === 'syslog'" @click="selectProductView('syslog')">Syslog</button>
    </nav>
    <template v-if="!productSurfaceReady || productView === 'catalog'">
    <section v-if="productSurface && persistentReadOnly" class="integer-quick-ping" aria-label="V2 Quick Ping">
      <header class="quick-ping-header">
        <div>
          <h2>Quick Ping</h2>
          <span>仅使用 Host 已批准的一次性能力</span>
        </div>
        <button type="button" data-testid="integer-quick-ping-start" :disabled="!quickPingCanStart" @click="startQuickPing">
          {{ quickPingState === 'idle' ? '开始' : '已锁定' }}
        </button>
      </header>
      <p data-testid="integer-quick-ping-state" role="status">状态：{{ quickPingStateLabel }}</p>
      <p v-if="quickPingTaskId" class="quick-ping-identifiers">Task {{ quickPingTaskId }} · Session {{ quickPingSessionId }}</p>
      <p v-if="quickPingTaskId" class="quick-ping-identifiers">Launch {{ quickPingLaunchId }}</p>
      <div v-if="quickPingCorrelation" class="quick-ping-history-query">
        <label>本次关联编号（不是授权）<input :value="quickPingCorrelation" aria-label="Quick Ping correlation" type="text" readonly /></label>
        <button type="button" data-testid="integer-quick-ping-copy-correlation" @click="copyQuickPingCorrelation">复制关联编号</button>
      </div>
      <p v-if="quickPingCorrelationStatus" role="status">{{ quickPingCorrelationStatus }}</p>
      <p v-if="quickPingWitness" data-testid="integer-quick-ping-witness" role="status">
        完成证据：{{ { PERSISTED: '已保存', UNCONFIRMED: '未确认', NOT_REQUESTED: '未请求' }[quickPingWitness] }}；历史读取仍需独立授权。
      </p>
      <p v-if="quickPingError" data-testid="integer-quick-ping-error" role="alert">{{ quickPingError }}</p>
      <V2QuickPingHistorySummary v-if="quickPingFacts.length && quickPingState === 'completed'" data-testid="integer-quick-ping-history"
        :facts="quickPingFacts" :target-label="targetLabel(quickPingTarget)" />
      <p v-else-if="quickPingState === 'completed'">没有历史样本</p>
    </section>
    <section v-if="productSurface && persistentReadOnly" class="integer-quick-ping prior-history" aria-label="V2 Quick Ping 已批准历史">
      <header class="quick-ping-header">
        <div>
          <h2>prior-run History</h2>
          <span>只读取 Host 已签发的持久范围，Renderer 不创建授权</span>
        </div>
        <span data-testid="integer-quick-ping-prior-history-state" role="status">状态：{{ priorHistoryStateLabel }}</span>
      </header>
      <div class="quick-ping-history-query">
        <label>粘贴关联编号（只填入 IDs）<input v-model="priorHistoryCorrelationInput" aria-label="prior history correlation" type="text" maxlength="128" /></label>
        <button type="button" data-testid="integer-quick-ping-fill-correlation" :disabled="!priorHistoryCanQuery" @click="fillPriorQuickPingCorrelation">填入 IDs</button>
      </div>
      <p v-if="priorHistoryCorrelationStatus" role="status">{{ priorHistoryCorrelationStatus }}</p>
      <form class="quick-ping-history-query" @submit.prevent="queryPriorQuickPingHistory()">
        <label>Prior Launch ID <input v-model="priorHistoryPriorLaunchId" aria-label="prior launch ID" type="text" inputmode="text" maxlength="32" /></label>
        <label>Task ID <input v-model="priorHistoryTaskId" aria-label="prior task ID" type="text" inputmode="numeric" maxlength="19" /></label>
        <label>Session ID <input v-model="priorHistorySessionId" aria-label="prior session ID" type="text" inputmode="numeric" maxlength="19" /></label>
        <label>接收起点（含，可选）<input v-model="priorHistoryReceivedFrom" aria-label="prior history received from" type="text" maxlength="32" placeholder="2026-12-21T00:00:00Z" /></label>
        <label>接收终点（不含，可选）<input v-model="priorHistoryReceivedBefore" aria-label="prior history received before" type="text" maxlength="32" placeholder="2026-12-21T08:00:01+08:00" /></label>
        <button type="submit" :disabled="!priorHistoryCanQuery">查询持久历史</button>
        <button v-if="priorHistoryHasMore" type="button" :disabled="!priorHistoryCanNext" @click="loadNextPriorQuickPingHistory">下一页</button>
      </form>
      <p class="quick-ping-identifiers">接收时间可全部留空，或成对填写带 Z / ±HH:MM 偏移的 RFC3339 时间。以实际绝对时间筛选。</p>
      <p v-if="priorHistoryScope" class="quick-ping-identifiers">
        Prior Launch {{ priorHistoryScope.priorLaunchId }} · Task {{ priorHistoryScope.taskId }} · Session {{ priorHistoryScope.sessionId }}
      </p>
      <p v-if="priorHistoryScope?.receivedFrom" class="quick-ping-identifiers" data-testid="integer-quick-ping-prior-history-range">
        本次查询接收时间：[{{ priorHistoryScope.receivedFrom }}, {{ priorHistoryScope.receivedBefore }})
      </p>
      <p v-if="priorHistoryError" data-testid="integer-quick-ping-prior-history-error" role="alert">{{ priorHistoryError }}</p>
      <V2QuickPingHistorySummary v-if="priorHistoryFacts.length && priorHistoryState === 'loaded'" data-testid="integer-quick-ping-prior-history-table"
        :facts="priorHistoryFacts" :target-label="targetLabel(priorHistoryTarget)" :has-more="priorHistoryHasMore" :filtered="Boolean(priorHistoryScope?.receivedFrom)" />
      <p v-else-if="priorHistoryState === 'loaded'">{{ priorHistoryScope?.receivedFrom ? '已批准的持久历史中没有符合时间范围的样本' : '没有已批准的持久历史样本' }}</p>
    </section>
    <details class="catalog-organizations">
      <summary>组织结构{{ persistentReadOnly ? '（只读）' : '' }}</summary>
      <el-alert v-if="organizationError" :title="organizationError" type="error" :closable="false" />
      <ul v-else>
        <li v-for="organization in organizations" :key="String(organization.org_id)">
          {{ organization.name }} · {{ organization.kind }} · {{ organization.org_id }}
          <span v-if="organization.parent_org_id !== null">（上级 {{ organization.parent_org_id }}）</span>
        </li>
      </ul>
      <el-button v-if="nextOrganization !== null" :loading="organizationLoading" @click="loadNextOrganization">下一页</el-button>
    </details>
    <form class="catalog-search" @submit.prevent="submitSearch">
      <label>查询字段 <select v-model="searchField" aria-label="查询字段">
        <option value="name">设备名称</option>
        <option value="device_id">设备 ID（精确）</option>
      </select></label>
      <label>关键词 <input v-model="searchInput" aria-label="设备查询关键词" type="search" maxlength="100" /></label>
      <button type="submit">查询</button>
      <button type="button" @click="clearSearch">清除查询</button>
      <span v-if="activeSearch">当前查询：{{ activeSearch.value }}</span>
      <span v-if="searchError" role="alert">{{ searchError }}</span>
    </form>
    <V2SwitchBatchPanel v-if="productSurface" :site-id="expectedSiteId" :launch-id="expectedLaunchId" :rows="rows" @finished="refreshSwitchCurrentAfterBatch" />
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div v-else v-loading="loading && loaded" class="table-host">
      <el-skeleton v-if="loading && !loaded" :rows="6" animated />
      <el-empty v-else-if="!rows.length" :description="emptyText" />
      <NcDataTable
        v-else
        table-id="v2-integer-device-catalog"
        route-key="/network/devices"
        :data="rows"
        :columns="columns"
        row-key="device_id"
        height="100%"
        :show-column-settings="false"
      >
        <template #cell-name="{ row }">
          <button type="button" class="detail-link" :disabled="loading" :aria-expanded="selectedDevice === row.device_id"
            @click="loadDetail(row.device_id)">{{ row.name }}</button>
        </template>
      </NcDataTable>
    </div>
    <section v-if="selectedDevice" class="device-detail" :aria-label="`设备详情${persistentReadOnly ? '（只读）' : ''}`">
      <header class="detail-header">
        <h2>设备详情{{ persistentReadOnly ? '（只读）' : '' }}</h2>
        <button type="button" @click="closeDetail">关闭详情</button>
        <button v-if="!persistentReadOnly && detail && !detail.device.retired" type="button" @click="openEditEditor">编辑设备</button>
        <button v-if="!persistentReadOnly && detail && !detail.device.retired" type="button" :disabled="editorSaving" @click="retireSelectedDevice">退休设备</button>
      </header>
      <p v-if="detailLoading" role="status">正在读取设备详情…</p>
      <p v-if="detailError" role="alert">{{ detailError }}</p>
      <template v-if="detail">
        <p>{{ detail.device.name }} · {{ detail.device.kind }} · ID {{ detail.device.device_id }}</p>
        <p v-if="detail.controller_id !== null">关联 AC ID：{{ detail.controller_id }}</p>
        <h3>管理地址</h3>
        <p v-if="!detail.addresses.items.length">无管理地址记录</p>
        <ul v-else>
          <li v-for="item in detail.addresses.items" :key="String(item.address_id)">
            {{ item.role === 'PRIMARY' ? '主用（PRIMARY）' : item.role === 'BACKUP' ? '备用（BACKUP）' : item.role }}：{{ item.address }}
          </li>
        </ul>
        <button v-if="detail.addresses.has_more" type="button" :disabled="detailLoading"
          @click="loadDetail(selectedDevice, 'addresses')">地址下一页</button>
        <V2SwitchLldpPanel
          v-if="productSurface && detail.device.kind === 'switch' && !detail.device.retired"
          :site-id="detail.site_id" :launch-id="detail.launch_id" :device-id="detail.device.device_id"
          :addresses="detail.addresses.items" :refresh-token="switchBatchRefreshToken" />
        <h3>端口</h3>
        <p v-if="!detail.ports.items.length">无端口记录</p>
        <ul v-else>
          <li v-for="port in detail.ports.items" :key="String(port.port_id)">{{ port.name }} · ID {{ port.port_id }}</li>
        </ul>
        <button v-if="detail.ports.has_more" type="button" :disabled="detailLoading"
          @click="loadDetail(selectedDevice, 'ports')">端口下一页</button>
      </template>
    </section>
    <section v-if="!persistentReadOnly && editorOpen" class="device-editor" aria-label="V2 设备编辑">
      <header class="detail-header">
        <h2>{{ editorDeviceId ? '编辑设备' : '新增设备' }}</h2>
        <button type="button" @click="resetEditor">取消</button>
      </header>
      <form @submit.prevent="saveEditor">
        <label>设备名称 <input v-model="editorName" required maxlength="255" /></label>
        <label>设备类型
          <select v-model="editorKind">
            <option value="switch">交换机</option><option value="ac">AC</option><option value="mr">MR</option><option value="other">其他</option>
          </select>
        </label>
        <label>组织
          <select v-model="editorOrganization"><option value="">未关联组织</option><option v-for="organization in organizations" :key="String(organization.org_id)" :value="String(organization.org_id)">{{ organizationLabels.get(String(organization.org_id)) }}</option></select>
        </label>
        <label>主地址（可选） <input v-model="editorPrimaryAddress" :disabled="Boolean(editorDeviceId)" inputmode="url" maxlength="45" placeholder="IPv4 / IPv6" /></label>
        <label>备用地址（可选） <input v-model="editorBackupAddress" :disabled="Boolean(editorDeviceId)" inputmode="url" maxlength="45" placeholder="IPv4 / IPv6" /></label>
        <p v-if="editorDeviceId" class="editor-note">已有管理地址保持原身份；地址替换或删除需独立的安全生命周期操作。</p>
        <p v-if="editorError" role="alert">{{ editorError }}</p>
        <button type="submit" :disabled="editorSaving">{{ editorSaving ? '保存中…' : '保存设备' }}</button>
      </form>
    </section>
    <button v-if="!persistentReadOnly" type="button" class="device-create" @click="openCreateEditor">新增设备</button>
    <div v-if="loaded" class="catalog-pagination">
      <button type="button" :disabled="loading" @click="load()">返回首页</button>
      <button v-if="nextCursor !== null" type="button" :disabled="loading" @click="loadNext">下一页</button>
    </div>
    </template>
    <V2IntegerSyslogView
      v-else-if="productView === 'syslog'"
      :expected-site-id="expectedSiteId"
      :expected-launch-id="expectedLaunchId"
      :approved-history-scope="approvedSyslogHistoryScope"
    />
  </section>
</template>

<style scoped>
.v2-integer-device-management { display: flex; flex-direction: column; width: 100%; height: 100%; min-width: 0; min-height: 0; gap: 16px; }
.heading { display: flex; align-items: center; justify-content: space-between; min-height: 44px; }
.heading h1 { margin: 0; }
.site { color: var(--nc-text-muted); font-size: 13px; }
.product-navigation { display: flex; gap: 4px; border-bottom: 1px solid var(--el-border-color-lighter); }
.product-navigation button { min-height: 34px; padding: 0 12px; border: 0; border-bottom: 2px solid transparent; background: transparent; color: var(--nc-text-muted); cursor: pointer; }
.product-navigation button[aria-selected='true'] { border-bottom-color: var(--el-color-primary); color: var(--el-color-primary); }
.catalog-pagination, .catalog-search { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.table-host { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.table-host :deep(.nc-data-table) { flex: 1; min-height: 0; }
.detail-link { color: var(--el-color-primary); text-decoration: underline; background: none; border: 0; cursor: pointer; text-align: left; }
.device-detail { max-height: 38%; overflow: auto; padding: 12px; border: 1px solid var(--el-border-color); }
.detail-header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.detail-header h2 { margin: 0; font-size: 16px; }
.integer-quick-ping { display: flex; flex-direction: column; gap: 8px; padding: 12px; border: 1px solid var(--el-border-color); }
.quick-ping-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.quick-ping-header h2 { margin: 0; font-size: 16px; }
.quick-ping-header span, .quick-ping-identifiers { color: var(--nc-text-muted); font-size: 13px; }
.integer-quick-ping p { margin: 0; }
.quick-ping-history-query { display: flex; align-items: end; flex-wrap: wrap; gap: 8px; }
.quick-ping-history-query label { display: flex; flex-direction: column; gap: 3px; color: var(--nc-text-muted); font-size: 12px; }
.quick-ping-history-query input { min-width: 160px; padding: 5px 7px; border: 1px solid var(--el-border-color); border-radius: 4px; }
.quick-ping-history-query label:first-child input { min-width: 260px; }
.prior-history caption { padding: 4px 8px; color: var(--nc-text-muted); text-align: left; }
</style>
