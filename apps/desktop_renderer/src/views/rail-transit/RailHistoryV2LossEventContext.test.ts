// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import RailHistoryV2View from './RailHistoryV2View.vue'
import GroundLossEventContext from './GroundLossEventContext.vue'
import type { HistoryV2Point, HistoryV2Result } from '../../types/historyV2'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { apiRequest } from '../../api/client'

vi.mock('../../api/client', async original => ({
  ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn(), getHealth: vi.fn(async () => ({ data_root: 'isolated' })),
}))

afterEach(() => { clearSiteContext(); vi.clearAllMocks() })

const timestamp = '2026-10-01T00:00:00Z'
const ref = 'archive://index.sqlite#ground_unattended_ping_summaries/bucket_start=' + timestamp
const point = { metric: 'ping_loss', source_id: 'ground.fleet_ping', value: 20, unit: '%', aggregation_type: 'min_max', data_quality: 'aggregated', timestamp, raw_ref: ref, archive_timestamp: '2026-10-01T08:00:00+08:00' }
function event(id: string, ms: number, extra = {}) {
  return { event_id: id, label: id, event_type: 'observed', severity: 'info', source_id: 'ground.archive.events',
    time_semantic: 'event_time', archive_timestamp: new Date(Date.parse(timestamp) + ms).toISOString(), timestamp: new Date(Date.parse(timestamp) + ms).toISOString(),
    raw_ref: 'archive://index.sqlite#ground_unattended_events/id=' + id, ...extra }
}
it('opens a frozen evidence window in the actual history view, makes no new request and refuses mixed-site or target-scoped segments', async () => {
  let failure: 'site' | 'mr' | 'old' | undefined
  let measured: number | null = 20
  let resolveHeld: (() => void) | undefined
  let evidenceSignal: AbortSignal | null | undefined
  let holdEvidence = false
  const calls: URLSearchParams[] = []
  vi.mocked(apiRequest).mockImplementation(async (url, options) => {
    if (!url.includes('history-v2/archive?')) return { items: [] }
    const params = new URL(url, 'http://localhost').searchParams
    const optedIn = params.get('archive_clock_evidence') === 'true'
    calls.push(params)
    if (optedIn) {
      expect(options?.cache).toBe('no-store')
      evidenceSignal = options?.signal
      if (holdEvidence) await new Promise<void>((resolve) => { resolveHeld = resolve })
    } else expect(options?.cache).toBeUndefined()
    const start = params.get('start_time')!, end = params.get('end_time')!
    return {
      domain: 'ground', source_mode: 'archive-read-only', cache: 'miss',
      query: { archive_clock_evidence: optedIn && failure !== 'old' ? true : undefined,
        site_id: optedIn && failure === 'site' ? 'other' : params.get('expected_site_id') || 'sim',
        mr_id: optedIn && failure === 'mr' ? 'wrong-mr' : params.get('mr_id') || '', target_ip: params.get('target_ip') },
      points: [{ ...point, value: measured, data_quality: measured === null ? 'gap' : 'aggregated' }],
      events: [event('early', -5000), event('late', 5000), event('outside', 5001), event('before', -5001),
        event('after-microsecond', 5000, {archive_timestamp:'2026-10-01T00:00:05.000001Z'}),
        event('minus-zero', 0, {archive_timestamp:'2026-10-01T00:00:00-00:00'}),
        event('inside-microsecond', 4999, {archive_timestamp:'2026-10-01T00:00:04.999999Z'}), event('other-clock', 0, {time_semantic:'receive_time'}), event('other-source', 0, {source_id:'unrelated'}),
        event('naive-original', 0, {archive_timestamp:'2026-10-01 08:00:00'}), event('old-response', 0, {archive_timestamp:undefined}),
        event('disagrees', 0, {archive_timestamp:'2026-10-01T00:01:00Z'}), event('missing-offset', 0, {timestamp:'2026-10-01T00:00:00'})],
      full_start_time: start, full_end_time: end, truncated: false, next_cursor: null,
      ...(optedIn && !calls.some(previous => previous !== params && previous.has('archive_clock_evidence'))
        ? { events_truncated: true } : {}),
    }
  })
  setActiveSiteContext({ site_id: 'sim', revision: 'r1' })
  const slot = { template: '<div><slot/></div>' }
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: {
    ElTabs: slot, ElTabPane: { props: ['name'], template: '<div v-if="name === \'ground\'"><slot/></div>' },
    V2QueryToolbar: false, GroundLossEventContext: false,
    HistoryV2TrackCard: { props: ['track'], emits: ['select-time'], template: '<button v-if="track.metric === \'ping_loss\'" aria-label="select-test-bucket" @click="$emit(\'select-time\', \'2026-10-01T00:00:00Z\')">loss</button>' },
    ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot/></select>' },
    ElOption: { props: ['value'], template: '<option :value="value">{{ value }}</option>' },
    ElInput: { props: ['modelValue'], emits: ['update:modelValue', 'change'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" @change="$emit(\'change\', $event.target.value)"/>' },
    ElAlert: { props: ['title'], template: '<div role="alert">{{ title }}</div>' },
  } } })
  try {
    await flushPromises()
    const source = wrapper.get('select[aria-label="数据源"]')
    await source.setValue('archive')
    await flushPromises()
    const selectBucket = () => wrapper.get('[aria-label="select-test-bucket"]').trigger('click')
    const panel = '[aria-label="丢包时间桶附近事件"]'
    const enable = () => wrapper.get('button[aria-label="读取邻近事件时间证据"]').trigger('click')
    const legacy = [...calls]
    expect(legacy.length).toBeGreaterThan(1)
    expect(legacy.every(params => !params.has('expected_site_id') && !params.has('archive_clock_evidence'))).toBe(true)
    expect([...legacy[0]!.keys()]).toEqual(['mr_id', 'start_time', 'end_time', 'resolution', 'limit', 'metric', 'metric', 'metric'])
    await selectBucket()
    expect(wrapper.find(panel).exists()).toBe(false)
    expect(calls.length).toBe(legacy.length)
    await enable()
    await flushPromises()
    expect(calls.slice(legacy.length).every(params => params.get('expected_site_id') === 'sim'
      && params.get('archive_clock_evidence') === 'true' && !params.has('target_ip'))).toBe(true)
    const saved = calls.length
    expect(saved).toBeGreaterThan(legacy.length)
    await selectBucket()
    await wrapper.get(panel + ' button').trigger('click')
    const evidence = wrapper.get(panel).text()
    expect(evidence).toContain('局点 sim')
    expect(evidence).toContain('本次比较未涵盖全部事件')
    for (const text of [ref, '-5000 ms', '+5000 ms', 'id=early', 'id=late', '+4999.999 ms', '不代表设备归属或因果关系']) expect(evidence).toContain(text)
    for (const text of ['outside', 'before', 'other-clock', 'other-source', 'missing-offset', 'after-microsecond', 'minus-zero', 'naive-original', 'old-response', 'disagrees']) expect(evidence).not.toContain(text)
    expect(calls.length).toBe(saved)
    const ip = wrapper.get('input[aria-label="归档 Ping 目标 IP"]')
    await ip.setValue('192.0.2.17')
    await flushPromises()
    await selectBucket()
    expect(wrapper.find(panel).exists()).toBe(false)
    expect(wrapper.find('button[aria-label="读取邻近事件时间证据"]').exists()).toBe(false)
    await ip.setValue('')
    await flushPromises()
    await selectBucket()
    expect(wrapper.find(panel).exists()).toBe(false)
    await wrapper.get('input[aria-label="MR"]').setValue('MR-TEST')
    await flushPromises()
    for (const bad of ['site', 'mr', 'old'] as const) {
      failure = bad
      const legacyCount = calls.length
      await enable()
      await flushPromises()
      expect(calls.length - legacyCount).toBe(1)
      expect(calls.at(-1)?.get('mr_id')).toBe('MR-TEST')
      expect(wrapper.find(panel).exists()).toBe(false)
      expect(wrapper.get('[role="alert"]').text()).toContain('归档未确认')
    }
    failure = undefined
    for (const value of [0, null]) {
      measured = value
      await enable()
      await flushPromises()
      await selectBucket()
      expect(wrapper.find(panel).exists()).toBe(false)
    }
    measured = 20
    holdEvidence = true
    await enable()
    await flushPromises()
    expect(evidenceSignal?.aborted).toBe(false)
    setActiveSiteContext({ site_id: 'new-site', revision: 'r2' })
    await flushPromises()
    expect(evidenceSignal?.aborted).toBe(true)
    holdEvidence = false
    resolveHeld?.()
    await flushPromises()
    await selectBucket()
    expect(wrapper.find(panel).exists()).toBe(false)
    expect(calls.at(-1)?.has('archive_clock_evidence')).toBe(false)
    await enable()
    await flushPromises()
    expect(calls.at(-1)?.get('expected_site_id')).toBe('new-site')
    await selectBucket()
    await wrapper.get(panel + ' button').trigger('click')
    expect(wrapper.get(panel).text()).toContain('局点 new-site')
    await wrapper.findAll('button').find(button => button.text() === '退出证据模式')!.trigger('click')
    await flushPromises()
    expect(wrapper.find(panel).exists()).toBe(false)
    expect(calls.at(-1)?.has('archive_clock_evidence')).toBe(false)
  } finally { wrapper.unmount() }
})


it('bounds displayed matches, freezes the clicked bucket, clears on result replacement and rejects a bucket with projected-only time', async () => {
  const original = point as HistoryV2Point
  const result = { domain: 'ground', verifiedOverviewSite: 'sim', query: {site_id: 'sim'},
    events: Array.from({length: 25}, (_, i) => event('same-' + String(i).padStart(2, '0'), 0)) } as unknown as HistoryV2Result
  const wrapper = shallowMount(GroundLossEventContext, {props: { point: original, result }})
  try {
    await wrapper.get('button').trigger('click')
    expect(wrapper.findAll('li')).toHaveLength(20)
    expect(wrapper.text()).toContain('匹配 25 条')
    await wrapper.setProps({ point: null })
    expect(wrapper.findAll('li')).toHaveLength(20)
    await wrapper.setProps({ result: {...result, events: []} })
    expect(wrapper.find('aside').exists()).toBe(false)
    for (const source of [undefined, '2026-10-01 08:00:00', '2026-10-01T00:00:00-00:00']) {
      await wrapper.setProps({ point: {...original, archive_timestamp:source} })
      expect(wrapper.find('aside').exists()).toBe(false)
    }
    await wrapper.setProps({point: original})
    await wrapper.get('button').trigger('click')
    expect(wrapper.text()).toContain('不代表没有事件')
  } finally { wrapper.unmount() }
})
