import { computed, reactive, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import {
  getAcApDetail,
  getAcConfigDiff,
  getAcConfigSnapshot,
  getAcSummary,
  listAcAps,
  listAcConfigSnapshots,
} from '../api/acManagement'
import { cancelAcWebTask, deleteAcFitAps, getAcWebTask, getAcWebTasks, importAcFitApMetadata, recoverAcWebTasks, saveAcFitApMetadata, startAcFitApVerbose, startAcResourceRefresh } from '../api/acWebParity'
import type {
  AcAp,
  AcApDetail,
  AcApFilterOptions,
  AcConfigContent,
  AcConfigDiff,
  AcConfigSnapshot,
  AcManagementSummary,
  AcRadioStatusFilter,
} from '../types/acManagement'
import type { AcWebTask } from '../types/acWebParity'
import { activeSiteContext } from './siteContext'

const ACTIVE_TASK_KEY = 'netconsole.ac.active-task'
const ACTIVE_TASKS_KEY = 'netconsole.ac.active-tasks'
const ACTIVE_ACTION_TASK_KEY = 'netconsole.ac.active-action-task'
const ACTIVE_ACTION_TASK_SITE_KEY = 'netconsole.ac.active-action-task-site'
const TERMINAL_TASKS = new Set(['COMPLETED', 'FAILED', 'CANCELLED', 'ABORTED', 'STOPPED'])
const REFRESH_ACTIONS = new Set(['ac_info_refresh', 'ac_fit_ap_resources_refresh', 'ac_fit_ap_detail_refresh', 'ac_fit_ap_verbose_all_refresh', 'ac_fit_ap_verbose_selected_refresh', 'ac_fit_ap_optical_refresh', 'ac_fit_ap_delete_many', 'fit_ap_metadata_import', 'fit_ap_metadata_save'])
type RefreshDomain = 'summary' | 'aps' | 'detail' | 'snapshots' | 'config'
const emptyFilterOptions = (): AcApFilterOptions => ({ stations: [], sections: [], models: [], switches: [] })

export const useAcManagementStore = defineStore('ac-management', () => {
  const summary = ref<AcManagementSummary | null>(null)
  const aps = ref<AcAp[]>([])
  const filterOptions = ref<AcApFilterOptions>(emptyFilterOptions())
  const total = ref(0)
  const displayedApFilters = ref<ReturnType<typeof readApFilters> | null>(null)
  const selected = ref<AcApDetail | null>(null)
  const snapshots = ref<AcConfigSnapshot[]>([])
  const snapshotTotal = ref(0)
  const configContent = ref<AcConfigContent | null>(null)
  const configDiff = ref<AcConfigDiff | null>(null)
  const loading = ref(false)
  const detailLoading = ref(false)
  const configLoading = ref(false)
  const refreshFailureCounts = reactive<Record<RefreshDomain, number>>({ summary: 0, aps: 0, detail: 0, snapshots: 0, config: 0 })
  const refreshErrors = reactive<Record<RefreshDomain, string>>({ summary: '', aps: '', detail: '', snapshots: '', config: '' })
  const failures = computed(() => Math.max(...Object.values(refreshFailureCounts)))
  const operationError = ref('')
  const error = computed(() => [operationError.value, ...Object.values(refreshErrors)].filter(Boolean).join(' '))
  const refreshTasks = reactive<Record<string, AcWebTask>>({})
  const refreshTaskKeys = reactive<Record<string, string>>({})
  const refreshTaskSites = reactive<Record<string, string>>({})
  const refreshTaskOrder = ref<string[]>([])
  const actionTask = ref<AcWebTask | null>(null)
  const refreshStartingByKey = reactive<Record<string, boolean>>({})
  const refreshTask = computed(() => {
    for (const taskId of [...refreshTaskOrder.value].reverse()) {
      const task = refreshTasks[taskId]
      if (task && (!refreshTaskSites[taskId] || refreshTaskSites[taskId] === currentSiteId())) return task
    }
    return null
  })
  const refreshStarting = computed(() => Object.values(refreshStartingByKey).some(Boolean))
  const filters = reactive({
    ac_id: '',
    ap_group: '',
    ap_group_model: '',
    page: 1,
    page_size: 50,
    query: '',
    radio_status: '' as AcRadioStatusFilter | '',
    status: '',
    model: '',
    switch: '',
    optical_status: '',
    sort_by: 'topology',
    sort_order: 'asc' as 'asc' | 'desc',
  })
  const multiFilters = reactive({
    statuses: [] as string[],
    optical_statuses: [] as string[],
    models: [] as string[],
    switches: [] as string[],
  })
  function readApFilters() {
    return {
      query: filters.query,
      status: filters.status,
      radio_status: filters.radio_status || undefined,
      optical_status: filters.optical_status,
      ap_group: filters.ap_group,
      ap_group_model: filters.ap_group_model,
      model: filters.model,
      switch: filters.switch,
      statuses: [...multiFilters.statuses],
      optical_statuses: [...multiFilters.optical_statuses],
      models: [...multiFilters.models],
      switches: [...multiFilters.switches],
    }
  }

  let appliedApFilters = readApFilters()
  const snapshotPage = ref(1)
  const snapshotPageSize = ref(30)
  const snapshotType = ref('')
  let summaryBusy = false
  let apsBusy = false
  let detailBusy = false
  let detailRequestId = 0
  let apsRequestId = 0
  let snapshotBusy = false
  let snapshotRequestId = 0
  let polling = false
  let summaryTimer: number | null = null
  let apsTimer: number | null = null
  let detailTimer: number | null = null
  let snapshotTimer: number | null = null
  let taskTimer: number | null = null
  let actionTaskTimer: number | null = null
  let taskPollInFlight = false
  let siteGeneration = 0
  let persistedActiveTaskSnapshot = ''
  let actionTaskSiteId = ''
  let actionTaskGeneration = 0

  const activeAc = computed(() => filters.ac_id
    ? summary.value?.acs.find((item) => item.id === filters.ac_id)
    : summary.value?.acs[0])

  function operationKey(action: string, acId: string, target = ''): string {
    const siteId = String(activeSiteContext.value?.siteId || summary.value?.site_id || '').trim()
    return `${siteId}|${String(acId || '').trim()}|${String(action || '').trim()}|${String(target || '').trim()}`
  }

  function currentSiteId(): string {
    return String(activeSiteContext.value?.siteId || summary.value?.site_id || '').trim()
  }

  function taskKey(task: AcWebTask, target = ''): string {
    return operationKey(task.action, task.target_id || '', target)
  }

  function allActiveTaskIds(): string[] {
    return refreshTaskOrder.value.filter((taskId) => {
      const task = refreshTasks[taskId]
      return !!task && !TERMINAL_TASKS.has(task.status)
    })
  }

  function activeTaskIds(): string[] {
    return allActiveTaskIds().filter((taskId) => !refreshTaskSites[taskId] || refreshTaskSites[taskId] === currentSiteId())
  }

  function persistActiveTaskIds(): void {
    const active = allActiveTaskIds()
    const snapshot = JSON.stringify([...active].sort())
    if (snapshot === persistedActiveTaskSnapshot) return
    persistedActiveTaskSnapshot = snapshot
    if (active.length) {
      window.localStorage?.setItem(ACTIVE_TASK_KEY, active[active.length - 1])
      window.localStorage?.setItem(ACTIVE_TASKS_KEY, JSON.stringify(active))
    } else {
      window.localStorage?.removeItem(ACTIVE_TASK_KEY)
      window.localStorage?.removeItem(ACTIVE_TASKS_KEY)
    }
  }

  function rememberRefreshTask(task: AcWebTask, target = '', siteId = currentSiteId()): void {
    refreshTasks[task.task_id] = task
    refreshTaskKeys[task.task_id] = taskKey(task, target)
    refreshTaskSites[task.task_id] = siteId
    refreshTaskOrder.value = [...refreshTaskOrder.value.filter((id) => id !== task.task_id), task.task_id]
    persistActiveTaskIds()
  }

  function taskMatches(taskId: string, action: string, acId: string, target = ''): boolean {
    const task = refreshTasks[taskId]
    if (!task || task.action !== action || String(task.target_id || '') !== String(acId || '')) return false
    if (refreshTaskSites[taskId] && refreshTaskSites[taskId] !== currentSiteId()) return false
    if (!target) return true
    const key = refreshTaskKeys[taskId] || ''
    // A recovered task may not retain the AP target in localStorage. Keep the
    // same operation conservative until its terminal state is known.
    return !key || !key.split('|').at(-1) || key === operationKey(action, acId, target)
  }

  function refreshTaskTarget(taskId: string): string {
    return refreshTaskKeys[taskId]?.split('|').at(-1) || ''
  }

  function isRefreshTaskActive(action: string, acId = filters.ac_id, target = ''): boolean {
    return refreshTaskOrder.value.some((taskId) => {
      const task = refreshTasks[taskId]
      return !!task && !TERMINAL_TASKS.has(task.status) && taskMatches(taskId, action, acId, target)
    })
  }

  function isRefreshStarting(action: string, acId = filters.ac_id, target = ''): boolean {
    return !!refreshStartingByKey[operationKey(action, acId, target)]
  }

  function setRefreshStarting(action: string, acId: string, target: string, value: boolean): void {
    const key = operationKey(action, acId, target)
    if (value) refreshStartingByKey[key] = true
    else delete refreshStartingByKey[key]
  }

  async function refreshSummary(): Promise<void> {
    if (summaryBusy) return
    summaryBusy = true
    try {
      const nextSummary = await getAcSummary()
      const selectedStillAvailable = nextSummary.acs.some((item) => item.id === filters.ac_id)
      summary.value = nextSummary
      if (!selectedStillAvailable) {
        const nextAcId = nextSummary.acs[0]?.id || ''
        if (nextAcId !== filters.ac_id) setAcId(nextAcId)
      }
      recordSuccess('summary')
    } catch (cause) {
      recordFailure('summary', cause)
    } finally {
      summaryBusy = false
    }
  }

  async function refreshAps(force = false): Promise<void> {
    if (apsBusy && !force) return
    const requestId = ++apsRequestId
    apsBusy = true
    loading.value = !aps.value.length
    try {
      if (!filters.ac_id && summary.value) {
        aps.value = []
        filterOptions.value = emptyFilterOptions()
        total.value = 0
        selected.value = null
        recordSuccess('aps')
        return
      }
      const requested = appliedApFilters
      const { ac_id, page, page_size, sort_by, sort_order } = filters
      const result = await listAcAps({ ...requested, ac_id, page, page_size, sort_by, sort_order })
      if (requestId !== apsRequestId) return
      aps.value = result.items
      displayedApFilters.value = requested
      filterOptions.value = result.filter_options || emptyFilterOptions()
      total.value = result.total
      recordSuccess('aps')
    } catch (cause) {
      if (requestId === apsRequestId) recordFailure('aps', cause)
    } finally {
      if (requestId === apsRequestId) {
        apsBusy = false
        loading.value = false
      }
    }
  }

  async function selectAp(apId: string): Promise<void> {
    if (selected.value?.ap.id !== apId) selected.value = null
    const acId = filters.ac_id
    const requestId = ++detailRequestId
    detailBusy = true
    detailLoading.value = true
    try {
      const detail = await getAcApDetail(apId)
      if (requestId === detailRequestId && (!acId || detail.ap.ac_id === acId)) {
        selected.value = detail
        recordSuccess('detail')
      }
    } catch (cause) {
      if (requestId === detailRequestId) {
        recordFailure('detail', cause)
      }
    } finally {
      if (requestId === detailRequestId) {
        detailBusy = false
        detailLoading.value = false
      }
    }
  }

  async function refreshSelected(): Promise<void> {
    if (selected.value && !detailBusy) await selectAp(selected.value.ap.id)
  }

  async function refreshSnapshots(force = false): Promise<void> {
    if (snapshotBusy && !force) return
    const requestId = ++snapshotRequestId
    snapshotBusy = true
    try {
      if (!filters.ac_id && (summary.value?.acs.length ?? 0) > 0) {
        snapshots.value = []
        snapshotTotal.value = 0
        recordSuccess('snapshots')
        return
      }
      const result = await listAcConfigSnapshots({
        ac_id: filters.ac_id,
        type: snapshotType.value,
        page: snapshotPage.value,
        page_size: snapshotPageSize.value,
      })
      if (requestId !== snapshotRequestId) return
      snapshots.value = result.items
      snapshotTotal.value = result.total
      recordSuccess('snapshots')
    } catch (cause) {
      if (requestId === snapshotRequestId) recordFailure('snapshots', cause)
    } finally {
      if (requestId === snapshotRequestId) snapshotBusy = false
    }
  }

  async function loadConfig(snapshotId: number): Promise<void> {
    configLoading.value = true
    configDiff.value = null
    try {
      configContent.value = await getAcConfigSnapshot(snapshotId)
      recordSuccess('config')
    } catch (cause) {
      recordFailure('config', cause)
    } finally {
      configLoading.value = false
    }
  }

  async function loadMoreConfig(): Promise<void> {
    const current = configContent.value
    if (!current?.next_offset) return
    configLoading.value = true
    try {
      const next = await getAcConfigSnapshot(current.snapshot.id, current.next_offset)
      configContent.value = { ...next, content: current.content + next.content, offset: 0 }
      recordSuccess('config')
    } catch (cause) {
      recordFailure('config', cause)
    } finally {
      configLoading.value = false
    }
  }

  async function loadDiff(snapshotId: number): Promise<void> {
    configLoading.value = true
    configContent.value = null
    configDiff.value = null
    try {
      configDiff.value = await getAcConfigDiff(snapshotId)
      recordSuccess('config')
    } catch (cause) {
      recordFailure('config', cause)
    } finally {
      configLoading.value = false
    }
  }

  async function manualRefresh(): Promise<void> {
    await refreshSummary()
    await Promise.all([refreshAps(), refreshSnapshots(), refreshSelected()])
  }

  async function startRefresh(kind: 'ac' | 'fit-ap' | 'ap-detail' | 'optical', apId = ''): Promise<void> {
    const acId = filters.ac_id
    const action = ({
      ac: 'ac_info_refresh',
      'fit-ap': 'ac_fit_ap_resources_refresh',
      'ap-detail': 'ac_fit_ap_detail_refresh',
      optical: 'ac_fit_ap_optical_refresh',
    } as const)[kind]
    const target = kind === 'ap-detail' || kind === 'optical' ? apId : ''
    if (!acId || isRefreshStarting(action, acId, target) || isRefreshTaskActive(action, acId, target)) return
    setRefreshStarting(action, acId, target, true)
    operationError.value = ''
    try {
      rememberRefreshTask(await startAcResourceRefresh(kind, acId, apId), target)
      scheduleTask()
    } catch (cause) {
      operationError.value = cause instanceof Error ? cause.message : 'AC / FIT-AP 更新启动失败'
    } finally {
      setRefreshStarting(action, acId, target, false)
    }
  }

  const startAcInfoRefresh = () => startRefresh('ac')
  const startFitApRefresh = () => startRefresh('fit-ap')
  const startFitApDetailRefresh = () => selected.value ? startRefresh('ap-detail', selected.value.ap.id) : Promise.resolve()
  const startOpticalRefresh = () => startRefresh('optical')
  const startApOpticalRefresh = (apId: string) => startRefresh('optical', apId)

  async function startFitApDelete(apIds: string[]): Promise<void> {
    const acId = filters.ac_id
    const action = 'ac_fit_ap_delete_many'
    if (!acId || !apIds.length || isRefreshStarting(action, acId) || isRefreshTaskActive(action, acId)) return
    setRefreshStarting(action, acId, '', true)
    operationError.value = ''
    try {
      rememberRefreshTask(await deleteAcFitAps(acId, apIds))
      scheduleTask()
    } catch (cause) {
      operationError.value = cause instanceof Error ? cause.message : 'FIT-AP 批量删除启动失败'
    } finally {
      setRefreshStarting(action, acId, '', false)
    }
  }

  async function startFitApMetadataImport(file: File): Promise<void> {
    const action = 'fit_ap_metadata_import'
    if (isRefreshStarting(action, '') || isRefreshTaskActive(action, '')) return
    setRefreshStarting(action, '', '', true)
    operationError.value = ''
    try {
      rememberRefreshTask(await importAcFitApMetadata(file))
      scheduleTask()
    } catch (cause) {
      operationError.value = cause instanceof Error ? cause.message : 'FIT-AP 元数据导入启动失败'
    } finally {
      setRefreshStarting(action, '', '', false)
    }
  }

  async function startFitApMetadataSave(metadata: {
    station_id?: string
    station_override_enabled?: boolean
    site_name?: string
    mileage: string
    location_note: string
    direction: string
  }): Promise<void> {
    const acId = filters.ac_id
    const action = 'fit_ap_metadata_save'
    if (!acId || !selected.value || isRefreshStarting(action, acId) || isRefreshTaskActive(action, acId)) return
    setRefreshStarting(action, acId, '', true)
    operationError.value = ''
    try {
      rememberRefreshTask(await saveAcFitApMetadata(acId, selected.value.ap.id, metadata))
      scheduleTask()
    } catch (cause) {
      operationError.value = cause instanceof Error ? cause.message : 'FIT-AP 元数据保存启动失败'
    } finally {
      setRefreshStarting(action, acId, '', false)
    }
  }

  async function startFitApVerbose(scope: 'all' | 'selected', apIds: string[] = []): Promise<void> {
    const acId = filters.ac_id
    const action = scope === 'all' ? 'ac_fit_ap_verbose_all_refresh' : 'ac_fit_ap_verbose_selected_refresh'
    if (!acId || isRefreshStarting(action, acId) || isRefreshTaskActive(action, acId)) return
    if (scope === 'selected' && !apIds.length) return
    setRefreshStarting(action, acId, '', true)
    operationError.value = ''
    try {
      rememberRefreshTask(await startAcFitApVerbose(acId, scope, apIds))
      scheduleTask()
    } catch (cause) {
      operationError.value = cause instanceof Error ? cause.message : 'FIT-AP 详细信息更新启动失败'
    } finally {
      setRefreshStarting(action, acId, '', false)
    }
  }

  async function cancelRefreshTask(taskId = ''): Promise<void> {
    const task = refreshTasks[taskId] || refreshTask.value
    if (!task || TERMINAL_TASKS.has(task.status)) return
    try {
      rememberRefreshTask(await cancelAcWebTask(task.task_id), refreshTaskTarget(task.task_id))
      scheduleTask()
    } catch (cause) {
      operationError.value = cause instanceof Error ? cause.message : '取消 AC / FIT-AP 更新失败'
    }
  }

  async function recoverRefreshTask(): Promise<void> {
    const generation = siteGeneration
    const siteId = currentSiteId()
    const saved = window.localStorage?.getItem(ACTIVE_TASK_KEY)
    const savedTasks = window.localStorage?.getItem(ACTIVE_TASKS_KEY)
    const savedAction = window.localStorage?.getItem(ACTIVE_ACTION_TASK_KEY)
    const savedActionSite = window.localStorage?.getItem(ACTIVE_ACTION_TASK_SITE_KEY)
    try {
      const tasks = await recoverAcWebTasks()
      if (generation !== siteGeneration || siteId !== currentSiteId()) return
      const savedIds = (() => {
        try {
          const parsed = JSON.parse(savedTasks || '[]')
          return Array.isArray(parsed) ? parsed.map(String) : []
        } catch {
          return []
        }
      })()
      const recovered = tasks.filter((item) => REFRESH_ACTIONS.has(item.action))
      const ordered = [...savedIds, saved || '', ...recovered.map((item) => item.task_id)]
      for (const taskId of [...new Set(ordered)].filter(Boolean)) {
        const task = recovered.find((item) => item.task_id === taskId)
        if (task) rememberRefreshTask(task, '', siteId)
      }
      if (polling && activeTaskIds().length) scheduleTask()
      actionTask.value = savedAction && (!savedActionSite || savedActionSite === siteId)
        ? tasks.find((item) => item.task_id === savedAction) || null
        : null
      actionTaskSiteId = siteId
      actionTaskGeneration = generation
      actionTask.value = actionTask.value
        || tasks.find((item) => item.action === 'ac_command_action_execute'
          && !TERMINAL_TASKS.has(item.status)
          && (!filters.ac_id || item.target_id === filters.ac_id))
        || null
      if (polling && actionTask.value && !TERMINAL_TASKS.has(actionTask.value.status)) scheduleActionTask()
    } catch {
      if (generation !== siteGeneration || siteId !== currentSiteId()) return
      if (saved) {
        const [task] = await getAcWebTasks([saved])
        if (generation !== siteGeneration || siteId !== currentSiteId()) return
        if (task) rememberRefreshTask(task, '', siteId)
      }
      if (savedAction && (!savedActionSite || savedActionSite === siteId)) await pollActionTask(savedAction, generation, siteId)
    }
  }

  async function trackActionTask(taskId: string): Promise<void> {
    const generation = siteGeneration
    const siteId = currentSiteId()
    let nextTask: AcWebTask
    try {
      nextTask = await getAcWebTask(taskId)
    } catch (cause) {
      if (generation === siteGeneration && siteId === currentSiteId()) {
        operationError.value = cause instanceof Error ? cause.message : 'AC 动作任务读取失败'
      }
      return
    }
    if (generation !== siteGeneration || siteId !== currentSiteId()) return
    actionTask.value = nextTask
    actionTaskSiteId = siteId
    actionTaskGeneration = generation
    window.localStorage?.setItem(ACTIVE_ACTION_TASK_KEY, taskId)
    window.localStorage?.setItem(ACTIVE_ACTION_TASK_SITE_KEY, siteId)
    scheduleActionTask()
  }

  async function pollActionTask(taskId: string, generation = actionTaskGeneration, siteId = actionTaskSiteId): Promise<void> {
    try {
      const nextTask = await getAcWebTask(taskId)
      if (generation !== siteGeneration || siteId !== currentSiteId() || (actionTaskSiteId && actionTaskSiteId !== siteId)) return
      actionTask.value = nextTask
      if (TERMINAL_TASKS.has(nextTask.status)) {
        window.localStorage?.removeItem(ACTIVE_ACTION_TASK_KEY)
        window.localStorage?.removeItem(ACTIVE_ACTION_TASK_SITE_KEY)
      }
      else if (polling) scheduleActionTask()
    } catch (cause) {
      if (generation === siteGeneration && siteId === currentSiteId() && (!actionTaskSiteId || actionTaskSiteId === siteId)) {
        operationError.value = cause instanceof Error ? cause.message : 'AC 动作任务读取失败'
      }
    }
  }

  async function pollTasks(): Promise<void> {
    if (taskPollInFlight) return
    const generation = siteGeneration
    const siteId = currentSiteId()
    const taskIds = activeTaskIds()
    if (!taskIds.length) {
      scheduleTask()
      return
    }
    taskPollInFlight = true
    try {
      const nextTasks = await getAcWebTasks(taskIds)
      if (generation !== siteGeneration || siteId !== currentSiteId()) return
      let terminal = false
      for (const next of nextTasks) {
        const previous = refreshTasks[next.task_id]
        rememberRefreshTask(next, previous ? refreshTaskTarget(next.task_id) : '', siteId)
        terminal ||= TERMINAL_TASKS.has(next.status)
      }
      if (terminal) await manualRefresh()
    } catch (cause) {
      if (generation === siteGeneration && siteId === currentSiteId()) {
        operationError.value = cause instanceof Error ? cause.message : 'AC / FIT-AP 更新任务读取失败'
      }
    } finally {
      taskPollInFlight = false
      if (polling && activeTaskIds().length) scheduleTask()
    }
  }

  function scheduleTask(): void {
    if (!activeTaskIds().length) {
      if (taskTimer !== null) window.clearTimeout(taskTimer)
      taskTimer = null
      persistActiveTaskIds()
      return
    }
    if (taskTimer !== null) window.clearTimeout(taskTimer)
    taskTimer = window.setTimeout(() => {
      taskTimer = null
      void pollTasks()
    }, 1000)
  }

  function scheduleActionTask(): void {
    if (!actionTask.value || TERMINAL_TASKS.has(actionTask.value.status)) return
    if (actionTaskTimer !== null) window.clearTimeout(actionTaskTimer)
    actionTaskTimer = window.setTimeout(() => void pollActionTask(actionTask.value!.task_id), 1000)
  }

  function setAcId(value: string, group = '', model = ''): void {
    const acChanged = value !== filters.ac_id
    filters.ac_id = value
    filters.ap_group = group
    filters.ap_group_model = model
    filters.page = 1
    detailRequestId++
    detailBusy = false
    detailLoading.value = false
    selected.value = null
    appliedApFilters = { ...appliedApFilters, ap_group: group, ap_group_model: model }
    if (acChanged) {
      recordSuccess('aps')
      recordSuccess('detail')
      recordSuccess('snapshots')
      aps.value = []
      filterOptions.value = emptyFilterOptions()
      total.value = 0
      displayedApFilters.value = null
      snapshots.value = []
      snapshotTotal.value = 0
      snapshotPage.value = 1
      void refreshSnapshots(true)
    }
    void refreshAps(true)
  }

  watch(() => activeSiteContext.value?.siteId, (next, previous) => {
    if (next === previous) return
    siteGeneration++
    if (taskTimer !== null) window.clearTimeout(taskTimer)
    taskTimer = null
    if (actionTaskTimer !== null) window.clearTimeout(actionTaskTimer)
    actionTaskTimer = null
    if (actionTask.value && actionTaskSiteId && actionTaskSiteId !== String(next || '').trim()) {
      actionTask.value = null
      actionTaskSiteId = ''
      actionTaskGeneration = siteGeneration
    }
    persistActiveTaskIds()
    if (polling) {
      void recoverRefreshTask()
      scheduleTask()
    }
  })

  function applyFilters(): void {
    filters.page = 1
    appliedApFilters = readApFilters()
    void refreshAps(true)
  }

  function setPage(page: number): void {
    filters.page = page
    void refreshAps(true)
  }

  function setPageSize(size: number): void {
    filters.page_size = size
    filters.page = 1
    void refreshAps(true)
  }

  function setSnapshotPage(page: number): void {
    snapshotPage.value = page
    void refreshSnapshots()
  }

  function setSnapshotType(value: string): void {
    snapshotType.value = value
    snapshotPage.value = 1
    void refreshSnapshots()
  }

  function startPolling(): void {
    if (polling) return
    polling = true
    void manualRefresh()
    void recoverRefreshTask()
    scheduleSummary()
    scheduleAps()
    scheduleDetail()
    scheduleSnapshots()
  }

  function stopPolling(): void {
    polling = false
    for (const timer of [summaryTimer, apsTimer, detailTimer, snapshotTimer, taskTimer, actionTaskTimer]) {
      if (timer !== null) window.clearTimeout(timer)
    }
    summaryTimer = apsTimer = detailTimer = snapshotTimer = null
    taskTimer = null
    actionTaskTimer = null
  }

  function scheduleSummary(): void {
    summaryTimer = schedule(refreshSummary, 'summary', 15_000, scheduleSummary)
  }

  function scheduleAps(): void {
    apsTimer = schedule(refreshAps, 'aps', 30_000, scheduleAps)
  }

  function scheduleDetail(): void {
    detailTimer = schedule(refreshSelected, 'detail', 15_000, scheduleDetail)
  }

  function scheduleSnapshots(): void {
    snapshotTimer = schedule(refreshSnapshots, 'snapshots', 30_000, scheduleSnapshots)
  }

  function schedule(callback: () => Promise<void>, domain: RefreshDomain, delay: number, again: () => void): number | null {
    if (!polling) return null
    return window.setTimeout(async () => {
      await callback()
      if (polling) again()
    }, refreshFailureCounts[domain] >= 3 ? 60_000 : delay)
  }

  function recordSuccess(domain: RefreshDomain): void {
    refreshFailureCounts[domain] = 0
    refreshErrors[domain] = ''
  }

  function recordFailure(domain: RefreshDomain, _cause: unknown): void {
    refreshFailureCounts[domain] += 1
    if (refreshFailureCounts[domain] >= 3) refreshErrors[domain] = 'AC 数据刷新失败，已保留最后一次成功数据并降低刷新频率。'
    else refreshErrors[domain] = '部分 AC 数据刷新失败，已保留最后成功数据。'
  }

  return {
    summary,
    aps,
    filterOptions,
    total,
    displayedApFilters,
    selected,
    snapshots,
    snapshotTotal,
    configContent,
    configDiff,
    loading,
    detailLoading,
    configLoading,
    failures,
    error,
    refreshTask,
    refreshTasks,
    actionTask,
    refreshStarting,
    isRefreshTaskActive,
    isRefreshStarting,
    filters,
    multiFilters,
    snapshotPage,
    snapshotPageSize,
    snapshotType,
    activeAc,
    refreshSummary,
    refreshAps,
    selectAp,
    refreshSnapshots,
    loadConfig,
    loadMoreConfig,
    loadDiff,
    manualRefresh,
    startAcInfoRefresh,
    startFitApRefresh,
    startFitApDetailRefresh,
    startOpticalRefresh,
    startApOpticalRefresh,
    startFitApDelete,
    startFitApMetadataImport,
    startFitApMetadataSave,
    startFitApVerbose,
    cancelRefreshTask,
    recoverRefreshTask,
    trackActionTask,
    setAcId,
    applyFilters,
    setPage,
    setPageSize,
    setSnapshotPage,
    setSnapshotType,
    startPolling,
    stopPolling,
  }
})
