import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useTaskStore } from './tasks'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext } from './siteContext'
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
import type { TaskItem } from '../types/task'
import { ApiRequestError } from '../api/client'

class FakeWebSocket {
  static readonly OPEN = 1
  static instances: FakeWebSocket[] = []
  readyState = FakeWebSocket.OPEN
  onopen: (() => void) | null = null
  onmessage: ((message: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null

  constructor(public readonly url: string) {
    FakeWebSocket.instances.push(this)
  }

  open(): void { this.onopen?.() }
  receive(payload: object): void { this.onmessage?.({ data: JSON.stringify(payload) }) }
  close(): void {
    if (this.readyState !== FakeWebSocket.OPEN) return
    this.readyState = 3
    this.onclose?.()
  }
}

vi.mock('../api/tasks', () => ({
  listTasks: vi.fn(),
  getTask: vi.fn(),
  getTaskLogs: vi.fn(),
  cancelTask: vi.fn(),
  cleanupTasks: vi.fn(),
  dismissTask: vi.fn(),
  acknowledgeTask: vi.fn(),
  acknowledgeAllTaskAlerts: vi.fn(),
}))

const task: TaskItem = {
  id: 'task-1', type: 'online_mr_collection_start', name: '车载 MR 在线收集', status: 'RUNNING', progress: 40,
  phase: 'COLLECTING', stage: 'collect', message: '采集中', site_name: 'demo', owner: 'legacy_qt', executor: 'LOCAL',
  source: 'external', device_id: '12', device_name: '列车12-MR-CT', agent: '', mr_name: 'MR-12', session_id: 'session-12',
  mapping_state: 'LINKED', created_time: '2026-07-14T08:00:00Z', started_time: '2026-07-14T08:00:01Z',
  finished_time: '', updated_time: '2026-07-14T08:01:00Z', duration_seconds: 59, error_code: '', error_summary: '',
  has_warning: false, snapshot_id: null, records_count: null, parser_version: '', cancellable: true,
}

describe('Job Center polling store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.mocked(listTasks).mockReset().mockResolvedValue([task])
    vi.mocked(getTask).mockReset().mockImplementation(async (id) => ({ ...task, id }))
    vi.mocked(getTaskLogs).mockReset().mockResolvedValue({
      task_id: task.id,
      lines: [{ sequence: 1, time: task.updated_time, level: 'INFO', type: 'log', source: 'worker', message: '采集中' }],
      message: '',
    })
    vi.mocked(cancelTask).mockReset().mockResolvedValue({ ...task, status: 'STOPPING' })
    vi.mocked(cleanupTasks).mockReset().mockResolvedValue({
      matched: 1,
      dismissed: 1,
      dismissed_by: 'local-user',
      skipped_active: 0,
      skipped_unacknowledged: 0,
      artifacts_deleted: 0,
      task_ids: [task.id],
      counts: { completed: 1, cancelled: 0, expired: 0, alerts: 0 },
    })
    vi.mocked(dismissTask).mockReset().mockResolvedValue({
      matched: 1,
      dismissed: 1,
      dismissed_by: 'local-user',
      skipped_active: 0,
      skipped_unacknowledged: 0,
      artifacts_deleted: 0,
      task_ids: [task.id],
      counts: { completed: 0, cancelled: 0, expired: 0, alerts: 0 },
    })
    vi.mocked(acknowledgeTask).mockReset().mockResolvedValue({
      acknowledged: 1,
      task_ids: [task.id],
      acknowledged_at: '2026-07-29T08:00:00Z',
    })
    vi.mocked(acknowledgeAllTaskAlerts).mockReset().mockResolvedValue({
      acknowledged: 1,
      task_ids: [task.id],
      acknowledged_at: '2026-07-29T08:00:00Z',
    })
    vi.stubGlobal('window', { setTimeout, clearTimeout, setInterval, clearInterval })
    vi.stubGlobal('WebSocket', undefined)
    FakeWebSocket.instances = []
  })

  it('applies task snapshots from WebSocket and releases the connection', async () => {
    vi.stubGlobal('window', {
      setTimeout,
      clearTimeout,
      setInterval,
      clearInterval,
      location: { origin: 'http://127.0.0.1:5173', protocol: 'http:', host: '127.0.0.1:5173' },
    })
    vi.stubGlobal('WebSocket', FakeWebSocket)
    const store = useTaskStore()

    store.acquirePolling('device-detail-panel')
    expect(FakeWebSocket.instances).toHaveLength(1)
    expect(FakeWebSocket.instances[0].url).toBe('ws://127.0.0.1:5173/ws/tasks?snapshot=metadata-v1')

    const completed = { ...task, status: 'COMPLETED' as const, progress: 100 }
    await vi.waitFor(() => expect(store.tasks).toEqual([task]))
    vi.mocked(listTasks).mockResolvedValue([completed])
    FakeWebSocket.instances[0].receive({
      type: 'snapshot',
      payload: { tasks: [completed] },
    })
    await vi.waitFor(() => expect(store.tasks).toEqual([completed]))

    store.releasePolling('device-detail-panel')
    expect(FakeWebSocket.instances[0].readyState).toBe(3)
  })

  describe('Trackside optical WebSocket refresh', () => {
    const optical: TaskItem = { ...task, type: 'trackside_ap_optical_update', site_name: 'alpha' }

    function begin() {
      vi.useFakeTimers()
      vi.stubGlobal('window', {
        setTimeout, clearTimeout, setInterval, clearInterval,
        location: { origin: 'http://127.0.0.1:5173', protocol: 'http:', host: '127.0.0.1:5173' },
      })
      vi.stubGlobal('WebSocket', FakeWebSocket)
      setActiveSiteContext({ site_id: 'alpha' })
      vi.mocked(listTasks).mockResolvedValue([optical])
      const store = useTaskStore()
      store.acquirePolling('optical-event-test')
      return { store, socket: FakeWebSocket.instances[0]! }
    }

    function opticalProgress(site = 'alpha') {
      return { type: 'progress', task_id: optical.id, payload: { stage: 'trackside_ap.fit_ap.collect', site_name: site } }
    }

    it('keeps the first authoritative read and limits a three-second burst to three list reads', async () => {
      const { store, socket } = begin()
      try {
        await store.refresh()
        vi.mocked(listTasks).mockClear()
        for (let index = 0; index < 60; index += 1) {
          socket.receive(opticalProgress())
          await vi.advanceTimersByTimeAsync(50)
          if (index === 5) expect(listTasks).toHaveBeenCalledTimes(1)
        }
        expect(listTasks).toHaveBeenCalledTimes(3)
      } finally {
        store.releasePolling('optical-event-test')
        clearSiteContext()
        vi.useRealTimers()
      }
    })

    it.each([
      ['finished', 'COMPLETED'],
      ['error', 'FAILED'],
      ['cancelled', 'CANCELLED'],
    ] as const)('keeps one immediate %s follow-up when an older read is in flight', async (type, status) => {
      const { store, socket } = begin()
      try {
        await store.refresh()
        vi.mocked(listTasks).mockClear()
        let completeOlder!: (tasks: TaskItem[]) => void
        vi.mocked(listTasks).mockImplementationOnce(() => new Promise((resolve) => { completeOlder = resolve }))
        const old = store.refresh()
        vi.mocked(listTasks).mockResolvedValue([{ ...optical, status }])
        const terminal = store.waitForTaskTerminal(optical.id, optical.type)

        socket.receive(opticalProgress()) // a normal delayed refresh is already scheduled
        socket.receive({ type, task_id: optical.id })
        socket.receive({ type, task_id: optical.id })
        await vi.advanceTimersByTimeAsync(0)
        expect(listTasks).toHaveBeenCalledTimes(1)
        completeOlder([optical])
        await old
        await vi.advanceTimersByTimeAsync(0)
        expect(listTasks).toHaveBeenCalledTimes(2)
        await expect(terminal).resolves.toMatchObject({ status })
      } finally {
        store.releasePolling('optical-event-test')
        clearSiteContext()
        vi.useRealTimers()
      }
    })

    it('refreshes STOPPING immediately and keeps fallback polling after disconnect', async () => {
      const { store, socket } = begin()
      try {
        await store.refresh()
        vi.mocked(listTasks).mockClear()
        vi.mocked(listTasks).mockResolvedValue([{ ...optical, status: 'STOPPING' }])
        socket.receive(opticalProgress())
        socket.receive({ type: 'state', task_id: optical.id, payload: { state: 'STOPPING' } })
        await vi.advanceTimersByTimeAsync(0)
        expect(store.tasks[0]?.status).toBe('STOPPING')
        expect(listTasks).toHaveBeenCalledTimes(1)

        socket.close()
        vi.mocked(listTasks).mockResolvedValue([{ ...optical, status: 'CANCELLED' }])
        await vi.advanceTimersByTimeAsync(4_000)
        expect(store.tasks[0]?.status).toBe('CANCELLED')
        expect(listTasks).toHaveBeenCalledTimes(2)
      } finally {
        store.releasePolling('optical-event-test')
        clearSiteContext()
        vi.useRealTimers()
      }
    })

    it('does not count cancellation of the old Site read as a list error', async () => {
      const { store, socket } = begin()
      try {
        await store.refresh()
        vi.mocked(listTasks).mockClear()
        vi.mocked(listTasks).mockImplementationOnce((_site, signal) => new Promise((_resolve, reject) => {
          signal?.addEventListener('abort', () => reject(new Error('old Site request aborted')), { once: true })
        }))
        const old = store.refresh()
        socket.receive(opticalProgress())
        markSiteContextSwitching()
        setActiveSiteContext({ site_id: 'beta' })
        vi.mocked(listTasks).mockResolvedValue([{ ...optical, site_name: 'beta' }])
        await old
        await vi.advanceTimersByTimeAsync(1_200)
        expect(store.tasks[0]?.site_name).toBe('beta')
        expect(store.failures).toBe(0)
        expect(store.error).toBe('')
        expect(listTasks).toHaveBeenCalledTimes(2)
      } finally {
        store.releasePolling('optical-event-test')
        clearSiteContext()
        vi.useRealTimers()
      }
    })

    it('discards queued events and delayed list results after a Site switch', async () => {
      const { store, socket } = begin()
      try {
        await store.refresh()
        let completeOld!: (tasks: TaskItem[]) => void
        vi.mocked(listTasks).mockImplementationOnce(() => new Promise((resolve) => { completeOld = resolve }))
        const old = store.refresh()
        const [oldSite, oldSignal] = vi.mocked(listTasks).mock.calls.at(-1)!
        expect(oldSite).toBe('alpha')
        socket.receive(opticalProgress())
        markSiteContextSwitching()
        expect(oldSignal?.aborted).toBe(true)
        socket.receive({ type: 'finished', task_id: optical.id })
        setActiveSiteContext({ site_id: 'beta' })
        const next = { ...optical, site_name: 'beta', name: 'new site' }
        vi.mocked(listTasks).mockResolvedValue([next])
        await vi.advanceTimersByTimeAsync(0)
        expect(store.tasks).toEqual([next])
        const [newSite, newSignal] = vi.mocked(listTasks).mock.calls.at(-1)!
        expect(newSite).toBe('beta')
        expect(newSignal?.aborted).toBe(false)
        expect(newSignal).not.toBe(oldSignal)
        const reads = vi.mocked(listTasks).mock.calls.length
        completeOld([optical])
        await old
        socket.receive(opticalProgress('alpha'))
        await vi.advanceTimersByTimeAsync(1_200)
        expect(store.tasks).toEqual([next])
        expect(listTasks).toHaveBeenCalledTimes(reads)
      } finally {
        store.releasePolling('optical-event-test')
        clearSiteContext()
        vi.useRealTimers()
      }
    })
  })

  it('coalesces live log invalidations and discards them after a task switch', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('window', {
      setTimeout, clearTimeout, setInterval, clearInterval,
      location: { origin: 'http://127.0.0.1:5173', protocol: 'http:', host: '127.0.0.1:5173' },
    })
    vi.stubGlobal('WebSocket', FakeWebSocket)
    const store = useTaskStore()
    store.acquirePolling('test-live-log')
    try {
      await store.selectTask('task-1')
      vi.mocked(getTaskLogs).mockClear()
      const socket = FakeWebSocket.instances[0]!
      socket.receive({ type: 'log', task_id: 'unrelated-task' })
      await vi.advanceTimersByTimeAsync(250)
      expect(getTaskLogs).not.toHaveBeenCalled()

      socket.receive({ type: 'log', task_id: 'task-1' })
      socket.receive({ type: 'progress', task_id: 'task-1' })
      await vi.advanceTimersByTimeAsync(250)
      expect(getTaskLogs).toHaveBeenCalledTimes(1)
      expect(vi.mocked(getTaskLogs).mock.calls[0]?.[0]).toBe('task-1')

      socket.receive({ type: 'log', task_id: 'task-1' })
      await store.selectTask('task-2')
      vi.mocked(getTaskLogs).mockClear()
      await vi.advanceTimersByTimeAsync(250)
      expect(getTaskLogs).not.toHaveBeenCalled()
    } finally {
      store.setDetailVisible(false)
      store.releasePolling('test-live-log')
      vi.useRealTimers()
    }
  })

  it('keeps selected detail separate from sparse list refreshes', async () => {
    const detail: TaskItem = {
      ...task,
      text_integrity: 'current_corrupted',
      text_integrity_reason: 'worker_protocol_decode_failed',
      producer_kind: 'local_worker',
      details: { diagnostic: 'preserved' },
    }
    vi.mocked(getTask).mockResolvedValue(detail)
    vi.mocked(listTasks).mockResolvedValue([{ ...task, text_integrity: 'ok' }])
    const store = useTaskStore()

    await store.selectTask(task.id)
    await store.refresh()

    expect(store.selectedDetail).toEqual(detail)
    expect(store.selected?.details).toEqual({ diagnostic: 'preserved' })
    expect(store.selected?.text_integrity).toBe('current_corrupted')
    expect(store.tasks[0].text_integrity).toBe('ok')
  })

  it('expands logs for every selected task and stops detail/log polling on final cleanup', async () => {
    vi.useFakeTimers()
    window.setTimeout = setTimeout
    window.clearTimeout = clearTimeout
    window.setInterval = setInterval
    window.clearInterval = clearInterval
    const store = useTaskStore()

    store.acquirePolling('main-window')
    await vi.runAllTicks()
    await store.selectTask(task.id)
    await vi.runAllTicks()
    expect(store.logsExpanded).toBe(true)
    expect(getTaskLogs).toHaveBeenLastCalledWith(task.id, 300)

    store.setLogsExpanded(false)
    const hiddenLogCalls = vi.mocked(getTaskLogs).mock.calls.length
    await vi.advanceTimersByTimeAsync(1000)
    expect(getTaskLogs).toHaveBeenCalledTimes(hiddenLogCalls)
    expect(store.logs).toHaveLength(1)

    store.setLogsExpanded(true)
    await vi.runAllTicks()
    expect(getTaskLogs).toHaveBeenCalledTimes(hiddenLogCalls + 1)

    store.setDetailVisible(false)
    expect(store.logsExpanded).toBe(false)
    await store.selectTask('task-2')
    await vi.runAllTicks()
    expect(store.logsExpanded).toBe(true)
    expect(getTaskLogs).toHaveBeenLastCalledWith('task-2', 300)

    const detailCalls = vi.mocked(getTask).mock.calls.length
    const logCalls = vi.mocked(getTaskLogs).mock.calls.length
    store.releasePolling('main-window')
    await vi.advanceTimersByTimeAsync(5000)
    expect(getTask).toHaveBeenCalledTimes(detailCalls)
    expect(getTaskLogs).toHaveBeenCalledTimes(logCalls)
    expect('requestCancel' in store).toBe(true)
    vi.useRealTimers()
  })

  it('stops status polling after a terminal snapshot', async () => {
    vi.useFakeTimers()
    window.setTimeout = setTimeout
    window.clearTimeout = clearTimeout
    window.setInterval = setInterval
    window.clearInterval = clearInterval
    const completed = { ...task, status: 'COMPLETED' as const, progress: 100 }
    vi.mocked(getTask).mockResolvedValue(completed)
    const store = useTaskStore()

    store.acquirePolling('terminal-detail')
    await store.selectTask(completed.id)
    await vi.advanceTimersByTimeAsync(5000)

    expect(getTask).toHaveBeenCalledTimes(1)
    expect(store.selected?.status).toBe('COMPLETED')
    store.releasePolling('terminal-detail')
    vi.useRealTimers()
  })

  it('waits for a shared terminal list snapshot and releases its polling consumer', async () => {
    vi.mocked(listTasks)
      .mockResolvedValueOnce([{ ...task }])
      .mockResolvedValueOnce([{ ...task, status: 'COMPLETED', progress: 100 }])
    const store = useTaskStore()

    const waiting = store.waitForTaskTerminal(task.id, task.type)
    await vi.waitFor(() => expect(listTasks).toHaveBeenCalledOnce())
    await store.refresh()

    await expect(waiting).resolves.toMatchObject({ id: task.id, status: 'COMPLETED' })
    expect(store.tasks[0]?.status).toBe('COMPLETED')
    const calls = vi.mocked(listTasks).mock.calls.length
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(vi.mocked(listTasks).mock.calls.length).toBe(calls)
  })

  it.each(['ABORTED', 'STOPPED'] as const)('resolves for the %s terminal status', async (status) => {
    vi.mocked(listTasks)
      .mockResolvedValueOnce([{ ...task }])
      .mockResolvedValueOnce([{ ...task, status }])
    const store = useTaskStore()

    const waiting = store.waitForTaskTerminal(task.id, task.type)
    await vi.waitFor(() => expect(listTasks).toHaveBeenCalledOnce())
    await store.refresh()

    await expect(waiting).resolves.toMatchObject({ id: task.id, status })
    expect(store.tasks[0]?.status).toBe(status)
  })

  it('rejects a terminal snapshot with an unexpected task type', async () => {
    const completed = { ...task, status: 'COMPLETED' as const, progress: 100 }
    vi.mocked(listTasks).mockResolvedValue([completed])
    const store = useTaskStore()

    await expect(store.waitForTaskTerminal(task.id, 'trackside_ap_optical_update'))
      .rejects.toThrow('任务类型不匹配')
  })

  it('stops log tail polling after a terminal event', async () => {
    vi.useFakeTimers()
    window.setTimeout = setTimeout
    window.clearTimeout = clearTimeout
    window.setInterval = setInterval
    window.clearInterval = clearInterval
    vi.mocked(getTaskLogs).mockResolvedValue({
      task_id: task.id,
      lines: [{
        sequence: 2,
        time: task.updated_time,
        level: 'INFO',
        type: 'finished',
        source: 'worker',
        message: 'COMPLETED',
      }],
      message: '',
    })
    const store = useTaskStore()

    store.acquirePolling('terminal-log')
    await store.selectTask(task.id)
    await vi.runAllTicks()
    const calls = vi.mocked(getTaskLogs).mock.calls.length
    await vi.advanceTimersByTimeAsync(5000)

    expect(getTaskLogs).toHaveBeenCalledTimes(calls)
    expect(store.logs[0]?.type).toBe('finished')
    store.releasePolling('terminal-log')
    vi.useRealTimers()
  })

  it('keeps a confirmed terminal detail when a late 404 arrives', async () => {
    const running = { ...task }
    const completed = { ...task, status: 'COMPLETED' as const, progress: 100 }
    vi.mocked(getTask).mockResolvedValueOnce(running).mockRejectedValueOnce(
      new ApiRequestError('任务不存在', 404),
    )
    const store = useTaskStore()

    await store.selectTask(task.id)
    store.selected = completed
    await store.refreshSelected()

    expect(store.selected?.status).toBe('COMPLETED')
    expect(store.detailError).toBe('')
  })

  it('shows a real 404 when no valid snapshot was ever received', async () => {
    vi.mocked(getTask).mockRejectedValue(new ApiRequestError('任务不存在', 404))
    const store = useTaskStore()

    await expect(store.selectTask('never-existing-task-id')).rejects.toThrow('任务不存在')
    expect(store.selected).toBeNull()
    expect(store.detailError).toBe('任务不存在')
  })

  it('applies dismiss and acknowledge WebSocket events without a list refresh', async () => {
    vi.stubGlobal('window', {
      setTimeout,
      clearTimeout,
      setInterval,
      clearInterval,
      location: { origin: 'http://127.0.0.1:5173', protocol: 'http:', host: '127.0.0.1:5173' },
    })
    vi.stubGlobal('WebSocket', FakeWebSocket)
    const store = useTaskStore()
    const failed = { ...task, id: 'failed-1', status: 'FAILED' as const }
    vi.mocked(listTasks).mockResolvedValue([failed, { ...task, id: 'done-1', status: 'COMPLETED' }])
    store.acquirePolling('task-center-events')
    await vi.waitFor(() => expect(store.tasks).toHaveLength(2))
    const refreshCalls = vi.mocked(listTasks).mock.calls.length

    FakeWebSocket.instances[0].receive({
      type: 'tasks.acknowledged',
      payload: { task_ids: ['failed-1'], acknowledged_at: '2026-07-29T08:00:00Z' },
    })
    expect(store.tasks.find((item) => item.id === 'failed-1')?.acknowledged_at)
      .toBe('2026-07-29T08:00:00Z')

    FakeWebSocket.instances[0].receive({
      type: 'tasks.dismissed',
      payload: { task_ids: ['done-1'] },
    })
    expect(store.tasks.map((item) => item.id)).toEqual(['failed-1'])
    expect(listTasks).toHaveBeenCalledTimes(refreshCalls)
    store.releasePolling('task-center-events')
  })

  it('does not overlap log requests or apply a previous task response after switching', async () => {
    vi.useFakeTimers()
    window.setTimeout = setTimeout
    window.clearTimeout = clearTimeout
    window.setInterval = setInterval
    window.clearInterval = clearInterval
    let resolveFirst: ((value: Awaited<ReturnType<typeof getTaskLogs>>) => void) | undefined
    vi.mocked(getTaskLogs)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockResolvedValueOnce({
        task_id: 'task-2',
        lines: [{ sequence: 2, time: task.updated_time, level: 'INFO', type: 'log', source: 'worker', message: '任务 B' }],
        message: '',
      })
    const store = useTaskStore()
    store.acquirePolling('main-window')
    await vi.runAllTicks()

    await store.selectTask(task.id)
    await vi.runAllTicks()
    await vi.advanceTimersByTimeAsync(1000)
    expect(getTaskLogs).toHaveBeenCalledTimes(1)

    await store.selectTask('task-2')
    await vi.runAllTicks()
    expect(getTaskLogs).toHaveBeenCalledTimes(2)
    expect(store.logs[0]?.message).toBe('任务 B')

    resolveFirst?.({
      task_id: task.id,
      lines: [{ sequence: 1, time: task.updated_time, level: 'INFO', type: 'log', source: 'worker', message: '任务 A' }],
      message: '',
    })
    await vi.runAllTicks()
    expect(store.logs[0]?.message).toBe('任务 B')

    store.releasePolling('main-window')
    vi.useRealTimers()
  })

  it('keeps the newest detail when an earlier task response arrives late', async () => {
    let resolveTaskA: ((value: TaskItem) => void) | undefined
    let resolveTaskB: ((value: TaskItem) => void) | undefined
    vi.mocked(getTask).mockImplementation((id) => new Promise((resolve) => {
      if (id === 'task-A') resolveTaskA = resolve
      else resolveTaskB = resolve
    }))
    const store = useTaskStore()

    const taskA = store.selectTask('task-A')
    const taskB = store.selectTask('task-B')
    resolveTaskB?.({ ...task, id: 'task-B', name: '任务 B' })
    await taskB
    expect(store.selected?.id).toBe('task-B')

    resolveTaskA?.({ ...task, id: 'task-A', name: '任务 A' })
    await taskA
    expect(store.selected?.id).toBe('task-B')
    expect(store.detailLoading).toBe(false)
  })

  it('drops a pending detail when the same ID exists at the next Site', async () => {
    const store = useTaskStore()
    let resolveOld!: (task: TaskItem) => void
    vi.mocked(getTask).mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve }))
    setActiveSiteContext({ site_id: 'alpha' })
    try {
      const request = store.selectTask('shared-id')
      expect(getTask).toHaveBeenCalledWith('shared-id', 'alpha')
      markSiteContextSwitching()
      setActiveSiteContext({ site_id: 'beta' })
      resolveOld({ id: 'shared-id', site_name: 'alpha' } as TaskItem)
      await request
      expect(store.selected).toBeNull()
      expect(store.detailLoading).toBe(false)
    } finally {
      clearSiteContext()
    }
  })

  it('clears selected detail and logs when the detail drawer closes', async () => {
    const store = useTaskStore()
    await store.selectTask(task.id)
    store.logs = [{
      sequence: 1,
      time: task.updated_time,
      level: 'INFO',
      type: 'log',
      source: 'worker',
      message: '旧日志',
    }]

    store.setDetailVisible(false)

    expect(store.selected).toBeNull()
    expect(store.logs).toEqual([])
    expect(store.logsExpanded).toBe(false)
    expect(store.detailError).toBe('')
    expect(store.logError).toBe('')
  })

  it('does not overlap list requests and reports after three failures', async () => {
    let rejectRequest: ((reason?: unknown) => void) | undefined
    vi.mocked(listTasks).mockImplementation(() => new Promise((_, reject) => { rejectRequest = reject }))
    const store = useTaskStore()
    const first = store.refresh()
    void store.refresh()
    expect(listTasks).toHaveBeenCalledOnce()
    rejectRequest?.(new Error('offline'))
    await first
    expect(store.error).toBe('')

    vi.mocked(listTasks).mockRejectedValue(new Error('offline'))
    await store.refresh()
    await store.refresh()
    expect(store.error).toContain('任务中心刷新失败')
  })

  it('refreshes once after cleanup so the list remains backed by server truth', async () => {
    vi.mocked(listTasks).mockResolvedValueOnce([])
    const store = useTaskStore()

    const result = await store.cleanupHistory('completed')

    expect(result.dismissed).toBe(1)
    expect(listTasks).toHaveBeenCalledOnce()
    expect(store.tasks).toEqual([])
  })

  it('keeps polling until main, task window and network page all release', async () => {
    vi.useFakeTimers()
    window.setTimeout = setTimeout
    window.clearTimeout = clearTimeout
    window.setInterval = setInterval
    window.clearInterval = clearInterval
    const store = useTaskStore()

    store.acquirePolling('main-window')
    store.acquirePolling('task-window')
    store.acquirePolling('network-page')
    await vi.runAllTicks()
    const initialCalls = vi.mocked(listTasks).mock.calls.length

    store.releasePolling('network-page')
    store.releasePolling('main-window')
    await vi.advanceTimersByTimeAsync(5000)
    expect(listTasks).toHaveBeenCalledTimes(initialCalls + 1)

    const callsBeforeFinalRelease = vi.mocked(listTasks).mock.calls.length
    store.releasePolling('task-window')
    await vi.advanceTimersByTimeAsync(10000)
    expect(listTasks).toHaveBeenCalledTimes(callsBeforeFinalRelease)
    vi.useRealTimers()
  })

  it('slows the list poll to one minute while the document is hidden', async () => {
    vi.useFakeTimers()
    window.setTimeout = setTimeout
    window.clearTimeout = clearTimeout
    window.setInterval = setInterval
    window.clearInterval = clearInterval
    vi.stubGlobal('document', { visibilityState: 'hidden' })
    const store = useTaskStore()

    store.acquirePolling('hidden-window')
    await vi.runAllTicks()
    const initialCalls = vi.mocked(listTasks).mock.calls.length
    await vi.advanceTimersByTimeAsync(59_999)
    expect(listTasks).toHaveBeenCalledTimes(initialCalls)
    await vi.advanceTimersByTimeAsync(1)
    expect(listTasks).toHaveBeenCalledTimes(initialCalls + 1)

    store.releasePolling('hidden-window')
    vi.stubGlobal('document', { visibilityState: 'visible' })
    vi.useRealTimers()
  })

  it('handles cancel success, owner conflict and failure messages', async () => {
    const store = useTaskStore()
    await store.selectTask(task.id)
    await store.requestCancel()
    expect(store.selected?.status).toBe('STOPPING')

    for (const message of ['任务当前不可停止', '后端连接失败']) {
      vi.mocked(cancelTask).mockRejectedValueOnce(new Error(message))
      store.selected = { ...task }
      await expect(store.requestCancel()).rejects.toThrow(message)
      expect(store.detailError).toBe(message)
    }
  })
})
