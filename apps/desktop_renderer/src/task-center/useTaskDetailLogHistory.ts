import { computed, onScopeDispose, readonly, ref, shallowRef, watch } from 'vue'
import { getTaskLogs } from '../api/tasks'
import { t } from '../i18n/runtime'
import type { TaskLogLine, TaskLogTail } from '../types/task'

const PAGE_SIZE = 300

interface TaskDetailLogContext {
  taskId: () => string
  site: () => string
  liveLogs: () => readonly TaskLogLine[]
  visible: () => boolean
}

function oldestSequence(lines: readonly TaskLogLine[]): number {
  return lines.reduce((oldest, line) => Math.min(oldest, line.sequence), Infinity)
}

export function useTaskDetailLogHistory(context: TaskDetailLogContext) {
  const history = shallowRef<TaskLogLine[] | null>(null)
  const loadingOlderLogs = ref(false)
  const error = ref('')
  const exhaustedBefore = ref<number>()
  let contextGeneration = 0
  let historyGeneration = 0

  const displayedLogs = computed(() => history.value ?? context.liveLogs())
  const browsingHistory = computed(() => history.value !== null)
  const hasOlderLogs = computed(() => {
    const before = oldestSequence(displayedLogs.value)
    return displayedLogs.value.length >= PAGE_SIZE && before > 1 && before !== exhaustedBefore.value
  })

  function showLatestLogs(): void {
    historyGeneration++
    history.value = null
    loadingOlderLogs.value = false
    error.value = ''
    exhaustedBefore.value = undefined
  }

  watch([context.taskId, context.site, context.visible], () => {
    contextGeneration++
    showLatestLogs()
  }, { flush: 'sync' })
  onScopeDispose(() => {
    contextGeneration++
    historyGeneration++
  })

  async function loadOlderLogs(): Promise<void> {
    if (loadingOlderLogs.value || !hasOlderLogs.value || !context.visible() || !context.taskId()) return
    const before = oldestSequence(displayedLogs.value)
    const generation = ++historyGeneration
    loadingOlderLogs.value = true
    error.value = ''
    try {
      const page = await getTaskLogs(context.taskId(), PAGE_SIZE, context.site(), before)
      if (historyGeneration !== generation) return
      const lines = page.lines.filter(line => line.sequence < before)
      if (lines.length) history.value = lines
      else exhaustedBefore.value = before
    } catch (cause) {
      if (historyGeneration === generation) {
        error.value = cause instanceof Error ? cause.message : t('job_center.detail.logs_error', '读取较早日志失败')
      }
    } finally {
      if (historyGeneration === generation) loadingOlderLogs.value = false
    }
  }

  async function copyAllTaskLogs(): Promise<TaskLogLine[] | undefined> {
    const id = context.taskId()
    const site = context.site()
    if (!id || !context.visible()) return undefined
    const generation = contextGeneration
    const lines = new Map<number, TaskLogLine>()
    let before: number | undefined
    while (true) {
      const page: TaskLogTail = await getTaskLogs(id, PAGE_SIZE, site, before)
      if (generation !== contextGeneration) return undefined
      const cursor = before
      const current = cursor === undefined ? page.lines : page.lines.filter(line => line.sequence < cursor)
      for (const line of current) lines.set(line.sequence, line)
      const oldest = oldestSequence(current)
      if (!current.length || oldest <= 1) break
      before = oldest
    }
    return [...lines.values()].sort((a, b) => a.sequence - b.sequence)
  }

  return {
    displayedLogs,
    hasOlderLogs,
    loadingOlderLogs: readonly(loadingOlderLogs),
    browsingHistory,
    error: readonly(error),
    loadOlderLogs,
    showLatestLogs,
    copyAllTaskLogs,
  }
}
