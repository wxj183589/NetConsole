// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GroundUnattendedReplayView from './GroundUnattendedReplayView.vue'
import GroundV2PinnedHistory from './GroundV2PinnedHistory.vue'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const mocks = vi.hoisted(() => ({ request: vi.fn(), context: vi.fn(), enabled: vi.fn() }))
vi.mock('../../api/client', async (original) => ({
  ...await original<typeof import('../../api/client')>(), apiRequest: mocks.request,
}))
vi.mock('./useGroundUnattended', () => ({ provideGroundContext: mocks.context }))
vi.mock('../../features', () => ({ isFeatureVisible: mocks.enabled, isFeatureEnabled: mocks.enabled }))
// The existing layout and new panel are real; unrelated async legacy
// siblings are inert to avoid mounting their independent watchers.
vi.mock('./ArchivePage.vue', () => ({ default: { template: '<div />' } }))
vi.mock('./SyslogPage.vue', () => ({ default: { template: '<div />' } }))
vi.mock('../../components/ground-unattended/GroundHistoryPlayback.vue', () => ({ default: { template: '<div />' } }))

const capabilities = (site_id = 'site-a') => ({ site_id, modes: [], v2_syslog_history_available: true })
const evidence = {
  items: [{
    record_id: 'v2_syslog:source:session:generation:1', data_type: 'syslog_parsed', event_type: 'SYSLOG_MESSAGE',
    ts: '2026-02-11T05:42:31.000000042Z', run_id: 'isolated-run', summary: '已固定的消息',
    details: { source_mode: 'v2_pinned_syslog', capture_format: 'syslog_application_bytes', raw_sha256: 'a'.repeat(64) },
  }],
  total: 1, total_exact: true, has_more: false, next_cursor: '', sources: { syslog_parsed: 'AVAILABLE' },
}

function setup() {
  const profile = ref<{ site_id: string } | null>({ site_id: 'site-a' })
  const runs = ref([{ run_id: 'legacy-run', actual_started_at: 'start', actual_ended_at: 'end', state: 'COMPLETED' }])
  const historySyslogRunId = ref('legacy-run')
  mocks.context.mockReturnValue({
    t: (_key: string, fallback: string) => fallback,
    activeTab: ref('playback'), pageVisible: ref(true), pageActivated: ref(true), profile, runs,
    generalLoadIssues: ref([]), historySyslogRunId, loading: ref(false), archiveDialog: ref(false),
  })
  const defaultSlot = { template: '<div><slot /></div>' }
  const wrapper = shallowMount(GroundUnattendedReplayView, { global: { stubs: {
    GroundV2PinnedHistory: false, ElTabs: defaultSlot, ElTabPane: defaultSlot, ElDialog: true,
  } } })
  return { wrapper, profile, runs, historySyslogRunId }
}

function historyRequests() {
  return mocks.request.mock.calls.filter(([url]) => String(url).includes('/history?'))
}

describe('existing Ground archive replay route: optional V2 Syslog proof', () => {
  beforeEach(() => { mocks.enabled.mockReturnValue(true) })
  afterEach(() => { vi.resetAllMocks() })

  it.each([
    { site_id: 'site-a', modes: [] },
    { ...capabilities(), v2_syslog_history_available: false },
    capabilities('different-site'),
  ])('never selects an unadvertised or wrong-site capability', async (reply) => {
    mocks.request.mockResolvedValue(reply)
    const { wrapper } = setup()
    await flushPromises()
    expect(wrapper.findComponent(GroundV2PinnedHistory).exists()).toBe(true)
    expect(wrapper.find('[data-test="select-v2-syslog"]').exists()).toBe(false)
    expect(historyRequests()).toHaveLength(0)
    wrapper.unmount()
  })

  it('requires explicit selection and sends only the exact scoped projection, not legacy filters', async () => {
    mocks.request.mockResolvedValueOnce(capabilities()).mockResolvedValueOnce(evidence)
    const { wrapper, runs, historySyslogRunId } = setup()
    await flushPromises()
    expect(historyRequests()).toHaveLength(0)
    expect(wrapper.text()).toContain('仅读取本局点已登记的一条应用载荷')
    await wrapper.get('[data-test="select-v2-syslog"]').trigger('click')
    await flushPromises()
    const [[path, options]] = historyRequests()
    expect(historyRequests()).toHaveLength(1)
    const query = new URL(String(path), 'http://localhost')
    expect(query.pathname).toBe('/api/rail-transit/ground-unattended/history')
    expect(Object.fromEntries(query.searchParams)).toEqual({
      projection: 'v2_syslog', data_type: 'syslog_parsed', expected_site_id: 'site-a', page: '1', page_size: '1',
    })
    expect(options?.signal).toBeInstanceOf(AbortSignal)
    expect(wrapper.get('[data-test="pinned-v2-syslog-event"]').text()).toContain('已固定的消息')
    expect(wrapper.text()).toContain('2026-02-11T05:42:31.000000042Z')
    expect(wrapper.text()).toContain('a'.repeat(64))
    expect(historySyslogRunId.value).toBe('legacy-run')
    expect(runs.value.map(row => row.run_id)).toEqual(['legacy-run'])
    wrapper.unmount()
  })

  it('lists both selectors, cancels the other projection, and never renders mixed history', async () => {
    const pingRow = {
      ...evidence.items[0], record_id: 'ping-observation', data_type: 'quick_ping', event_type: 'QUICK_PING_SAMPLE',
      mr_id: 'MR-X', mr_role: 'PRIMARY', status: 'REPLY', details: {
        source_mode: 'v2_pinned_quick_ping', capture_format: 'process_output_bytes', target: '192.0.2.4',
        site_alias: 'site-a', device_state: 'UNKNOWN', device_time: null, address_role: 'PRIMARY',
        ok: true, rtt_ms: 0,
      },
    }
    let deliverOld!: (value: typeof evidence) => void
    mocks.request.mockResolvedValueOnce({ ...capabilities(), v2_quick_ping_history_available: true })
      .mockImplementationOnce(() => new Promise(resolve => { deliverOld = resolve }))
      .mockResolvedValueOnce({ ...evidence, items: [pingRow], sources: { quick_ping: 'AVAILABLE' } })
      .mockResolvedValueOnce(evidence)
    const { wrapper } = setup()
    await flushPromises()
    expect(historyRequests()).toHaveLength(0)
    await wrapper.get('[data-test="select-v2-syslog"]').trigger('click')
    await wrapper.get('[data-test="select-v2-ping"]').trigger('click')
    await flushPromises()
    const [first, second] = historyRequests()
    expect(first[1].signal.aborted).toBe(true)
    expect(String(first[0])).toContain('projection=v2_syslog')
    expect(String(second[0])).toContain('projection=v2_quick_ping')
    deliverOld(evidence)
    await flushPromises()
    expect(wrapper.get('[data-test="pinned-v2-ping-sample"]').text()).toContain('0 ms')
    expect(wrapper.find('[data-test="pinned-v2-syslog-event"]').exists()).toBe(false)
    await wrapper.get('[data-test="select-v2-syslog"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="pinned-v2-syslog-event"]').text()).toContain('已固定的消息')
    expect(wrapper.find('[data-test="pinned-v2-ping-sample"]').exists()).toBe(false)
    expect(historyRequests()).toHaveLength(3)
    wrapper.unmount()
  })

  it.each([false, true])('reads an explicitly registered Heartbeat batch (wrong final scope: %s)', async (wrong) => {
    const base = {
      ...evidence.items[0], data_type: 'heartbeat', run_id: 'heartbeat-shard-session',
      details: {
        source_mode: 'v2_pinned_heartbeat', capture_format: 'process_output_bytes', site_alias: 'site-a',
        site_uuid: 'isolated-uuid', session_id: 'heartbeat-shard-session', generation_id: 'native-generation',
        source_id: 'timed-native-shard', sequence: 1, computed_status: false,
        device_state: 'UNKNOWN', device_time: null, gap_state: 'UNASSESSED',
      },
    }
    const rows = [
      { ...base, record_id: 'hb1', status: 'REPLY', event_type: 'HEARTBEAT_PROBE', mr_id: 'MR-X', mr_role: 'PRIMARY',
        details: { ...base.details, address_role: 'PRIMARY', target: '192.0.2.4', rtt_ms: 0 } },
      { ...base, record_id: 'hb2', status: 'TIMEOUT', event_type: 'HEARTBEAT_PROBE', mr_id: 'MR-X', mr_role: 'BACKUP',
        details: { ...base.details, sequence: 2, address_role: 'BACKUP', target: '192.0.2.5', rtt_ms: null } },
      { ...base, record_id: 'hb3', status: 'RAW_ONLY', event_type: 'HEARTBEAT_RAW_ONLY', mr_id: '', mr_role: '',
        details: { ...base.details, sequence: 3, site_alias: wrong ? 'other-site' : 'site-a' } },
    ]
    mocks.request.mockResolvedValueOnce({ site_id: 'site-a', modes: [], v2_heartbeat_history_available: true })
      .mockResolvedValueOnce({ ...evidence, items: rows, total: 3, sources: { heartbeat: 'AVAILABLE' } })
    const { wrapper } = setup()
    await flushPromises()
    expect(historyRequests()).toHaveLength(0)
    expect(wrapper.find('[data-test="select-v2-ping"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="select-v2-syslog"]').exists()).toBe(false)
    await wrapper.get('[data-test="select-v2-heartbeat"]').trigger('click')
    await flushPromises()
    const [[url, request]] = historyRequests()
    expect(Object.fromEntries(new URL(String(url), 'http://localhost').searchParams)).toEqual({
      projection: 'v2_heartbeat', data_type: 'heartbeat', expected_site_id: 'site-a', page: '1', page_size: '32', sort_order: 'asc',
    })
    expect(request.cache).toBe('no-store')
    const shown = wrapper.findAll('[data-test="pinned-v2-heartbeat"]')
    if (wrong) {
      expect(shown).toHaveLength(0)
      expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    } else {
      expect(shown).toHaveLength(3)
      expect(shown[0].text()).toContain('PRIMARY')
      expect(shown[0].text()).toContain('0 ms')
      expect(shown[1].text()).toContain('BACKUP')
      expect(shown[1].text()).toContain('超时（RTT 未知）')
      expect(shown[2].text()).toContain('仅原始输出，未生成探测事实')
      expect(shown[2].text()).not.toContain('超时')
    }
    wrapper.unmount()
  })

  it.each([['PRIMARY', true, 0], ['BACKUP', false, null]] as const)(
    'shows %s sample without converting timeout into device state', async (role, ok, rtt) => {
      const row = {
        ...evidence.items[0], record_id: 'single-observation', data_type: 'quick_ping', event_type: 'QUICK_PING_SAMPLE',
        mr_role: role, mr_id: 'MR-X', status: ok ? 'REPLY' : 'TIMEOUT', details: {
          source_mode: 'v2_pinned_quick_ping', capture_format: 'process_output_bytes', target: '192.0.2.4',
          site_alias: 'site-a', device_state: 'UNKNOWN', device_time: null, address_role: role, ok, rtt_ms: rtt,
        },
      }
      mocks.request.mockResolvedValueOnce({ site_id: 'site-a', modes: [], v2_quick_ping_history_available: true })
        .mockResolvedValueOnce({ ...evidence, items: [row], sources: { quick_ping: 'AVAILABLE' } })
      const { wrapper } = setup()
      await flushPromises()
      expect(historyRequests()).toHaveLength(0)
      await wrapper.get('[data-test="select-v2-ping"]').trigger('click')
      await flushPromises()
      const [[url, opts]] = historyRequests()
      expect(Object.fromEntries(new URL(String(url), 'http://localhost').searchParams)).toEqual({
        projection: 'v2_quick_ping', data_type: 'quick_ping', expected_site_id: 'site-a', page: '1', page_size: '1',
      })
      expect(opts.cache).toBe('no-store')
      const sample = wrapper.get('[data-test="pinned-v2-ping-sample"]').text()
      expect(sample).toContain(role)
      expect(sample).toContain(ok ? '0 ms' : '超时（RTT 未知）')
      expect(sample).toContain('设备状态未知')
      expect(sample).not.toContain('离线')
      wrapper.unmount()
    },
  )

  it('rejects a pinned Quick Ping sample with a non-finite RTT', async () => {
    const row = {
      ...evidence.items[0], record_id: 'invalid-rtt', data_type: 'quick_ping', event_type: 'QUICK_PING_SAMPLE',
      mr_role: 'PRIMARY', mr_id: 'MR-X', status: 'REPLY', details: {
        source_mode: 'v2_pinned_quick_ping', capture_format: 'process_output_bytes', target: '192.0.2.4',
        site_alias: 'site-a', device_state: 'UNKNOWN', device_time: null, address_role: 'PRIMARY',
        ok: true, rtt_ms: Number.POSITIVE_INFINITY,
      },
    }
    mocks.request.mockResolvedValueOnce({ site_id: 'site-a', modes: [], v2_quick_ping_history_available: true })
      .mockResolvedValueOnce({ ...evidence, items: [row], sources: { quick_ping: 'AVAILABLE' } })
    const { wrapper } = setup()
    await flushPromises()
    await wrapper.get('[data-test="select-v2-ping"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="pinned-v2-ping-sample"]').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    wrapper.unmount()
  })

  it.each([false, true])('displays only an intact scoped batch (mixed role: %s)', async (mixed) => {
    const first = {
      ...evidence.items[0], record_id: 'obs-1', data_type: 'quick_ping', event_type: 'QUICK_PING_SAMPLE',
      mr_role: 'PRIMARY', mr_id: 'MR-X', status: 'REPLY', details: {
        source_mode: 'v2_pinned_quick_ping', capture_format: 'process_output_bytes', target: '192.0.2.4',
        site_alias: 'site-a', device_state: 'UNKNOWN', device_time: null, address_role: 'PRIMARY',
        ok: true, rtt_ms: 0, site_uuid: 'site-uuid', source_id: 'source-test', session_id: 'session-test',
        generation_id: 'generation-test', sequence: 1,
      },
    }
    const second = {
      ...first, record_id: 'obs-2', status: 'TIMEOUT', mr_role: mixed ? 'BACKUP' : 'PRIMARY',
      details: { ...first.details, address_role: mixed ? 'BACKUP' : 'PRIMARY', ok: false, rtt_ms: null, sequence: 2 },
    }
    mocks.request.mockResolvedValueOnce({
      site_id: 'site-a', modes: [], v2_quick_ping_history_available: true, v2_quick_ping_history_batch: true,
    }).mockResolvedValueOnce({ ...evidence, items: [first, second], total: 2, sources: { quick_ping: 'AVAILABLE' } })
    const { wrapper } = setup()
    await flushPromises()
    await wrapper.get('[data-test="select-v2-ping"]').trigger('click')
    await flushPromises()
    const [[url]] = historyRequests()
    const query = new URL(String(url), 'http://localhost').searchParams
    expect(query.get('page_size')).toBe('32')
    expect(query.get('sort_order')).toBe('asc')
    const displayed = wrapper.findAll('[data-test="pinned-v2-ping-sample"]')
    if (mixed) {
      expect(displayed).toHaveLength(0)
      expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    } else {
      expect(displayed).toHaveLength(2)
      expect(displayed[0].text()).toContain('0 ms')
      expect(displayed[1].text()).toContain('超时（RTT 未知）')
    }
    wrapper.unmount()
  })

  it('does not show a Ping sample for a different authority site or fall back to legacy history', async () => {
    const row = {
      ...evidence.items[0], data_type: 'quick_ping', event_type: 'QUICK_PING_SAMPLE', mr_role: 'PRIMARY',
      status: 'REPLY', details: {
        source_mode: 'v2_pinned_quick_ping', capture_format: 'process_output_bytes', target: '192.0.2.4',
        site_alias: 'other', device_state: 'UNKNOWN', device_time: null, address_role: 'PRIMARY', ok: true, rtt_ms: 2,
      },
    }
    mocks.request.mockResolvedValueOnce({ site_id: 'site-a', modes: [], v2_quick_ping_history_available: true })
      .mockResolvedValueOnce({ ...evidence, items: [row], sources: { quick_ping: 'AVAILABLE' } })
    const { wrapper } = setup()
    await flushPromises()
    await wrapper.get('[data-test="select-v2-ping"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    expect(wrapper.find('[data-test="pinned-v2-ping-sample"]').exists()).toBe(false)
    expect(historyRequests()).toHaveLength(1)
    wrapper.unmount()
  })

  it('does not substitute a legacy-looking row and does not retry a failed scoped request', async () => {
    const oldShape = { ...evidence, items: [{ ...evidence.items[0], details: {}, summary: '旧消息' }] }
    mocks.request.mockResolvedValueOnce(capabilities()).mockResolvedValueOnce(oldShape)
    const { wrapper } = setup()
    await flushPromises()
    await wrapper.get('[data-test="select-v2-syslog"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    expect(wrapper.text()).not.toContain('旧消息')
    expect(historyRequests()).toHaveLength(1)
    wrapper.unmount()
  })

  it('shows scoped unavailability without issuing a fallback request', async () => {
    mocks.request.mockResolvedValueOnce(capabilities()).mockRejectedValueOnce(new Error('unavailable'))
    const { wrapper } = setup()
    await flushPromises()
    await wrapper.get('[data-test="select-v2-syslog"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    expect(wrapper.find('[data-test="pinned-v2-syslog-event"]').exists()).toBe(false)
    expect(historyRequests()).toHaveLength(1)
    wrapper.unmount()
  })

  it.each(['syslog', 'ping', 'heartbeat'] as const)('retries a failed %s projection only after explicit user action', async (kind) => {
    const enabled = {
      ...capabilities(),
      v2_syslog_history_available: kind === 'syslog',
      v2_quick_ping_history_available: kind === 'ping',
      v2_heartbeat_history_available: kind === 'heartbeat',
    }
    const ping = {
      ...evidence.items[0], record_id: 'retry-ping', data_type: 'quick_ping', event_type: 'QUICK_PING_SAMPLE',
      mr_id: 'MR-X', mr_role: 'PRIMARY', status: 'REPLY', details: {
        source_mode: 'v2_pinned_quick_ping', capture_format: 'process_output_bytes', target: '192.0.2.4',
        site_alias: 'site-a', device_state: 'UNKNOWN', device_time: null, address_role: 'PRIMARY', ok: true, rtt_ms: 1,
      },
    }
    const heartbeat = {
      ...evidence.items[0], record_id: 'retry-heartbeat', data_type: 'heartbeat', event_type: 'HEARTBEAT_RAW_ONLY', status: 'RAW_ONLY',
      mr_id: '', mr_role: '', details: {
        source_mode: 'v2_pinned_heartbeat', capture_format: 'process_output_bytes', site_alias: 'site-a',
        device_state: 'UNKNOWN', device_time: null, computed_status: false, gap_state: 'UNASSESSED',
        site_uuid: 'isolated-uuid', source_id: 'heartbeat-source', session_id: 'heartbeat-session',
        generation_id: 'heartbeat-generation', sequence: 1,
      },
    }
    const available = kind === 'syslog' ? evidence : kind === 'ping'
      ? { ...evidence, items: [ping], sources: { quick_ping: 'AVAILABLE' } }
      : { ...evidence, items: [heartbeat], sources: { heartbeat: 'AVAILABLE' } }
    const expectedTestId = kind === 'syslog' ? 'select-v2-syslog' : kind === 'ping' ? 'select-v2-ping' : 'select-v2-heartbeat'
    const expectedSample = kind === 'syslog' ? 'pinned-v2-syslog-event' : kind === 'ping' ? 'pinned-v2-ping-sample' : 'pinned-v2-heartbeat'
    mocks.request.mockResolvedValueOnce(enabled).mockRejectedValueOnce(new Error('temporarily unavailable'))
      .mockResolvedValueOnce(available)
    const { wrapper } = setup()
    await flushPromises()
    await wrapper.get(`[data-test="${expectedTestId}"]`).trigger('click')
    await flushPromises()
    expect(historyRequests()).toHaveLength(1)
    expect(wrapper.get('[role="alert"]').text()).toContain('未改用旧历史')
    expect(wrapper.find(`[data-test="${expectedSample}"]`).exists()).toBe(false)

    await wrapper.get('[data-test="retry-v2-history"]').trigger('click')
    await flushPromises()
    expect(historyRequests()).toHaveLength(2)
    expect(historyRequests()[1]?.[0]).toBe(historyRequests()[0]?.[0])
    expect(historyRequests()[1]?.[1]?.signal).not.toBe(historyRequests()[0]?.[1]?.signal)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find(`[data-test="${expectedSample}"]`).exists()).toBe(true)
    wrapper.unmount()
  })

  it('aborts, clears and ignores late history on site switch before the profile has reloaded', async () => {
    let resolve!: (reply: typeof evidence) => void
    const delayed = new Promise<typeof evidence>(done => { resolve = done })
    mocks.request.mockResolvedValueOnce(capabilities()).mockReturnValueOnce(delayed)
    const { wrapper, profile } = setup()
    await flushPromises()
    await wrapper.get('[data-test="select-v2-syslog"]').trigger('click')
    const [[, options]] = historyRequests()
    window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
    await flushPromises()
    expect(options?.signal?.aborted).toBe(true)
    expect(wrapper.find('[data-test="select-v2-syslog"]').exists()).toBe(false)

    mocks.request.mockResolvedValueOnce(capabilities('site-b'))
    profile.value = { site_id: 'site-b' }
    resolve(evidence)
    await flushPromises()
    expect(wrapper.find('[data-test="select-v2-syslog"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('已固定的消息')
    expect(historyRequests()).toHaveLength(1)
    wrapper.unmount()
  })
})
