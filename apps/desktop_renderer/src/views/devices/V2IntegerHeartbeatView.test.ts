// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

import { ApiRequestError } from '../../api/client'
import type { IntegerHeartbeatFact, IntegerHeartbeatStatus } from '../../api/v2IntegerHeartbeat'
const mocks = vi.hoisted(() => ({
  getIntegerHeartbeatStatus: vi.fn(), getIntegerHeartbeatReadback: vi.fn(), getIntegerHeartbeatHistory: vi.fn(),
  startIntegerHeartbeat: vi.fn(), stopIntegerHeartbeat: vi.fn(),
}))
vi.mock('../../api/v2IntegerHeartbeat', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/v2IntegerHeartbeat')>(),
  ...mocks,
}))
import View from './V2IntegerHeartbeatView.vue'

const props = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const binding = {
  model: 'netconsole-v2-integer', schema_version: 1, site_id: props.siteId,
  launch_id: props.launchId, run_id: '9223372036854775807',
} as const
const ready: IntegerHeartbeatStatus = { ...binding, state: 'READY', drained: true, drain_unconfirmed: false }
const running: IntegerHeartbeatStatus = { ...ready, state: 'RUNNING', drained: false }
const stopped: IntegerHeartbeatStatus = { ...ready, state: 'STOPPED' }
const reply: IntegerHeartbeatFact = {
  run_id: binding.run_id, sequence: 1, site_id: props.siteId, source_id: 2, generation_id: 3,
  device_id: '9007199254740995', address_id: 4, role: 'PRIMARY', received_at: '2026-12-22T00:00:00.123+08:00',
  probe_sequence: 0, outcome: 'REPLY', rtt_ms: 10, timeout_ms: 100,
}
const loss: IntegerHeartbeatFact = { ...reply, sequence: 2, probe_sequence: 1, outcome: 'NO_REPLY', rtt_ms: null }

afterEach(() => Object.values(mocks).forEach(mock => mock.mockReset()))

it('only starts explicitly, presents durable Facts, and keeps cleanup available after unconfirmed drain or revocation', async () => {
  mocks.getIntegerHeartbeatStatus.mockResolvedValueOnce(ready)
    .mockRejectedValueOnce(new ApiRequestError('approval revoked', 403))
  mocks.startIntegerHeartbeat.mockResolvedValue(running)
  mocks.getIntegerHeartbeatReadback.mockResolvedValue({ ...binding, readback: [reply, loss], count: 2 })
  mocks.stopIntegerHeartbeat.mockRejectedValueOnce(new ApiRequestError('drain blocked', 503)).mockResolvedValueOnce(stopped)
  const wrapper = mount(View, { props })
  await flushPromises()
  expect(mocks.getIntegerHeartbeatStatus).toHaveBeenCalledWith(props, expect.any(AbortSignal))
  expect(mocks.startIntegerHeartbeat).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="heartbeat-start"]').element).toHaveProperty('disabled', false)
  await wrapper.get('[data-testid="heartbeat-start"]').trigger('click')
  await flushPromises()
  expect(mocks.startIntegerHeartbeat).toHaveBeenCalledExactlyOnceWith(props, expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('运行中')
  expect(wrapper.get('[data-testid="heartbeat-start"]').element).toHaveProperty('disabled', true)
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', false)

  await wrapper.get('[data-testid="heartbeat-readback"]').trigger('click')
  await flushPromises()
  expect(mocks.getIntegerHeartbeatReadback).toHaveBeenCalledWith(props, expect.any(AbortSignal))
  expect(wrapper.get('[data-testid="heartbeat-facts"]').text()).toContain('9007199254740995')
  expect(wrapper.get('[data-testid="heartbeat-facts"]').text()).toContain('NO_REPLY')
  expect(wrapper.get('[data-testid="heartbeat-fact-summary"]').text()).toContain('未回包：1')

  await wrapper.get('[data-testid="heartbeat-stop"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('未确认排空')
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('待重新确认')
  expect(wrapper.find('[data-testid="heartbeat-facts"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', false)

  await wrapper.get('[data-testid="heartbeat-status"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('已撤销')
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', false)
  await wrapper.get('[data-testid="heartbeat-stop"]').trigger('click')
  await flushPromises()
  expect(mocks.stopIntegerHeartbeat).toHaveBeenCalledTimes(2)
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('已停止')
  expect(wrapper.get('[data-testid="heartbeat-drain"]').text()).toContain('已确认')
  expect(wrapper.get('[data-testid="heartbeat-start"]').element).toHaveProperty('disabled', true)
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', true)
  wrapper.unmount()
})

it('does not offer start or readback when Host has not provided approval', async () => {
  mocks.getIntegerHeartbeatStatus.mockRejectedValue(new ApiRequestError('approval required', 403))
  const wrapper = mount(View, { props })
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Host 未批准')
  expect(wrapper.get('[data-testid="heartbeat-start"]').element).toHaveProperty('disabled', true)
  expect(wrapper.get('[data-testid="heartbeat-readback"]').element).toHaveProperty('disabled', true)
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', true)
  expect(mocks.startIntegerHeartbeat).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('shows Host unconfirmed drain flags explicitly and keeps start locked', async () => {
  mocks.getIntegerHeartbeatStatus.mockResolvedValue({
    ...running, state: 'DRAIN_UNCONFIRMED', drain_unconfirmed: true,
  })
  const wrapper = mount(View, { props })
  await flushPromises()
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('排空未确认')
  expect(wrapper.get('[data-testid="heartbeat-drain"]').text()).toContain('未排空')
  expect(wrapper.get('[data-testid="heartbeat-drain"]').text()).toContain('未确认：是')
  expect(wrapper.get('[data-testid="heartbeat-start"]').element).toHaveProperty('disabled', true)
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', false)
  wrapper.unmount()
})

it('keeps a pending status read from hiding the explicit stop control', async () => {
  let resolve!: (value: IntegerHeartbeatStatus) => void
  mocks.getIntegerHeartbeatStatus.mockResolvedValueOnce(running)
    .mockReturnValueOnce(new Promise(done => { resolve = done }))
  mocks.stopIntegerHeartbeat.mockResolvedValue(stopped)
  const wrapper = mount(View, { props })
  await flushPromises()
  await wrapper.get('[data-testid="heartbeat-status"]').trigger('click')
  const signal = mocks.getIntegerHeartbeatStatus.mock.calls[1]![1] as AbortSignal
  expect(wrapper.get('[data-testid="heartbeat-stop"]').element).toHaveProperty('disabled', false)
  await wrapper.get('[data-testid="heartbeat-stop"]').trigger('click')
  await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve(running)
  await flushPromises()
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('已停止')
  wrapper.unmount()
})

it('aborts stale readback on site/launch change and never displays the previous run', async () => {
  let resolve!: (value: unknown) => void
  const next = { siteId: '41', launchId: 'b'.repeat(32) }
  const nextStatus = { ...ready, site_id: 41, launch_id: next.launchId, run_id: 9 }
  mocks.getIntegerHeartbeatStatus.mockResolvedValueOnce(stopped).mockResolvedValueOnce(nextStatus)
  mocks.getIntegerHeartbeatReadback.mockReturnValueOnce(new Promise(done => { resolve = done }))
  const wrapper = mount(View, { props })
  await flushPromises()
  await wrapper.get('[data-testid="heartbeat-readback"]').trigger('click')
  const signal = mocks.getIntegerHeartbeatReadback.mock.calls[0]![1] as AbortSignal
  await wrapper.setProps(next)
  await flushPromises()
  expect(signal.aborted).toBe(true)
  expect(mocks.getIntegerHeartbeatStatus).toHaveBeenLastCalledWith(next, expect.any(AbortSignal))
  resolve({ ...binding, readback: [reply], count: 1 })
  await flushPromises()
  expect(wrapper.find('[data-testid="heartbeat-facts"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('Run 9')
  expect(wrapper.text()).not.toContain(binding.run_id)
  wrapper.unmount()
})

it('queries prior History without a current collector or automatic start, pins the exact previous run across pages', async () => {
  const prior = 'c'.repeat(32)
  mocks.getIntegerHeartbeatStatus.mockRejectedValue(new ApiRequestError('current approval absent', 403))
  const historical = Array.from({ length: 16 }, (_, index) => ({
    sequence: index + 1, projection: index ? 'FACT' : 'RAW_ONLY',
    fact: index ? { ...reply, sequence: index + 1 } : null,
  }))
  mocks.getIntegerHeartbeatHistory
    .mockResolvedValueOnce({
      ...binding, prior_launch_id: prior, count: 16, items: historical, has_more: true, next_cursor: 16,
    })
    .mockResolvedValueOnce({
      ...binding, prior_launch_id: prior, count: 1, items: [{ sequence: 17, projection: 'FACT', fact: { ...loss, sequence: 17 } }],
      has_more: false, next_cursor: null,
    })
    .mockRejectedValueOnce(new ApiRequestError('history revoked', 403))
  const wrapper = mount(View, { props })
  await flushPromises()
  expect(mocks.getIntegerHeartbeatHistory).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid="heartbeat-start"]').element).toHaveProperty('disabled', true)
  await wrapper.get('[aria-label="Heartbeat prior launch ID"]').setValue(prior)
  await wrapper.get('[aria-label="Heartbeat prior run ID"]').setValue('01')
  await wrapper.get('form.heartbeat-controls').trigger('submit')
  expect(mocks.getIntegerHeartbeatHistory).not.toHaveBeenCalled()
  await wrapper.get('[aria-label="Heartbeat prior run ID"]').setValue(binding.run_id)
  await wrapper.get('form.heartbeat-controls').trigger('submit')
  await flushPromises()
  expect(mocks.getIntegerHeartbeatHistory).toHaveBeenNthCalledWith(1, props, prior, binding.run_id, {
    limit: 16, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="heartbeat-history-table"]').text()).toContain('RAW_ONLY')
  expect(wrapper.text()).toContain('不是未回包')
  await wrapper.get('[aria-label="Heartbeat prior run ID"]').setValue('12')
  await wrapper.get('[data-testid="heartbeat-history-next"]').trigger('click')
  await flushPromises()
  expect(mocks.getIntegerHeartbeatHistory).toHaveBeenNthCalledWith(2, props, prior, binding.run_id, {
    afterSequence: 16, limit: 16, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="heartbeat-history-scope"]').text()).toContain(binding.run_id)
  expect(wrapper.get('[data-testid="heartbeat-history-table"]').text()).toContain('NO_REPLY')
  await wrapper.get('form.heartbeat-controls').trigger('submit')
  await flushPromises()
  expect(mocks.getIntegerHeartbeatHistory).toHaveBeenNthCalledWith(3, props, prior, '12', {
    limit: 16, signal: expect.any(AbortSignal),
  })
  expect(wrapper.get('[data-testid="heartbeat-history-error"]').text()).toContain('已撤销')
  expect(wrapper.find('[data-testid="heartbeat-history-table"]').exists()).toBe(false)
  expect(mocks.startIntegerHeartbeat).not.toHaveBeenCalled()
  expect(mocks.stopIntegerHeartbeat).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('abandons late prior History on site/launch change without altering current-run scope', async () => {
  let resolve!: (value: unknown) => void
  const prior = 'c'.repeat(32)
  mocks.getIntegerHeartbeatStatus.mockResolvedValueOnce(stopped).mockResolvedValueOnce({
    ...ready, site_id: 42, launch_id: 'd'.repeat(32), run_id: 8,
  })
  mocks.getIntegerHeartbeatHistory.mockReturnValueOnce(new Promise(done => { resolve = done }))
  const wrapper = mount(View, { props })
  await flushPromises()
  await wrapper.get('[aria-label="Heartbeat prior launch ID"]').setValue(prior)
  await wrapper.get('[aria-label="Heartbeat prior run ID"]').setValue(binding.run_id)
  await wrapper.get('form.heartbeat-controls').trigger('submit')
  const signal = mocks.getIntegerHeartbeatHistory.mock.calls[0]![3].signal as AbortSignal
  await wrapper.setProps({ siteId: '42', launchId: 'd'.repeat(32) })
  await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve({ ...binding, prior_launch_id: prior, items: [{ sequence: 1, projection: 'FACT', fact: reply }],
    count: 1, has_more: false, next_cursor: null })
  await flushPromises()
  expect(wrapper.find('[data-testid="heartbeat-history-table"]').exists()).toBe(false)
  expect(wrapper.get('[aria-label="Heartbeat prior launch ID"]').element).toHaveProperty('value', '')
  expect(wrapper.get('[aria-label="Heartbeat prior run ID"]').element).toHaveProperty('value', '')
  expect(wrapper.get('[data-testid="heartbeat-host-state"]').text()).toContain('Run 8')
  wrapper.unmount()
})
