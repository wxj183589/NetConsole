// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { GroundMrMonitoring, GroundRun, GroundTrain } from '../../types/groundUnattended'
import GroundHistoryPlayback from './GroundHistoryPlayback.vue'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'

const api = vi.hoisted(() => ({ heartbeat: vi.fn(), monitor: vi.fn(), timeline: vi.fn(), quickRuns: vi.fn(), quickSamples: vi.fn(), exportHistory: vi.fn(), selectDestination: vi.fn() }))
vi.mock('../../api/groundUnattended', () => ({ getGroundHeartbeat: api.heartbeat, getGroundMrMonitoring: api.monitor, listGroundHistory: api.timeline, listGroundQuickPing: api.quickRuns, getGroundQuickPingSamples: api.quickSamples, startGroundHistoryExport: api.exportHistory }))
vi.mock('../../composables/useUserSelectedExport', () => ({
  useUserSelectedExport: () => ({
    submitExportAfterDestinationSelected: api.selectDestination,
    hasActiveExportAction: () => false,
  }),
}))
vi.mock('../../features', async (original) => ({ ...await original<typeof import('../../features')>(), isFeatureEnabled: () => true }))
afterEach(() => { clearSiteContext(); sessionStorage.clear(); vi.resetAllMocks() })

describe('Ground history playback isolation', () => {
  it('distinguishes WMESH positioning, reception and device clocks without changing the cursor', async () => {
    const run = { run_id: 'run-1', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as GroundRun
    const train = { train_id: 'train-1', train_no: '001', endpoints: [{ mr_id: 'mr-1', endpoint: 'CT', mr_name: 'MR-1' }] } as GroundTrain
    const received = '2026-11-07T00:20:00.120Z'
    const displayEvent = {
      event_type: 'MESH_ACTIVELINK_SWITCH', event_time: received, old_ap_name: 'AP-1', new_ap_name: 'AP-2',
      receive_time: received, device_time: '2026-11-07 08:19:58.123',
    }
    api.heartbeat.mockResolvedValue({ mrs: [] })
    api.quickRuns.mockResolvedValue({ items: [] })
    api.monitor.mockResolvedValue({
      mr: { mr_uuid: 'mr-1', management_ip: '192.0.2.1' },
      queried_start: run.actual_started_at, queried_end: run.actual_ended_at,
      series: { points: [], diagnostics: { truncated: false } },
      mesh_events: [
        { ...displayEvent, id: 1, event_time_source: 'RECEIVE_TIME' },
        { ...displayEvent, id: 2, event_time: '2026-11-07T00:21:00Z', event_time_source: 'DEVICE_TIME' },
        { ...displayEvent, id: 3, event_time: '2026-11-07T00:22:00Z', receive_time: '', device_time: '', event_time_source: '' },
      ],
      peer_intervals: [], loss_events: [], loss_event_total: 0,
    } as unknown as GroundMrMonitoring)
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'demo', runs: [run], trains: [train], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true } },
    })
    try {
      const view = wrapper.vm as unknown as { query: () => Promise<void>; cursorTime: string }
      await flushPromises()
      await view.query()
      await wrapper.vm.$nextTick()
      const rows = wrapper.findAll('button.event-row')
      expect(rows).toHaveLength(3)
      expect(rows[0]!.text()).toContain('定位时间（按接收时间）')
      expect(rows[0]!.text()).toContain('接收时间（原值）：' + received)
      expect(rows[0]!.text()).toContain('设备时间（原值）：2026-11-07 08:19:58.123')
      expect(rows[1]!.text()).toContain('定位时间（按设备时间）')
      expect(rows[2]!.text()).toContain('定位时间（来源未确认）')
      expect(rows[2]!.text()).toContain('接收时间（原值）：未记录')
      expect(rows[2]!.text()).toContain('设备时间（原值）：未记录')
      await rows[0]!.trigger('click')
      expect(view.cursorTime).toBe(received)
    } finally { wrapper.unmount() }
  })

  it('shows independent same-day run outcomes after reopening history', async () => {
    const a = {
      run_id: 'run-a', state: 'COMPLETED', run_date: '2026-12-18',
      actual_started_at: '2026-12-18T01:00:00Z', actual_ended_at: '2026-12-18T02:00:00Z',
      archive_outcome: { kind: 'ZIP_FAILED' },
    } as GroundRun
    const b = { ...a, run_id: 'run-b', archive_outcome: {
      kind: 'OWNERSHIP_CONFLICT', conflicting_run_ids: ['run-a'],
    } } as GroundRun
    api.heartbeat.mockResolvedValue({ mrs: [] })
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'demo', runs: [b, a], trains: [], active: true },
      global: { stubs: { GroundArchiveOutcomeNotice: false, ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true } },
    })
    await flushPromises()
    const notice = wrapper.get('[data-testid="ground-archive-outcome"]')
    expect(notice.text()).toContain('run-b')
    expect(notice.text()).toContain('run-a')
    expect(notice.text()).toContain('未发布归档 ZIP')
    expect(wrapper.get('el-button-stub[type="danger"]').attributes('disabled')).toBeDefined()
    const view = wrapper.vm as unknown as { selectedRunId: string }
    view.selectedRunId = 'run-a'
    await flushPromises()
    expect(notice.text()).toContain('ZIP 生成或校验失败')
    expect(notice.text()).not.toContain('run-b')
    expect(wrapper.emitted('delete-run')).toBeUndefined()
    wrapper.unmount()
  })

  it('keeps the selected Quick Ping target while Windows Save As is open', async () => {
    setActiveSiteContext({ site_id: 'demo' })
    api.heartbeat.mockResolvedValue({ mrs: [] })
    api.selectDestination.mockResolvedValue({ status: 'submitted' })
    const run = { run_id: 'history', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as GroundRun
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'demo', runs: [run], trains: [], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true } },
    })
    const view = wrapper.vm as unknown as {
      rawExportKind: string
      quickExportRun: string
      quickExportTarget: string
      exportTimeline: (format: 'csv', useSelectedRange: boolean, raw: boolean) => Promise<void>
    }
    view.rawExportKind = 'quick_ping'
    view.quickExportRun = 'quick-original'
    view.quickExportTarget = '192.0.2.1'
    await view.exportTimeline('csv', false, true)
    view.quickExportRun = 'quick-other'
    view.quickExportTarget = '192.0.2.2'
    await api.selectDestination.mock.calls[0]![0].submit()
    expect(api.exportHistory).toHaveBeenCalledWith(expect.objectContaining({
      run_id: 'quick-original',
      data_type: 'quick_ping',
    }), 'demo', 'csv', { targetIp: '192.0.2.1' })
    wrapper.unmount()
  })

  it('does not start or query anything merely by entering playback', async () => {
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'hzdt-09', runs: [], trains: [], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true, ElPagination: true, MrMonitoringChart: true } },
    })
    await wrapper.vm.$nextTick()
    expect(api.monitor).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('不启动采集')
    wrapper.unmount()
  })

  it('loads MR choices from the selected historical run instead of live trains', async () => {
    const run = { run_id: 'run-archive', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as unknown as GroundRun
    api.heartbeat.mockResolvedValue({ mrs: [{ mr_uuid: 'mr-archive', train_id: 'train-archive', train_no: '009', role: 'CT', mr_name: 'MR archive' }] })
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'hzdt-09', runs: [run], trains: [], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true, ElPagination: true, MrMonitoringChart: true } },
    })
    await flushPromises()
    expect(api.heartbeat).toHaveBeenCalledWith(
      'run-archive',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
      expect.objectContaining({ data_mode: 'HISTORICAL_PLAYBACK' }),
    )
    expect((wrapper.vm as unknown as { mrOptions: Array<{ id: string }> }).mrOptions).toEqual([{ id: 'mr-archive', role: 'CT', name: 'MR archive', trainId: 'train-archive', trainNo: '009' }])
    wrapper.unmount()
  })

  it('queries the selected run by cursor and abandons its result when playback closes', async () => {
    const run = { run_id: 'run-archive', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as GroundRun
    api.heartbeat.mockResolvedValue({ mrs: [] })
    api.timeline.mockResolvedValueOnce({ items: [], has_more: true, next_cursor: 'next' })
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'hzdt-09', runs: [run], trains: [], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true, ElTable: true, ElTableColumn: true } },
    })
    const view = wrapper.vm as unknown as { loadTimeline: (cursor?: string) => Promise<void>; timelinePage: unknown }
    await view.loadTimeline()
    expect(api.timeline).toHaveBeenNthCalledWith(1, {
      run_id: 'run-archive', data_type: 'timeline', start_at: '2026-11-07T00:00:00.000Z',
      end_at: '2026-11-07T01:00:00.000Z', page_size: 25, include_total: false, cursor: '',
    }, { signal: expect.any(AbortSignal) })
    let finish!: () => void
    api.timeline.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ items: [], has_more: false })
    }))
    const pending = view.loadTimeline('next')
    const signal = api.timeline.mock.calls[1]![1].signal as AbortSignal
    expect(api.timeline.mock.calls[1]![0]).toMatchObject({ run_id: 'run-archive', cursor: 'next' })
    await wrapper.setProps({ active: false })
    expect(signal.aborted).toBe(true)
    finish()
    await pending
    expect(view.timelinePage).toBeNull()
    wrapper.unmount()
  })

  it('aborts an in-flight MR replay when the selected run changes', async () => {
    const first = { run_id: 'first', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as GroundRun
    const second = { ...first, run_id: 'second' }
    api.heartbeat.mockResolvedValue({ mrs: [{ mr_uuid: 'mr', train_id: 'train', role: 'CT' }] })
    let finish!: () => void
    api.monitor.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve }))
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'demo', runs: [first, second], trains: [], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true } },
    })
    await flushPromises()
    const view = wrapper.vm as unknown as { selectedRunId: string; query: () => Promise<void>; result: unknown; loading: boolean }
    const pending = view.query()
    const signal = api.monitor.mock.calls[0]![2].signal as AbortSignal
    view.selectedRunId = 'second'
    expect(signal.aborted).toBe(true)
    finish()
    await pending
    expect(view.result).toBeNull()
    expect(view.loading).toBe(false)
    wrapper.unmount()
  })

  it('keeps MR discovery alive when querying during an A to B to A switch and restores selection after remount', async () => {
    const first = { run_id: 'first', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as GroundRun
    const second = { ...first, run_id: 'second' }
    const firstRows = { mrs: [
      { mr_uuid: 'mr-ct', train_id: 'train', role: 'CT' },
      { mr_uuid: 'mr-cw', train_id: 'train', role: 'CW' },
    ] }
    const secondRows = { mrs: [{ mr_uuid: 'other', train_id: 'other-train', role: 'CT' }] }
    api.heartbeat.mockResolvedValueOnce(firstRows).mockResolvedValueOnce(secondRows)
    let finish!: (response: typeof firstRows) => void
    api.heartbeat.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve })).mockResolvedValue(firstRows)
    const mountPlayback = () => shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'demo', runs: [first, second], trains: [], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true } },
    })
    type Playback = { selectedRunId: string; selectedMrId: string; range: Date[]; query: () => Promise<void>; historyLoading: boolean }
    const wrapper = mountPlayback()
    await flushPromises()
    const view = wrapper.vm as unknown as Playback
    view.selectedMrId = 'mr-cw'
    const chosen = [new Date('2026-11-07T00:10:00Z'), new Date('2026-11-07T00:20:00Z')]
    view.range = chosen
    view.selectedRunId = 'second'
    await flushPromises()
    expect(view.selectedMrId).toBe('other')
    view.selectedRunId = 'first'
    const signal = api.heartbeat.mock.calls[2]![1].signal as AbortSignal
    await view.query()
    expect(signal.aborted).toBe(false)
    expect(view.historyLoading).toBe(true)
    expect(api.monitor).not.toHaveBeenCalled()
    finish(firstRows)
    await flushPromises()
    expect(view.historyLoading).toBe(false)
    expect(view.selectedMrId).toBe('mr-cw')
    expect(view.range).toEqual(chosen)
    wrapper.unmount()

    const remounted = mountPlayback()
    await flushPromises()
    const restored = remounted.vm as unknown as Playback
    expect(restored.selectedRunId).toBe('first')
    expect(restored.selectedMrId).toBe('mr-cw')
    expect(restored.range).toEqual(chosen)
    remounted.unmount()
  })

  it('puts one navigator before five independently collapsible chart regions', async () => {
    const run = { run_id: 'run-1', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as unknown as GroundRun
    const train = { train_id: 'train-1', train_no: '001', endpoints: [{ mr_id: 'mr-1', endpoint: 'CT', mr_name: 'MR-1' }] } as unknown as GroundTrain
    const mr = { mr_uuid: 'mr-1', train_id: 'train-1', train_no: '001', role: 'CT', management_ip: '192.0.2.1', backup_management_ip: '192.0.2.2' }
    api.heartbeat.mockResolvedValue({ mrs: [] })
    api.quickRuns.mockResolvedValue({ items: [] })
    api.monitor.mockResolvedValue({
      mr, queried_start: run.actual_started_at, queried_end: run.actual_ended_at,
      series: { points: [
        { ts: run.actual_started_at, target_ip: '192.0.2.1', ok: true, rtt_ms: 3 },
        { ts: run.actual_started_at, target_ip: '192.0.2.2', ok: true, rtt_ms: 4 },
      ], diagnostics: { truncated: false } }, mesh_events: [], peer_intervals: [], loss_events: [], loss_event_total: 0,
      loss_event_limit: 3, loss_event_offset: 0, events_truncated: false, run_sent_count: 2, run_lost_count: 0,
    } as unknown as GroundMrMonitoring)
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'hzdt-09', runs: [run], trains: [train], active: true },
      global: { stubs: {
        ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true, ElPagination: true,
        ElTag: true, ElTooltip: true,
        MrMonitoringChart: {
          props: ['visibleStart', 'visibleEnd', 'selectedTime'],
          emits: ['viewport-change', 'cursor-change'],
          template: '<div class="chart-stub">{{ visibleStart }}|{{ visibleEnd }}|{{ selectedTime }}<button class="viewport-emitter" @click="$emit(\'viewport-change\', { start: \'2026-11-07T00:10:00.000Z\', end: \'2026-11-07T00:20:00.000Z\' })" /><button class="cursor-emitter" @click="$emit(\'cursor-change\', \'2026-11-07T00:15:00.000Z\')" /></div>',
        },
        QuickPingChart: {
          props: ['visibleStart', 'visibleEnd', 'selectedTime'],
          emits: ['viewport-change', 'cursor-change'],
          template: '<div class="chart-stub">{{ visibleStart }}|{{ visibleEnd }}|{{ selectedTime }}<button class="viewport-emitter" @click="$emit(\'viewport-change\', { start: \'2026-11-07T00:10:00.000Z\', end: \'2026-11-07T00:20:00.000Z\' })" /><button class="cursor-emitter" @click="$emit(\'cursor-change\', \'2026-11-07T00:15:00.000Z\')" /></div>',
        },
      } },
    })
    await flushPromises()
    await (wrapper.vm as unknown as { query: () => Promise<void> }).query()
    await wrapper.vm.$nextTick()
    expect(wrapper.findAll('.navigator')).toHaveLength(1)
    expect(wrapper.findAll('.track')).toHaveLength(3)
    expect(wrapper.find('.navigator').element.compareDocumentPosition(wrapper.find('.track').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(wrapper.findAll('.chart-stub')).toHaveLength(4)

    const toggle = (label: string) => wrapper.findAll('button.track-toggle').find((button) => button.text().includes(label))!
    await toggle('主用管理 IP').trigger('click')
    expect(wrapper.findAll('.chart-stub')).toHaveLength(3)
    await toggle('备用管理 IP').trigger('click')
    expect(wrapper.findAll('.chart-stub')).toHaveLength(2)
    await toggle('Peer AP').trigger('click')
    expect(wrapper.findAll('.chart-stub')).toHaveLength(1)

    const nextStart = '2026-11-07T00:10:00.000Z', nextEnd = '2026-11-07T00:20:00.000Z'
    ;(wrapper.vm as unknown as { changeViewport: (value: { start: string; end: string }) => void }).changeViewport({ start: nextStart, end: nextEnd })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.navigator-range').text()).toContain('2026')
    await wrapper.find('.viewport-emitter').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.findAll('.chart-stub').every((chart) => chart.text().includes(`${nextStart}|${nextEnd}`))).toBe(true)
    await wrapper.find('.cursor-emitter').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.findAll('.chart-stub').every((chart) => chart.text().includes('|2026-11-07T00:15:00.000Z'))).toBe(true)
    wrapper.unmount()
  })

  it('keeps the last verified event page and reports a retryable history error', async () => {
    const run = { run_id: 'run-1', actual_started_at: '2026-11-07T00:00:00Z', actual_ended_at: '2026-11-07T01:00:00Z' } as GroundRun
    const train = { train_id: 'train-1', train_no: '001', endpoints: [{ mr_id: 'mr-1', endpoint: 'CT', mr_name: 'MR-1' }] } as GroundTrain
    const mr = { mr_uuid: 'mr-1', train_id: 'train-1', train_no: '001', role: 'CT', management_ip: '192.0.2.1' }
    const base = {
      mr, queried_start: run.actual_started_at, queried_end: run.actual_ended_at,
      series: { points: [], diagnostics: { truncated: false } }, mesh_events: [], peer_intervals: [], loss_events: [], loss_event_total: 0,
    } as unknown as GroundMrMonitoring
    const visiblePage = {
      mesh_events: [{ id: 'mesh-page-1', event_type: 'MESH_ACTIVELINK_SWITCH', event_time: '2026-11-07T00:15:00Z', old_ap_name: 'AP-1', new_ap_name: 'AP-2' }],
      loss_events: [{ id: 'loss-page-1', started_at: '2026-11-07T00:16:00Z', ended_at: '', state: 'OPEN', target_ip: '192.0.2.1', loss_count: 3 }],
      loss_event_total: 4,
    }
    api.heartbeat.mockResolvedValue({ mrs: [] })
    api.monitor.mockResolvedValueOnce(base).mockResolvedValueOnce(visiblePage).mockRejectedValueOnce(new Error('历史查询暂时不可用'))
    const wrapper = shallowMount(GroundHistoryPlayback, {
      props: { siteId: 'demo', runs: [run], trains: [train], active: true },
      global: { stubs: { ElSelect: true, ElOption: true, ElDatePicker: true, ElButton: true, ElAlert: true, ElPagination: true } },
    })
    try {
      await flushPromises()
      const view = wrapper.vm as unknown as { query: () => Promise<void>; loadVisibleEvents: (page?: number) => Promise<void> }
      await view.query()
      await view.loadVisibleEvents(1)
      await flushPromises()
      const verifiedRows = wrapper.findAll('button.event-row').map((row) => row.text())
      expect(verifiedRows.some((row) => row.includes('AP-1'))).toBe(true)
      expect(verifiedRows.some((row) => row.includes('丢包中'))).toBe(true)

      await view.loadVisibleEvents(2)
      await flushPromises()
      expect(wrapper.findAll('button.event-row').map((row) => row.text())).toEqual(verifiedRows)
      expect(wrapper.get('[data-testid="ground-history-event-error"]').attributes('title')).toBe('历史查询暂时不可用')
    } finally { wrapper.unmount() }
  })
})
