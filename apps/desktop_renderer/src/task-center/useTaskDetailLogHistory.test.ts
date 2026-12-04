import { effectScope, ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { getTaskLogs } from '../api/tasks'
import type { TaskLogLine, TaskLogTail } from '../types/task'
import { useTaskDetailLogHistory } from './useTaskDetailLogHistory'

vi.mock('../api/tasks', () => ({ getTaskLogs: vi.fn() }))
const fetchLogs = vi.mocked(getTaskLogs)

function page(start: number, length = 300): TaskLogLine[] {
  return Array.from({ length }, (_, index) => ({
    sequence: start + index, time: '', level: 'INFO', type: 'progress', source: 'worker', message: '消息',
  }))
}

function createHistory() {
  const scope = effectScope()
  const task = ref('task-a')
  const site = ref('site-a')
  const visible = ref(true)
  const live = ref(page(400))
  const history = scope.run(() => useTaskDetailLogHistory({
    taskId: () => task.value,
    site: () => site.value,
    visible: () => visible.value,
    liveLogs: () => live.value,
  }))!
  return { scope, task, site, visible, live, history }
}

beforeEach(() => fetchLogs.mockReset())

describe('task detail log history', () => {
  it('holds an older page when live logs continue, then resumes the current live page', async () => {
    const { scope, live, history } = createHistory()
    fetchLogs.mockResolvedValueOnce({ lines: page(100), task_id: 'task-a', message: '' })
    await history.loadOlderLogs()
    live.value = page(500)
    expect(fetchLogs).toHaveBeenCalledWith('task-a', 300, 'site-a', 400)
    expect(history.displayedLogs.value[0].sequence).toBe(100)
    expect(history.browsingHistory.value).toBe(true)
    history.showLatestLogs()
    expect(history.displayedLogs.value[0].sequence).toBe(500)
    scope.stop()
  })

  it('discards late history requests after a site change', async () => {
    const { scope, site, history } = createHistory()
    let resolve!: (value: TaskLogTail) => void
    fetchLogs.mockImplementationOnce(() => new Promise(done => { resolve = done }))
    const loading = history.loadOlderLogs()
    site.value = 'site-b'
    resolve({ lines: page(100), task_id: 'task-a', message: '' })
    await loading
    expect(history.displayedLogs.value[0].sequence).toBe(400)
    expect(history.loadingOlderLogs.value).toBe(false)
    scope.stop()
  })

  it('copies available logs across cursor pages in chronological sequence', async () => {
    const { scope, history } = createHistory()
    fetchLogs
      .mockResolvedValueOnce({ lines: page(400), task_id: 'task-a', message: '' })
      .mockResolvedValueOnce({ lines: page(100), task_id: 'task-a', message: '' })
      .mockResolvedValueOnce({ lines: page(99, 1), task_id: 'task-a', message: '' })
      .mockResolvedValueOnce({ lines: [], task_id: 'task-a', message: '' })
    const lines = await history.copyAllTaskLogs()
    expect(lines).toHaveLength(601)
    expect([lines?.[0].sequence, lines?.at(-1)?.sequence]).toEqual([99, 699])
    expect(fetchLogs.mock.calls.map(call => call[3])).toEqual([undefined, 400, 100, 99])
    scope.stop()
  })
})
