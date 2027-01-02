// @vitest-environment happy-dom

import { defineComponent, h, useAttrs, type Component } from 'vue'
import { flushPromises as flushVuePromises, mount } from '@vue/test-utils'
import { ElMessage, ElMessageBox } from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  deleteGroundArchive: vi.fn(),
  deleteGroundRunHistory: vi.fn(),
  getGroundArchive: vi.fn(),
  getGroundArchiveDetail: vi.fn(),
  getGroundProfile: vi.fn(),
  getGroundStatus: vi.fn(),
  getOnlineMrControlPresets: vi.fn(),
  getOnlineMrSession: vi.fn(),
  getGroundTrain: vi.fn(),
  groundArchiveSummaryDownloadRequest: vi.fn(),
  groundArchiveZipDownloadRequest: vi.fn(),
  listGroundArchives: vi.fn(),
  getGroundHealth: vi.fn(),
  getGroundHeartbeat: vi.fn(),
  getActiveGroundOperation: vi.fn(),
  getGroundOperation: vi.fn(),
  getGroundPingSeries: vi.fn(),
  getGroundPingSeriesIncremental: vi.fn(),
  getGroundSyslogTransportStatus: vi.fn(),
  listGroundDeepCollectionRecords: vi.fn(),
  listGroundDeepCollections: vi.fn(),
  listGroundPingTargets: vi.fn(),
  listGroundRuns: vi.fn(),
  listGroundSyslogRecords: vi.fn(),
  listGroundTimeline: vi.fn(),
  listGroundTrains: vi.fn(),
  requestGroundConfigCheck: vi.fn(),
  openGroundArchiveDirectory: vi.fn(),
  pauseGroundRun: vi.fn(),
  resumeGroundRun: vi.fn(),
  saveGroundProfile: vi.fn(),
  setGroundTrainPriority: vi.fn(),
  startGroundRun: vi.fn(),
  stopAndArchiveGroundRun: vi.fn(),
  stopGroundRun: vi.fn(),
  saveGroundTrainPolicy: vi.fn(),
  syncGroundInventory: vi.fn(),
  checkGroundUdpPort: vi.fn(),
  listLocalIpv4Addresses: vi.fn(),
  recommendLocalSourceIp: vi.fn(),
  previewGroundSyslogDelete: vi.fn(),
  probeGroundRawQueryTransportState: vi.fn(),
  probeGroundSyslogTransportState: vi.fn(),
  submitGroundSyslogDelete: vi.fn(),
  getLatestGroundOperation: vi.fn(),
  verifyGroundArchive: vi.fn(),
  downloadBackendResource: vi.fn(),
}))
const workspace = vi.hoisted(() => ({ openOrActivateRoute: vi.fn() }))

vi.mock('../../api/groundUnattended', () => api)
vi.mock('../../api/onlineMrControl', () => ({ getOnlineMrControlPresets: api.getOnlineMrControlPresets }))
vi.mock('../../api/onlineMr', () => ({ getOnlineMrSession: api.getOnlineMrSession }))
vi.mock('../../stores/workspace', () => ({ useWorkspaceStore: () => workspace }))
vi.mock('../../api/client', () => {
  class ApiRequestError extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly code = '',
      readonly details: Record<string, unknown> = {},
    ) {
      super(message)
      this.name = 'ApiRequestError'
    }
  }
  return {
    ApiRequestError,
    apiErrorDetail: (reason: unknown, path = '') => {
      if (reason instanceof ApiRequestError) return {
        path,
        code: reason.code || 'HTTP_ERROR',
        status: reason.status,
        requestId: String(reason.details.request_id || ''),
        message: reason.message,
        originalMessage: reason.message,
      }
      const message = reason instanceof Error ? reason.message : '未知错误'
      return { path, code: 'UNEXPECTED_ERROR', status: 0, requestId: '', message, originalMessage: message }
    },
  }
})
vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return { ...actual, useRouter: () => ({ push: vi.fn() }) }
})
vi.mock('../../platform/runtime', () => ({ downloadBackendResource: api.downloadBackendResource, getRuntimeConfig: () => ({ hostType: 'browser' }), onPlatformRuntimeStatusChanged: () => () => undefined }))
vi.mock('../../components/ground-unattended/GroundPingChart.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent(() => () => h('div', { class: 'ground-ping-chart' })) }
})
vi.mock('../../components/table', async () => {
  const { defineComponent, h } = await import('vue')
  return { NcDataTable: defineComponent(() => () => h('div', { class: 'nc-data-table' })) }
})
vi.mock('../../components/workspace/NcFloatingWindow.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      props: { modelValue: Boolean },
      emits: ['update:modelValue', 'close'],
      setup(props, { slots }) {
        return () => props.modelValue ? h('section', { class: 'nc-floating-window' }, slots.default?.()) : null
      },
    }),
  }
})

import GroundUnattendedView from './GroundUnattendedView.vue'
import GroundUnattendedReplayView from './GroundUnattendedReplayView.vue'
import { ApiRequestError } from '../../api/client'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'
import { setRendererFeaturesForTest } from '../../features'
import { GROUND_TAB_FEATURES } from './groundFeatures'
import { useGroundContext } from './useGroundUnattended'
import type { GroundArchiveDetail } from '../../types/groundUnattended'

const passthrough = defineComponent({
  inheritAttrs: false,
  setup(_props, { slots }) {
    const attrs = useAttrs()
    return () => h('div', attrs, slots.default?.())
  },
})

const alertStub = defineComponent({
  props: { title: { type: String, default: '' }, description: { type: String, default: '' } },
  setup(props) {
    return () => h('div', { class: 'el-alert' }, `${props.title} ${props.description}`)
  },
})

const emptyStub = defineComponent({
  props: { description: { type: String, default: '' } },
  setup(props, { slots }) {
    return () => h('div', { class: 'el-empty' }, [props.description, slots.default?.()])
  },
})

const tableColumnStub = defineComponent({
  setup() {
    return () => h('div')
  },
})

const stubs: Record<string, Component> = {
  ElAlert: alertStub,
  ElButton: passthrough,
  ElCheckbox: passthrough,
  ElDatePicker: passthrough,
  ElDescriptions: passthrough,
  ElDescriptionsItem: passthrough,
  ElDialog: passthrough,
  ElEmpty: emptyStub,
  ElForm: passthrough,
  ElFormItem: passthrough,
  ElInput: passthrough,
  ElInputNumber: passthrough,
  ElOption: passthrough,
  ElPagination: passthrough,
  ElProgress: passthrough,
  ElSkeleton: passthrough,
  ElSelect: passthrough,
  ElSwitch: passthrough,
  ElTabPane: passthrough,
  ElTable: passthrough,
  ElTableColumn: tableColumnStub,
  ElTabs: passthrough,
  ElTag: passthrough,
}

async function flushPromises(): Promise<void> {
  await flushVuePromises()
  await vi.dynamicImportSettled()
  await flushVuePromises()
}

function profile() {
  return {
    site_id: 'line-12', enabled: false, schedule_start_time: '07:00', schedule_end_time: '23:00', timezone: 'Asia/Shanghai',
    ac_poll_interval_seconds: 10, stationary_exclusion_minutes: 10, ac_stale_grace_seconds: 120,
    ac_ping_correlation_tolerance_seconds: 15, ap_switch_before_seconds: 5, ap_switch_after_seconds: 5,
    max_active_trains: 2, max_active_mrs: 4, max_starting_mrs: 2, max_finalizing_mrs: 2,
    deep_collection_master_enabled: true,
    deep_fping_required: true,
    deep_fping: {
      enabled: true, target: '', preset_key: 'pis_high_ping_acceptance', preset_name: 'PIS 高频 Ping 验收',
      packet_size: 64, interval_ms: 100, timeout_ms: 1000, loss_warn_percent: 1, latency_warn_ms: 100,
    },
    fleet_ping_interval_ms: 1000, fleet_ping_timeout_ms: 4000, fleet_ping_packet_size: 64, fleet_ping_shard_size: 12, fleet_ping_warmup_seconds: 10,
    udp_listen_host: '0.0.0.0', udp_listen_port: 5514, udp_queue_capacity: 20000, raw_flush_interval_seconds: 1, raw_flush_record_count: 100,
    event_batch_size: 100, event_batch_interval_seconds: 1, boot_time_tolerance_seconds: 120, config_check_cooldown_seconds: 1800,
    syslog_server_ip: '10.8.0.4', syslog_server_port: 5514, ping_raw_retention_days: 30, syslog_raw_retention_days: 30,
    allow_external_syslog_address: false,
    minimum_valid_collection_minutes: 10, preferred_collection_minutes: 20, maximum_collection_minutes: 30,
    start_jitter_seconds: 3, start_batch_size: 1, detail_retention_days: 30, summary_retention_days: 180,
    storage_warning_free_gb: 5, storage_critical_free_gb: 1, created_at: '', updated_at: '',
  }
}

function status() {
  return {
    site_id: 'line-12', enabled: false, state: 'DISABLED', paused: false, run_id: '', run_date: '', actual_started_at: '', actual_ended_at: '',
    schedule_start_time: '07:00', schedule_end_time: '23:00', timezone: 'Asia/Shanghai', running_mode: 'STANDARD',
    next_start_at: '', next_end_at: '', profile_effective_at: '', ac_last_updated_at: '', ac_freshness_status: 'NO_DATA',
    mainline_train_count: 0, ping_target_count: 0, active_deep_train_count: 0, covered_train_count: 0, incomplete_train_count: 0,
    disk_used_bytes: 0, disk_free_bytes: 0, disk_status: 'UNKNOWN', inventory_train_count: 0, syslog_active_mr_count: 0,
    config_abnormal_count: 0, data_quality_warning_count: 0, latest_archive_status: '', latest_archive_message: '', message: '', updated_at: '',
    service_state: 'DISABLED', active_run_id: '', active_run_state: '', active_run_date: '', active_run_started_at: '',
    latest_run_id: '', latest_run_state: '', latest_run_date: '', latest_run_started_at: '', latest_run_ended_at: '',
    active_operation_id: '', active_operation_state: '', latest_operation_id: '', latest_operation_state: '',
  }
}

function pingTarget(overrides: Record<string, unknown> = {}) {
  return {
    run_id: 'run-active',
    run_date: '2026-07-30',
    target_ip: '192.0.2.10',
    train_id: 'train-1',
    train_no: '01',
    mr_id: 'mr-ct',
    mr_name: '01-MR-CT',
    mr_position_code: 'CT',
    started_at: '',
    updated_at: '',
    shard_id: 'shard-1',
    raw_sample_count: 1,
    effective_sample_count: 1,
    warmup_ignored_count: 0,
    sent_count: 1,
    success_count: 1,
    loss_count: 0,
    loss_rate_percent: 0,
    min_rtt_ms: 2,
    avg_rtt_ms: 2,
    max_rtt_ms: 2,
    continuous_loss_max_count: 0,
    continuous_loss_max_seconds: 0,
    current_ap_name: 'AP01',
    station: '站点A',
    section: '站点A-站点B',
    first_sample_at: '2026-07-30T08:00:00+08:00',
    last_sample_at: '2026-07-30T08:00:02+08:00',
    active_raw_file_count: 1,
    archived_raw_file_count: 0,
    raw_file_count: 1,
    raw_record_count: 1,
    raw_file_ids: ['raw-1'],
    raw_file_available: true,
    archive_available: false,
    archive_id: '',
    data_source: 'ACTIVE',
    source_kind: 'ACTIVE',
    data_availability: 'ACTIVE_RAW',
    availability_reason: '',
    query_identity: 'gpq1.stable-target',
    ...overrides,
  }
}

function pingSeries(points: Array<Record<string, unknown>>, overrides: Record<string, unknown> = {}) {
  const effective = points.filter((point) => !point.warmup_ignored)
  const successes = effective.filter((point) => point.ok)
  const rtts = successes.flatMap((point) => (
    typeof point.rtt_ms === 'number' ? [point.rtt_ms] : []
  ))
  return {
    raw_sample_count: points.length,
    effective_sample_count: effective.length,
    ignored_sample_count: points.length - effective.length,
    success_count: successes.length,
    loss_count: effective.length - successes.length,
    rtt_sample_count: rtts.length,
    rtt_sum_ms: rtts.reduce((total, rtt) => total + rtt, 0),
    current_rtt_ms: rtts.at(-1) ?? null,
    average_rtt_ms: rtts.length
      ? rtts.reduce((total, rtt) => total + rtt, 0) / rtts.length
      : null,
    max_rtt_ms: rtts.length ? Math.max(...rtts) : null,
    points,
    loss_windows: [],
    ap_transitions: [],
    position_segments: [],
    diagnostics: {
      request_id: 'request-ping',
      requested_run_id: 'run-active',
      resolved_start_time: '',
      resolved_end_time: '',
      source_kind: 'ACTIVE',
      data_availability: 'ACTIVE_RAW',
      files_considered: 1,
      files_scanned: 1,
      records_scanned: points.length,
      bytes_scanned: 100,
      malformed_record_count: 0,
      duplicate_record_count: 0,
      truncated: false,
      legacy_archive: false,
      no_data_reason: '',
      resolved_train_ids: ['train-1'],
      resolved_mr_ids: ['mr-ct'],
      raw_file_registry_hit_count: 1,
      matched_count: points.length,
    },
    next_cursor: 'cursor-1',
    latest_sequence: Number(points.at(-1)?.seq ?? 0),
    latest_timestamp: String(points.at(-1)?.ts ?? ''),
    server_time: '2026-07-30T08:00:03+08:00',
    active: true,
    target_state: 'RUNNING',
    has_more: false,
    query_identity: 'gpq1.stable-target',
    ...overrides,
  }
}

function pingPoint(sampleId: string, ts: string, seq: number) {
  return {
    sample_id: sampleId,
    ts,
    seq,
    target_ip: '192.0.2.10',
    train_id: 'train-1',
    train_no: '01',
    mr_id: 'mr-ct',
    mr_name: '01-MR-CT',
    mr_position_code: 'CT',
    ok: true,
    rtt_ms: 2,
    warmup_ignored: false,
    position_quality: 'MATCHED',
    current_ap_name: 'AP01',
    station: '站点A',
    section: '站点A-站点B',
    data_source: 'ACTIVE',
  }
}

function mountPage(component = GroundUnattendedView) {
  return mount(component, {
    global: { stubs, directives: { loading: {} } },
  })
}

beforeEach(() => {
  setRendererFeaturesForTest(Object.fromEntries([...Object.values(GROUND_TAB_FEATURES), 'capability.ground_unattended.quick_ping', 'capability.ground_unattended.history_export'].map((id) => [id, { visible: true, enabled: true }])))
  vi.clearAllMocks()
  api.getGroundArchiveDetail.mockReset()
  api.verifyGroundArchive.mockReset()
  api.deleteGroundRunHistory.mockResolvedValue({
    accepted: true,
    state: 'WAITING_WINDOW',
    run_id: 'run-history',
    message: '运行历史已删除',
  })
  api.getGroundStatus.mockResolvedValue(status())
  api.getOnlineMrControlPresets.mockResolvedValue({
    ping: [{
      key: 'pis_high_ping_acceptance', name: 'PIS 高频 Ping 验收', packet_size_bytes: 64,
      interval_ms: 100, timeout_ms: 1000, loss_warn_percent: 1, latency_warn_ms: 100,
      description: '无人值守深度采集共享默认方案',
    }],
    traffic: [],
  })
  api.getOnlineMrSession.mockResolvedValue({ session_id: 'session-ct', status: 'RUNNING' })
  workspace.openOrActivateRoute.mockResolvedValue({ id: 'online-mr-tab' })
  api.getGroundProfile.mockResolvedValue(profile())
  api.listGroundTrains.mockResolvedValue({ items: [], total: 0 })
  api.listGroundPingTargets.mockResolvedValue({ items: [], total: 0 })
  api.listGroundDeepCollections.mockResolvedValue({ items: [], total: 0 })
  api.listGroundDeepCollectionRecords.mockResolvedValue({ collector: {}, records: [], next_cursor: '', has_more: false })
  api.listGroundTimeline.mockResolvedValue({ items: [], total: 0 })
  api.listGroundArchives.mockResolvedValue({ items: [], total: 0 })
  api.getGroundHealth.mockResolvedValue({ site_id: 'line-12', status: 'HEALTHY' })
  api.getGroundHeartbeat.mockResolvedValue({
    items: [], total: 0, mrs: [], trains: [], data_state: 'STOPPED', run_id: '', run_state: 'STOPPED',
    mr_counts: {}, train_counts: {},
  })
  api.getGroundSyslogTransportStatus.mockResolvedValue({
    configured_return_ip: '10.8.0.4',
    configured_return_port: 5514,
    return_address_status: 'LOCAL_ADDRESS',
    return_address_is_local: true,
    allow_external_address: false,
    listen_host: '0.0.0.0',
    listen_port: 5514,
    receiver_running: false,
    receiver_state: 'STOPPED',
    actual_listen_address: '',
    port_state: 'AVAILABLE',
    port_message: '端口空闲',
    ports_match: true,
    target_port_message: '目标端口与本地监听一致',
    last_received_at: '',
    received_count: 0,
    active_mr_count: 0,
    unidentified_count: 0,
    identity_conflict_count: 0,
    queue_length: 0,
    queue_capacity: 20_000,
    dropped_count: 0,
    recommended_local_ip: '10.8.0.4',
    recommended_adapter_name: '板载',
    checked_at: '',
  })
  api.getActiveGroundOperation.mockResolvedValue(null)
  api.getGroundOperation.mockResolvedValue(null)
  api.getLatestGroundOperation.mockResolvedValue(null)
  api.listGroundRuns.mockResolvedValue({ items: [], total: 0 })
  api.listGroundSyslogRecords.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 100 })
  api.listLocalIpv4Addresses.mockResolvedValue({ items: [], total: 0, generated_at: '' })
  api.groundArchiveSummaryDownloadRequest.mockReturnValue({
    apiPath: '/api/rail-transit/ground-unattended/artifacts/archive-1/summary-download',
    suggestedName: '2026-07-30_ground_unattended_summary.json',
  })
  api.groundArchiveZipDownloadRequest.mockReturnValue({
    apiPath: '/api/rail-transit/ground-unattended/artifacts/archive-1/download',
    suggestedName: '2026-07-30_ground_unattended.zip',
    expectedSizeBytes: 1024,
    expectedSha256: 'a'.repeat(64),
  })
  api.downloadBackendResource.mockResolvedValue({ status: 'cancelled' })
  api.probeGroundSyslogTransportState.mockImplementation(async (reason: unknown) => ({
    code: reason instanceof ApiRequestError ? reason.code : 'UNKNOWN_ERROR',
    requestId: reason instanceof ApiRequestError ? String(reason.details.request_id || '') : '',
    backendState: reason instanceof ApiRequestError && reason.status > 0 ? 'ONLINE' : 'UNKNOWN',
  }))
  api.probeGroundRawQueryTransportState.mockImplementation(
    api.probeGroundSyslogTransportState,
  )
})

afterEach(() => {
  vi.useRealTimers()
})

describe('Ground unattended page loading behavior', () => {
  it('defers mounting every Ground tab until it is selected', async () => {
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(wrapper.findAll('.ground-tabs [lazy]')).toHaveLength(9)
    } finally {
      wrapper.unmount()
    }
  })

  it('defers Ping preset loading until the settings tab is opened', async () => {
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(api.getOnlineMrControlPresets).not.toHaveBeenCalled()
      const view = wrapper.vm as unknown as { activeTab: string }
      view.activeTab = 'settings'
      await flushPromises()
      expect(api.getOnlineMrControlPresets).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
    }
  })

  it('keeps archived runs available without querying them from the idle live workspace', async () => {
    let resolveRuns!: (value: { items: Array<{ run_id: string; run_date: string; archive_status: string; state: string }>; total: number }) => void
    let historySignal: AbortSignal | undefined
    api.listGroundRuns.mockImplementationOnce((options: { signal: AbortSignal }) => {
      historySignal = options.signal
      return new Promise((resolve) => { resolveRuns = resolve })
    })
    const wrapper = mountPage()
    ;(wrapper.vm as unknown as { activeTab: string }).activeTab = 'health'
    let replay: ReturnType<typeof mountPage> | undefined
    try {
      await flushPromises()
      expect(api.listGroundRuns).not.toHaveBeenCalled()
      const view = wrapper.vm as unknown as {
        activeTab: string
        runs: Array<{ run_id: string }>
        selectedRunId: string
      }
      view.activeTab = 'heartbeat'
      await flushPromises()
      expect(api.listGroundRuns).not.toHaveBeenCalled()
      api.getGroundStatus.mockClear()
      replay = mountPage(GroundUnattendedReplayView as typeof GroundUnattendedView)
      await flushPromises()
      expect(historySignal).toBeDefined()
      expect(historySignal?.aborted).toBe(false)
      resolveRuns({ items: [
        { run_id: 'run-history', run_date: '2026-11-06', archive_status: 'READY', state: 'COMPLETED' },
        { run_id: 'run-live', run_date: '2026-11-07', archive_status: 'READY', state: 'RUNNING' },
        { run_id: 'run-unarchived', run_date: '2026-11-06', archive_status: 'NONE', state: 'COMPLETED' },
      ], total: 3 })
      await flushPromises()
      expect(api.getGroundStatus).not.toHaveBeenCalled()
      expect(api.startGroundRun).not.toHaveBeenCalled()
      expect(replay.text()).toContain('归档回放')
      expect(view.runs).toEqual([])
      expect(view.selectedRunId).toBe('')
      for (const tab of ['syslog', 'timeline', 'deep']) {
        view.activeTab = tab
        await flushPromises()
      }
      expect(api.listGroundSyslogRecords).not.toHaveBeenCalled()
      expect(api.listGroundTimeline).not.toHaveBeenCalled()
      expect(api.listGroundDeepCollections).not.toHaveBeenCalled()
      expect(api.listGroundRuns).toHaveBeenCalledTimes(1)
    } finally {
      replay?.unmount()
      wrapper.unmount()
    }
  })

  it('loads vehicle inventory on the heartbeat tab while stopped without starting Ping polling', async () => {
    vi.useFakeTimers()
    api.listGroundTrains.mockResolvedValue({
      items: [{ train_id: 'train-inventory', train_no: '001', status: 'UNKNOWN', endpoints: [] }],
      total: 1,
    })
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      activeTab: string
      loadActiveTab: (silent?: boolean) => Promise<void>
      trains: Array<{ train_id: string }>
    }
    view.activeTab = 'heartbeat'
    await view.loadActiveTab(false)
    await flushPromises()

    expect(view.trains).toEqual([{ train_id: 'train-inventory', train_no: '001', status: 'UNKNOWN', endpoints: [] }])
    expect(api.listGroundPingTargets).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(api.listGroundPingTargets).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('clears cached site data and reloads after the current site changes', async () => {
    api.getGroundStatus
      .mockResolvedValueOnce({ ...status(), site_id: 'line-10' })
      .mockResolvedValue({ ...status(), site_id: 'line-12' })
    api.getGroundProfile
      .mockResolvedValueOnce({ ...profile(), site_id: 'line-10' })
      .mockResolvedValue({ ...profile(), site_id: 'line-12' })

    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      status: { site_id: string } | null
      profile: { site_id: string } | null
    }
    expect(view.status?.site_id).toBe('line-10')
    expect(view.profile?.site_id).toBe('line-10')

    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, {
      detail: { siteId: 'line-12', displayName: '十二号线' },
    }))
    await flushPromises()

    expect(view.status?.site_id).toBe('line-12')
    expect(view.profile?.site_id).toBe('line-12')
    expect(api.getGroundStatus).toHaveBeenCalledTimes(2)
    expect(api.getGroundProfile).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('preflights and opens CT and historical CW sessions through the workspace', async () => {
    api.getOnlineMrSession
      .mockResolvedValueOnce({ session_id: 'session-ct', status: 'RUNNING' })
      .mockResolvedValueOnce({ session_id: 'session-cw', status: 'COMPLETED' })
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      openDeepSession: (sessionId: string) => Promise<void>
    }

    await view.openDeepSession('session-ct')
    await view.openDeepSession('session-cw')

    expect(api.getOnlineMrSession).toHaveBeenNthCalledWith(1, 'session-ct')
    expect(api.getOnlineMrSession).toHaveBeenNthCalledWith(2, 'session-cw')
    expect(workspace.openOrActivateRoute).toHaveBeenNthCalledWith(
      1,
      '/rail-transit/online-mr-analysis?session_id=session-ct',
    )
    expect(workspace.openOrActivateRoute).toHaveBeenNthCalledWith(
      2,
      '/rail-transit/online-mr-analysis?session_id=session-cw',
    )
    wrapper.unmount()
  })

  it('reports missing, invalid, and workspace navigation failures', async () => {
    const error = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as never)
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      openDeepSession: (sessionId: string) => Promise<void>
    }

    api.getOnlineMrSession.mockRejectedValueOnce(
      new ApiRequestError('not found', 404, 'ONLINE_MR_SESSION_NOT_FOUND', { request_id: 'req-404' }),
    )
    await view.openDeepSession('missing-session')
    expect(error).toHaveBeenCalledWith('会话不存在或已被清理')

    await view.openDeepSession('../invalid session')
    expect(error).toHaveBeenCalledWith('会话 ID 无效')

    api.getOnlineMrSession.mockResolvedValueOnce({ session_id: 'session-nav', status: 'RUNNING' })
    workspace.openOrActivateRoute.mockRejectedValueOnce(new Error('desktop route failed'))
    await view.openDeepSession('session-nav')
    expect(error).toHaveBeenCalledWith(
      'desktop route failed（error_code: UNEXPECTED_ERROR）',
    )
    wrapper.unmount()
    error.mockRestore()
  })

  it('shows NOT_LOCAL Transport status, blocks start, and does not overwrite the saved address', async () => {
    api.getGroundProfile.mockResolvedValue({ ...profile(), enabled: true, syslog_server_ip: '10.8.0.3' })
    api.getGroundSyslogTransportStatus.mockResolvedValue({
      ...(await api.getGroundSyslogTransportStatus()),
      configured_return_ip: '10.8.0.3',
      configured_return_port: 514,
      return_address_status: 'NOT_LOCAL',
      return_address_is_local: false,
      recommended_local_ip: '10.0.0.24',
      recommended_adapter_name: '板载',
      port_state: 'AVAILABLE',
      target_port_message: '目标为外部/NAT 地址，本机监听端口状态不适用',
    })

    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      profile: { syslog_server_ip: string }
      startBlockedReason: string
    }

    expect(wrapper.text()).toContain('10.8.0.3:514 当前不属于本机')
    expect(wrapper.text()).toContain('10.0.0.24')
    expect(wrapper.text()).toContain('仅展示，不自动覆盖')
    expect(view.profile.syslog_server_ip).toBe('10.8.0.3')
    expect(view.startBlockedReason).toContain('当前不属于本机')
    wrapper.unmount()
  })

  it('updates the packet chart subtitle when automatic refresh is turned off or paused', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), state: 'RUNNING', service_state: 'RUNNING', active_run_id: 'run-active', active_run_state: 'RUNNING' })
    api.getGroundPingSeries.mockResolvedValue(pingSeries([pingPoint('sample', '2026-07-30T08:00:02+08:00', 1)]))
    const wrapper = mountPage()
    try {
      await flushPromises()
      const view = wrapper.vm as unknown as {
        showPingSeries: (row: ReturnType<typeof pingTarget>) => Promise<void>
        pingAutoRefresh: boolean
        pingPaused: boolean
      }
      await view.showPingSeries(pingTarget())
      await flushPromises()
      const subtitle = () => wrapper.get('[window-id="ground-ping-series"]').attributes('subtitle')
      expect(subtitle()).toContain('实时增量')
      view.pingAutoRefresh = false
      await wrapper.vm.$nextTick()
      expect(subtitle()).toContain('自动刷新已关闭')
      expect(subtitle()).not.toContain('实时增量')
      view.pingAutoRefresh = true
      view.pingPaused = true
      await wrapper.vm.$nextTick()
      expect(subtitle()).toContain('实时刷新已暂停')
      view.pingPaused = false
      await wrapper.vm.$nextTick()
      expect(subtitle()).toContain('实时增量')
      await view.showPingSeries(pingTarget({ run_id: 'run-historical' }))
      await flushPromises()
      expect(subtitle()).toContain('历史静态数据')
    } finally { wrapper.unmount() }
  })

  it('merges incremental Ping samples without duplicates and sorts late samples', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{ run_id: 'run-active', run_date: '2026-07-30', state: 'RUNNING' }],
      total: 1,
    })
    const second = pingPoint('sample-2', '2026-07-30T08:00:02+08:00', 2)
    api.getGroundPingSeries.mockResolvedValue(pingSeries([second], {
      position_segments: [{
        started_at: '2026-07-30T08:00:02+08:00',
        target_ip: '192.0.2.10',
        current_ap_identity: 'ap-a',
        current_ap_name: 'AP01',
        station: '站点A',
        section: '站点A-站点B',
        position_quality: 'MATCHED',
      }],
    }))
    api.getGroundPingSeriesIncremental.mockResolvedValue(pingSeries([
      second,
      pingPoint('sample-late', '2026-07-30T08:00:01.500+08:00', 3),
      pingPoint('sample-3', '2026-07-30T08:00:03+08:00', 4),
    ], {
      raw_sample_count: 3,
      effective_sample_count: 3,
      next_cursor: 'cursor-2',
      latest_sequence: 4,
      latest_timestamp: '2026-07-30T08:00:03+08:00',
      position_segments: [{
        started_at: '2026-07-30T08:00:01.500+08:00',
        target_ip: '192.0.2.10',
        current_ap_identity: 'ap-a',
        current_ap_name: 'AP01',
        station: '站点A',
        section: '站点A-站点B',
        position_quality: 'MATCHED',
      }, {
        started_at: '2026-07-30T08:00:03+08:00',
        target_ip: '192.0.2.10',
        current_ap_identity: 'ap-b',
        current_ap_name: 'AP02',
        station: '站点B',
        section: '站点A-站点B',
        position_quality: 'MATCHED',
      }],
    }))
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      pingSeries: {
        points: Array<{ sample_id: string }>
        raw_sample_count: number
        position_segments: Array<Record<string, unknown>>
      }
      showPingSeries: (row: ReturnType<typeof pingTarget>) => Promise<void>
      loadPingIncremental: () => Promise<void>
      pingPaused: boolean
    }

    await view.showPingSeries(pingTarget())
    await view.loadPingIncremental()
    expect(api.getGroundPingSeriesIncremental).toHaveBeenCalledWith(
      expect.objectContaining({ cursor: 'cursor-1', max_points: 200 }),
      expect.any(Object),
    )
    expect(view.pingSeries.points.map((point) => point.sample_id)).toEqual([
      'sample-late',
      'sample-2',
      'sample-3',
    ])
    expect(view.pingSeries.raw_sample_count).toBe(3)
    expect(view.pingSeries.position_segments.map((row) => row.current_ap_identity)).toEqual([
      'ap-a',
      'ap-b',
    ])

    view.pingPaused = true
    await view.loadPingIncremental()
    expect(api.getGroundPingSeriesIncremental).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('does not start Ping incremental reads after the initial query fails', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })
    api.getGroundPingSeries.mockRejectedValue(new ApiRequestError(
      '未找到逐包记录',
      422,
      'PING_TARGET_NOT_FOUND',
      { request_id: 'request-ping-failed' },
    ))
    api.probeGroundRawQueryTransportState.mockResolvedValue({
      code: 'PING_TARGET_NOT_FOUND',
      requestId: 'request-ping-failed',
      backendState: 'ONLINE',
    })
    const toast = vi.spyOn(ElMessage, 'error')
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      showPingSeries: (row: ReturnType<typeof pingTarget>) => Promise<void>
      loadPingIncremental: () => Promise<void>
      pingInitialLoadSucceeded: boolean
      pingRequestId: string
      pingErrorCode: string
    }

    await view.showPingSeries(pingTarget())
    await view.loadPingIncremental()

    expect(view.pingInitialLoadSucceeded).toBe(false)
    expect(view.pingRequestId).toBe('request-ping-failed')
    expect(view.pingErrorCode).toBe('PING_TARGET_NOT_FOUND')
    expect(api.getGroundPingSeriesIncremental).not.toHaveBeenCalled()
    expect(toast).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('uses stable Ping query identity and never increments a completed run', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-other',
      active_run_state: 'RUNNING',
    })
    api.getGroundPingSeries.mockResolvedValue(pingSeries([
      pingPoint('sample-history', '2026-07-30T08:00:01+08:00', 1),
    ], { active: false, target_state: 'COMPLETED' }))
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      showPingSeries: (row: ReturnType<typeof pingTarget>) => Promise<void>
      loadPingIncremental: () => Promise<void>
      pingInitialLoadSucceeded: boolean
    }
    const target = pingTarget({ run_id: 'run-history' })

    await view.showPingSeries(target)
    await view.loadPingIncremental()

    expect(api.getGroundPingSeries).toHaveBeenCalledWith(
      expect.objectContaining({
        run_id: 'run-history',
        query_identity: 'gpq1.stable-target',
      }),
      expect.any(Object),
    )
    expect(view.pingInitialLoadSucceeded).toBe(true)
    expect(api.getGroundPingSeriesIncremental).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps one floating window while switching the selected Ping target', async () => {
    api.getGroundPingSeries.mockResolvedValue(pingSeries([
      pingPoint('sample-1', '2026-07-30T08:00:01+08:00', 1),
    ]))
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      activeTab: string
      pingWindowOpen: boolean
      selectedPingTarget: { target_ip: string }
      showPingSeries: (row: ReturnType<typeof pingTarget>) => Promise<void>
    }

    await view.showPingSeries(pingTarget({ target_ip: '192.0.2.10' }))
    await view.showPingSeries(pingTarget({
      target_ip: '192.0.2.11',
      mr_id: 'mr-cw',
      mr_name: '01-MR-CW',
      mr_position_code: 'CW',
    }))

    expect(view.pingWindowOpen).toBe(true)
    expect(view.selectedPingTarget.target_ip).toBe('192.0.2.11')
    expect(api.getGroundPingSeries).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('.nc-floating-window')).toHaveLength(1)

    view.activeTab = 'timeline'
    await flushPromises()
    expect(view.pingWindowOpen).toBe(true)
    expect(view.selectedPingTarget.target_ip).toBe('192.0.2.11')
    expect(wrapper.findAll('.nc-floating-window')).toHaveLength(1)
    wrapper.unmount()
  })

  it('caps the live Ping ring buffer and keeps duplicate statistics classified', async () => {
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      mergePingSeries: (value: ReturnType<typeof pingSeries>, reset: boolean) => void
      pingSeries: {
        points: Array<{ sample_id: string }>
        raw_sample_count: number
        effective_sample_count: number
        ignored_sample_count: number
        success_count: number
        loss_count: number
        rtt_sample_count: number
        rtt_sum_ms: number
        average_rtt_ms: number | null
      }
      pingLiveStats: { success: number; loss: number; averageRtt: number | null }
    }
    const startedAt = Date.parse('2026-07-30T08:00:00+08:00')
    const initial = Array.from({ length: 3_000 }, (_, index) => (
      pingPoint(
        `sample-${index}`,
        new Date(startedAt + index * 1_000).toISOString(),
        index,
      )
    ))
    view.mergePingSeries(pingSeries(initial), true)
    const duplicateWarmup = {
      ...initial.at(-1)!,
      warmup_ignored: true,
    }
    const additions = [
      duplicateWarmup,
      pingPoint('sample-3000', new Date(startedAt + 3_000_000).toISOString(), 3_000),
      pingPoint('sample-3001', new Date(startedAt + 3_001_000).toISOString(), 3_001),
    ]
    view.mergePingSeries(pingSeries(additions, {
      raw_sample_count: 3,
      effective_sample_count: 2,
      ignored_sample_count: 1,
    }), false)

    expect(view.pingSeries.points).toHaveLength(3_000)
    expect(view.pingSeries.points[0]?.sample_id).toBe('sample-2')
    expect(view.pingSeries.points.at(-1)?.sample_id).toBe('sample-3001')
    expect(view.pingSeries.raw_sample_count).toBe(3_002)
    expect(view.pingSeries.effective_sample_count).toBe(3_002)
    expect(view.pingSeries.ignored_sample_count).toBe(0)
    expect(view.pingSeries.success_count).toBe(3_002)
    expect(view.pingSeries.loss_count).toBe(0)
    expect(view.pingSeries.rtt_sample_count).toBe(3_002)
    expect(view.pingSeries.rtt_sum_ms).toBe(6_004)
    expect(view.pingSeries.average_rtt_ms).toBe(2)
    expect(view.pingLiveStats).toMatchObject({
      success: 3_002,
      loss: 0,
      averageRtt: 2,
    })
    wrapper.unmount()
  })

  it('keeps initial Syslog failure local and confirms Backend remains online', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-active' })
    const message = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as never)
    api.listGroundSyslogRecords.mockRejectedValue(
      new ApiRequestError(
        'Backend 连接中断，请重试。',
        0,
        'BACKEND_CONNECTION_INTERRUPTED',
      ),
    )
    api.probeGroundSyslogTransportState.mockResolvedValue({
      code: 'BACKEND_CONNECTION_INTERRUPTED',
      requestId: '',
      backendState: 'ONLINE',
    })
    const wrapper = mountPage()
    await flushPromises()

    ;(wrapper.vm as unknown as { activeTab: string }).activeTab = 'syslog'
    await flushPromises()

    expect(api.probeGroundSyslogTransportState).toHaveBeenCalledOnce()
    expect(wrapper.text()).toContain('Syslog 日志暂时无法加载')
    expect(wrapper.text()).toContain('Syslog 查询连接中断，Backend 仍在线')
    expect(wrapper.text()).toContain('Backend 状态 在线')
    expect(message).not.toHaveBeenCalled()
    message.mockRestore()
    wrapper.unmount()
  })

  it('only reports Backend unreachable when the health recheck also fails', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-active' })
    api.listGroundSyslogRecords.mockRejectedValue(
      new ApiRequestError(
        'Backend 连接中断，请重试。',
        0,
        'BACKEND_CONNECTION_INTERRUPTED',
      ),
    )
    api.probeGroundSyslogTransportState.mockResolvedValue({
      code: 'BACKEND_UNREACHABLE',
      requestId: '',
      backendState: 'OFFLINE',
    })
    const wrapper = mountPage()
    await flushPromises()

    ;(wrapper.vm as unknown as { activeTab: string }).activeTab = 'syslog'
    await flushPromises()

    expect(wrapper.text()).toContain('无法连接本机 Backend')
    expect(wrapper.text()).toContain('Backend 状态 离线')
    expect(wrapper.text()).toContain('BACKEND_UNREACHABLE')
    wrapper.unmount()
  })

  it('shows one Toast for a manual Syslog failure', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-active' })
    const message = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as never)
    api.listGroundSyslogRecords.mockRejectedValue(
      new ApiRequestError('查询失败', 500, 'GROUND_SYSLOG_QUERY_FAILED'),
    )
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as { loadSyslog: (silent?: boolean) => Promise<void> }

    await view.loadSyslog(false)
    await flushPromises()

    expect(message).toHaveBeenCalledWith('Syslog 日志加载失败：查询失败')
    expect(message).toHaveBeenCalledTimes(1)
    message.mockRestore()
    wrapper.unmount()
  })

  it('previews selected Syslog records and submits one confirmed delete task', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      latest_run_id: 'run-delete',
      latest_run_state: 'COMPLETED',
      latest_run_date: '2026-07-29',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{
        run_id: 'run-delete',
        run_date: '2026-07-29',
        state: 'COMPLETED',
        data_availability: 'ACTIVE_RAW',
      }],
      total: 1,
    })
    api.previewGroundSyslogDelete.mockResolvedValue({
      run_id: 'run-delete',
      run_date: '2026-07-29',
      mode: 'SELECTED',
      matched_record_count: 1,
      affected_file_count: 1,
      affected_event_count: 1,
      affected_timeline_count: 1,
      total_bytes: 128,
      file_statuses: [],
      archive_status: '',
      blocked_reasons: [],
      warnings: [],
      preview_token: 'preview-token-with-safe-length',
      expires_at: '2026-07-31T12:00:00+08:00',
      confirmation_hint: 'DELETE 2026-07-29',
    })
    api.submitGroundSyslogDelete.mockResolvedValue({
      accepted: true,
      operation_id: 'operation-1',
      task_id: 'task-1',
      run_id: 'run-delete',
      status: 'PENDING',
      message: 'Syslog 删除任务已进入任务中心',
    })
    vi.spyOn(ElMessageBox, 'prompt').mockResolvedValue({
      value: 'DELETE 2026-07-29',
      action: 'confirm',
    } as never)
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      handleSyslogSelection: (rows: Array<Record<string, unknown>>) => void
      historySyslogRunId: string
      loadRuns: () => Promise<boolean>
      deleteSyslog: (mode: 'SELECTED') => Promise<void>
    }
    await view.loadRuns()
    view.historySyslogRunId = 'run-delete'
    await flushPromises()
    view.handleSyslogSelection([{
      raw_file_id: 'raw-1',
      global_receive_sequence: 10,
      source_receive_sequence: 3,
      raw_line_number: 7,
    }])

    await view.deleteSyslog('SELECTED')

    expect(api.previewGroundSyslogDelete).toHaveBeenCalledWith(
      expect.objectContaining({
        run_id: 'run-delete',
        mode: 'SELECTED',
        record_keys: [{
          raw_file_id: 'raw-1',
          global_receive_sequence: 10,
          source_receive_sequence: 3,
          raw_line_number: 7,
        }],
      }),
    )
    expect(api.submitGroundSyslogDelete).toHaveBeenCalledWith({
      preview_token: 'preview-token-with-safe-length',
      explicit_confirmation: true,
      confirmation_text: 'DELETE 2026-07-29',
      include_derived_events: true,
    })
    vi.mocked(ElMessageBox.prompt).mockRestore()
    wrapper.unmount()
  })

  it('sends the current server-side filters for one filtered delete preview', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      latest_run_id: 'run-delete',
      latest_run_state: 'COMPLETED',
      latest_run_date: '2026-07-29',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{
        run_id: 'run-delete',
        run_date: '2026-07-29',
        state: 'COMPLETED',
        data_availability: 'ACTIVE_RAW',
      }],
      total: 1,
    })
    api.previewGroundSyslogDelete.mockResolvedValue({
      run_id: 'run-delete',
      run_date: '2026-07-29',
      mode: 'FILTERED',
      matched_record_count: 4,
      affected_file_count: 1,
      affected_event_count: 2,
      affected_timeline_count: 2,
      total_bytes: 512,
      file_statuses: [],
      archive_status: '',
      blocked_reasons: [],
      warnings: [],
      preview_token: 'preview-token-with-safe-length',
      expires_at: '2026-07-31T12:00:00+08:00',
      confirmation_hint: 'DELETE 2026-07-29',
    })
    api.submitGroundSyslogDelete.mockResolvedValue({
      accepted: true,
      operation_id: 'operation-filtered',
      task_id: 'task-filtered',
      run_id: 'run-delete',
      status: 'PENDING',
      message: 'Syslog 删除任务已进入任务中心',
    })
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValue({
      value: 'DELETE 2026-07-29',
      action: 'confirm',
    } as never)
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      syslogFilter: {
        keyword: string
        mrRole: string
        sourceIp: string
        eventType: string
      }
      deleteSyslog: (mode: 'FILTERED') => Promise<void>
      historySyslogRunId: string
      loadRuns: () => Promise<boolean>
    }
    await view.loadRuns()
    view.historySyslogRunId = 'run-delete'
    await flushPromises()
    view.syslogFilter.keyword = 'WMESH'
    view.syslogFilter.mrRole = 'CT'
    view.syslogFilter.sourceIp = '192.0.2.3'
    view.syslogFilter.eventType = 'MESH_LINKUP'

    await view.deleteSyslog('FILTERED')

    expect(api.previewGroundSyslogDelete).toHaveBeenCalledWith(
      expect.objectContaining({
        run_id: 'run-delete',
        mode: 'FILTERED',
        record_keys: [],
        filters: expect.objectContaining({
          keyword: 'WMESH',
          mr_role: 'CT',
          source_ip: '192.0.2.3',
          event_type: 'MESH_LINKUP',
        }),
      }),
    )
    prompt.mockRestore()
    wrapper.unmount()
  })

  it('shows READY immutability reasons and does not submit a blocked delete', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      latest_run_id: 'run-ready',
      latest_run_state: 'COMPLETED',
      latest_run_date: '2026-07-29',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{
        run_id: 'run-ready',
        run_date: '2026-07-29',
        state: 'COMPLETED',
        data_availability: 'ARCHIVED',
      }],
      total: 1,
    })
    api.previewGroundSyslogDelete.mockResolvedValue({
      run_id: 'run-ready',
      run_date: '2026-07-29',
      mode: 'RUN_ALL',
      matched_record_count: 0,
      affected_file_count: 0,
      affected_event_count: 0,
      affected_timeline_count: 0,
      total_bytes: 0,
      file_statuses: [],
      archive_status: 'READY',
      blocked_reasons: [
        'READY_ARCHIVE_IMMUTABLE: 该日志已进入不可变 READY 归档。需要清理时请删除完整归档。',
      ],
      warnings: [],
      preview_token: '',
      expires_at: '',
      confirmation_hint: 'DELETE 2026-07-29',
    })
    const alert = vi.spyOn(ElMessageBox, 'alert').mockResolvedValue(
      'confirm' as never,
    )
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      deleteSyslog: (mode: 'RUN_ALL') => Promise<void>
      historySyslogRunId: string
      loadRuns: () => Promise<boolean>
    }

    await view.loadRuns()
    view.historySyslogRunId = 'run-ready'
    await flushPromises()
    await view.deleteSyslog('RUN_ALL')

    expect(alert).toHaveBeenCalledWith(
      expect.stringContaining('READY_ARCHIVE_IMMUTABLE'),
      '当前范围禁止记录级删除',
      expect.objectContaining({ type: 'warning' }),
    )
    expect(api.submitGroundSyslogDelete).not.toHaveBeenCalled()
    alert.mockRestore()
    wrapper.unmount()
  })

  it('disables Syslog deletion for an ERROR run before preview', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      latest_run_id: 'run-error',
      latest_run_state: 'ERROR',
      latest_run_date: '2026-07-29',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{
        run_id: 'run-error',
        run_date: '2026-07-29',
        state: 'ERROR',
      }],
      total: 1,
    })
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      syslogDeleteBlocked: boolean
    }

    expect(view.syslogDeleteBlocked).toBe(true)
    expect(wrapper.text()).toContain('ERROR 状态')
    expect(api.previewGroundSyslogDelete).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('loads timeline search with the selected server page and size', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      active_run_id: 'run-timeline',
      active_run_state: 'RUNNING',
      latest_run_date: '2026-07-29',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{
        run_id: 'run-timeline',
        run_date: '2026-07-29',
        state: 'RUNNING',
      }],
      total: 1,
    })
    api.listGroundTimeline.mockResolvedValue({
      items: [],
      total: 250,
      page: 3,
      page_size: 50,
      total_exact: true,
    })
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      timelinePage: number
      timelinePageSize: number
      timelineFilter: { eventType: string; query: string }
      loadTimelineData: (silent?: boolean) => Promise<void>
    }
    view.timelinePage = 3
    view.timelinePageSize = 50
    view.timelineFilter.eventType = 'mesh_linkup'
    view.timelineFilter.query = 'AP01'

    await view.loadTimelineData(false)

    expect(api.listGroundTimeline).toHaveBeenLastCalledWith(
      '',
      'mesh_linkup',
      'run-timeline',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
      3,
      50,
      'AP01',
      { mrId: '', mrRole: '', startAt: undefined, endAt: undefined },
    )
    wrapper.unmount()
  })

  it('reuses an in-flight Syslog request with the same fingerprint', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-active' })
    const resolveRequests: Array<(value: { items: []; total: number; page: number; page_size: number }) => void> = []
    api.listGroundSyslogRecords.mockImplementation(() => new Promise((resolve) => {
      resolveRequests.push(resolve)
    }))
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as { loadSyslog: (silent?: boolean) => Promise<void> }

    const first = view.loadSyslog(true)
    const second = view.loadSyslog(true)
    await flushPromises()

    expect(api.listGroundSyslogRecords).toHaveBeenCalledTimes(5)
    resolveRequests.forEach((resolveRequest) => resolveRequest({ items: [], total: 0, page: 1, page_size: 100 }))
    await Promise.all([first, second])
    wrapper.unmount()
  })

  it('cancels changed Syslog parameters and ignores the old response', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-active' })
    const requests: Array<{
      signal: AbortSignal
      resolve: (value: { items: Array<{ raw_text: string }>; total: number; page: number; page_size: number }) => void
    }> = []
    api.listGroundSyslogRecords.mockImplementation(
      (_params: unknown, options: { signal: AbortSignal }) => new Promise((resolve) => {
        requests.push({ signal: options.signal, resolve })
      }),
    )
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      loadSyslog: (silent?: boolean) => Promise<void>
      syslogFilter: { keyword: string }
      syslogRecords: Array<{ raw_text: string }>
    }

    void view.loadSyslog(true)
    await flushPromises()
    view.syslogFilter.keyword = 'new-filter'
    void view.loadSyslog(true)
    await flushPromises()

    expect(requests).toHaveLength(10)
    expect(requests.slice(0, 5).every(({ signal }) => signal.aborted)).toBe(true)
    requests.slice(5).forEach((request, index) => request.resolve({
      items: index === 0 ? [{ raw_text: 'new' }] : [],
      total: index === 0 ? 1 : 0,
      page: 1,
      page_size: 100,
    }))
    await flushPromises()
    requests.slice(0, 5).forEach((request) => request.resolve({ items: [{ raw_text: 'old' }], total: 1, page: 1, page_size: 100 }))
    await flushPromises()
    expect(view.syslogRecords).toEqual([{ raw_text: 'new' }])
    wrapper.unmount()
  })

  it('clears the Syslog issue and reports recovery once', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-active' })
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as never)
    api.listGroundSyslogRecords
      .mockRejectedValueOnce(new ApiRequestError(
        'Backend 连接中断，请重试。',
        0,
        'BACKEND_CONNECTION_INTERRUPTED',
      ))
      .mockResolvedValue({ items: [], total: 0, page: 1, page_size: 100 })
    api.probeGroundSyslogTransportState.mockResolvedValue({
      code: 'BACKEND_CONNECTION_INTERRUPTED',
      requestId: '',
      backendState: 'ONLINE',
    })
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      activeTab: string
      loadSyslog: (silent?: boolean) => Promise<void>
    }
    view.activeTab = 'syslog'
    await flushPromises()
    expect(wrapper.text()).toContain('Syslog 日志暂时无法加载')

    await view.loadSyslog(true)
    await flushPromises()

    expect(wrapper.text()).not.toContain('Syslog 日志暂时无法加载')
    expect(success).toHaveBeenCalledWith('Syslog 日志已恢复')
    expect(success).toHaveBeenCalledTimes(1)
    success.mockRestore()
    wrapper.unmount()
  })

  it('turns historical Syslog auto-refresh off by default', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
      latest_run_id: 'run-history',
      latest_run_state: 'COMPLETED',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [
        { run_id: 'run-active', run_date: '2026-07-30', state: 'RUNNING' },
        { run_id: 'run-history', run_date: '2026-07-29', state: 'COMPLETED' },
      ],
      total: 2,
    })
    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      selectedRunId: string
      syslogAutoRefresh: boolean
    }

    view.selectedRunId = 'run-history'
    await flushPromises()

    expect(view.syslogAutoRefresh).toBe(false)
    wrapper.unmount()
  })

  function archiveDetail(id: string, site = 'line-12'): GroundArchiveDetail {
    return {
      archive: {
        archive_id: id, run_id: 'run-' + id, site_id: site, run_date: '2026-12-19',
        actual_started_at: '', actual_ended_at: '', mainline_train_count: 0, ping_target_count: 0,
        ping_sample_count: 0, covered_train_count: 0, session_count: 0, complete_session_count: 0,
        partial_session_count: 0, syslog_record_count: 0, archive_size_bytes: 9,
        sha256: 'previous-zip-sha', manifest_sha256: 'previous-manifest-sha', archive_status: 'READY',
        file_count: 0, integrity_status: 'READY', retention_until: '', summary: {}, message: '',
        created_at: '', updated_at: '',
      },
      files: [],
      validation: {
        status: 'READY', checked_at: '2026-12-19T12:00:00Z', archive_size_bytes: 9,
        archive_sha256: 'previous-zip-sha', manifest_sha256: 'previous-manifest-sha',
        file_count: 0, legacy_manifest: false, message: '上次 ZIP 校验通过',
      },
    }
  }

  function mountArchiveReplay() {
    let activeSite = 'line-12'
    const ArchiveDriver = defineComponent({
      name: 'ArchivePage',
      setup() {
        const { showArchive } = useGroundContext()
        return () => h('div', ['a', 'b'].map(id => h('button', {
          'data-testid': 'open-archive-' + id,
          onClick: () => showArchive(archiveDetail(id, activeSite).archive),
        }, id)))
      },
    })
    const DialogStub = defineComponent({
      props: { modelValue: Boolean },
      setup(props, { slots }) {
        return () => props.modelValue ? h('section', { 'data-testid': 'archive-dialog' }, [
          slots.default?.(), slots.footer?.(),
        ]) : null
      },
    })
    const ButtonStub = defineComponent({
      inheritAttrs: false,
      props: { disabled: Boolean, loading: Boolean },
      setup(props, { slots }) {
        const attrs = useAttrs()
        return () => h('button', { ...attrs, disabled: props.disabled || props.loading }, slots.default?.())
      },
    })
    const wrapper = mount(GroundUnattendedReplayView, {
      global: { stubs: { ...stubs, ElDialog: DialogStub, ElButton: ButtonStub, ArchivePage: ArchiveDriver },
        directives: { loading: {} } },
    })
    return { wrapper, siteChanged(site: string) {
      activeSite = site
      window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: site } }))
    } }
  }

  it.each([
    [new ApiRequestError('ARCHIVE FAILURE', 409, 'ARCHIVE_INTEGRITY_FAILED'), '当前 ZIP 未通过完整性校验'],
    [new ApiRequestError('OFFLINE', 0, 'NETWORK_ERROR'), '本次未能确认归档完整性'],
  ])('separates catalog and current ZIP after a failed archive recheck: %s', async (reason, label) => {
    api.getGroundArchiveDetail.mockResolvedValue(archiveDetail('a'))
    api.verifyGroundArchive.mockRejectedValueOnce(reason).mockResolvedValueOnce(archiveDetail('a'))
    const { wrapper } = mountArchiveReplay()
    await flushPromises()
    await wrapper.get('[data-testid="open-archive-a"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[data-testid="archive-dialog"]')
    const button = (text: string) => dialog.findAll('button').find(item => item.text() === text)!
    expect(dialog.text()).toContain('上次 ZIP 校验通过')
    await button('重新校验').trigger('click')
    await flushPromises()
    expect(dialog.get('[data-testid="ground-archive-verification"]').text()).toContain(label)
    expect(dialog.get('[label="目录登记状态"]').text()).toBe('已登记')
    expect(dialog.text()).not.toContain('上次 ZIP 校验通过')
    expect(dialog.text()).toContain('run-a')
    expect((button('下载原始 ZIP').element as HTMLButtonElement).disabled).toBe(true)
    expect((button('下载 JSON').element as HTMLButtonElement).disabled).toBe(false)
    await button('重新校验').trigger('click')
    await flushPromises()
    expect(dialog.find('[data-testid="ground-archive-verification"]').exists()).toBe(false)
    expect(dialog.text()).toContain('上次 ZIP 校验通过')
    expect((button('下载原始 ZIP').element as HTMLButtonElement).disabled).toBe(false)
    wrapper.unmount()
  })

  it.each([false, true])('discards a late archive verification on a new selection (site change: %s)', async (changeSite) => {
    api.getGroundArchiveDetail.mockResolvedValueOnce(archiveDetail('a'))
      .mockResolvedValueOnce(archiveDetail('b', changeSite ? 'line-other' : 'line-12'))
    let resolveCheck!: (detail: GroundArchiveDetail) => void
    api.verifyGroundArchive.mockImplementation(() => new Promise(resolve => { resolveCheck = resolve }))
    const { wrapper, siteChanged } = mountArchiveReplay()
    await flushPromises()
    await wrapper.get('[data-testid="open-archive-a"]').trigger('click')
    await flushPromises()
    const dialog = () => wrapper.get('[data-testid="archive-dialog"]')
    await dialog().findAll('button').find(button => button.text() === '重新校验')!.trigger('click')
    await flushPromises()
    expect(dialog().text()).toContain('正在复核当前 ZIP')
    if (changeSite) siteChanged('line-other')
    await flushPromises()
    await wrapper.get('[data-testid="open-archive-b"]').trigger('click')
    await flushPromises()
    expect(dialog().text()).toContain('run-b')
    resolveCheck(archiveDetail('a'))
    await flushPromises()
    expect(dialog().text()).toContain('run-b')
    expect(dialog().text()).not.toContain('run-a')
    wrapper.unmount()
  })

  function scheduledFailure(kind = 'RAW_INCOMPLETE', overrides: Record<string, unknown> = {}) {
    return {
      operation_id: 'op-night', site_id: 'line-12', run_id: 'run-night',
      operation_type: 'STOP_AND_ARCHIVE', operation_state: 'FAILED', operation_stage: 'FAILED',
      stop_trigger: 'SCHEDULE_END', progress_percent: 100,
      completed_at: new Date(Date.now() - 4 * 60 * 60 * 1_000).toISOString(),
      archive_outcome: { kind }, result_summary: {},
      ...overrides,
    }
  }

  function nightStatus(overrides: Record<string, unknown> = {}) {
    return { ...status(), latest_run_id: 'run-night', latest_operation_id: 'op-night', latest_operation_state: 'FAILED', ...overrides }
  }

  it.each(['RAW_INCOMPLETE', 'PROJECTION_DEFERRED'])('shows a same-run historical day-end %s after a cold page open', async (kind) => {
    api.getGroundStatus.mockResolvedValue(nightStatus({ latest_archive_status: 'READY' }))
    api.getGroundOperation.mockResolvedValue(scheduledFailure(kind))
    api.listGroundRuns.mockResolvedValue({
      items: [{ site_id: 'line-other', run_id: 'run-night', archive_status: 'READY', archive_id: 'another-site-ready' }],
      total: 1,
    })
    const wrapper = mountPage()
    await flushPromises()
    const notice = wrapper.get('[data-testid="ground-archive-outcome"]')
    expect(notice.text()).toContain('上次自动日终')
    expect(notice.text()).toContain('不表示当前恢复状态')
    expect(notice.text()).toContain('run-night')
    expect(api.listGroundRuns).toHaveBeenCalledWith(expect.objectContaining({ signal: expect.anything() }), 1)
    expect(api.stopAndArchiveGroundRun).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['too old', 'manual', 'different run', 'different site', 'same run READY', 'newer operation'])(
    'does not resurrect a day-end notice for %s', async (scenario) => {
      const overrides = scenario === 'too old'
        ? { completed_at: new Date(Date.now() - 25 * 60 * 60 * 1_000).toISOString() }
        : scenario === 'manual' ? { stop_trigger: 'USER_STOP_AND_ARCHIVE' }
        : scenario === 'different run' ? { run_id: 'older-run' }
        : scenario === 'different site' ? { site_id: 'line-old' }
        : {}
      const scenarioId = scenario === 'same run READY' ? 'op-ready-cold' : 'op-night'
      api.getGroundStatus.mockResolvedValue(nightStatus({ latest_operation_id: scenario === 'newer operation' ? 'op-newer' : scenarioId }))
      api.getGroundOperation.mockResolvedValue(scheduledFailure('RAW_INCOMPLETE', { ...overrides, operation_id: scenarioId }))
      if (scenario === 'same run READY') {
        api.listGroundRuns.mockResolvedValue({
          items: [{ site_id: 'line-12', run_id: 'run-night', archive_id: 'ready-night', archive_status: 'READY' }],
          total: 1,
        })
      }
      const wrapper = mountPage()
      await flushPromises()
      expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
      wrapper.unmount()
    },
  )

  it('removes the historical notice when the same run later has a READY receipt', async () => {
    api.getGroundStatus.mockResolvedValue(nightStatus({ latest_operation_id: 'op-ready-transition' }))
    api.getGroundOperation.mockResolvedValue(scheduledFailure('RAW_INCOMPLETE', { operation_id: 'op-ready-transition' }))
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(true)
    api.listGroundRuns.mockResolvedValue({
      items: [{ site_id: 'line-12', run_id: 'run-night', archive_status: 'READY', archive_id: 'ready-night' }],
      total: 1,
    })
    const view = wrapper.vm as unknown as { loadOperation: () => Promise<void> }
    await view.loadOperation()
    await flushPromises()
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('remembers closing the scheduled notice across sites and page mounts without hiding another site', async () => {
    let currentSite = 'line-12'
    api.getGroundStatus.mockImplementation(async () => nightStatus({ site_id: currentSite, latest_operation_id: 'op-close-night' }))
    api.getGroundOperation.mockImplementation(async () => scheduledFailure('RAW_INCOMPLETE', { site_id: currentSite, operation_id: 'op-close-night' }))
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(true)
    const view = wrapper.vm as unknown as { dismissOperation: () => void }
    view.dismissOperation()

    currentSite = 'line-10'
    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: currentSite } }))
    await flushPromises()
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(true)

    currentSite = 'line-12'
    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: currentSite } }))
    await flushPromises()
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
    wrapper.unmount()

    const reopened = mountPage()
    await flushPromises()
    expect(reopened.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
    reopened.unmount()
  })

  it.each([
    ['PROJECTION_DEFERRED', '原文已保存，结构化解析待恢复', 'SYSLOG_PROJECTION_DEFERRED'],
    ['RAW_INCOMPLETE', '原始记录有缺口或尚未确认', 'SYSLOG_RAW_INCOMPLETE'],
  ])('keeps the stop warning separate from %s without echoing raw diagnostics', async (kind, text, syslogCode) => {
    api.getGroundStatus.mockResolvedValue({
      ...status(), latest_operation_id: 'op-mixed', latest_operation_state: 'FAILED',
    })
    api.getGroundOperation.mockResolvedValue({
      operation_id: 'op-mixed', site_id: 'line-12', run_id: 'run-mixed',
      operation_type: 'STOP_AND_ARCHIVE', operation_state: 'FAILED', operation_stage: 'FAILED',
      completed_at: new Date().toISOString(), progress_percent: 100,
      failure_code: 'AC_POLLER_STOP_TIMEOUT', failure_reason: 'private failure reason',
      archive_outcome: { kind },
      result_summary: { stop_failures: [
        { component: 'ac_resident_poller', code: 'AC_POLLER_STOP_TIMEOUT', message: 'private poller diagnostic' },
        { component: 'ac_resident_poller', code: 'AC_POLLER_STOP_TIMEOUT' },
        { component: 'syslog', code: syslogCode },
        { component: 'other', code: 'DEEP_COLLECTION_STOP_TIMEOUT' },
        null,
      ] },
    })
    const wrapper = mountPage()
    await flushPromises()
    const warning = wrapper.get('[data-testid="ground-additional-stop-warning"]')
    expect(warning.text()).toContain('部分采集组件未确认安全停机')
    expect(warning.findAll('li').map(item => item.text())).toEqual(['AC 常驻轮询未确认停止'])
    expect(wrapper.get('[data-testid="ground-archive-outcome"]').text()).toContain(text)
    expect(wrapper.text()).not.toContain('private poller diagnostic')
    expect(wrapper.text()).not.toContain('private failure reason')
    expect(wrapper.text()).not.toContain('归档目录已登记')
    wrapper.unmount()
  })

  it.each([
    ['OWNERSHIP_CONFLICT', '归档被原文归属保护阻止'],
    ['ZIP_FAILED', '归档 ZIP 生成或校验失败'],
    ['PROJECTION_DEFERRED', '原文已保存，结构化解析待恢复'],
    ['RAW_INCOMPLETE', '原始记录有缺口或尚未确认'],
    ['READY', '归档目录已登记'],
  ])('renders the persisted archive kind %s in the real stop panel', async (kind, text) => {
    const operationState = kind === 'READY' ? 'COMPLETED' : 'FAILED'
    api.getGroundStatus.mockResolvedValue({
      ...status(), latest_operation_id: 'op-newer', latest_operation_state: operationState,
    })
    api.getGroundOperation.mockResolvedValue({
      operation_id: 'op-newer', site_id: 'line-12', run_id: 'run-newer',
      operation_type: 'STOP_AND_ARCHIVE', operation_state: operationState,
      operation_stage: operationState, progress_percent: 100,
      completed_at: new Date(Date.now() - (kind === 'OWNERSHIP_CONFLICT' ? 120_000 : 0)).toISOString(),
      failure_code: kind === 'READY' ? '' : 'GROUND_UNATTENDED_ARCHIVE_FAILED',
      archive_outcome: kind === 'OWNERSHIP_CONFLICT'
        ? { kind, conflicting_run_ids: ['run-older', '/private/path', 'run-newer'] }
        : { kind },
      message: 'legacy message', failure_reason: 'do not surface arbitrary contents in typed notice',
      result_summary: { raw_text: 'private raw test marker', path: '/private/path' },
    })
    const wrapper = mountPage()
    await flushPromises()
    const notice = wrapper.get('[data-testid="ground-archive-outcome"]')
    expect(wrapper.find('[data-testid="ground-additional-stop-warning"]').exists()).toBe(false)
    expect(notice.text()).toContain(text)
    expect(notice.text()).toContain('run-newer')
    expect(notice.text()).not.toContain('/private/path')
    expect(notice.text()).not.toContain('private raw test marker')
    if (kind === 'OWNERSHIP_CONFLICT') {
      expect(notice.text()).toContain('run-older')
      expect(notice.text()).toContain('未发布归档 ZIP')
      expect(notice.text()).toContain('未自动清理')
      expect(notice.text()).not.toContain('归档目录已登记')
      const view = wrapper.vm as unknown as { dismissOperation: () => void; loadOperation: () => Promise<void> }
      view.dismissOperation()
      await view.loadOperation()
      await flushPromises()
      expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
    }
    expect(api.stopAndArchiveGroundRun).not.toHaveBeenCalled()
    expect(api.downloadBackendResource).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('abandons an in-flight old-site ownership notice after switching sites', async () => {
    function archivedConflict(operationId: string, siteId: string, runId: string) {
      return {
        operation_id: operationId, site_id: siteId, run_id: runId,
        operation_type: 'STOP_AND_ARCHIVE', operation_state: 'FAILED', operation_stage: 'FAILED',
        progress_percent: 100, completed_at: new Date(Date.now() - 120_000).toISOString(),
        archive_outcome: { kind: 'OWNERSHIP_CONFLICT' },
      }
    }
    api.getGroundStatus
      .mockResolvedValueOnce({ ...status(), site_id: 'line-10', latest_operation_id: 'op-a', latest_operation_state: 'FAILED' })
      .mockResolvedValue({ ...status(), site_id: 'line-12', latest_operation_id: 'op-b', latest_operation_state: 'FAILED' })
    let settleOld!: (receipt: ReturnType<typeof archivedConflict>) => void
    let oldSignal!: AbortSignal
    api.getGroundOperation.mockImplementation((id: string, options: { signal: AbortSignal }) => {
      if (id === 'op-b') return Promise.resolve(archivedConflict(id, 'line-12', 'run-new-site'))
      oldSignal = options.signal
      return new Promise(resolve => { settleOld = resolve })
    })
    const wrapper = mountPage()
    await flushPromises()
    expect(oldSignal.aborted).toBe(false)
    window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, {
      detail: { siteId: 'line-12', displayName: '十二号线' },
    }))
    expect(oldSignal.aborted).toBe(true)
    settleOld(archivedConflict('op-a', 'line-10', 'run-old-site'))
    await flushPromises()
    const notice = wrapper.get('[data-testid="ground-archive-outcome"]')
    expect(notice.text()).toContain('run-new-site')
    expect(notice.text()).not.toContain('run-old-site')
    wrapper.unmount()
  })

  it('rejects a persisted ownership notice stamped with an unexpected site', async () => {
    api.getGroundStatus.mockResolvedValue({
      ...status(), site_id: 'line-12', latest_operation_id: 'same-id', latest_operation_state: 'FAILED',
    })
    api.getGroundOperation.mockResolvedValue({
      operation_id: 'same-id', site_id: 'line-10', run_id: 'run-wrong-site',
      operation_type: 'STOP_AND_ARCHIVE', operation_state: 'FAILED', operation_stage: 'FAILED',
      progress_percent: 100, completed_at: new Date(Date.now() - 120_000).toISOString(),
      archive_outcome: { kind: 'OWNERSHIP_CONFLICT' },
    })
    const wrapper = mountPage()
    await flushPromises()
    expect(api.getGroundOperation).toHaveBeenCalled()
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('invalidates a stop confirmation across A to B to A even with the same run ID', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-shared', state: 'RUNNING' })
    let confirmStop!: (value: never) => void
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockImplementationOnce(
      () => new Promise(resolve => { confirmStop = resolve }),
    )
    const wrapper = mountPage()
    try {
      await flushPromises()
      const view = wrapper.vm as unknown as { submitStop: (archive: boolean) => Promise<void> }
      const pending = view.submitStop(true)
      for (const siteId of ['line-10', 'line-12']) {
        api.getGroundStatus.mockResolvedValue({ ...status(), site_id: siteId, active_run_id: 'run-shared', state: 'RUNNING' })
        window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId } }))
        await flushPromises()
      }
      confirmStop('confirm' as never)
      await pending
      expect(api.stopAndArchiveGroundRun).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
      confirm.mockRestore()
    }
  })

  it('does not read or show a late stop receipt after switching sites', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-a', state: 'RUNNING' })
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as never)
    let finishStop!: (value: Record<string, unknown>) => void
    api.stopGroundRun.mockImplementationOnce(() => new Promise(resolve => { finishStop = resolve }))
    const wrapper = mountPage()
    try {
      await flushPromises()
      const view = wrapper.vm as unknown as { submitStop: (archive: boolean) => Promise<void>; action: string }
      const pending = view.submitStop(false)
      await flushPromises()
      expect(api.stopGroundRun).toHaveBeenCalledExactlyOnceWith({ expected_site_id: 'line-12', expected_run_id: 'run-a' })
      api.getGroundStatus.mockResolvedValue({ ...status(), site_id: 'line-10', active_run_id: 'run-b', state: 'RUNNING' })
      window.dispatchEvent(new CustomEvent(SITE_CONTEXT_CHANGED_EVENT, { detail: { siteId: 'line-10' } }))
      await flushPromises()
      finishStop({ accepted: true, operation_id: 'op-a', message: 'A 回执' })
      await pending
      expect(success).not.toHaveBeenCalled()
      expect(api.getGroundOperation).not.toHaveBeenCalledWith('op-a')
      expect(view.action).toBe('')
    } finally {
      wrapper.unmount()
      confirm.mockRestore()
      success.mockRestore()
    }
  })

  it('warns when an existing normal stop is not switched to stop and archive', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), active_run_id: 'run-1', state: 'RUNNING' })
    const message = '正在处理正常停止（不创建归档），未切换到本次请求的停止方式。'
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    const warn = vi.spyOn(ElMessage, 'warning').mockImplementation(() => undefined as never)
    const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as never)
    api.stopAndArchiveGroundRun.mockResolvedValueOnce({
      accepted: true, state: 'STOPPING', run_id: 'run-1', operation_id: 'op-1',
      existing_stop_mode: 'STOP', message,
    })
    api.getGroundOperation.mockResolvedValueOnce({
      operation_id: 'op-1', run_id: 'run-1', operation_type: 'STOP', operation_state: 'PENDING',
    })
    const wrapper = mountPage()
    try {
      await flushPromises()
      const view = wrapper.vm as unknown as { submitStop: (archive: boolean) => Promise<void> }
      await view.submitStop(true)
      expect(api.stopAndArchiveGroundRun).toHaveBeenCalledTimes(1)
      expect(api.getGroundOperation).toHaveBeenCalledWith('op-1')
      expect(warn).toHaveBeenCalledWith(message)
      expect(success).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
      confirm.mockRestore()
      warn.mockRestore()
      success.mockRestore()
    }
  })

  it('keeps an older backend stop message when no archive category is present', async () => {
    api.getGroundStatus.mockResolvedValue({ ...status(), latest_operation_id: 'old-api', latest_operation_state: 'FAILED' })
    api.getGroundOperation.mockResolvedValue({
      operation_id: 'old-api', run_id: 'f23-legacy', operation_type: 'STOP_AND_ARCHIVE',
      operation_state: 'FAILED', operation_stage: 'FAILED', progress_percent: 100,
      completed_at: new Date().toISOString(),
      message: '旧版归档失败', failure_reason: '原始记录仍保留',
    })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('旧版归档失败')
    expect(wrapper.text()).toContain('原始记录仍保留')
    expect(wrapper.find('[data-testid="ground-archive-outcome"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('saves existing archive artifacts only after an explicit user action', async () => {
    const wrapper = mountPage()
    await flushPromises()
    expect(api.downloadBackendResource).not.toHaveBeenCalled()
    const view = wrapper.vm as unknown as {
      downloadArchiveSummary: (row: { archive_id: string; run_date: string }) => Promise<void>
      downloadArchiveZip: (row: { archive_id: string; run_date: string }) => Promise<void>
    }
    const archive = { archive_id: 'archive-1', run_date: '2026-07-30' }

    await view.downloadArchiveSummary(archive)
    await view.downloadArchiveZip(archive)

    expect(api.downloadBackendResource).toHaveBeenNthCalledWith(1, {
      apiPath: '/api/rail-transit/ground-unattended/artifacts/archive-1/summary-download',
      suggestedName: '2026-07-30_ground_unattended_summary.json',
    })
    expect(api.downloadBackendResource).toHaveBeenNthCalledWith(2, {
      apiPath: '/api/rail-transit/ground-unattended/artifacts/archive-1/download',
      suggestedName: '2026-07-30_ground_unattended.zip',
      expectedSizeBytes: 1024,
      expectedSha256: 'a'.repeat(64),
    })
    expect(api.downloadBackendResource.mock.calls.flat()).not.toEqual(
      expect.arrayContaining([expect.objectContaining({ destinationPath: expect.anything() })]),
    )
    wrapper.unmount()
  })

  it('selects the active run even when the run list responds first', async () => {
    let resolveStatus!: (value: ReturnType<typeof status>) => void
    api.getGroundStatus.mockImplementation(() => new Promise((resolve) => {
      resolveStatus = resolve
    }))
    api.listGroundRuns.mockResolvedValue({
      items: [
        { run_id: 'run-recent', run_date: '2026-07-29', state: 'COMPLETED' },
        { run_id: 'run-active', run_date: '2026-07-30', state: 'RUNNING' },
      ],
      total: 2,
    })

    const wrapper = mountPage()
    await flushPromises()
    resolveStatus({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
      latest_run_id: 'run-recent',
      latest_run_state: 'COMPLETED',
    })
    await flushPromises()

    expect((wrapper.vm as unknown as { selectedRunId: string }).selectedRunId).toBe('run-active')
    wrapper.unmount()
  })

  it('cancels Ping detail loading and polling when the dialog closes', async () => {
    vi.useFakeTimers()
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{ run_id: 'run-active', run_date: '2026-07-30', state: 'RUNNING' }],
      total: 1,
    })
    let requestSignal: AbortSignal | undefined
    api.getGroundPingSeries.mockImplementation(
      (_params: unknown, options: { signal: AbortSignal }) => new Promise((_resolve, reject) => {
        requestSignal = options.signal
        options.signal.addEventListener('abort', () => {
          reject(new DOMException('aborted', 'AbortError'))
        })
      }),
    )
    const target = {
      run_id: 'run-active',
      train_id: 'train-1',
      train_no: '01',
      mr_id: 'mr-ct',
      mr_name: '01-MR-CT',
      mr_position_code: 'CT',
      target_ip: '192.0.2.10',
    }

    const wrapper = mountPage()
    await flushPromises()
    const view = wrapper.vm as unknown as {
      activeTab: string
      handlePingDialogClosed: () => void
      pingWindowOpen: boolean
      selectedPingTarget: unknown
      showPingSeries: (row: typeof target) => Promise<void>
    }
    view.activeTab = 'ping'
    await flushPromises()
    void view.showPingSeries(target)
    await flushPromises()
    expect(api.getGroundPingSeries).toHaveBeenCalledOnce()
    expect(requestSignal?.aborted).toBe(false)

    view.pingWindowOpen = false
    view.handlePingDialogClosed()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(20_000)
    await flushPromises()

    expect(requestSignal?.aborted).toBe(true)
    expect(view.selectedPingTarget).toBeNull()
    expect(api.getGroundPingSeries).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('keeps the profile and settings visible when an optional request fails', async () => {
    api.getGroundHealth.mockRejectedValue(new Error('健康接口故障'))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('运行时间与 AC')
    expect(wrapper.text()).toContain('地面无人值守部分数据未加载')
    expect(wrapper.text()).toContain('系统健康：健康接口故障')
    expect(wrapper.text()).not.toContain('无人值守配置未加载')
    wrapper.unmount()
  })

  it('shows an actionable settings error instead of an empty pane when profile loading fails', async () => {
    api.getGroundProfile.mockRejectedValue(new Error('后台初始化失败'))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('无人值守配置未加载')
    expect(wrapper.text()).toContain('后台初始化失败')
    expect(wrapper.text()).toContain('重新加载配置')
    expect(wrapper.text()).not.toContain('运行时间与 AC')
    wrapper.unmount()
  })

  it('does not present a missing status response as disabled', async () => {
    api.getGroundStatus.mockRejectedValue(new Error('状态接口故障'))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('状态未加载')
    expect(wrapper.text()).toContain('运行时间与 AC')
    wrapper.unmount()
  })

  it('shows a recent completed operation once and does not poll it back after auto-hide', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-07-30T08:00:00+08:00'))
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      latest_operation_id: 'groundop-completed',
      latest_operation_state: 'COMPLETED',
    })
    api.getGroundOperation.mockResolvedValue({
      operation_id: 'groundop-completed',
      site_id: 'line-12',
      run_id: 'run-1',
      operation_type: 'STOP',
      operation_state: 'COMPLETED',
      operation_stage: 'COMPLETED',
      progress_percent: 100,
      message: '正常停止完成',
      started_at: '2026-07-30T07:59:50+08:00',
      updated_at: '2026-07-30T07:59:59+08:00',
      completed_at: '2026-07-30T07:59:59+08:00',
      failure_code: '',
      failure_reason: '',
      result_summary: {},
    })

    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('groundop-completed')

    await vi.advanceTimersByTimeAsync(15_000)
    await flushPromises()

    expect(wrapper.text()).not.toContain('groundop-completed')
    expect(api.getGroundOperation).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it.each([
    ['2026-07-30T08:00:01+08:00', true],
    ['2026-07-31T08:00:01+08:00', false],
  ])('displays a failed operation based on its age at page open (%s)', async (now, visible) => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(now))
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      latest_operation_id: 'groundop-failed',
      latest_operation_state: 'FAILED',
    })
    api.getGroundOperation.mockResolvedValue({
      operation_id: 'groundop-failed',
      site_id: 'line-12',
      run_id: 'run-1',
      operation_type: 'STOP_AND_ARCHIVE',
      operation_state: 'FAILED',
      operation_stage: 'ARCHIVE_VERIFYING',
      progress_percent: 90,
      message: '归档校验失败',
      started_at: '',
      updated_at: '2026-07-30T08:00:00+08:00',
      completed_at: '',
      failure_code: 'ARCHIVE_FAILED',
      failure_reason: 'SHA-256 不一致',
      result_summary: {},
    })

    const wrapper = mountPage()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()

    expect(wrapper.text().includes('groundop-failed')).toBe(visible)
    expect(wrapper.text().includes('SHA-256 不一致')).toBe(visible)
    expect(api.getGroundOperation).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('does not poll inactive timeline, deep, syslog, ping or archive tabs', async () => {
    vi.useFakeTimers()
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })

    const wrapper = mountPage()
    ;(wrapper.vm as unknown as { activeTab: string }).activeTab = 'health'
    await flushPromises()
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()

    expect(api.listGroundPingTargets).not.toHaveBeenCalled()
    expect(api.listGroundDeepCollections).not.toHaveBeenCalled()
    expect(api.listGroundTimeline).not.toHaveBeenCalled()
    expect(api.listGroundSyslogRecords).not.toHaveBeenCalled()
    expect(api.listGroundArchives).not.toHaveBeenCalled()
    expect(api.getGroundHealth.mock.calls.length).toBeGreaterThan(1)
    wrapper.unmount()
  })

  it('does not overlap a pending request of the same polling class', async () => {
    vi.useFakeTimers()
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })
    api.getGroundHealth.mockImplementation(() => new Promise(() => undefined))

    const wrapper = mountPage()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()

    expect(api.getGroundHealth).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('does not start a dependent read when the first response arrives after unmount', async () => {
    let finishStatus: ((value: ReturnType<typeof status>) => void) | undefined
    api.getGroundStatus.mockImplementationOnce(() => new Promise(resolve => { finishStatus = resolve }))
    const wrapper = mountPage()
    await flushPromises()
    const options = api.getGroundStatus.mock.calls[0]?.[0]
    expect(api.getGroundProfile).not.toHaveBeenCalled()

    wrapper.unmount()
    expect(options?.signal?.aborted).toBe(true)
    finishStatus?.(status())
    await flushPromises()
    expect(api.getGroundProfile).not.toHaveBeenCalled()
  })

  it('runs overview polling for 30 simulated minutes and stops after unmount', async () => {
    vi.useFakeTimers()
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })

    const wrapper = mountPage()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(30 * 60_000)
    await flushPromises()

    expect(api.getGroundStatus.mock.calls.length).toBeGreaterThanOrEqual(350)
    expect(api.getGroundStatus.mock.calls.length).toBeLessThanOrEqual(370)
    expect(api.getGroundHealth.mock.calls.length).toBeGreaterThanOrEqual(350)
    expect(api.getGroundHealth.mock.calls.length).toBeLessThanOrEqual(370)
    expect(api.getGroundHeartbeat).toHaveBeenCalledWith('', expect.objectContaining({
      signal: expect.any(AbortSignal),
    }), { data_mode: 'LIVE_COLLECTION' })
    expect(api.getGroundHeartbeat.mock.calls.every(([runId]) => runId === '')).toBe(true)

    wrapper.unmount()
    const statusCalls = api.getGroundStatus.mock.calls.length
    const healthCalls = api.getGroundHealth.mock.calls.length
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    expect(api.getGroundStatus).toHaveBeenCalledTimes(statusCalls)
    expect(api.getGroundHealth).toHaveBeenCalledTimes(healthCalls)
  })

  it('keeps Syslog auto-refresh bounded for 10 simulated minutes', async () => {
    vi.useFakeTimers()
    api.getGroundStatus.mockResolvedValue({
      ...status(),
      state: 'RUNNING',
      service_state: 'RUNNING',
      active_run_id: 'run-active',
      active_run_state: 'RUNNING',
    })
    api.listGroundRuns.mockResolvedValue({
      items: [{
        run_id: 'run-active',
        run_date: '2026-07-30',
        state: 'RUNNING',
        actual_started_at: '2026-07-30T07:00:00+08:00',
        actual_ended_at: '',
        archive_status: '',
        ping_sample_count: 0,
        syslog_record_count: 0,
        source_availability: 'ACTIVE_RAW',
      }],
      total: 1,
    })

    const wrapper = mountPage()
    await flushPromises()
    ;(wrapper.vm as unknown as { activeTab: string }).activeTab = 'syslog'
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10 * 60_000)
    await flushPromises()

    expect(api.listGroundSyslogRecords.mock.calls.length).toBeGreaterThanOrEqual(350)
    expect(api.listGroundSyslogRecords.mock.calls.length).toBeLessThanOrEqual(400)
    wrapper.unmount()
  })
  it('hides unavailable pages and falls back when the selected page becomes disabled', async () => {
    const wrapper = mountPage()
    await flushPromises()
    const vm = wrapper.vm as unknown as { activeTab: string }
    vm.activeTab = 'health'
    await flushPromises()
    const states = Object.fromEntries(Object.values(GROUND_TAB_FEATURES).map((id) => [id, { visible: true, enabled: true }]))
    states[GROUND_TAB_FEATURES.health!] = { visible: true, enabled: false }
    states[GROUND_TAB_FEATURES.syslog!] = { visible: false, enabled: false }
    setRendererFeaturesForTest(states)
    await flushPromises()
    expect(vm.activeTab).toBe('overview')
    expect(wrapper.text()).not.toContain('Syslog 日志')
    setRendererFeaturesForTest({})
    await flushPromises()
    expect(vm.activeTab).toBe('')
    wrapper.unmount()
  })

})
