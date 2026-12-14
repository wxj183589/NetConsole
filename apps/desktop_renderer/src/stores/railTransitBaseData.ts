import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'

import { apiErrorDetail, getHealth, type ApiErrorDetail } from '../api/client'
import { getTracksideApPlan } from '../api/tracksideApBusiness'
import {
  applyRailTransitImport,
  clearRailTransitBaseData,
  getRailTransitBaseDataClearPreview,
  getRailTransitBaseDataEditSnapshot,
  getRailTransitBaseDataEditSession,
  getRailTransitSummary,
  getRailTransitImportPolicies,
  getStationSourcePreview,
  listRailTransitImportChanges,
  listRailTransitImportOperations,
  listDataQualityIssueGroups,
  listRelations,
  listSections,
  listStations,
  listTracksideAps,
  listTrains,
  listVehicleMrs,
  previewRailTransitImport,
  previewSectionGeneration,
  previewStationTemplate,
  rollbackRailTransitImport,
  saveRailTransitBaseDataChanges,
  validateRailTransitBaseDataChanges,
} from '../api/railTransitBaseData'
import type {
  BaseDataChange,
  BaseDataClearPreview,
  BaseDataClearResult,
  BaseDataEditSession,
  BaseDataEditScope,
  BaseDataEditSnapshot,
  BaseDataSaveResult,
  BaseDataValidationResult,
  DataQualityIssue,
  DataQualityEntityGroup,
  ImportChange,
  ImportOperation,
  ImportPolicyStatus,
  ImportPreviewResult,
  MergeFieldDecision,
  RailTransitSummary,
  Relation,
  Section,
  SectionGenerationPreview,
  Station,
  StationSourcePreview,
  StationTemplatePreview,
  TracksideAp,
  Train,
  VehicleMr,
} from '../types/railTransitBaseData'
import type { TracksideApPlanRow } from '../types/tracksideApBusiness'

type RefreshDomain = 'summary' | 'static' | 'runtime' | 'governance' | 'health'
type RefreshEndpointKey =
  | 'summary'
  | 'stations'
  | 'sections'
  | 'tracksideApPlan'
  | 'issueGroups'
  | 'tracksideAps'
  | 'trains'
  | 'vehicleMrs'
  | 'relations'
  | 'importPolicies'
  | 'importOperations'
  | 'editSession'
  | 'editSnapshot'
  | 'health'

export function isBaseDataRefreshAbort(cause: unknown): boolean {
  return (cause instanceof Error && cause.name === 'AbortError')
    || (typeof cause === 'object' && cause !== null && 'code' in cause && cause.code === 'REQUEST_ABORTED')
}

export interface BaseDataRefreshError extends ApiErrorDetail {
  key: RefreshEndpointKey
  domain: RefreshDomain
  label: string
  failedAt: string
  retainedLastSuccess: boolean
  consecutiveFailures: number
  lastSuccessfulAt: string
}

const REFRESH_ENDPOINTS: Record<RefreshEndpointKey, {
  domain: RefreshDomain
  label: string
  path: string
}> = {
  summary: { domain: 'summary', label: '基础资料总览', path: '/api/rail-transit/base-data/summary' },
  stations: { domain: 'static', label: '站点资料', path: '/api/rail-transit/base-data/stations' },
  sections: { domain: 'static', label: '区间资料', path: '/api/rail-transit/base-data/sections' },
  tracksideApPlan: { domain: 'static', label: '轨旁 AP 规划', path: '/api/rail-transit/trackside-ap-business/plan' },
  issueGroups: { domain: 'static', label: '数据质量问题', path: '/api/rail-transit/base-data/issues/groups' },
  tracksideAps: { domain: 'static', label: '轨旁 AP', path: '/api/rail-transit/base-data/aps' },
  trains: { domain: 'runtime', label: '列车资料', path: '/api/rail-transit/base-data/trains' },
  vehicleMrs: { domain: 'runtime', label: '车载 MR', path: '/api/rail-transit/base-data/mrs' },
  relations: { domain: 'runtime', label: '关联运行状态', path: '/api/rail-transit/base-data/relations' },
  importPolicies: { domain: 'governance', label: '导入策略', path: '/api/rail-transit/base-data/import-policies' },
  importOperations: { domain: 'governance', label: '导入审计', path: '/api/rail-transit/base-data/import-operations' },
  editSession: { domain: 'governance', label: '编辑会话', path: '/api/rail-transit/base-data/revision' },
  editSnapshot: { domain: 'governance', label: '完整编辑快照', path: '/api/rail-transit/base-data/edit-snapshot' },
  health: { domain: 'health', label: 'Backend 健康检查', path: '/api/health' },
}
const SUMMARY_ENDPOINTS: RefreshEndpointKey[] = ['summary']
const STATIC_ENDPOINTS: RefreshEndpointKey[] = ['stations', 'sections', 'tracksideApPlan', 'tracksideAps']
const QUALITY_ENDPOINTS: RefreshEndpointKey[] = ['issueGroups']
const RUNTIME_ENDPOINTS: RefreshEndpointKey[] = ['trains', 'vehicleMrs', 'relations']
const GOVERNANCE_ENDPOINTS: RefreshEndpointKey[] = ['importPolicies', 'importOperations', 'editSession', 'editSnapshot']
const CORE_ENDPOINTS: RefreshEndpointKey[] = ['summary', 'stations', 'sections', 'tracksideApPlan', 'tracksideAps']

export const useRailTransitBaseDataStore = defineStore('rail-transit-base-data', () => {
  const summary = ref<RailTransitSummary | null>(null)
  const editSession = ref<BaseDataEditSession | null>(null)
  const editSnapshot = ref<BaseDataEditSnapshot | null>(null)
  const stations = ref<Station[]>([])
  const sections = ref<Section[]>([])
  const tracksideApPlans = ref<TracksideApPlanRow[]>([])
  const aps = ref<TracksideAp[]>([])
  const trains = ref<Train[]>([])
  const mrs = ref<VehicleMr[]>([])
  const issues = ref<DataQualityIssue[]>([])
  const issueGroups = ref<DataQualityEntityGroup[]>([])
  const relations = ref<Relation[]>([])
  const apTotal = ref(0)
  const trainTotal = ref(0)
  const mrTotal = ref(0)
  const issueTotal = ref(0)
  const issueGroupTotal = ref(0)
  const issueCodeCounts = ref<Record<string, number>>({})
  const importPreview = ref<ImportPreviewResult | null>(null)
  const stationSourcePreview = ref<StationSourcePreview | null>(null)
  const stationTemplatePreview = ref<StationTemplatePreview | null>(null)
  const sectionGenerationPreview = ref<SectionGenerationPreview | null>(null)
  const importPolicies = ref<ImportPolicyStatus | null>(null)
  const importOperations = ref<ImportOperation[]>([])
  const importChanges = ref<ImportChange[]>([])
  const selectedOperationId = ref('')
  const selectedFileName = ref('')
  const loading = ref(false)
  const previewLoading = ref(false)
  const stationSourceLoading = ref(false)
  const sectionGenerationLoading = ref(false)
  const applyLoading = ref(false)
  const endpointErrors = reactive<Partial<Record<RefreshEndpointKey, BaseDataRefreshError>>>({})
  const endpointFailureCounts = reactive<Record<RefreshEndpointKey, number>>(
    Object.fromEntries(Object.keys(REFRESH_ENDPOINTS).map((key) => [key, 0])) as Record<RefreshEndpointKey, number>,
  )
  const endpointLastSuccessfulAt = reactive<Record<RefreshEndpointKey, string>>(
    Object.fromEntries(Object.keys(REFRESH_ENDPOINTS).map((key) => [key, ''])) as Record<RefreshEndpointKey, string>,
  )
  const healthError = ref<BaseDataRefreshError | null>(null)
  const backendState = ref<'unknown' | 'online' | 'offline'>('unknown')
  const summaryError = computed(() => endpointErrors.summary || null)
  const staticError = computed(() => errorsFor([...STATIC_ENDPOINTS, 'issueGroups']))
  const runtimeError = computed(() => errorsFor(RUNTIME_ENDPOINTS))
  const governanceError = computed(() => errorsFor(GOVERNANCE_ENDPOINTS))
  const refreshErrors = computed(() => [
    ...errorsFor([...SUMMARY_ENDPOINTS, ...STATIC_ENDPOINTS, ...QUALITY_ENDPOINTS, ...RUNTIME_ENDPOINTS, ...GOVERNANCE_ENDPOINTS]),
    ...(healthError.value ? [healthError.value] : []),
  ])
  const backendOffline = computed(() => backendState.value === 'offline')
  const failures = computed(() => Math.max(0, ...Object.values(endpointFailureCounts)))
  const error = computed(() => {
    if (backendOffline.value) return 'Backend 连接中断，请重试。'
    if (refreshErrors.value.length) return '部分基础资料刷新失败，已保留最后成功数据。'
    return ''
  })
  const apFilters = reactive({ query: '', station: '', section: '', line_side: '', uplink_switch: '', uplink_port: '', build_phase: '', source_type: '', location_class: '', has_issue_values: [] as string[], page: 1, page_size: 50, sort_by: 'station_switch_port', sort_order: 'asc' })
  const mrFilters = reactive({ query: '', train: '', mr_roles: [] as string[], has_issue: undefined as boolean | undefined, page: 1, page_size: 50, sort_by: 'train_no', sort_order: 'asc' })
  const issueFilters = reactive({ query: '', blocking_values: [] as string[], needs_confirmation_values: [] as string[], page: 1, page_size: 50 })
  type DomainRequest = { key: string; promise: Promise<void> }
  type EndpointRequest = { generation: number; id: number; queryKey: string; controller: AbortController; promise: Promise<boolean> }
  let summaryRequest: DomainRequest | null = null
  let runtimeRequest: DomainRequest | null = null
  let staticRequest: DomainRequest | null = null
  let healthProbe: Promise<void> | null = null
  let refreshGeneration = 0
  let nextRequestId = 0
  const endpointRequests = new Map<RefreshEndpointKey, EndpointRequest>()

  function refreshSummary(probeBackend = true): Promise<void> {
    if (summaryRequest?.key === '') return summaryRequest.promise
    const generation = refreshGeneration
    const promise = (async () => {
      await refreshEndpoint('summary', getRailTransitSummary, (value) => { summary.value = value })
      if (probeBackend && generation === refreshGeneration) await evaluateBackendReachability()
    })()
    summaryRequest = { key: '', promise }
    void promise.then(() => { if (summaryRequest?.promise === promise) summaryRequest = null }, () => { if (summaryRequest?.promise === promise) summaryRequest = null })
    return promise
  }

  function refreshRuntime(probeBackend = true): Promise<void> {
    const filters = { ...mrFilters, mr_roles: [...mrFilters.mr_roles] }
    const key = JSON.stringify(filters)
    if (runtimeRequest?.key === key) return runtimeRequest.promise
    const generation = refreshGeneration
    const promise = (async () => {
      await Promise.all([
        refreshEndpoint('trains', (signal) => listTrains({ page: 1, page_size: 100 }, signal), (page) => {
          trains.value = page.items
          trainTotal.value = page.total
        }, JSON.stringify({ page: 1, page_size: 100 })),
        refreshEndpoint('vehicleMrs', (signal) => listVehicleMrs(filters, signal), (page) => {
          mrs.value = page.items
          mrTotal.value = page.total
        }, key),
        refreshEndpoint('relations', (signal) => listRelations({ page: 1, page_size: 100 }, signal), (page) => {
          relations.value = page.items
        }, JSON.stringify({ page: 1, page_size: 100 })),
      ])
      if (probeBackend && generation === refreshGeneration) await evaluateBackendReachability()
    })()
    runtimeRequest = { key, promise }
    void promise.then(() => { if (runtimeRequest?.promise === promise) runtimeRequest = null }, () => { if (runtimeRequest?.promise === promise) runtimeRequest = null })
    return promise
  }

  function refreshStatic(probeBackend = true): Promise<void> {
    const filters = { ...apFilters, has_issue_values: [...apFilters.has_issue_values] }
    const key = JSON.stringify(filters)
    if (staticRequest?.key === key) return staticRequest.promise
    const generation = refreshGeneration
    const promise = (async () => {
      await Promise.all([
        refreshEndpoint('stations', (signal) => listStations({ page: 1, page_size: 200 }, signal), (page) => {
          stations.value = page.items
        }, JSON.stringify({ page: 1, page_size: 200 })),
        refreshEndpoint('sections', (signal) => listSections({ page: 1, page_size: 200 }, signal), (page) => {
          sections.value = page.items
        }, JSON.stringify({ page: 1, page_size: 200 })),
        refreshEndpoint('tracksideApPlan', getTracksideApPlan, (plan) => {
          tracksideApPlans.value = plan.items
        }),
        refreshEndpoint('tracksideAps', (signal) => listTracksideAps(filters, signal), (page) => {
          aps.value = page.items
          apTotal.value = page.total
        }, key),
      ])
      if (probeBackend && generation === refreshGeneration) await evaluateBackendReachability()
    })()
    staticRequest = { key, promise }
    void promise.then(() => { if (staticRequest?.promise === promise) staticRequest = null }, () => { if (staticRequest?.promise === promise) staticRequest = null })
    return promise
  }

  async function manualRefresh(): Promise<void> {
    const generation = refreshGeneration
    loading.value = true
    try {
      await Promise.all([refreshSummary(false), refreshStatic(false)])
      if (generation === refreshGeneration) await evaluateBackendReachability()
    }
    finally { if (generation === refreshGeneration) loading.value = false }
  }

  async function previewImport(file: File): Promise<void> {
    previewLoading.value = true
    selectedFileName.value = file.name
    try {
      importPreview.value = await previewRailTransitImport(file)
    } catch (cause) {
      throw cause
    } finally { previewLoading.value = false }
  }

  async function refreshStationSourcePreview(): Promise<StationSourcePreview> {
    stationSourceLoading.value = true
    try {
      stationSourcePreview.value = await getStationSourcePreview()
      return stationSourcePreview.value
    } catch (cause) {
      throw cause
    } finally { stationSourceLoading.value = false }
  }

  async function previewStationTemplateFile(file: File): Promise<StationTemplatePreview> {
    previewLoading.value = true
    selectedFileName.value = file.name
    try {
      stationTemplatePreview.value = await previewStationTemplate(file)
      return stationTemplatePreview.value
    } catch (cause) {
      throw cause
    } finally { previewLoading.value = false }
  }

  async function previewSectionsFromDraft(
    metadata: {
      main_path_code: string
      increasing_direction_name: string
      decreasing_direction_name: string
      increasing_direction_line_side: string
      decreasing_direction_line_side: string
    },
    stations: Station[],
    currentSections: Section[],
  ): Promise<SectionGenerationPreview> {
    if (!editSession.value) await refreshEditSession()
    sectionGenerationLoading.value = true
    try {
      sectionGenerationPreview.value = await previewSectionGeneration({
        site_id: editSession.value!.site_id,
        base_revision: editSession.value!.base_revision,
        line_metadata: metadata,
        stations,
        current_sections: currentSections,
      })
      return sectionGenerationPreview.value
    } catch (cause) {
      throw cause
    } finally {
      sectionGenerationLoading.value = false
    }
  }

  async function refreshImportGovernance(): Promise<void> {
    const generation = refreshGeneration
    await Promise.all([
      refreshEndpoint('importPolicies', getRailTransitImportPolicies, (value) => { importPolicies.value = value }),
      refreshEndpoint('importOperations', listRailTransitImportOperations, (value) => { importOperations.value = value }),
      refreshEndpoint('editSession', getRailTransitBaseDataEditSession, (value) => { editSession.value = value }),
    ])
    if (generation === refreshGeneration) await evaluateBackendReachability()
  }

  async function refreshEditSession(): Promise<BaseDataEditSession> {
    try {
      let value: BaseDataEditSession | undefined
      const ok = await refreshEndpoint(
        'editSession',
        getRailTransitBaseDataEditSession,
        (next) => { value = next; editSession.value = next },
        '',
        true,
      )
      if (ok && value) return value
      throw refreshAbortError()
    } catch (cause) {
      if (!isBaseDataRefreshAbort(cause)) await evaluateBackendReachability()
      throw cause
    }
  }

  async function refreshEditSnapshot(scope: BaseDataEditScope = 'all'): Promise<BaseDataEditSnapshot> {
    try {
      let value: BaseDataEditSnapshot | undefined
      const ok = await refreshEndpoint(
        'editSnapshot',
        (signal) => getRailTransitBaseDataEditSnapshot(scope, signal),
        (next) => {
          value = next
          editSnapshot.value = next
          editSession.value = {
            site_id: next.site_id,
            base_revision: next.base_revision,
            loaded_at: next.loaded_at,
            can_write: next.can_write,
            write_scope: next.write_scope,
            storage_mode: next.storage_mode,
            write_denial_code: next.write_denial_code,
            write_denial_reason: next.write_denial_reason,
          }
        },
        scope,
        true,
      )
      if (ok && value) return value
      throw refreshAbortError()
    } catch (cause) {
      if (!isBaseDataRefreshAbort(cause)) await evaluateBackendReachability()
      throw cause
    }
  }

  async function previewClearAll(): Promise<BaseDataClearPreview> {
    return getRailTransitBaseDataClearPreview()
  }

  async function clearAll(preview: BaseDataClearPreview): Promise<BaseDataClearResult> {
    const result = await clearRailTransitBaseData({
      site_id: preview.site_id,
      base_revision: preview.base_revision,
      explicit_confirmation: true,
    })
    editSession.value = editSession.value
      ? { ...editSession.value, base_revision: result.revision, loaded_at: new Date().toISOString() }
      : null
    return result
  }

  async function validateChanges(scope: BaseDataEditScope, baseRevision: string, changes: BaseDataChange[]): Promise<BaseDataValidationResult> {
    if (!editSession.value) await refreshEditSession()
    return validateRailTransitBaseDataChanges({
      site_id: editSession.value!.site_id,
      base_revision: baseRevision,
      scope,
      changes,
    })
  }

  async function refreshStationBaseData(): Promise<void> {
    const generation = refreshGeneration
    await Promise.all([
      refreshEndpoint('stations', (signal) => listStations({ page: 1, page_size: 200 }, signal), (page) => {
        stations.value = page.items
      }, JSON.stringify({ page: 1, page_size: 200 })),
      refreshEndpoint('sections', (signal) => listSections({ page: 1, page_size: 200 }, signal), (page) => {
        sections.value = page.items
      }, JSON.stringify({ page: 1, page_size: 200 })),
    ])
    if (generation === refreshGeneration) await evaluateBackendReachability()
  }

  async function refreshTracksideApBaseData(): Promise<void> {
    const filters = { ...apFilters, has_issue_values: [...apFilters.has_issue_values] }
    const generation = refreshGeneration
    await refreshEndpoint('tracksideAps', (signal) => listTracksideAps(filters, signal), (page) => {
      aps.value = page.items
      apTotal.value = page.total
    }, JSON.stringify(filters))
    if (generation === refreshGeneration) await evaluateBackendReachability()
  }

  async function refreshTracksideApPlanningData(): Promise<void> {
    const generation = refreshGeneration
    await refreshEndpoint('tracksideApPlan', getTracksideApPlan, (plan) => {
      tracksideApPlans.value = plan.items
    })
    if (generation === refreshGeneration) await evaluateBackendReachability()
  }

  async function refreshQuality(): Promise<void> {
    const filters = { ...issueFilters, blocking_values: [...issueFilters.blocking_values], needs_confirmation_values: [...issueFilters.needs_confirmation_values] }
    const generation = refreshGeneration
    await refreshEndpoint('issueGroups', (signal) => listDataQualityIssueGroups(filters, signal), (page) => {
      issueGroups.value = page.items
      issues.value = page.items.flatMap((item) => item.issues)
      issueTotal.value = page.issue_total
      issueGroupTotal.value = page.total
      issueCodeCounts.value = page.code_counts
    }, JSON.stringify(filters))
    if (generation === refreshGeneration) await evaluateBackendReachability()
  }

  async function refreshVehicleBaseData(): Promise<void> {
    const filters = { ...mrFilters, mr_roles: [...mrFilters.mr_roles] }
    const generation = refreshGeneration
    await Promise.all([
      refreshEndpoint('trains', (signal) => listTrains({ page: 1, page_size: 100 }, signal), (page) => {
        trains.value = page.items
        trainTotal.value = page.total
      }, JSON.stringify({ page: 1, page_size: 100 })),
      refreshEndpoint('vehicleMrs', (signal) => listVehicleMrs(filters, signal), (page) => {
        mrs.value = page.items
        mrTotal.value = page.total
      }, JSON.stringify(filters)),
    ])
    if (generation === refreshGeneration) await evaluateBackendReachability()
  }

  async function saveChanges(scope: BaseDataEditScope, baseRevision: string, changes: BaseDataChange[]): Promise<BaseDataSaveResult> {
    if (!editSession.value) await refreshEditSession()
    const result = await saveRailTransitBaseDataChanges({
      site_id: editSession.value!.site_id,
      base_revision: baseRevision,
      scope,
      changes,
      explicit_confirmation: true,
    })
    editSession.value = { ...editSession.value!, base_revision: result.revision, loaded_at: new Date().toISOString() }
    return result
  }

  function canApplyImport(): boolean {
    const policy = importPolicies.value
    return Boolean(policy?.feature_enabled && policy.write_enabled
      && (policy.write_scope === 'copy_validation' ? policy.copy_write_authorized : policy.real_write_authorized))
  }

  async function applyImport(decisions: MergeFieldDecision[]): Promise<string> {
    const preview = importPreview.value
    if (!preview?.merge_plan || !canApplyImport()) throw new Error('基础资料写入未授权')
    applyLoading.value = true
    try {
      const result = await applyRailTransitImport({
        preview_id: preview.preview_id,
        site_id: preview.merge_plan.site_id,
        explicit_confirmation: true,
        decisions,
        expected_database_sha256: preview.database_hash,
      })
      await refreshImportGovernance().catch(() => undefined)
      return result.operation_id
    } finally { applyLoading.value = false }
  }

  async function selectImportOperation(operationId: string): Promise<void> {
    selectedOperationId.value = operationId
    importChanges.value = await listRailTransitImportChanges(operationId)
  }

  async function rollbackImport(operationId: string): Promise<void> {
    if (!importPolicies.value?.rollback_enabled || !canApplyImport()) throw new Error('基础资料回滚未授权')
    applyLoading.value = true
    try {
      await rollbackRailTransitImport(operationId)
      await refreshImportGovernance().catch(() => undefined)
      if (selectedOperationId.value === operationId) {
        await selectImportOperation(operationId).catch(() => undefined)
      }
    } finally { applyLoading.value = false }
  }

  function applyApFilters(): void { apFilters.page = 1; void refreshTracksideApBaseData() }
  function setApPage(page: number): void { apFilters.page = page; void refreshTracksideApBaseData() }
  function applyMrFilters(): void { mrFilters.page = 1; void refreshRuntime() }
  function setMrPage(page: number): void { mrFilters.page = page; void refreshRuntime() }
  function applyIssueFilters(): void { issueFilters.page = 1; void refreshQuality() }
  function setIssuePage(page: number): void { issueFilters.page = page; void refreshQuality() }

  function cancelRefreshes(): void {
    refreshGeneration += 1
    for (const request of endpointRequests.values()) request.controller.abort()
    endpointRequests.clear()
    summaryRequest = null
    runtimeRequest = null
    staticRequest = null
    healthProbe = null
    loading.value = false
  }

  function errorsFor(keys: RefreshEndpointKey[]): BaseDataRefreshError[] {
    return keys.flatMap((key) => endpointErrors[key] ? [endpointErrors[key]!] : [])
  }

  function refreshError(key: RefreshEndpointKey, cause: unknown): BaseDataRefreshError {
    const endpoint = REFRESH_ENDPOINTS[key]
    return {
      key,
      domain: endpoint.domain,
      label: endpoint.label,
      failedAt: new Date().toISOString(),
      retainedLastSuccess: Boolean(endpointLastSuccessfulAt[key]),
      consecutiveFailures: endpointFailureCounts[key],
      lastSuccessfulAt: endpointLastSuccessfulAt[key],
      ...apiErrorDetail(cause, endpoint.path),
    }
  }

  async function refreshEndpoint<T>(
    key: RefreshEndpointKey,
    request: (signal: AbortSignal) => Promise<T>,
    apply: (value: T) => void,
    queryKey = '',
    throwOnFailure = false,
  ): Promise<boolean> {
    const generation = refreshGeneration
    const existing = endpointRequests.get(key)
    if (existing && existing.generation === generation && existing.queryKey === queryKey) return existing.promise
    existing?.controller.abort()
    const controller = new AbortController()
    const id = ++nextRequestId
    let promise!: Promise<boolean>
    promise = (async () => {
      try {
        const value = await request(controller.signal)
        const current = endpointRequests.get(key)
        if (generation !== refreshGeneration || current?.id !== id) return false
        apply(value)
        recordEndpointSuccess(key)
        return true
      } catch (cause) {
        const current = endpointRequests.get(key)
        if (isBaseDataRefreshAbort(cause) || controller.signal.aborted || generation !== refreshGeneration || current?.id !== id) return false
        recordEndpointFailure(key, cause)
        if (throwOnFailure) throw cause
        return false
      } finally {
        if (endpointRequests.get(key)?.id === id) endpointRequests.delete(key)
      }
    })()
    endpointRequests.set(key, { generation, id, queryKey, controller, promise })
    return promise
  }

  function refreshAbortError(): Error {
    const error = new Error('请求已取消')
    error.name = 'AbortError'
    return error
  }

  function recordEndpointSuccess(key: RefreshEndpointKey): void {
    endpointFailureCounts[key] = 0
    endpointLastSuccessfulAt[key] = new Date().toISOString()
    delete endpointErrors[key]
    if (!healthError.value) backendState.value = 'online'
  }

  function recordEndpointFailure(key: RefreshEndpointKey, cause: unknown): void {
    endpointFailureCounts[key] += 1
    const detail = refreshError(key, cause)
    endpointErrors[key] = detail
    if (detail.status > 0 && !healthError.value) {
      backendState.value = 'online'
    }
  }

  async function evaluateBackendReachability(): Promise<void> {
    const persistentTransportFailures = CORE_ENDPOINTS.filter((key) => {
      const detail = endpointErrors[key]
      return endpointFailureCounts[key] >= 3 && detail?.status === 0
    })
    const healthRecoveryRequired = Boolean(healthError.value)
    if (persistentTransportFailures.length < 2 && !healthRecoveryRequired) return
    if (!healthProbe) {
      const generation = refreshGeneration
      const probe = (async () => {
        const ok = await refreshEndpoint('health', getHealth, () => {
          backendState.value = 'online'
          healthError.value = null
        })
        if (!ok && generation === refreshGeneration) {
          backendState.value = 'offline'
          healthError.value = endpointErrors.health || null
        }
      })()
      healthProbe = probe
      void probe.then(() => { if (healthProbe === probe) healthProbe = null }, () => { if (healthProbe === probe) healthProbe = null })
    }
    await healthProbe
  }

  return {
    summary, editSession, editSnapshot, stations, sections, tracksideApPlans, aps, trains, mrs, issues, issueGroups, relations,
    apTotal, trainTotal, mrTotal, issueTotal, issueGroupTotal, issueCodeCounts, importPreview, stationSourcePreview, stationTemplatePreview, sectionGenerationPreview, importPolicies,
    importOperations, importChanges, selectedOperationId, selectedFileName,
    loading, previewLoading, stationSourceLoading, sectionGenerationLoading, applyLoading,
    failures, error, summaryError, staticError, runtimeError, governanceError, refreshErrors, backendOffline,
    apFilters, mrFilters, issueFilters,
    refreshSummary, refreshRuntime, refreshStatic, manualRefresh,
    refreshStationBaseData, refreshTracksideApBaseData, refreshTracksideApPlanningData, refreshQuality, refreshVehicleBaseData, cancelRefreshes,
    previewImport, refreshStationSourcePreview, previewStationTemplateFile, previewSectionsFromDraft,
    refreshImportGovernance, refreshEditSession, refreshEditSnapshot, previewClearAll, clearAll, validateChanges, saveChanges, canApplyImport, applyImport, selectImportOperation, rollbackImport,
    applyApFilters, setApPage, applyMrFilters, setMrPage, applyIssueFilters, setIssuePage,
  }
})
