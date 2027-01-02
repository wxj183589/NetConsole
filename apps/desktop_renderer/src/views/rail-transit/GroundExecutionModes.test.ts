import { ApiRequestError } from '../../api/client'
// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GroundExecutionModes from './GroundExecutionModes.vue'
import GroundUnattendedEntry from './GroundUnattendedEntry.vue'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const api = vi.hoisted(() => ({ modes: vi.fn(), preflight: vi.fn(), start: vi.fn(), isolatedStandard: vi.fn(), status: vi.fn(), stop: vi.fn(), resources: vi.fn() }))
vi.mock('../../api/groundUnattended', () => ({ getGroundExecutionModes: api.modes, getGroundReplayPreflight: api.preflight, startGroundMode: api.start, startGroundIsolatedStandard: api.isolatedStandard, getGroundManagedRun: api.status, stopGroundManagedRun: api.stop, getGroundExecutionResources: api.resources }))
const options = { global: { stubs: {
  RouterLink: { template: '<a><slot /></a>' },
  ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
} } }
const modes = { site_id: 'test-site', modes: [
  { mode: 'STANDARD', available: false, reason: '传统调度已关闭' },
  { mode: 'COLLECT_ONLY', available: false, reason: '未接入' },
  { mode: 'OFFLINE_REPLAY', available: true, reason: '' },
] }

describe('existing Ground route mode selection', () => {
  beforeEach(() => { api.modes.mockResolvedValue(modes); api.start.mockResolvedValue({ state: 'COMPLETED', message: '离线完成' }) })
  afterEach(() => { vi.useRealTimers(); vi.resetAllMocks() })
  it('mounts only the light mode panel on the execution route', async () => {
    const wrapper = mount(GroundUnattendedEntry, { ...options, props: { initialTab: 'execution' } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('test-site'))
    expect(wrapper.findComponent(GroundExecutionModes).exists()).toBe(true)
    // Entire legacy controls workspace (and therefore its polling lifecycle) is absent.
    expect(wrapper.find('.ground-page').exists()).toBe(false)
    expect(wrapper.find('[aria-label="隔离运行资源"]').exists()).toBe(false)
    expect(api.resources).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('exposes isolated STANDARD only as an explicit separate action', async () => {
    api.modes.mockResolvedValueOnce({ ...modes, isolated_standard_available: true })
    api.isolatedStandard.mockResolvedValueOnce({
      state: 'COMPLETED', mode: 'STANDARD', message: '隔离标准流程完成',
      progress: { received: 2, persisted: 2, parsed: 2, projected: 2,
        failed: 0, duplicate_raw_receipts: 0, last_issue: null },
    })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    expect(wrapper.text()).toContain('不启动现场采集')
    await wrapper.get('[data-test="start-isolated-standard"]').trigger('click')
    await flushPromises()
    expect(api.isolatedStandard).toHaveBeenCalledExactlyOnceWith('test-site')
    expect(api.start).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('已投影2')
    wrapper.unmount()
  })
  it('never downgrades unsupported raw-only to standard; sends selected replay with its site', async () => {
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    const select = wrapper.get('select')
    await select.setValue('COLLECT_ONLY')
    expect(wrapper.text()).toContain('未接入')
    expect(wrapper.get('button').element.disabled).toBe(true)
    api.start.mockResolvedValueOnce({
      state: 'COMPLETED', message: '离线完成', mode: 'OFFLINE_REPLAY',
      progress: { received: 3, persisted: 3, parsed: 3, projected: 3, failed: 0, duplicate_raw_receipts: 0, last_issue: null },
    })
    await select.setValue('OFFLINE_REPLAY')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.start).toHaveBeenCalledTimes(1)
    expect(api.start).toHaveBeenCalledWith('OFFLINE_REPLAY', 'test-site')
    expect(wrapper.text()).toContain('离线完成')
    expect(wrapper.text()).toContain('已核验原始回执3')
    expect(wrapper.text()).not.toContain('已确认持久化')
    expect(api.status).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('requires a fresh explicit choice in dual replay and keeps each result attributed', async () => {
    api.modes.mockResolvedValue({ ...modes, v2_replay_sources: ['quick_ping', 'syslog'] })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue('OFFLINE_REPLAY')
    const source = wrapper.get('[data-test="offline-replay-source"]')
    expect((source.element as HTMLSelectElement).value).toBe('')
    expect(wrapper.get('button').element.disabled).toBe(true)
    await wrapper.get('button').trigger('click')
    expect(api.start).not.toHaveBeenCalled()
    await source.setValue('syslog')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.start).toHaveBeenNthCalledWith(1, 'OFFLINE_REPLAY', 'test-site', 'syslog')
    expect(wrapper.text()).toContain('Syslog · COMPLETED')
    await source.setValue('quick_ping')
    expect(wrapper.text()).not.toContain('Syslog · COMPLETED')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.start).toHaveBeenNthCalledWith(2, 'OFFLINE_REPLAY', 'test-site', 'quick_ping')
    expect(wrapper.text()).toContain('快 Ping 批次 · COMPLETED')
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    await flushPromises()
    expect((wrapper.get('[data-test="offline-replay-source"]').element as HTMLSelectElement).value).toBe('')
    wrapper.unmount()
  })
  it('runs source preflight only on request and discards a stale selection without starting replay', async () => {
    api.modes.mockResolvedValue({ ...modes, v2_replay_sources: ['quick_ping', 'syslog'], v2_replay_preflight_available: true })
    let delayed!: (value: unknown) => void
    api.preflight.mockImplementationOnce(() => new Promise(resolve => { delayed = resolve })).mockResolvedValueOnce({
      site_id: 'test-site', source: 'quick_ping', source_run_id: 'ping-synthetic', state: 'NEEDS_REPLAY',
      expected_observations: 3, verified_observations: 3, verified_facts: 0,
    }).mockResolvedValueOnce({
      site_id: 'test-site', source: 'syslog', source_run_id: 'syslog-synthetic', state: 'BLOCKED',
      expected_observations: 1, verified_observations: 0, verified_facts: 0, issue: 'RAW_UNVERIFIED',
    })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue('OFFLINE_REPLAY')
    const selector = wrapper.get('[data-test="offline-replay-source"]')
    const button = wrapper.get('[data-test="inspect-offline-replay"]')
    expect(button.attributes('disabled')).toBeDefined()
    await selector.setValue('syslog')
    expect(api.preflight).not.toHaveBeenCalled()
    await button.trigger('click')
    const [[, , staleSignal]] = api.preflight.mock.calls
    await selector.setValue('quick_ping')
    expect(staleSignal.aborted).toBe(true)
    await button.trigger('click')
    await flushPromises()
    delayed({ site_id: 'test-site', source: 'syslog', state: 'PUBLISHED', source_run_id: 'discarded-run' })
    await flushPromises()
    const report = wrapper.get('[data-test="replay-preflight-result"]')
    expect(report.text()).toContain('快 Ping 批次 · 原始证据已核验，尚未发布历史')
    expect(report.text()).toContain('3/3')
    expect(report.text()).not.toContain('discarded-run')
    await selector.setValue('syslog')
    await button.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="replay-preflight-result"]').text()).toContain('原始封段或回执不可核验')
    expect(api.start).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it.each([
    ['ANALYSIS_LEDGER_FAILED', '无法核对已有的处理记录'],
    ['FAILURE_RECEIPT_FAILED', '未能保存失败记录'],
  ])('shows the exact replay problem %s without implying loss of Raw', async (code, label) => {
    api.start.mockResolvedValueOnce({
      state: 'ERROR', message: '离线重放未完成', mode: 'OFFLINE_REPLAY',
      progress: { received: 1, persisted: 1, parsed: 0, projected: 0, failed: 1,
        duplicate_raw_receipts: 0, last_issue: code },
    })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue('OFFLINE_REPLAY')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get(`dd[title="${code}"]`).text()).toContain(label)
    expect(wrapper.text()).toContain('已核验原始回执1')
    expect(wrapper.text()).toContain('已投影0')
    wrapper.unmount()
  })
  it.each([
    ['CAPTURE_GENERATION_UNAVAILABLE', '未启动该源采集', 0],
    ['SOURCE_DRAIN_UNCONFIRMED', '采集源未确认排空，未封段或导出', 1],
  ])('distinguishes the recorded Raw count from %s', async (issue, label, persisted) => {
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === 'COLLECT_ONLY'
      ? { ...row, available: true, reason: '' } : row) })
    api.start.mockResolvedValueOnce({
      state: 'ERROR', message: '采集未完成', mode: 'COLLECT_ONLY',
      progress: { received: persisted, persisted, parsed: 0, projected: 0, failed: 1,
        duplicate_raw_receipts: 0, last_issue: issue },
    })
    const wrapper = mount(GroundExecutionModes, options)
    try {
      await flushPromises()
      await wrapper.get('select').setValue('COLLECT_ONLY')
      await wrapper.get('button').trigger('click')
      await flushPromises()
      expect(wrapper.get(`dd[title="${issue}"]`).text()).toContain(label)
      expect(wrapper.text()).toContain(`已确认持久化${persisted}`)
    } finally {
      wrapper.unmount()
    }
  })
  it('shows a partial seal without claiming bundle export', async () => {
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === 'COLLECT_ONLY'
      ? { ...row, available: true, reason: '' } : row) })
    api.start.mockResolvedValueOnce({
      state: 'ERROR', message: '采集中止', mode: 'COLLECT_ONLY',
      progress: { received: 1, persisted: 1, parsed: 0, projected: 0, failed: 0,
        duplicate_raw_receipts: 0, last_issue: 'CANCELLED', raw_segment_state: 'SEALED_PARTIAL', raw_transfer_state: 'NOT_EXPORTED',
        source_counts: [
          { name: 'quick_ping', received: 1, persisted: 1, failed: 0, last_issue: 'CANCELLED', raw_segment_state: 'SEALED_PARTIAL' },
          { name: 'syslog', received: 0, persisted: 0, failed: 0, last_issue: 'CANCELLED', raw_segment_state: 'NOT_SEALED' },
        ] },
    })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue('COLLECT_ONLY')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已封存确认数据，采集未完整完成')
    expect(wrapper.text()).toContain('本次未生成导出包')
    const sourceRows = wrapper.get('[aria-label="本次任务逐源状态"]')
    expect(sourceRows.text()).toContain('quick_ping：已接收 1，已确认持久化 1')
    expect(sourceRows.text()).toContain('syslog：已接收 0，已确认持久化 0')
    wrapper.unmount()
  })
  it('invalidates old-site capability on site switch even when discovery fails', async () => {
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue('OFFLINE_REPLAY')
    api.modes.mockRejectedValueOnce(new Error('局点不可用'))
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    await flushPromises()
    expect(wrapper.text()).toContain('局点不可用')
    expect(wrapper.get('button').element.disabled).toBe(true)
    expect(api.start).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('keeps the return link unavailable while collecting or waiting for a verified stop', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const key = { run_id: `v2run_${'d'.repeat(32)}`, site_id: modes.site_id, mode: 'COLLECT_ONLY' }
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === key.mode
      ? { ...row, available: true, reason: '', can_status: true, can_stop: true } : row) })
    let admit!: (reply: unknown) => void
    api.start.mockImplementationOnce(() => new Promise(resolve => { admit = resolve }))
    api.status.mockResolvedValueOnce({ ...key, state: 'RUNNING' })
      .mockRejectedValueOnce(new ApiRequestError('运行状态暂不可查', 409, 'GROUND_V2_RUN_CONTROL_UNAVAILABLE'))
      .mockResolvedValueOnce({ ...key, state: 'RUNNING' })
      .mockResolvedValueOnce({ ...key, state: 'CANCELLED' })
    let failStop!: (error: Error) => void
    api.stop.mockImplementationOnce(() => new Promise((_resolve, reject) => { failStop = reject }))
      .mockResolvedValueOnce({ ...key, state: 'STOP_REQUESTED' })
    const wrapper = mount(GroundExecutionModes, options)
    const canReturn = () => wrapper.findAll('a').some(link => link.text() === '返回标准工作区')
    await flushPromises()
    expect(canReturn()).toBe(true)
    await wrapper.get('select').setValue(key.mode)
    await wrapper.get('button').trigger('click')
    expect(canReturn()).toBe(false)
    expect(wrapper.get('[data-test="return-standard-blocked"]').text()).toContain('先确认当前任务结束')
    admit({ run_id: key.run_id, accepted: true, state: 'STARTING' })
    await flushPromises()
    expect(wrapper.text()).toContain('RUNNING')
    expect(canReturn()).toBe(false)
    await wrapper.get('[data-test="stop-managed"]').trigger('click')
    expect(canReturn()).toBe(false)
    failStop(new Error('停止请求未确认'))
    await flushPromises()
    expect(wrapper.text()).toContain('停止请求未确认')
    expect(canReturn()).toBe(false)
    await vi.advanceTimersByTimeAsync(1_000)
    await flushPromises()
    expect(wrapper.text()).toContain('运行状态暂不可查')
    expect(canReturn()).toBe(false)
    await vi.advanceTimersByTimeAsync(5_000)
    await flushPromises()
    await wrapper.get('[data-test="stop-managed"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('STOP_REQUESTED')
    expect(canReturn()).toBe(false)
    await vi.advanceTimersByTimeAsync(1_000)
    await flushPromises()
    expect(wrapper.text()).toContain('CANCELLED')
    expect(canReturn()).toBe(true)
    expect(api.stop).toHaveBeenNthCalledWith(2, key)
    wrapper.unmount()
  })

  it('restores the return link after a rejected startup and a verified failed terminal run', async () => {
    const key = { run_id: `v2run_${'e'.repeat(32)}`, site_id: modes.site_id, mode: 'OFFLINE_REPLAY' }
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === key.mode
      ? { ...row, can_status: true, can_stop: true } : row) })
    api.start.mockRejectedValueOnce(new ApiRequestError('隔离执行位已满', 409, 'GROUND_V2_RUN_BUSY'))
      .mockResolvedValueOnce({ run_id: key.run_id, accepted: true, state: 'STARTING' })
    api.status.mockResolvedValueOnce({ ...key, state: 'FAILED' })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue(key.mode)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('隔离执行位已满')
    expect(wrapper.findAll('a').some(link => link.text() === '返回标准工作区')).toBe(true)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('FAILED')
    expect(wrapper.findAll('a').some(link => link.text() === '返回标准工作区')).toBe(true)
    expect(api.stop).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('restores the return link when the scoped backend confirms the run does not exist', async () => {
    const key = { run_id: `v2run_${'f'.repeat(32)}`, site_id: modes.site_id, mode: 'OFFLINE_REPLAY' }
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === key.mode
      ? { ...row, can_status: true, can_stop: true } : row) })
    api.start.mockResolvedValueOnce({ run_id: key.run_id, accepted: true, state: 'STARTING' })
    api.status.mockRejectedValueOnce(new ApiRequestError('当前局点未找到此任务', 404, 'GROUND_V2_RUN_NOT_FOUND'))
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue(key.mode)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('a').some(link => link.text() === '返回标准工作区')).toBe(true)
    expect(wrapper.text()).toContain('当前局点无此任务')
    expect(api.stop).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('polls a backend-issued run once at a time and requests dedicated cooperative stop', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const run = { run_id: `v2run_${'a'.repeat(32)}`, site_id: modes.site_id, mode: 'OFFLINE_REPLAY' }
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === run.mode
      ? { ...row, can_status: true, can_stop: true } : row) })
    api.start.mockResolvedValueOnce({ run_id: run.run_id, accepted: true, state: 'STARTING' })
    api.status.mockResolvedValueOnce({ ...run, state: 'RUNNING', progress: null })
    api.stop.mockResolvedValueOnce({ ...run, state: 'STOP_REQUESTED', progress: null })
    api.status.mockResolvedValueOnce({ ...run, state: 'CANCELLED', progress: null })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue(run.mode)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.status).toHaveBeenCalledTimes(1)
    expect(api.status.mock.calls[0][0]).toEqual(run)
    expect(wrapper.text()).toContain('RUNNING')
    expect(wrapper.find('dl').exists()).toBe(false)
    await wrapper.get('[data-test="stop-managed"]').trigger('click')
    await flushPromises()
    expect(api.stop).toHaveBeenCalledExactlyOnceWith(run)
    expect(wrapper.text()).toContain('STOP_REQUESTED')
    expect((wrapper.get('[data-test="stop-managed"]').element as HTMLButtonElement).disabled).toBe(true)
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(wrapper.text()).toContain('CANCELLED')
    expect(wrapper.find('[data-test="stop-managed"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(10000)
    expect(api.status).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })
  it('aborts in-flight status on site change, ignoring stale data and its stop affordance', async () => {
    const run = { run_id: `v2run_${'b'.repeat(32)}`, site_id: modes.site_id, mode: 'OFFLINE_REPLAY' }
    api.modes.mockResolvedValueOnce({ ...modes, modes: modes.modes.map(row => row.mode === run.mode
      ? { ...row, can_status: true, can_stop: true } : row) })
    api.start.mockResolvedValueOnce({ run_id: run.run_id, accepted: true })
    let finish: (x: object) => void = () => {}
    api.status.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    await wrapper.get('select').setValue(run.mode)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.status).toHaveBeenCalledTimes(1)
    const signal = api.status.mock.calls[0][1] as AbortSignal
    api.modes.mockResolvedValueOnce({ ...modes, site_id: 'other-site' })
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    finish({ ...run, state: 'RUNNING', progress: null })
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(wrapper.text()).toContain('other-site')
    expect(wrapper.text()).not.toContain(run.run_id)
    expect(wrapper.find('[data-test="stop-managed"]').exists()).toBe(false)
    expect(api.stop).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows only measured resource telemetry; no per-second resource polling', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    api.modes.mockResolvedValueOnce({ ...modes, can_resources: true })
    api.resources.mockResolvedValue({
      site_id: modes.site_id, sampled_at: '2026-12-18T08:20:00Z',
      cpu_percent: null, rss_bytes: 4 * 1024 ** 2, disk_free_bytes: 2 * 1024 ** 3,
      queue_depth: 0, raw_write_bytes_per_second: null, raw_write_latency_ms: 0,
      network_connections: null, sqlite_lock_wait_ms: null, collection_delay_ms: null,
      pressure_action: 'DEFER_ANALYSIS', pressure_reasons: ['CPU_SOFT'],
    })
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    const readout = wrapper.get('[aria-label="隔离运行资源"]')
    expect(readout.text()).toContain('宿主 CPU未测量')
    expect(readout.text()).toContain('后端进程 RSS4 MiB')
    expect(readout.text()).toContain('采集文件系统剩余空间2 GiB')
    expect(readout.text()).toContain('待处理原始数据定位符0')
    expect(readout.text()).toContain('持久化延迟0 ms')
    expect(readout.text()).toContain('暂缓新分析')
    expect(api.resources.mock.calls[0][0]).toBe(modes.site_id)
    await vi.advanceTimersByTimeAsync(15000)
    expect(api.resources).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-test="refresh-resources"]').trigger('click')
    await flushPromises()
    expect(api.resources).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })
  it('cancels a resource snapshot on site switch; stale scope cannot populate the next view', async () => {
    api.modes.mockResolvedValueOnce({ ...modes, can_resources: true })
    let resolveResources: (x: object) => void = () => {}
    api.resources.mockImplementationOnce(() => new Promise(resolve => { resolveResources = resolve }))
    const wrapper = mount(GroundExecutionModes, options)
    await flushPromises()
    const signal = api.resources.mock.calls[0][1] as AbortSignal
    api.modes.mockResolvedValueOnce({ ...modes, site_id: 'next-site', can_resources: false })
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    await flushPromises()
    resolveResources({ site_id: modes.site_id, disk_free_bytes: 1, sampled_at: '2026-12-18T08:20:00Z' })
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(wrapper.find('[aria-label="隔离运行资源"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('next-site')
    wrapper.unmount()
  })

})
