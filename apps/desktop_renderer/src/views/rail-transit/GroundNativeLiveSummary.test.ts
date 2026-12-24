// @vitest-environment happy-dom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { IntegerUnattendedLiveTarget } from '../../api/v2IntegerUnattended'
import GroundNativeLiveSummary from './GroundNativeLiveSummary.vue'

const { request } = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('../../api/client', async (original) => ({
  ...await original<typeof import('../../api/client')>(), apiRequest: request,
}))

const scope = { siteId: '9', launchId: 'a'.repeat(32) }
const targets: IntegerUnattendedLiveTarget[] = Array.from({ length: 5 }, (_, index) => ({
  device_id: index + 1, address_id: index + 10, address: `192.0.2.${index + 10}`,
  role: index === 1 ? 'BACKUP' : 'PRIMARY', kind: index === 1 ? 'HEARTBEAT' : 'QUICK_PING',
}))
const end = 1_800_000_000_000
const query = (url: string) => new URL(url, 'http://localhost').searchParams
const calls = (operation: string) => request.mock.calls.filter(([url]) => url.includes(`/${operation}?`))

function reply(url: string, latestEnd = end) {
  const params = query(url)
  const windowEnd = Number(params.get('anchor_end_ms') ?? latestEnd)
  const start = windowEnd - 1000 * Number(params.get('window_seconds'))
  const base = {
    model: 'netconsole-v2-integer', schema_version: 1, site_id: Number(params.get('site_id')),
    launch_id: params.get('launch_id'), coverage: 'COMMITTED_LOCAL_SOURCE_FACTS_ONLY', start_ms: start, end_ms: windowEnd,
  }
  if (params.has('group_page')) {
    const page = Number(params.get('group_page'))
    return { ...base, group_page: page, group_total: targets.length, more_groups: page === 1,
      groups: targets.slice((page - 1) * 4, page * 4).map((target) => ({ ...target,
        sources: [{ kind: target.kind, status: 'READY', observed: 0, lost: 0, event_total: 0, events: [] }],
      })),
    }
  }
  const target = targets.find((item) => String(item.address_id) === params.get('address_id'))!
  const page = Number(params.get('event_page'))
  return { ...base, ...target, bucket_ms: 5000,
    buckets: Array.from({ length: (windowEnd - start) / 5000 }, (_, index) => ({
      start_ms: start + index * 5000, observed: index === 0 ? 65 : 0, lost: index === 0 ? 65 : 0,
      mean_rtt_ms: null, loss_percent: index === 0 ? 100 : null,
    })),
    observed: 65, lost: 65, event_total: 65, event_page: page, more_events: page === 1,
    events: Array.from({ length: page === 1 ? 64 : 1 }, (_, index) => ({
      first_ms: start + index, last_loss_ms: start + index, recovered_ms: null, lost: 1,
    })),
  }
}

const open = () => mount(GroundNativeLiveSummary, {
  props: { scope, targets, active: true },
  global: { stubs: { ElSelect: true, ElOption: true, GroundPingChart: true,
    ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
  } },
})
const button = (view: ReturnType<typeof open>, text: string) => view.findAll('button').find((item) => item.text() === text)!

enableAutoUnmount(afterEach)
beforeEach(() => { request.mockReset().mockImplementation(async (url: string) => reply(url)) })
afterEach(() => { vi.useRealTimers() })

it('下钻到另一个地址和业务时只发送同窗请求，明确返回实时后才解锁', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const view = open()
  await flushPromises()
  request.mockClear()
  await view.findAll('[data-testid="ground-live-address-group"]')[1]!.get('button').trigger('click')
  await flushPromises()

  const drilldown = calls('live-summary')
  expect(drilldown).toHaveLength(1)
  expect(Object.fromEntries(query(drilldown[0]![0]))).toMatchObject({
    site_id: scope.siteId, launch_id: scope.launchId, kind: 'HEARTBEAT', address_id: '11',
    window_seconds: '300', event_page: '1', anchor_end_ms: String(end),
  })
  expect(view.get('[data-testid="ground-live-pinned"]').text()).toContain('第 1 页')
  await vi.advanceTimersByTimeAsync(5000)
  expect(calls('live-summary')).toHaveLength(1)
  expect(calls('live-loss-groups')).toHaveLength(1)

  await button(view, '返回实时 / 刷新').trigger('click')
  await flushPromises()
  expect(calls('live-summary')).toHaveLength(2)
  expect(query(calls('live-summary')[1]![0]).has('anchor_end_ms')).toBe(false)
  expect(view.find('[data-testid="ground-live-pinned"]').exists()).toBe(false)
})

it('普通轮询失败时保留上一成功窗口，直到校验到新数据才清除告警', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const view = open()
  await flushPromises()
  const trend = '[data-testid="ground-live-stale"]'
  const groups = '[data-testid="ground-live-group-stale"]'
  const count = '[data-testid="ground-live-count"]'
  const group = '[data-testid="ground-live-address-group"]'
  request.mockRejectedValueOnce(new Error('groups unavailable')).mockRejectedValueOnce(new Error('trend unavailable'))
  await vi.advanceTimersByTimeAsync(5000)
  expect(view.findAll('[role="alert"]')).toHaveLength(2)
  expect(view.get(trend).text()).toContain(new Date(end).toLocaleString())
  expect(view.get(groups).text()).toContain(new Date(end).toLocaleString())
  expect(view.get(count).text()).toContain('已观测 65 条')
  expect(view.findAll(group)).toHaveLength(4)

  const nextEnd = end + 10_000
  const finish: (() => void)[] = []
  for (let i = 0; i < 2; i++) {
    request.mockImplementationOnce((url: string) => new Promise(resolve => {
      finish.push(() => resolve(reply(url, nextEnd)))
    }))
  }
  await vi.advanceTimersByTimeAsync(5000)
  expect(finish).toHaveLength(2)
  expect(view.findAll('[role="alert"]')).toHaveLength(2)
  expect(view.get(trend).text()).toContain(new Date(end).toLocaleString())
  expect(view.get(groups).text()).toContain(new Date(end).toLocaleString())
  finish.forEach(resolve => resolve())
  await flushPromises()
  expect(view.findAll('[role="alert"]')).toHaveLength(0)
  expect(view.find(trend).exists()).toBe(false)
  expect(view.find(groups).exists()).toBe(false)
  await view.findAll(group)[1]!.get('button').trigger('click')
  expect(query(calls('live-summary').at(-1)![0]).get('anchor_end_ms')).toBe(String(nextEnd))
})

it('手动刷新实时查询时保留上次窗口和失败提示，恢复后才替换', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const view = open()
  await flushPromises()
  for (const [action, operation, content, stale] of [
    ['返回实时 / 刷新', 'live-summary', 'ground-live-count', 'ground-live-stale'],
    ['返回最新分组', 'live-loss-groups', 'ground-live-address-group', 'ground-live-group-stale'],
  ]) {
    let finish!: (value: ReturnType<typeof reply>) => void
    request.mockRejectedValueOnce(new Error('manual refresh failed'))
    await button(view, action!).trigger('click'); await flushPromises()
    expect(view.find(`[data-testid="${content}"]`).exists()).toBe(true)
    expect(view.get(`[data-testid="${stale}"]`).text()).toContain(new Date(end).toLocaleString())
    const failedUrl = calls(operation!).at(-1)![0]
    request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await button(view, action!).trigger('click')
    expect(view.find(`[data-testid="${content}"]`).exists()).toBe(true)
    expect(view.find(`[data-testid="${stale}"]`).exists()).toBe(true)
    expect(calls(operation!).at(-1)![0]).toBe(failedUrl)
    finish(reply(failedUrl, end + 10_000)); await flushPromises()
    expect(view.find(`[data-testid="${stale}"]`).exists()).toBe(false)
  }
  expect(view.findAll('[role="alert"]')).toHaveLength(0)
})

it('固定历史窗口返回实时期间立即清除旧窗口', async () => {
  const view = open()
  await flushPromises()
  await view.findAll('[data-testid="ground-live-address-group"]')[1]!.get('button').trigger('click')
  await flushPromises()
  expect(view.find('[data-testid="ground-live-pinned"]').exists()).toBe(true)
  request.mockImplementationOnce(() => new Promise(() => {}))
  await button(view, '返回实时 / 刷新').trigger('click')
  expect(view.find('[data-testid="ground-live-count"]').exists()).toBe(false)
  expect(view.find('[data-testid="ground-live-pinned"]').exists()).toBe(false)
  expect(query(calls('live-summary').at(-1)![0]).has('anchor_end_ms')).toBe(false)

  await button(view, '下一批IP').trigger('click'); await flushPromises()
  expect(view.findAll('[data-testid="ground-live-address-group"]')).toHaveLength(1)
  request.mockImplementationOnce(() => new Promise(() => {}))
  await button(view, '返回最新分组').trigger('click')
  expect(view.find('[data-testid="ground-live-address-group"]').exists()).toBe(false)
  expect(query(calls('live-loss-groups').at(-1)![0]).has('anchor_end_ms')).toBe(false)
})

it('更换局点时清除上一成功窗口，并不接纳旧局点的轮询结果', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const view = open()
  await flushPromises()
  request.mockRejectedValueOnce(new Error('groups unavailable')).mockRejectedValueOnce(new Error('trend unavailable'))
  await vi.advanceTimersByTimeAsync(5000)
  let finish!: () => void
  request.mockImplementationOnce(() => new Promise(() => {}))
    .mockImplementationOnce((url: string) => new Promise(resolve => { finish = () => resolve(reply(url)) }))
  await vi.advanceTimersByTimeAsync(5000)
  const old = calls('live-summary').at(-1)![1].signal as AbortSignal
  request.mockImplementation(() => new Promise(() => {}))
  await view.setProps({ scope: { ...scope, siteId: '10' } })
  expect(old.aborted).toBe(true)
  finish()
  await flushPromises()
  expect(view.findAll('[role="alert"]')).toHaveLength(0)
  expect(view.find('[data-testid="ground-live-count"]').exists()).toBe(false)
  expect(view.find('[data-testid="ground-live-address-group"]').exists()).toBe(false)
  expect(query(calls('live-summary').at(-1)![0]).get('site_id')).toBe('10')
})

it('趋势和分组第二页失败时不显示空数据，并能原样重试查询', async () => {
  const view = open()
  await flushPromises()
  for (const [label, operation, retry] of [
    ['下一页', 'live-summary', 'ground-live-retry'],
    ['下一批IP', 'live-loss-groups', 'ground-live-group-retry'],
  ]) {
    request.mockRejectedValueOnce(new Error('temporarily unavailable'))
    await button(view, label!).trigger('click')
    await flushPromises()
    const failed = calls(operation!).at(-1)!
    expect(query(failed[0]).get('anchor_end_ms')).toBe(String(end))
    expect(query(failed[0]).get(operation === 'live-summary' ? 'event_page' : 'group_page')).toBe('2')
    expect(view.get('[role="alert"]').text()).toContain('丢包')
    expect(view.find(operation === 'live-summary' ? '[data-testid="ground-live-count"]' : '[data-testid="ground-live-address-group"]').exists()).toBe(false)

    await view.get(`[data-testid="${retry}"]`).trigger('click')
    await flushPromises()
    expect(calls(operation!).at(-1)![0]).toBe(failed[0])
    expect(view.find('[role="alert"]').exists()).toBe(false)
  }
})

it('切离时取消固定窗口请求，重新激活时恢复同一窗口并忽略旧结果', async () => {
  const view = open()
  await flushPromises()
  let finish!: (value: ReturnType<typeof reply>) => void
  request.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
  await view.findAll('[data-testid="ground-live-address-group"]')[1]!.get('button').trigger('click')
  const [url, options] = calls('live-summary').at(-1)!
  await view.setProps({ active: false })
  expect(options.signal.aborted).toBe(true)
  await view.setProps({ active: true })
  await flushPromises()
  expect(calls('live-summary').at(-1)![0]).toBe(url)
  finish({ ...reply(url), events: [] })
  await flushPromises()
  expect(view.find('[role="alert"]').exists()).toBe(false)
  expect(view.get('[data-testid="ground-live-count"]').text()).toContain('已观测 65 条')
})
