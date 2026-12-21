import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import {
  acknowledgeAllTaskAlerts,
  acknowledgeTask,
  cancelTask,
  cleanupTasks,
  dismissTask,
  getTask,
  getTaskLogs,
  listTasks,
} from '../api/tasks'
import { ApiRequestError } from '../api/client'
import { resolveWebSocketUrl } from '../platform/runtime'
import type {
  TaskCleanupResult,
  TaskCleanupType,
  TaskItem,
  TaskLogLine,
} from '../types/task'
import { activeTaskStatuses } from '../utils/taskStatus'
import { activeSiteContext, siteContextState } from './siteContext'

const TRACKSIDE_PROGRESS_REFRESH_MS = 1_000
const TERMINAL_TASK_STATES = ['COMPLETED', 'FAILED', 'CANCELLED', 'ABORTED', 'STOPPED']

export const useTaskStore = defineStore('tasks', () => {
  const tasks = ref<TaskItem[]>([])
  const selectedDetail = ref<TaskItem | null>(null)
  const selected = selectedDetail
  const logs = ref<TaskLogLine[]>([])
  const logMessage = ref('')
  const loading = ref(false)
  const detailLoading = ref(false)
  const error = ref('')
  const detailError = ref('')
  const logError = ref('')
  const failures = ref(0)
  const logsExpanded = ref(true)
  const pollingConsumers = new Set<string>()
  let detailVisible = false
  let detailSite = ''
  let deviceDetailOnly = false
  let listRefreshInFlight: Promise<void> | null = null
  let listContextGeneration = 0
  let listRefreshAbort: AbortController | null = null
  let detailBusy = false
  let detailContextGeneration = 0
  let logContextGeneration = 0
  let activeLogRequest: { generation: number; taskId: string } | null = null
  let detailPollingStopped = false
  let logPollingStopped = false
  let listTimer: number | null = null
  let detailTimer: number | null = null
  let logTimer: number | null = null
  let socket: WebSocket | null = null
  let socketReconnectTimer: number | null = null
  let socketRefreshTimer: number | null = null
  let socketRefreshUrgent = false
  let socketFollowup: Promise<void> | null = null
  let nextTracksideProgressRefreshAt = 0
  let eventLogTimer: number | null = null
  let socketReconnectEnabled = false
  type TaskTerminalWaiter = {
    expectedType: string
    resolve: (task: TaskItem) => void
    reject: (reason: Error) => void
  }
  const terminalWaiters = new Map<string, Set<TaskTerminalWaiter>>()

  const runningCount = computed(() => tasks.value.filter((task) => activeTaskStatuses.includes(task.status)).length)
  const activeTasks = computed(() => tasks.value.filter((task) => activeTaskStatuses.includes(task.status)))
  const failedCount = computed(() => tasks.value.filter((task) => task.status === 'FAILED').length)
  const completedCount = computed(() => tasks.value.filter((task) => task.status === 'COMPLETED').length)
  const warningCount = computed(() => tasks.value.filter((task) => task.has_warning).length)
  const unacknowledgedFailedTasks = computed(() => (
    tasks.value.filter((task) => task.status === 'FAILED' && !task.acknowledged_at)
  ))
  const unacknowledgedWarningTasks = computed(() => (
    tasks.value.filter((task) => task.has_warning && !task.acknowledged_at)
  ))

  async function refresh(): Promise<void> {
    if (siteContextState.value === 'switching') return
    if (listRefreshInFlight) return listRefreshInFlight
    const controller = new AbortController()
    listRefreshAbort = controller
    const request = refreshTaskList(listContextGeneration, activeSiteContext.value?.siteId || '', controller.signal)
    listRefreshInFlight = request
    try {
      await request
    } finally {
      if (listRefreshInFlight === request) listRefreshInFlight = null
      if (listRefreshAbort === controller) listRefreshAbort = null
    }
  }

  async function refreshTaskList(generation: number, site: string, signal: AbortSignal): Promise<void> {
    loading.value = !tasks.value.length
    try {
      const next = await listTasks(site, signal)
      if (generation !== listContextGeneration) return
      tasks.value = next
      settleTerminalWaiters()
      failures.value = 0
      error.value = ''
    } catch (_cause) {
      if (generation !== listContextGeneration) return
      failures.value += 1
      if (failures.value >= 3) error.value = '任务中心刷新失败，请检查主程序服务。已降低刷新频率。'
    } finally {
      if (generation === listContextGeneration) loading.value = false
    }
  }

  function waitForTaskTerminal(taskId: string, expectedType = ''): Promise<TaskItem> {
    const normalizedId = taskId.trim()
    if (!normalizedId) return Promise.reject(new Error('任务标识不能为空'))
    const current = tasks.value.find((task) => task.id === normalizedId)
    if (current && isTerminalSnapshot(current) && (!expectedType || current.type === expectedType)) {
      return Promise.resolve(current)
    }
    if (current && isTerminalSnapshot(current) && expectedType && current.type !== expectedType) {
      return Promise.reject(new Error(`任务类型不匹配：期望 ${expectedType}，实际 ${current.type}`))
    }
    const consumer = `task-terminal:${normalizedId}`
    acquirePolling(consumer)
    return new Promise((resolve, reject) => {
      const waiters = terminalWaiters.get(normalizedId) || new Set<TaskTerminalWaiter>()
      waiters.add({ expectedType, resolve, reject })
      terminalWaiters.set(normalizedId, waiters)
      settleTerminalWaiters()
    })
  }

  function settleTerminalWaiters(): void {
    for (const [taskId, waiters] of terminalWaiters) {
      const task = tasks.value.find((item) => item.id === taskId)
      if (!task || !isTerminalSnapshot(task)) continue
      const pending = [...waiters]
      terminalWaiters.delete(taskId)
      releasePolling(`task-terminal:${taskId}`)
      for (const waiter of pending) {
        if (waiter.expectedType && waiter.expectedType !== task.type) {
          waiter.reject(new Error(`任务类型不匹配：期望 ${waiter.expectedType}，实际 ${task.type}`))
        } else {
          waiter.resolve(task)
        }
      }
    }
  }

  function readDetail(taskId: string): Promise<TaskItem> {
    if (deviceDetailOnly) return getTask(taskId, detailSite, true)
    return detailSite ? getTask(taskId, detailSite) : getTask(taskId)
  }

  async function selectTask(id: string, deviceOnly = false): Promise<void> {
    const taskId = id.trim()
    const generation = ++detailContextGeneration
    detailVisible = true
    detailSite = activeSiteContext.value?.siteId || ''
    deviceDetailOnly = deviceOnly
    detailError.value = ''
    detailLoading.value = true
    selected.value = null
    logs.value = []
    logMessage.value = ''
    logError.value = ''
    logContextGeneration += 1
    activeLogRequest = null
    detailPollingStopped = false
    logPollingStopped = false
    setLogsExpanded(false)
    try {
      const detail = await readDetail(taskId)
      if (generation !== detailContextGeneration || !detailVisible) return
      selected.value = detail
      if (isTerminalSnapshot(detail)) {
        detailPollingStopped = true
        stopDetailTimer()
      } else {
        startDetailTimer()
      }
      setLogsExpanded(true)
    } catch (cause) {
      if (generation !== detailContextGeneration || !detailVisible) return
      detailError.value = cause instanceof Error ? cause.message : '任务详情加载失败'
      throw cause
    } finally {
      if (generation === detailContextGeneration) detailLoading.value = false
    }
  }

  async function refreshSelected(force = false): Promise<void> {
    if (!detailVisible || !selected.value || detailBusy || (detailPollingStopped && !force)) return
    const generation = detailContextGeneration
    const taskId = selected.value.id
    detailBusy = true
    try {
      const detail = await readDetail(taskId)
      if (
        generation !== detailContextGeneration
        || !detailVisible
        || selected.value?.id !== taskId
      ) return
      selected.value = detail
      if (isTerminalSnapshot(detail)) {
        detailPollingStopped = true
        stopDetailTimer()
      } else {
        startDetailTimer()
      }
      detailError.value = ''
    } catch (cause) {
      if (generation !== detailContextGeneration || selected.value?.id !== taskId) return
      if (isTerminalSnapshot(selected.value) && isNotFound(cause)) {
        detailPollingStopped = true
        stopDetailTimer()
        detailError.value = ''
        return
      }
      detailError.value = cause instanceof Error ? cause.message : '任务详情刷新失败'
    } finally {
      detailBusy = false
    }
  }

  async function refreshLogs(): Promise<void> {
    if (!detailVisible || !logsExpanded.value || !selected.value || logPollingStopped) return
    const generation = logContextGeneration
    const taskId = selected.value.id
    if (activeLogRequest?.generation === generation && activeLogRequest.taskId === taskId) return
    const request = { generation, taskId }
    activeLogRequest = request
    try {
      const payload = await (detailSite ? getTaskLogs(taskId, 300, detailSite) : getTaskLogs(taskId, 300))
      if (
        generation !== logContextGeneration
        || selected.value?.id !== taskId
        || !detailVisible
        || !logsExpanded.value
      ) return
      logs.value = payload.lines
      logMessage.value = payload.message || ''
      if (hasTerminalLog(payload.lines)) {
        logPollingStopped = true
        stopLogTimer()
      }
      logError.value = ''
    } catch (cause) {
      if (generation !== logContextGeneration || selected.value?.id !== taskId) return
      if (isTerminalSnapshot(selected.value) && isNotFound(cause)) {
        logPollingStopped = true
        stopLogTimer()
        logError.value = ''
        return
      }
      logError.value = cause instanceof Error ? cause.message : '任务日志读取失败'
    } finally {
      if (activeLogRequest === request) activeLogRequest = null
    }
  }

  async function manualRefresh(): Promise<void> {
    await refresh()
    await refreshSelected()
    await refreshLogs()
  }

  async function requestCancel(): Promise<void> {
    if (!selected.value?.cancellable) return
    const generation = detailContextGeneration
    try {
      const updated = await (detailSite ? cancelTask(selected.value.id, detailSite) : cancelTask(selected.value.id))
      if (generation !== detailContextGeneration) return
      detailError.value = ''
      await refresh()
      if (generation !== detailContextGeneration) return
      selected.value = updated
    } catch (cause) {
      if (generation !== detailContextGeneration) return
      detailError.value = cause instanceof Error ? cause.message : '停止任务失败'
      throw cause
    }
  }

  async function requestCancelTask(id: string): Promise<void> {
    const task = tasks.value.find((item) => item.id === id)
    if (!task?.cancellable) return
    try {
      const updated = await cancelTask(id)
      const index = tasks.value.findIndex((item) => item.id === id)
      if (index >= 0) tasks.value[index] = updated
      if (selected.value?.id === id) selected.value = updated
      detailError.value = ''
      await refresh()
    } catch (cause) {
      detailError.value = cause instanceof Error ? cause.message : '停止任务失败'
      throw cause
    }
  }

  async function previewCleanup(cleanupType: TaskCleanupType): Promise<TaskCleanupResult> {
    return cleanupTasks(cleanupType, { dryRun: true })
  }

  async function cleanupHistory(cleanupType: TaskCleanupType): Promise<TaskCleanupResult> {
    const result = await cleanupTasks(cleanupType)
    applyDismissed(result.task_ids)
    await refresh()
    return result
  }

  async function dismissHistoryTask(id: string, site = activeSiteContext.value?.siteId || ''): Promise<TaskCleanupResult> {
    const result = await (site ? dismissTask(id, site) : dismissTask(id))
    if (!site || activeSiteContext.value?.siteId === site) applyDismissed(result.task_ids)
    return result
  }

  async function acknowledgeHistoryTask(id: string): Promise<void> {
    const site = activeSiteContext.value?.siteId || ''
    const result = await (site ? acknowledgeTask(id, site) : acknowledgeTask(id))
    if (!site || activeSiteContext.value?.siteId === site) applyAcknowledged(result.task_ids, result.acknowledged_at)
  }

  async function acknowledgeAllAlerts(): Promise<number> {
    const result = await acknowledgeAllTaskAlerts()
    applyAcknowledged(result.task_ids, result.acknowledged_at)
    return result.acknowledged
  }

  function setDetailVisible(value: boolean): void {
    detailVisible = value
    if (!value) {
      detailSite = ''
      detailContextGeneration += 1
      logContextGeneration += 1
      activeLogRequest = null
      setLogsExpanded(false)
      detailLoading.value = false
      selected.value = null
      detailPollingStopped = false
      logPollingStopped = false
      logs.value = []
      logMessage.value = ''
      detailError.value = ''
      logError.value = ''
    }
  }

  watch(
    [() => activeSiteContext.value?.siteId, siteContextState],
    ([site, state], [previousSite, previousState]) => {
      if (state === 'switching' || site !== previousSite) {
        listContextGeneration += 1
        listRefreshAbort?.abort()
        listRefreshInFlight = null
        clearSocketRefresh()
        nextTracksideProgressRefreshAt = 0
        tasks.value = []
        loading.value = false
        failures.value = 0
        error.value = ''
        setDetailVisible(false)
      }
      if (state === 'ready' && pollingConsumers.size && (site !== previousSite || previousState === 'switching')) {
        scheduleSocketRefresh(true)
      }
    },
    { flush: 'sync' },
  )

  function setLogsExpanded(value: boolean): void {
    logsExpanded.value = value
    if (!value) {
      logContextGeneration += 1
      activeLogRequest = null
      if (eventLogTimer !== null) window.clearTimeout(eventLogTimer)
      eventLogTimer = null
    }
    if (logTimer !== null) window.clearInterval(logTimer)
    logTimer = null
    if (value && pollingConsumers.size && detailVisible && !logPollingStopped) {
      void refreshLogs()
      logTimer = window.setInterval(() => void refreshLogs(), 1000)
    }
  }

  function acquirePolling(consumer: string): void {
    const key = consumer.trim()
    if (!key || pollingConsumers.has(key)) return
    pollingConsumers.add(key)
    if (pollingConsumers.size !== 1) return
    connectSocket()
    void refresh().finally(scheduleListRefresh)
    startDetailTimer()
    if (logsExpanded.value) setLogsExpanded(true)
  }

  function releasePolling(consumer: string): void {
    pollingConsumers.delete(consumer.trim())
    if (pollingConsumers.size) return
    for (const timer of [listTimer, detailTimer, logTimer]) {
      if (timer !== null) {
        window.clearTimeout(timer)
        window.clearInterval(timer)
      }
    }
    listTimer = detailTimer = logTimer = null
    disconnectSocket()
  }

  function connectSocket(): void {
    if (typeof WebSocket === 'undefined' || !window.location) return
    if (socket && socket.readyState <= WebSocket.OPEN) return
    socketReconnectEnabled = true
    socket = new WebSocket(resolveWebSocketUrl('/ws/tasks?snapshot=metadata-v1'))
    const connected = socket
    socket.onopen = () => {
      if (socket !== connected) return
      void refresh()
      void refreshLogs()
    }
    socket.onmessage = (message) => {
      if (socket !== connected || siteContextState.value === 'switching') return
      try {
        const event = JSON.parse(String(message.data)) as {
          type?: string
          task_id?: string
          payload?: {
            tasks?: TaskItem[]
            state?: string
            stage?: string
            site_name?: string
            task_ids?: string[]
            acknowledged_at?: string
          }
        }
        if (event.type === 'snapshot') {
          scheduleSocketRefresh(true)
          return
        }
        if (event.type === 'tasks.dismissed') {
          applyDismissed(event.payload?.task_ids || [])
          return
        }
        if (event.type === 'tasks.acknowledged') {
          applyAcknowledged(
            event.payload?.task_ids || [],
            event.payload?.acknowledged_at || '',
          )
          return
        }
        if (event.type === 'heartbeat') return
        const task = event.task_id ? tasks.value.find((item) => item.id === event.task_id) : undefined
        const activeSite = activeSiteContext.value?.siteId
        const eventSite = event.payload?.site_name || task?.site_name
        if (activeSite && eventSite && activeSite !== eventSite) return

        const stage = event.payload?.stage || ''
        const tracksideProgress = event.type === 'progress' && (
          task?.type === 'trackside_ap_optical_update'
          || stage === 'trackside_ap_optical_update'
          || stage.startsWith('trackside_ap.')
        )
        if (tracksideProgress) {
          // Limit only the noisy optical progress. REST remains authoritative;
          // later events and regular polling still bring the current progress.
          const now = Date.now()
          if (!isTerminalSnapshot(task || null) && now >= nextTracksideProgressRefreshAt) {
            nextTracksideProgressRefreshAt = now + TRACKSIDE_PROGRESS_REFRESH_MS
            scheduleSocketRefresh()
          }
        } else {
          const urgent = ['finished', 'error', 'cancelled'].includes(event.type || '')
            || (event.type === 'state' && (
              event.payload?.state === 'STOPPING' || TERMINAL_TASK_STATES.includes(event.payload?.state || '')
            ))
          scheduleSocketRefresh(urgent, urgent)
        }
        if (event.task_id && event.task_id === selected.value?.id) scheduleEventLogRefresh()
      } catch {
        // REST 仍是事实来源；损坏事件由下一个正常事件或轮询恢复。
      }
    }
    socket.onclose = () => {
      if (socket !== connected) return
      socket = null
      if (socketReconnectEnabled && pollingConsumers.size) {
        socketReconnectTimer = window.setTimeout(connectSocket, 2000)
      }
    }
    socket.onerror = () => connected.close()
  }

  function disconnectSocket(): void {
    socketReconnectEnabled = false
    if (socketReconnectTimer !== null) window.clearTimeout(socketReconnectTimer)
    socketReconnectTimer = null
    clearSocketRefresh()
    nextTracksideProgressRefreshAt = 0
    if (eventLogTimer !== null) window.clearTimeout(eventLogTimer)
    eventLogTimer = null
    const disconnected = socket
    socket = null
    disconnected?.close()
  }

  function scheduleEventLogRefresh(): void {
    if (!logsExpanded.value || logPollingStopped || eventLogTimer !== null) return
    const generation = logContextGeneration
    eventLogTimer = window.setTimeout(() => {
      eventLogTimer = null
      if (generation === logContextGeneration) void refreshLogs()
    }, 250)
  }

  function clearSocketRefresh(): void {
    if (socketRefreshTimer !== null) window.clearTimeout(socketRefreshTimer)
    socketRefreshTimer = null
    socketRefreshUrgent = false
    socketFollowup = null
  }

  function scheduleSocketRefresh(immediate = false, urgent = false): void {
    if (socketRefreshTimer !== null) {
      if (!urgent || socketRefreshUrgent) return
      window.clearTimeout(socketRefreshTimer)
    }
    const generation = listContextGeneration
    socketRefreshUrgent = urgent
    socketRefreshTimer = window.setTimeout(() => {
      socketRefreshTimer = null
      socketRefreshUrgent = false
      if (generation !== listContextGeneration) return
      const inFlight = listRefreshInFlight
      if (urgent && inFlight) {
        // A completion may have arrived after the server started the current
        // response. Keep one follow-up rather than losing the invalidation.
        if (socketFollowup === inFlight) return
        socketFollowup = inFlight
        void inFlight.then(() => {
          if (socketFollowup !== inFlight) return
          socketFollowup = null
          if (generation === listContextGeneration) void refresh()
        })
      } else {
        void refresh()
      }
    }, immediate ? 0 : 300)
  }

  function scheduleListRefresh(): void {
    if (!pollingConsumers.size || listTimer !== null) return
    const hidden = typeof document !== 'undefined' && document.visibilityState === 'hidden'
    const delay = hidden
      ? 60_000
      : failures.value >= 3
        ? 10_000
        : runningCount.value
          ? 4_000
          : 25_000
    listTimer = window.setTimeout(async () => {
      listTimer = null
      await refresh()
      scheduleListRefresh()
    }, delay)
  }

  function applyDismissed(taskIds: string[]): void {
    const dismissed = new Set(taskIds)
    if (!dismissed.size) return
    tasks.value = tasks.value.filter((task) => !dismissed.has(task.id))
    if (selected.value && dismissed.has(selected.value.id)) {
      detailContextGeneration += 1
      selected.value = null
      logs.value = []
      logMessage.value = ''
      detailVisible = false
      detailLoading.value = false
      logContextGeneration += 1
      activeLogRequest = null
    }
  }

  function stopDetailTimer(): void {
    if (detailTimer !== null) window.clearInterval(detailTimer)
    detailTimer = null
  }

  function startDetailTimer(): void {
    if (!pollingConsumers.size || !detailVisible || detailPollingStopped || detailTimer !== null) return
    detailTimer = window.setInterval(() => void refreshSelected(), 2000)
  }

  function stopLogTimer(): void {
    if (logTimer !== null) window.clearInterval(logTimer)
    logTimer = null
  }

  function isTerminalSnapshot(task: TaskItem | null): boolean {
    return Boolean(task && TERMINAL_TASK_STATES.includes(task.status))
  }

  function hasTerminalLog(lines: TaskLogLine[]): boolean {
    return lines.some((line) => {
      if (['finished', 'error', 'cancelled'].includes(line.type)) return true
      if (line.type !== 'state') return false
      const state = String(line.details?.state || '').toUpperCase()
      return ['COMPLETED', 'FAILED', 'CANCELLED', 'ABORTED', 'STOPPED'].includes(state)
    })
  }

  function isNotFound(cause: unknown): boolean {
    return cause instanceof ApiRequestError && cause.status === 404
  }

  function applyAcknowledged(taskIds: string[], acknowledgedAt: string): void {
    const acknowledged = new Set(taskIds)
    if (!acknowledged.size) return
    tasks.value = tasks.value.map((task) => (
      acknowledged.has(task.id)
        ? { ...task, acknowledged_at: acknowledgedAt || task.acknowledged_at || '' }
        : task
    ))
    if (selected.value && acknowledged.has(selected.value.id)) {
      selected.value = {
        ...selected.value,
        acknowledged_at: acknowledgedAt || selected.value.acknowledged_at || '',
      }
    }
  }

  return {
    tasks,
    selected,
    selectedDetail,
    logs,
    logMessage,
    loading,
    detailLoading,
    error,
    detailError,
    logError,
    failures,
    logsExpanded,
    runningCount,
    failedCount,
    completedCount,
    warningCount,
    unacknowledgedFailedTasks,
    unacknowledgedWarningTasks,
    activeTasks,
    refresh,
    selectTask,
    refreshSelected,
    refreshLogs,
    waitForTaskTerminal,
    manualRefresh,
    requestCancel,
    requestCancelTask,
    previewCleanup,
    cleanupHistory,
    dismissHistoryTask,
    acknowledgeHistoryTask,
    acknowledgeAllAlerts,
    setDetailVisible,
    setLogsExpanded,
    acquirePolling,
    releasePolling,
  }
})
