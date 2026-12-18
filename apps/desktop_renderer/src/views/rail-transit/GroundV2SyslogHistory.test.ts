// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GroundUnattendedReplayView from './GroundUnattendedReplayView.vue'
import GroundV2SyslogHistory from './GroundV2SyslogHistory.vue'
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
    GroundV2SyslogHistory: false, ElTabs: defaultSlot, ElTabPane: defaultSlot, ElDialog: true,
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
    expect(wrapper.findComponent(GroundV2SyslogHistory).exists()).toBe(true)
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
