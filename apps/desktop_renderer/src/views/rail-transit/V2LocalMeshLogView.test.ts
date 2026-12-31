// @vitest-environment happy-dom

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { V2MeshPreviewCheckpoint } from '../../../../desktop_electron/src/shared/bridge'

const mocks = vi.hoisted(() => ({
  inspect: vi.fn(),
  analyze: vi.fn(),
  history: vi.fn(),
  replay: vi.fn(),
  retry: vi.fn(),
  stop: vi.fn(),
  download: vi.fn(),
  runtime: { hostType: 'electron', apiBaseUrl: 'http://127.0.0.1:39041', integerPersistentReadOnly: { siteId: '41', launchId: 'a'.repeat(32) } },
}))
vi.mock('../../api/v2LocalMeshLog', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2LocalMeshLog')>(),
  inspectLocalMeshLog: mocks.inspect, analyzeLocalMeshLog: mocks.analyze, MAX_LOCAL_MESH_BYTES: 100 * 1024 * 1024,
  localMeshHistory: mocks.history, replayLocalMeshHistory: mocks.replay, retryLocalMeshHistory: mocks.retry,
  stopLocalMeshHistory: mocks.stop,
}))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => mocks.runtime, downloadBackendResource: mocks.download }))

import { setActiveSiteContext } from '../../stores/siteContext'
import V2LocalMeshLogView from './V2LocalMeshLogView.vue'

const readable = {
  raw_size: 4, expanded_size: 256,
  preview: '日志内容', verification: 'COMPUTED_RAW_SHA256', preview_truncated: false,
  preview_search: 'INITIAL', next_preview_offset: null, raw_sha256: 'a'.repeat(64), content_sha256: 'b'.repeat(64),
  preview_observation_count: 0, preview_issue_count: 0, preview_events: [], observations: [],
  scan: { complete_clock_blocks: 0, invalid_active_snapshots: 0, zero_count_rows: 0, oversize_clock_blocks: 0 },
}

const report = {
  report_id: 'c'.repeat(32), report_sha256: 'd'.repeat(64), report_size: 123,
  report_format: 'json',
  record_count: 5, event_count: 1, issue_count: 0,
  source: { name: 'mr.log', raw_size: 4, expanded_size: 4, raw_sha256: 'a'.repeat(64), content_sha256: 'b'.repeat(64) },
  summary: { record_count: 5 },
}

async function choose(wrapper: VueWrapper, file?: File) {
  const field = wrapper.get('input[type="file"]')
  Object.defineProperty(field.element, 'files', { value: file ? [file] : [], configurable: true })
  await field.trigger('change')
}

describe('V2 local MR log preview', () => {
  beforeEach(() => {
    localStorage.clear()
    mocks.inspect.mockReset()
    mocks.analyze.mockReset()
    mocks.history.mockReset()
    mocks.replay.mockReset()
    mocks.retry.mockReset()
    mocks.stop.mockReset()
    mocks.download.mockReset()
    mocks.runtime.apiBaseUrl = 'http://127.0.0.1:39041'
    mocks.runtime.integerPersistentReadOnly = { siteId: '41', launchId: 'a'.repeat(32) }
    setActiveSiteContext({ site_id: '41' })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('requests stop for only the live retry from the task panel and waits for history confirmation', async () => {
    setActiveSiteContext({ site_id: '41', revision: 'a'.repeat(32) })
    const running = { task_id: '11', session_id: '12', origin_launch_id: 'd'.repeat(32), source_name: 'mr.log',
      state: 'RAW_READY', raw_sha256: 'a'.repeat(64), stop_attempt_id: 'e'.repeat(32) }
    const notStoppable = { ...running, task_id: '13', source_name: 'other.log', stop_attempt_id: undefined }
    const terminal = { ...running, state: 'RAW_ONLY', failure_code: 'INTERRUPTED', stop_attempt_id: undefined }
    mocks.history.mockResolvedValueOnce({ available: true, items: [running, notStoppable], next_before_task: null })
      .mockResolvedValueOnce({ available: true, items: [terminal], next_before_task: null })
    mocks.stop.mockResolvedValue(undefined)
    const wrapper = mount(V2LocalMeshLogView, { props: { historyOnly: true } })
    const refresh = wrapper.get('[data-testid="mesh-analysis-history"]')
    await refresh.trigger('click')
    await flushPromises()
    const buttons = wrapper.findAll('tbody button').filter(button => button.text() === '停止此任务')
    expect(buttons).toHaveLength(1)
    await buttons[0].trigger('click')
    await flushPromises()
    expect(mocks.stop).toHaveBeenCalledExactlyOnceWith(mocks.runtime.integerPersistentReadOnly, running, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('已请求停止，等待任务退出')
    await refresh.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('分析中断，已保留原始日志')
    expect(wrapper.text()).not.toContain('停止此任务')
    expect(wrapper.text()).toContain('使用已封存日志重新分析')
    wrapper.unmount()
  })

  it('does not read on chooser cancel and displays a readable preview without making observations', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper)
    expect(mocks.inspect).not.toHaveBeenCalled()
    const file = new File(['test'], 'mr.log')
    await choose(wrapper, file)
    expect(mocks.inspect).not.toHaveBeenCalled()
    mocks.inspect.mockResolvedValue(readable)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenCalledWith(mocks.runtime.integerPersistentReadOnly, file, '', expect.any(AbortSignal))
    expect(wrapper.text()).toContain('mr.log')
    expect(wrapper.get('pre').text()).toBe('日志内容')
    expect(wrapper.text()).toContain('本次未能检查完整采样时间块，无法判断是否有有效链路')
    wrapper.unmount()
  })

  it('reports zero-link evidence separately from a readable block with no usable link rows', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce({ ...readable, scan: { ...readable.scan, complete_clock_blocks: 1 } })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('已检查 1 个完整采样时间块')
    expect(wrapper.text()).toContain('已检查的采样块中没有可用的链路记录')
    expect(wrapper.text()).not.toContain('LinkCnt=0')

    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: 'Active … LinkCnt=0',
      scan: { ...readable.scan, complete_clock_blocks: 2, invalid_active_snapshots: 1, zero_count_rows: 1 } })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('pre').text()).toContain('LinkCnt=0')
    expect(wrapper.text()).toContain('主链 LinkCnt=0，排除 1 个快照')
    expect(wrapper.text()).toContain('另有 1 条 LinkCnt=0 槽位未计入观测')
    expect(wrapper.find('tbody').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows only source-bound events returned for the checked preview blocks', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce({
      ...readable, preview_observation_count: 2,
      preview_events: [{ event_type: 'ACTIVE_SWITCH', radio: 1, previous_sample_time: '2025-12-03T10:12:33',
        current_sample_time: '2025-12-03T10:12:34', observed_window_ms: 1000, from_peer_mac: '30f5-277a-5a2f',
        to_peer_mac: '30f5-277a-5a30', source_line_number: 9 }],
    })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="mesh-preview-events"]').text()).toContain('主链切换')
    expect(wrapper.get('[data-testid="mesh-preview-events"]').text()).toContain('30f5-277a-5a30')
    wrapper.unmount()
  })

  it('aborts a cancelled read and drops a late result before showing the next file', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    let finish!: (value: typeof readable) => void
    mocks.inspect.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    await choose(wrapper, new File(['old'], 'mr.log'))
    await wrapper.get('form').trigger('submit')
    const signal: AbortSignal = mocks.inspect.mock.calls[0][3]
    await wrapper.findAll('button[type="button"]').find(button => !button.attributes('data-testid'))!.trigger('click')
    expect(signal.aborted).toBe(true)
    await choose(wrapper, new File(['new'], 'mr.log'))
    finish(readable)
    await flushPromises()
    expect(wrapper.find('pre').exists()).toBe(false)
    mocks.inspect.mockRejectedValueOnce(new Error('损坏的 GZIP'))
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('损坏的 GZIP')
    expect(wrapper.find('pre').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each(['cancelled', 'failed', 'completed', 'returned with a mismatched content digest'])(
    'keeps the verified preview when full analysis is %s', async (outcome) => {
      const wrapper = mount(V2LocalMeshLogView)
      const file = new File(['test'], 'mr.log')
      await choose(wrapper, file)
      mocks.inspect.mockResolvedValueOnce(readable)
      await wrapper.get('form').trigger('submit')
      await flushPromises()

      const analyze = wrapper.get('[data-testid="mesh-full-analysis-button"]')
      let finish!: (value: typeof report) => void
      let reject!: (error: Error) => void
      mocks.analyze.mockImplementationOnce(() => new Promise((resolve, fail) => { finish = resolve; reject = fail }))
      await analyze.trigger('click')
      expect(mocks.analyze).toHaveBeenCalledWith(mocks.runtime.integerPersistentReadOnly, file,
        readable.raw_sha256, expect.any(AbortSignal))
      expect(wrapper.get('pre').text()).toBe('日志内容')
      if (outcome === 'cancelled') {
        await wrapper.findAll('button').find(button => button.text() === '取消读取')!.trigger('click')
        expect(mocks.analyze.mock.lastCall?.[3].aborted).toBe(true)
        finish(report)
      } else if (outcome === 'failed') {
        reject(new Error('MESH 分析超时'))
      } else if (outcome === 'returned with a mismatched content digest') {
        finish({ ...report, source: { ...report.source, content_sha256: 'f'.repeat(64) } })
      } else {
        finish(report)
      }
      await flushPromises()
      expect(wrapper.findAll('pre').map(preview => preview.text())).toContain('日志内容')
      expect(wrapper.find('[data-testid="mesh-full-analysis"]').exists()).toBe(outcome === 'completed')
      if (outcome === 'failed') expect(wrapper.get('[role="alert"]').text()).toBe('MESH 分析超时')
      if (outcome === 'returned with a mismatched content digest') expect(wrapper.get('[role="alert"]').text()).toContain('摘要无效')
      wrapper.unmount()
    },
  )

  it('rejects a supplied digest that differs from the verified preview', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce(readable)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    await wrapper.get('input[maxlength="64"]').setValue('e'.repeat(64))
    await wrapper.get('[data-testid="mesh-full-analysis-button"]').trigger('click')
    expect(mocks.analyze).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('SHA-256')
    expect(wrapper.get('pre').text()).toBe('日志内容')
    wrapper.unmount()
  })

  it.each(['replacement file', 'site switch'])('discards a late full report after a %s', async (change) => {
    const wrapper = mount(V2LocalMeshLogView)
    await choose(wrapper, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce(readable)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    const analyze = wrapper.get('[data-testid="mesh-full-analysis-button"]')
    let finish!: (value: typeof report) => void
    mocks.analyze.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await analyze.trigger('click')
    const signal: AbortSignal = mocks.analyze.mock.lastCall?.[3]
    const replacement = new File(['diff'], 'mr.log')
    if (change === 'replacement file') await choose(wrapper, replacement)
    else setActiveSiteContext({ site_id: '42' })
    finish(report)
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(wrapper.find('pre').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mesh-full-analysis"]').exists()).toBe(false)
    if (change === 'replacement file') {
      mocks.analyze.mockResolvedValueOnce(report)
      await analyze.trigger('click')
      await flushPromises()
      expect(mocks.analyze).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, replacement, '', expect.any(AbortSignal))
    }
    wrapper.unmount()
  })

  it.each(['json', 'zip'])('uses the native Save As action for a verified %s report and supports retry', async (format) => {
    const wrapper = mount(V2LocalMeshLogView)
    const file = new File(['test'], 'mr.log')
    await choose(wrapper, file)
    mocks.analyze.mockResolvedValue({ ...report, report_format: format })
    await wrapper.get('[data-testid="mesh-full-analysis-button"]').trigger('click')
    await flushPromises()
    expect(mocks.analyze).toHaveBeenCalledWith(mocks.runtime.integerPersistentReadOnly, file, '', expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="mesh-full-analysis"]').text()).toContain('记录 5')
    const save = wrapper.get('[data-testid="mesh-full-analysis"] button')
    expect(save.text()).toContain(format.toUpperCase())
    mocks.download.mockResolvedValueOnce({ status: 'cancelled' })
    await save.trigger('click')
    await flushPromises()
    expect(mocks.download).toHaveBeenCalledExactlyOnceWith({
      apiPath: '/api/v2/integer/local-mesh-log/inspect/reports/' + report.report_id,
      query: { site_id: '41', requested_launch_id: 'a'.repeat(32) },
      suggestedName: 'mesh-analysis-' + report.report_id + '.' + format,
      filters: [{ name: format === 'zip' ? 'ZIP 压缩包' : 'JSON 文件', extensions: [format] }],
      expectedSizeBytes: report.report_size, expectedSha256: report.report_sha256,
    })
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    mocks.download.mockResolvedValueOnce({ status: 'failed', error: '写入失败' })
    await save.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('写入失败')
    mocks.download.mockResolvedValueOnce({ status: 'saved' })
    await save.trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(mocks.analyze).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('pages through saved analyses, opens a specific Task after restart, and saves through Electron', async () => {
    const completed = { task_id: '9007199254740999', session_id: '15', source_name: 'mr.log',
      origin_launch_id: 'd'.repeat(32), input_format: 'text', raw_size: 4, raw_sha256: report.source.raw_sha256,
      state: 'COMPLETED', report_id: report.report_id }
    const failed = { ...completed, task_id: '9007199254741000', session_id: '16', source_name: 'invalid.gz',
      input_format: 'gzip', state: 'RAW_ONLY', report_id: null }
    const pending = { ...failed, task_id: '9007199254741001', state: 'UNCONFIRMED' }
    mocks.history.mockResolvedValueOnce({ available: true, items: [pending, failed], next_before_task: failed.task_id })
      .mockResolvedValueOnce({ available: true, items: [completed], next_before_task: null })
    mocks.replay.mockResolvedValueOnce({ ...report, task_id: completed.task_id, session_id: completed.session_id })
    mocks.download.mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
    const wrapper = mount(V2LocalMeshLogView)
    await wrapper.get('[data-testid="mesh-analysis-history"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已保留原始日志')
    expect(wrapper.findAll('tbody tr')[0].find('button').exists()).toBe(false)
    expect(wrapper.get('tbody button').text()).toBe('保存原始日志')
    expect(mocks.download).not.toHaveBeenCalled()
    await wrapper.get('tbody button').trigger('click')
    await flushPromises()
    expect(mocks.download).toHaveBeenCalledExactlyOnceWith({
      apiPath: `/api/v2/integer/local-mesh-log/inspect/history/${failed.task_id}/raw`,
      query: { site_id: '41', requested_launch_id: 'a'.repeat(32), session_id: failed.session_id,
        origin_launch_id: failed.origin_launch_id, raw_sha256: failed.raw_sha256 },
      suggestedName: `mesh-log-${failed.task_id}.gz`, filters: [{ name: 'Gzip 压缩日志', extensions: ['gz'] }],
      expectedSha256: failed.raw_sha256, expectedSizeBytes: failed.raw_size,
    })
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    await wrapper.findAll('section[aria-label="MESH 分析历史"] button').at(-1)!.trigger('click')
    await flushPromises()
    expect(mocks.history).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, expect.any(AbortSignal), failed.task_id)
    await wrapper.get('tbody button').trigger('click')
    await flushPromises()
    expect(mocks.replay).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, completed, expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="mesh-full-analysis"]').text()).toContain('任务 9007199254740999 · 会话 15')
    await wrapper.get('[data-testid="mesh-full-analysis"] button').trigger('click')
    await flushPromises()
    expect(mocks.download).toHaveBeenCalledWith(expect.objectContaining({ expectedSha256: report.report_sha256,
      query: { site_id: '41', requested_launch_id: 'a'.repeat(32) } }))
    expect(mocks.analyze).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['complete', 'switch site', 'select another file'])('handles a sealed-log retry when asked to %s', async (action) => {
    const failed = { task_id: '9007199254740999', session_id: '15', source_name: 'mr.log',
      origin_launch_id: 'd'.repeat(32), input_format: 'text', raw_size: 4, raw_sha256: report.source.raw_sha256,
      state: 'RAW_ONLY', failure_code: 'INTERRUPTED', report_id: null }
    const invalid = { ...failed, task_id: '9007199254741000', session_id: '16', failure_code: 'PARSE_FAILED' }
    mocks.history.mockResolvedValueOnce({ available: true, items: [invalid, failed], next_before_task: null })
    let finish!: (value: unknown) => void
    mocks.retry.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mount(V2LocalMeshLogView)
    await wrapper.get('[data-testid="mesh-analysis-history"]').trigger('click')
    await flushPromises()
    const retryButtons = () => wrapper.findAll('tbody button').filter(button => button.text() === '使用已封存日志重新分析')
    expect(retryButtons()).toHaveLength(1)
    await retryButtons()[0].trigger('click')
    expect(retryButtons()[0].attributes('disabled')).toBeDefined()
    await retryButtons()[0].trigger('click')
    expect(mocks.retry).toHaveBeenCalledExactlyOnceWith(mocks.runtime.integerPersistentReadOnly, failed, expect.any(AbortSignal))
    expect(mocks.analyze).not.toHaveBeenCalled()
    const signal = mocks.retry.mock.calls[0][2] as AbortSignal
    if (action === 'switch site') setActiveSiteContext({ site_id: '42' })
    if (action === 'select another file') await choose(wrapper, new File(['new'], 'other.log'))
    await flushPromises()
    finish({ ...report, task_id: failed.task_id, session_id: failed.session_id })
    await flushPromises()
    expect(signal.aborted).toBe(action !== 'complete')
    if (action === 'complete') {
      expect(wrapper.get('[data-testid="mesh-full-analysis"]').text()).toContain('任务 9007199254740999 · 会话 15')
      expect(wrapper.findAll('tbody tr')[1].text()).toContain('分析完成')
      expect(retryButtons()).toHaveLength(0)
    } else {
      expect(wrapper.find('[data-testid="mesh-full-analysis"]').exists()).toBe(false)
    }
    wrapper.unmount()
  })

  it('drops an in-flight history response on site change', async () => {
    let finish!: (value: unknown) => void
    mocks.history.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mount(V2LocalMeshLogView)
    await wrapper.get('[data-testid="mesh-analysis-history"]').trigger('click')
    const signal = mocks.history.mock.calls[0][1]
    setActiveSiteContext({ site_id: '42' })
    await flushPromises()
    finish({ available: true, items: [], next_before_task: null })
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(wrapper.find('section[aria-label="MESH 分析历史"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each(['site switch', 'runtime rebind', 'new analysis'])(
    'discards a stale save failure after %s', async (change) => {
      const wrapper = mount(V2LocalMeshLogView)
      await choose(wrapper, new File(['test'], 'mr.log'))
      const analyzeButton = wrapper.get('[data-testid="mesh-full-analysis-button"]')
      mocks.analyze.mockResolvedValueOnce(report)
      await analyzeButton.trigger('click')
      await flushPromises()
      let finishDownload!: (value: { status: string; error: string }) => void
      mocks.download.mockImplementationOnce(() => new Promise(resolve => { finishDownload = resolve }))
      await wrapper.get('[data-testid="mesh-full-analysis"] button').trigger('click')

      if (change === 'site switch') {
        setActiveSiteContext({ site_id: '42' })
      } else if (change === 'runtime rebind') {
        mocks.runtime.integerPersistentReadOnly = { siteId: '41', launchId: 'b'.repeat(32) }
      } else {
        mocks.analyze.mockResolvedValueOnce({ ...report, report_id: 'e'.repeat(32) })
        await analyzeButton.trigger('click')
        await flushPromises()
      }
      finishDownload({ status: 'failed', error: '旧报告写入失败' })
      await flushPromises()
      expect(mocks.download).toHaveBeenCalledTimes(1)
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      wrapper.unmount()
    },
  )

  it('searches only on demand using the selected File and keeps its previous preview at EOF', async () => {
    const wrapper = mount(V2LocalMeshLogView)
    const file = new File(['test'], 'mr.log.gz')
    const first = { ...readable, next_preview_offset: 0, preview_truncated: true }
    mocks.inspect.mockResolvedValueOnce(first)
    await choose(wrapper, file)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenCalledTimes(1)

    mocks.inspect.mockResolvedValueOnce({
      ...readable, next_preview_offset: 200,
      verification: 'MATCHED_EXPECTED_RAW_SHA256', preview_search: 'FOUND', preview: '后续采样块',
      preview_observation_count: 1,
      scan: { ...readable.scan, complete_clock_blocks: 2, invalid_active_snapshots: 1 },
      observations: [{ line: 5, sample_time: '2025-12-03T10:12:34', radio: 1, peer_mac: '30f5-277a-5a2f' }],
    })
    await wrapper.findAll('button[type="button"]').find(button => !button.attributes('data-testid'))!.trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenNthCalledWith(2, mocks.runtime.integerPersistentReadOnly, file,
      first.raw_sha256, expect.any(AbortSignal), 0)
    expect(wrapper.get('pre').text()).toBe('后续采样块')
    expect(wrapper.get('tbody tr').text()).toContain('30f5-277a-5a2f')
    expect(wrapper.text()).toContain('主链 LinkCnt=0，排除 1 个快照')

    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: '', preview_search: 'EOF_WITHOUT_OBSERVATIONS',
      scan: { ...readable.scan, complete_clock_blocks: 1, zero_count_rows: 1, oversize_clock_blocks: 2 } })
    await wrapper.findAll('button[type="button"]').find(button => !button.attributes('data-testid'))!.trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenNthCalledWith(3, mocks.runtime.integerPersistentReadOnly, file,
      first.raw_sha256, expect.any(AbortSignal), 200)
    expect(wrapper.get('[role="status"]').text()).toContain('查找已到文件末尾')
    expect(wrapper.get('[role="status"]').text()).toContain('另有 1 条 LinkCnt=0 槽位未计入观测')
    expect(wrapper.get('[role="status"]').text()).toContain('跳过 2 个超过预览上限的采样块')
    expect(wrapper.get('pre').text()).toBe('后续采样块')
    expect(wrapper.findAll('button[type="button"]').some(button => !button.attributes('data-testid'))).toBe(false)
    wrapper.unmount()
  })

  it('resumes a reselected log from the last verified cursor after closing the page', async () => {
    const first = mount(V2LocalMeshLogView)
    await choose(first, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce({ ...readable, next_preview_offset: 64, preview_truncated: true })
    await first.get('form').trigger('submit')
    await flushPromises()
    const stored = localStorage.getItem(localStorage.key(0)!)
    expect(stored).not.toBeNull()
    expect(stored).not.toContain('日志内容')
    expect(stored).not.toContain('mr.log')
    first.unmount()

    mocks.runtime.integerPersistentReadOnly = { siteId: '41', launchId: 'b'.repeat(32) }
    const reopened = mount(V2LocalMeshLogView)
    expect(reopened.find('[data-testid="resume-mesh-preview"]').exists()).toBe(false)
    await choose(reopened, new File(['longer'], 'mr.log'))
    expect(reopened.find('[data-testid="resume-mesh-preview"]').exists()).toBe(false)
    await choose(reopened, new File(['diff'], 'mr.log'))
    expect(mocks.inspect).toHaveBeenCalledTimes(1)
    mocks.inspect.mockRejectedValueOnce(new Error('原始摘要不符'))
    await reopened.get('[data-testid="resume-mesh-preview"]').trigger('click')
    await flushPromises()
    expect(reopened.get('[role="alert"]').text()).toBe('原始摘要不符')
    expect(localStorage.getItem(localStorage.key(0)!)).toBe(stored)
    expect(reopened.find('pre').exists()).toBe(false)

    const original = new File(['test'], 'renamed.txt')
    await choose(reopened, original)
    let finish!: (value: unknown) => void
    mocks.inspect.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await reopened.get('[data-testid="resume-mesh-preview"]').trigger('click')
    await choose(reopened, new File(['diff'], 'mr.log'))
    expect((mocks.inspect.mock.lastCall?.[3] as AbortSignal).aborted).toBe(true)
    finish({ ...readable, next_preview_offset: 128, preview_truncated: true })
    await flushPromises()
    expect(localStorage.getItem(localStorage.key(0)!)).toBe(stored)

    await choose(reopened, original)
    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: '', verification: 'MATCHED_EXPECTED_RAW_SHA256',
      preview_search: 'EOF_WITHOUT_OBSERVATIONS' })
    await reopened.get('[data-testid="resume-mesh-preview"]').trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, original,
      readable.raw_sha256, expect.any(AbortSignal), 64)
    expect(reopened.get('[role="status"]').text()).toContain('查找已到文件末尾')
    expect(localStorage.length).toBe(0)
    reopened.unmount()
  })

  it('resumes after the Electron origin and backend launch change even when page storage is empty', async () => {
    const stored = new Map<string, V2MeshPreviewCheckpoint | null>()
    function replaceBridge(siteId: string) {
      const bridge = {
        loadV2MeshPreviewCheckpoint: vi.fn(async () => stored.get(siteId) ?? null),
        saveV2MeshPreviewCheckpoint: vi.fn(async (value: V2MeshPreviewCheckpoint | null) => { stored.set(siteId, value) }),
      }
      vi.stubGlobal('netconsoleDesktop', bridge)
      return bridge
    }

    const bridge = replaceBridge('41')
    const first = mount(V2LocalMeshLogView)
    await choose(first, new File(['test'], 'mr.log'))
    mocks.inspect.mockResolvedValueOnce({ ...readable, next_preview_offset: 64, preview_truncated: true })
    await first.get('form').trigger('submit')
    await flushPromises()
    expect(bridge.saveV2MeshPreviewCheckpoint).toHaveBeenCalledExactlyOnceWith({
      version: 1, expiresAt: expect.any(Number), gzip: false, raw_sha256: readable.raw_sha256,
      content_sha256: readable.content_sha256, raw_size: 4, expanded_size: 256, next_preview_offset: 64,
    })
    first.unmount()
    localStorage.clear()

    mocks.runtime.apiBaseUrl = 'http://127.0.0.1:39042'
    mocks.runtime.integerPersistentReadOnly = { siteId: '42', launchId: 'b'.repeat(32) }
    setActiveSiteContext({ site_id: '42' })
    replaceBridge('42')
    const otherSite = mount(V2LocalMeshLogView)
    await choose(otherSite, new File(['test'], 'mr.log'))
    await flushPromises()
    expect(otherSite.find('[data-testid="resume-mesh-preview"]').exists()).toBe(false)
    otherSite.unmount()

    mocks.runtime.apiBaseUrl = 'http://127.0.0.1:39043'
    mocks.runtime.integerPersistentReadOnly = { siteId: '41', launchId: 'c'.repeat(32) }
    setActiveSiteContext({ site_id: '41' })
    const reopenedBridge = replaceBridge('41')
    const reopened = mount(V2LocalMeshLogView)
    await flushPromises()
    expect(localStorage.length).toBe(0)
    expect(reopened.find('[data-testid="resume-mesh-preview"]').exists()).toBe(false)
    const file = new File(['test'], 'renamed.log')
    await choose(reopened, file)
    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: '', verification: 'MATCHED_EXPECTED_RAW_SHA256',
      preview_search: 'EOF_WITHOUT_OBSERVATIONS' })
    await reopened.get('[data-testid="resume-mesh-preview"]').trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, file,
      readable.raw_sha256, expect.any(AbortSignal), 64)
    expect(reopenedBridge.saveV2MeshPreviewCheckpoint).toHaveBeenCalledExactlyOnceWith(null)
    mocks.analyze.mockRejectedValueOnce(new Error('无法完成分析'))
    await reopened.get('[data-testid="mesh-full-analysis-button"]').trigger('click')
    await flushPromises()
    expect(mocks.analyze).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, file,
      readable.raw_sha256, expect.any(AbortSignal))
    expect(reopened.get('[role="status"]').text()).toContain('查找已到文件末尾')
    reopened.unmount()
  })

  it('does not replace a new successful checkpoint with a late disk read', async () => {
    let finishLoad!: (value: V2MeshPreviewCheckpoint) => void
    vi.stubGlobal('netconsoleDesktop', {
      loadV2MeshPreviewCheckpoint: () => new Promise(resolve => { finishLoad = resolve }),
      saveV2MeshPreviewCheckpoint: vi.fn(async () => undefined),
    })
    const first = mount(V2LocalMeshLogView)
    const file = new File(['test'], 'mr.log')
    await choose(first, file)
    mocks.inspect.mockResolvedValueOnce({ ...readable, next_preview_offset: 128, preview_truncated: true })
    await first.get('form').trigger('submit')
    await flushPromises()
    finishLoad({ ...readable, version: 1, expiresAt: Date.now() + 1000, gzip: false, next_preview_offset: 64 })
    await flushPromises()
    await choose(first, file)
    mocks.inspect.mockResolvedValueOnce({ ...readable, preview: '', verification: 'MATCHED_EXPECTED_RAW_SHA256',
      preview_search: 'EOF_WITHOUT_OBSERVATIONS' })
    await first.get('[data-testid="resume-mesh-preview"]').trigger('click')
    await flushPromises()
    expect(mocks.inspect).toHaveBeenLastCalledWith(mocks.runtime.integerPersistentReadOnly, file,
      readable.raw_sha256, expect.any(AbortSignal), 128)
    first.unmount()
  })

  it.each([{ version: 0 }, { expiresAt: 0 }])('isolates sites and discards an unusable checkpoint: %j', async (invalid) => {
    const file = new File(['test'], 'mr.log')
    const first = mount(V2LocalMeshLogView)
    await choose(first, file)
    mocks.inspect.mockResolvedValueOnce({ ...readable, next_preview_offset: 64, preview_truncated: true })
    await first.get('form').trigger('submit')
    await flushPromises()
    first.unmount()
    const key = localStorage.key(0)!
    const stored = localStorage.getItem(key)!

    mocks.runtime.integerPersistentReadOnly = { siteId: '42', launchId: 'b'.repeat(32) }
    setActiveSiteContext({ site_id: '42' })
    const differentSite = mount(V2LocalMeshLogView)
    await choose(differentSite, file)
    expect(differentSite.find('[data-testid="resume-mesh-preview"]').exists()).toBe(false)
    expect(localStorage.getItem(key)).toBe(stored)
    differentSite.unmount()

    localStorage.setItem(key, JSON.stringify({ ...JSON.parse(stored), ...invalid }))
    mocks.runtime.integerPersistentReadOnly = { siteId: '41', launchId: 'c'.repeat(32) }
    setActiveSiteContext({ site_id: '41' })
    const reopened = mount(V2LocalMeshLogView)
    await choose(reopened, file)
    expect(reopened.find('[data-testid="resume-mesh-preview"]').exists()).toBe(false)
    expect(localStorage.getItem(key)).toBeNull()
    expect(mocks.inspect).toHaveBeenCalledTimes(1)
    reopened.unmount()
  })
})
