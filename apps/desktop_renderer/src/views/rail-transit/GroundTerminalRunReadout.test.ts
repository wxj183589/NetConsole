// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GroundExecutionModes from './GroundExecutionModes.vue'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const http = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('../../api/client', async (original) => ({
  ...await original<typeof import('../../api/client')>(), apiRequest: http.request,
}))

const mode = 'COLLECT_ONLY'
const site = 'test-site'
const id = 'v2run_0123456789abcdef0123456789abcdef'
function modes(terminal?: boolean, site_id = site) {
  return { site_id, modes: [
    { mode: 'STANDARD', available: false, reason: '传统采集已禁用' },
    { mode, available: false, reason: '未接入采集', can_status: true, can_stop: false, can_read_terminal: terminal },
    { mode: 'OFFLINE_REPLAY', available: false, reason: '未接入回放' },
  ] }
}
const confirmed = {
  run_id: id, site_id: site, mode, state: 'COMPLETED', message: 'private-data-path-or-hash',
  progress: { received: 2, persisted: 2, parsed: 0, projected: 0 },
}
const mountModes = () => mount(GroundExecutionModes, { global: { stubs: {
  RouterLink: { template: '<a><slot /></a>' },
  ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
} } })
const reads = () => http.request.mock.calls.filter(([url]) => String(url).includes('/execution-runs/'))
const methods = () => http.request.mock.calls.map(([, opts]) => opts?.method ?? 'GET')
const openReadout = async () => {
  const view = mountModes()
  await flushPromises()
  await view.get('select').setValue(mode)
  return view
}

describe('actual Ground execution panel: read-only D05 terminal status', () => {
  afterEach(() => { vi.resetAllMocks() })

  it.each([undefined, false])('does not infer terminal read from generic live status (%s)', async (terminal) => {
    http.request.mockResolvedValueOnce(modes(terminal))
    const view = await openReadout()
    expect(view.find('[data-test="terminal-run-id"]').exists()).toBe(false)
    expect(reads()).toHaveLength(0)
    expect(methods()).toEqual(['GET'])
    view.unmount()
  })

  it('requires exact input and makes a single scoped GET, not a start or live poll', async () => {
    http.request.mockResolvedValueOnce(modes(true)).mockResolvedValueOnce(confirmed)
    const view = mountModes()
    await flushPromises()
    expect(view.find('[data-test="terminal-run-id"]').exists()).toBe(false)
    await view.get('select').setValue(mode)
    expect(reads()).toHaveLength(0)
    const input = view.get('[data-test="terminal-run-id"]')
    await input.setValue('known-but-not-a-v2-id')
    expect(view.get<HTMLButtonElement>('[data-test="read-terminal-run"]').element.disabled).toBe(true)
    await view.get('form').trigger('submit')
    expect(reads()).toHaveLength(0)
    await input.setValue(id)
    await view.get('form').trigger('submit')
    await flushPromises()
    const [[path, options]] = reads()
    expect(reads()).toHaveLength(1)
    const query = new URL(String(path), 'http://localhost')
    expect(query.pathname).toBe(`/api/rail-transit/ground-unattended/execution-runs/${id}`)
    expect(Object.fromEntries(query.searchParams)).toEqual({ expected_site_id: site, mode })
    expect(options.signal).toBeInstanceOf(AbortSignal)
    expect(options.coalesce).toBe(false)
    const result = view.get('[data-test="confirmed-terminal-run"]').text()
    expect(result).toContain('已核验终态：已完成')
    expect(result).toContain('已接收 2')
    expect(result).not.toContain(confirmed.message)
    expect(view.find('[data-test="stop-managed"]').exists()).toBe(false)
    expect(methods()).toEqual(['GET', 'GET'])
    view.unmount()
  })

  it('reports a failure with unrecorded counters, not false zeros', async () => {
    http.request.mockResolvedValueOnce(modes(true)).mockResolvedValueOnce({ ...confirmed, state: 'FAILED', progress: null })
    const view = await openReadout()
    await view.get('[data-test="terminal-run-id"]').setValue(id)
    await view.get('form').trigger('submit')
    await flushPromises()
    const result = view.get('[data-test="confirmed-terminal-run"]').text()
    expect(result).toContain('失败')
    expect(result).toContain('未记录阶段计数')
    expect(result).not.toContain('已接收')
    view.unmount()
  })

  it('distinguishes a recorded seal failure from lost Raw or a successful export', async () => {
    http.request.mockResolvedValueOnce(modes(true)).mockResolvedValueOnce({
      ...confirmed, state: 'FAILED', progress: {
        ...confirmed.progress, received: 1, persisted: 1, failed: 1,
        last_issue: 'SEAL_FAILED', raw_segment_state: 'SEAL_FAILED', raw_transfer_state: 'NOT_EXPORTED',
      },
    })
    const view = await openReadout()
    try {
      await view.get('[data-test="terminal-run-id"]').setValue(id)
      await view.get('form').trigger('submit')
      await flushPromises()
      const result = view.get('[data-test="confirmed-terminal-run"]').text()
      expect(result).toContain('已核验终态：失败')
      expect(result).toContain('已确认原始回执 1')
      expect(result).toContain('原始数据封段：失败')
      expect(result).toContain('导出：未生成导出包')
      expect(result).toContain('本次查询不重新核验原始文件')
      expect(result).not.toContain('封段完成')
      expect(methods()).toEqual(['GET', 'GET'])
    } finally {
      view.unmount()
    }
  })

  it.each([
    { ...confirmed, state: 'RUNNING' },
    { ...confirmed, site_id: 'spoofed-site' },
    { ...confirmed, mode: 'OFFLINE_REPLAY' },
    { ...confirmed, run_id: 'v2run_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' },
  ])('does not present an unconfirmed or mismatched response as terminal', async (observed) => {
    http.request.mockResolvedValueOnce(modes(true)).mockResolvedValueOnce(observed)
    const view = await openReadout()
    await view.get('[data-test="terminal-run-id"]').setValue(id)
    await view.get('form').trigger('submit')
    await flushPromises()
    expect(view.get('[role="alert"]').text()).toContain('无法确认此任务的终态')
    expect(view.find('[data-test="confirmed-terminal-run"]').exists()).toBe(false)
    expect(methods()).toEqual(['GET', 'GET'])
    view.unmount()
  })

  it('keeps an HTTP error local without exposing its message or starting a fallback', async () => {
    http.request.mockResolvedValueOnce(modes(true)).mockRejectedValueOnce(new Error('sensitive diagnostic'))
    const view = await openReadout()
    await view.get('[data-test="terminal-run-id"]').setValue(id)
    await view.get('form').trigger('submit')
    await flushPromises()
    expect(view.get('[role="alert"]').text()).toContain('无法确认此任务的终态')
    expect(view.text()).not.toContain('sensitive diagnostic')
    expect(methods()).toEqual(['GET', 'GET'])
    view.unmount()
  })

  it('aborts stale scope on site switch, clears input and never implicitly checks the new site', async () => {
    let finish!: (reply: typeof confirmed) => void
    const delayed = new Promise<typeof confirmed>(resolve => { finish = resolve })
    http.request.mockResolvedValueOnce(modes(true)).mockReturnValueOnce(delayed)
    const view = await openReadout()
    await view.get('[data-test="terminal-run-id"]').setValue(id)
    await view.get('form').trigger('submit')
    const [[, options]] = reads()
    http.request.mockResolvedValueOnce(modes(true, 'different-site'))
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    await flushPromises()
    expect(options.signal.aborted).toBe(true)
    finish(confirmed)
    await flushPromises()
    expect(view.find('[data-test="confirmed-terminal-run"]').exists()).toBe(false)
    expect(view.get<HTMLInputElement>('[data-test="terminal-run-id"]').element.value).toBe('')
    expect(reads()).toHaveLength(1)
    expect(methods()).toEqual(['GET', 'GET', 'GET'])
    view.unmount()
  })
})
