// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiRequestError } from '../../api/client'

const mocks = vi.hoisted(() => ({
  getIntegerSyslogConfig: vi.fn(),
  getIntegerSyslogHistory: vi.fn(),
  getIntegerSyslogHistoryScope: vi.fn(),
  getIntegerSyslogReadback: vi.fn(),
  getIntegerSyslogStatus: vi.fn(),
  reopenIntegerSyslog: vi.fn(),
  stopIntegerSyslog: vi.fn(),
}))

vi.mock('../../api/v2IntegerSyslog', () => ({
  getIntegerSyslogConfig: mocks.getIntegerSyslogConfig,
  getIntegerSyslogHistory: mocks.getIntegerSyslogHistory,
  getIntegerSyslogHistoryScope: mocks.getIntegerSyslogHistoryScope,
  getIntegerSyslogReadback: mocks.getIntegerSyslogReadback,
  getIntegerSyslogStatus: mocks.getIntegerSyslogStatus,
  reopenIntegerSyslog: mocks.reopenIntegerSyslog,
  stopIntegerSyslog: mocks.stopIntegerSyslog,
}))

import V2IntegerSyslogView from './V2IntegerSyslogView.vue'

const siteId = '41'
const launchId = 'a'.repeat(32)
const running = {
  model: 'netconsole-v2-integer' as const, schema_version: 1 as const, site_id: siteId, launch_id: launchId,
  saved_listener: { address: '0.0.0.0', port: 514, tcp_enabled: true, udp_enabled: true, revision: 'c'.repeat(64) },
  state: 'RUNNING', address: { host: '0.0.0.0', port: 514 },
  tcp_address: { host: '0.0.0.0', port: 514 }, udp_address: null, loss: { capacity_rejections: 0 },
}

afterEach(() => {
  mocks.getIntegerSyslogConfig.mockReset()
  mocks.getIntegerSyslogHistory.mockReset()
  mocks.getIntegerSyslogHistoryScope.mockReset()
  mocks.getIntegerSyslogReadback.mockReset()
  mocks.getIntegerSyslogStatus.mockReset()
  mocks.reopenIntegerSyslog.mockReset()
  mocks.stopIntegerSyslog.mockReset()
})

describe('standalone V2 integer Syslog view', () => {
  beforeEach(() => {
    mocks.getIntegerSyslogConfig.mockResolvedValue(running)
  })

  it('shows actual TCP/UDP status and uses reopen as the only start control', async () => {
    mocks.getIntegerSyslogStatus.mockResolvedValue(running)
    mocks.getIntegerSyslogReadback.mockResolvedValue({ ...running, readback: [], count: 0 })
    const wrapper = mount(V2IntegerSyslogView, { props: { expectedSiteId: siteId, expectedLaunchId: launchId } })
    await flushPromises()

    expect(wrapper.get('[data-testid="integer-syslog-protocols"]').text()).toContain('TCP')
    expect(wrapper.get('[data-testid="integer-syslog-protocols"]').text()).toContain('正在监听')
    expect(wrapper.get('[data-testid="integer-syslog-protocols"]').text()).toContain('UDP')
    expect(wrapper.get('[data-testid="integer-syslog-protocols"]').text()).toContain('未监听')
    expect(wrapper.get('[data-testid="integer-syslog-protocol-summary"]').text()).toContain('部分协议监听：TCP')
    expect(wrapper.get('[data-testid="integer-syslog-saved-listener"]').text()).toContain('0.0.0.0:514')
    expect(wrapper.get('[data-testid="integer-syslog-saved-listener"]').text()).toContain('TCP 已启用 · UDP 已启用')
    expect(wrapper.get('[data-testid="integer-syslog-saved-listener"]').text()).not.toContain('c'.repeat(64))
    expect(wrapper.text()).not.toContain(launchId)
    expect(wrapper.get('[data-testid="integer-syslog-reopen"]').text()).toContain('启动 / 重开')
    expect(wrapper.findAll('[data-testid="integer-syslog-stop"]')).toHaveLength(1)

    mocks.reopenIntegerSyslog.mockResolvedValue({ ...running, state: 'RUNNING', reopened: true })
    await wrapper.get('[data-testid="integer-syslog-reopen"]').trigger('click')
    await flushPromises()
    expect(mocks.reopenIntegerSyslog).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
    expect(mocks.getIntegerSyslogReadback).toHaveBeenCalledTimes(2)

    mocks.stopIntegerSyslog.mockResolvedValue({ ...running, state: 'STOPPED', address: null, tcp_address: null, udp_address: null })
    await wrapper.get('[data-testid="integer-syslog-stop"]').trigger('click')
    await flushPromises()
    expect(mocks.stopIntegerSyslog).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
    wrapper.unmount()
  })

  it('does not read or show data when Syslog operator authorization is unavailable', async () => {
    mocks.getIntegerSyslogStatus.mockRejectedValue(new ApiRequestError('operator Syslog approval required', 403))
    const wrapper = mount(V2IntegerSyslogView, { props: { expectedSiteId: siteId, expectedLaunchId: launchId } })
    await flushPromises()

    expect(mocks.getIntegerSyslogConfig).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
    expect(wrapper.get('[data-testid="integer-syslog-saved-listener"]').text()).toContain('0.0.0.0:514')
    expect(wrapper.text()).toContain('当前工作区暂未授权 Syslog 操作')
    expect(wrapper.text()).toContain('当前没有可读取的历史记录')
    expect(mocks.getIntegerSyslogReadback).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="integer-syslog-readback"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="integer-syslog-reopen"]')).toHaveLength(0)
    wrapper.unmount()
  })

  it('keeps readback empty and explicit when readback approval is unavailable', async () => {
    mocks.getIntegerSyslogStatus.mockResolvedValue(running)
    mocks.getIntegerSyslogReadback.mockRejectedValue(new ApiRequestError('operator Syslog approval required', 403))
    const wrapper = mount(V2IntegerSyslogView, { props: { expectedSiteId: siteId, expectedLaunchId: launchId } })
    await flushPromises()

    expect(wrapper.get('[data-testid="integer-syslog-readback-error"]').text()).toContain('未显示日志数据')
    expect(wrapper.find('[data-testid="integer-syslog-readback"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('reads only the Host-provided bounded History scope and keeps it separate from readback', async () => {
    mocks.getIntegerSyslogStatus.mockResolvedValue(running)
    mocks.getIntegerSyslogReadback.mockResolvedValue({ ...running, readback: [], count: 0 })
    mocks.getIntegerSyslogHistory.mockResolvedValue({
      ...running, capture_launch_id: 'b'.repeat(32), run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4',
      items: [{ sequence: '5', transport: 'UDP', source_ip: '192.0.2.1', source_port: 514, received_ns: '6', device_id: null, address_id: null, mapping_state: 'UNMAPPED', parse_state: 'OK', format: 'RFC3164', priority: 13, message: 'bounded', reported_time_text: 'Dec 22 12:00:00', device_time_with_offset: null, radio_event: { state: 'PARSED', family: 'WMESH', event_type: 'MESH_ACTIVELINK_SWITCH', peer_mac: '02:00:00:00:00:01', previous_peer_mac: null, reported_rssi: 0, previous_reported_rssi: null, interface_name: null, physical_state: null, reason_code: null, switch_reason_code: 0, old_active_link_missing: true } }],
      has_more: false, next_cursor: null,
    })
    const wrapper = mount(V2IntegerSyslogView, {
      props: {
        expectedSiteId: siteId, expectedLaunchId: launchId,
        approvedHistoryScope: { captureLaunchId: 'b'.repeat(32), runId: '1', sessionId: '2', rawStreamId: '3', segmentId: '4' },
      },
    })
    await flushPromises()
    await wrapper.get('section.history button').trigger('click')
    await flushPromises()

    expect(mocks.getIntegerSyslogHistory).toHaveBeenCalledWith(siteId, launchId, expect.objectContaining({ captureLaunchId: 'b'.repeat(32) }), {
      limit: 32, signal: expect.any(AbortSignal),
    })
    expect(wrapper.get('[data-testid="integer-syslog-history"]').text()).toContain('bounded')
    expect(wrapper.get('[data-testid="syslog-radio-event"]').text()).toContain('原链路')
    expect(wrapper.get('[data-testid="integer-syslog-history"]').text()).toContain('Dec 22 12:00:00')
    expect(wrapper.get('[data-testid="integer-syslog-readback"]').text()).toContain('最近读取 0 条日志')
    wrapper.unmount()
  })

  it('discovers History scope after the status read and keeps collection approval separate', async () => {
    mocks.getIntegerSyslogStatus.mockRejectedValue(new ApiRequestError('operator Syslog approval required', 403))
    mocks.getIntegerSyslogHistoryScope.mockResolvedValue({
      site_id: siteId, launch_id: launchId, capture_launch_id: 'b'.repeat(32),
      run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4',
    })
    mocks.getIntegerSyslogHistory.mockResolvedValue({
      ...running, capture_launch_id: 'b'.repeat(32), run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4',
      items: [], has_more: false, next_cursor: null,
    })
    const wrapper = mount(V2IntegerSyslogView, { props: { expectedSiteId: siteId, expectedLaunchId: launchId } })
    await flushPromises()

    expect(mocks.getIntegerSyslogHistoryScope).toHaveBeenCalledWith(siteId, launchId, expect.any(AbortSignal))
    await wrapper.get('section.history button').trigger('click')
    await flushPromises()
    expect(mocks.getIntegerSyslogHistory).toHaveBeenCalledWith(siteId, launchId, expect.objectContaining({
      captureLaunchId: 'b'.repeat(32), runId: '1', sessionId: '2', rawStreamId: '3', segmentId: '4',
    }), { limit: 32, signal: expect.any(AbortSignal) })
    wrapper.unmount()
  })

  it('fails closed when a continued History page has an invalid sequence cursor', async () => {
    mocks.getIntegerSyslogStatus.mockRejectedValue(new ApiRequestError('operator Syslog approval required', 403))
    const malformedPage = {
      ...running, capture_launch_id: 'b'.repeat(32), run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4',
      items: Array.from({ length: 32 }, (_, index) => ({ sequence: String(index + 1) })),
      has_more: true, next_cursor: '31',
    }
    mocks.getIntegerSyslogHistory.mockResolvedValue(malformedPage as never)
    const wrapper = mount(V2IntegerSyslogView, {
      props: { expectedSiteId: siteId, expectedLaunchId: launchId,
        approvedHistoryScope: { captureLaunchId: 'b'.repeat(32), runId: '1', sessionId: '2', rawStreamId: '3', segmentId: '4' } },
    })
    await flushPromises()
    await wrapper.get('section.history button').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="integer-syslog-history"]').exists()).toBe(false)
    expect(wrapper.get('section.history [role="alert"]').text()).toContain('当前不可用')
    wrapper.unmount()
  })

  it('cancels a stale scope discovery when the site or launch changes', async () => {
    mocks.getIntegerSyslogStatus.mockResolvedValue(running)
    mocks.getIntegerSyslogReadback.mockResolvedValue({ ...running, readback: [], count: 0 })
    let resolveScope!: (value: unknown) => void
    const pendingScope = new Promise((resolve) => { resolveScope = resolve })
    mocks.getIntegerSyslogHistoryScope.mockReturnValue(pendingScope)
    const wrapper = mount(V2IntegerSyslogView, { props: { expectedSiteId: siteId, expectedLaunchId: launchId } })
    await flushPromises()
    const signal = mocks.getIntegerSyslogHistoryScope.mock.calls[0][2] as AbortSignal
    await wrapper.setProps({ expectedSiteId: '42', expectedLaunchId: 'b'.repeat(32) })
    expect(signal.aborted).toBe(true)
    resolveScope({ site_id: siteId, launch_id: launchId, capture_launch_id: 'b'.repeat(32), run_id: '1', session_id: '2', raw_stream_id: '3', segment_id: '4' })
    await flushPromises()
    expect(wrapper.find('section.history button').exists()).toBe(false)
    wrapper.unmount()
  })
})
