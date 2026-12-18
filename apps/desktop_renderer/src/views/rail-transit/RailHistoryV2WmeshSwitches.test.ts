// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import RailHistoryV2View from './RailHistoryV2View.vue'

vi.mock('../../api/client', async original => ({
  ...await original<typeof import('../../api/client')>(),
  apiRequest: vi.fn(), getHealth: vi.fn(async () => ({ data_root: 'isolated' })),
}))

it('uses the actual Ground archive view and refuses stale or unscoped switch evidence', async () => {
  const calls: URLSearchParams[] = []
  let siteMismatch = false
  let held: (() => void) | undefined
  let signal: AbortSignal | null | undefined
  let hold = false
  const row = {
    id: 42, event_type: 'MESH_ACTIVELINK_SWITCH', device_uuid: 'MR-A',
    run_id: 'archive-run', train_id: 'TRAIN-A', mr_role: 'BACKUP', section: '<script>not html</script>',
    receive_time: '2026-11-20T17:00:45+08:00', device_time: null, event_time: '2026-11-20 16:00:40',
    event_time_source: 'RECEIVE_TIME', previous_peer_mac: '02:00:00:00:00:01', peer_mac: '02:00:00:00:00:02',
    data_quality: 'COMPLETE', raw_file_id: 'archive-wmesh', raw_line_number: 15,
    direction_status: 'reported', evidence_flags: [],
  }
  vi.mocked(apiRequest).mockImplementation(async (url, options) => {
    const parsed = new URL(url, 'http://localhost')
    const query = parsed.searchParams
    if (parsed.pathname.endsWith('/wmesh-switches')) {
      expect(options?.cache).toBe('no-store')
      signal = options?.signal
      calls.push(query)
      if (hold) await new Promise<void>(resolve => { held = resolve })
      return {
        source_mode: 'archive-read-only', source_type: 'WMESH_SYSLOG', clock_basis: 'RECEIVE_TIME',
        site_id: siteMismatch ? 'different-site' : query.get('expected_site_id'),
        mr_id: query.get('mr_id'), start_time: query.get('start_time'), end_time: query.get('end_time'), truncated: false,
        items: [row, {...row, id: 43, raw_line_number: 16, direction_status: 'undetermined', evidence_flags: ['PEER_CONFLICT']}],
      }
    }
    if (parsed.pathname.endsWith('/history-v2/archive')) {
      return {
        domain: 'ground', source_mode: 'archive-read-only',
        points: [], events: [], query: { ...Object.fromEntries(query), site_id: 'sim' },
        full_start_time: query.get('start_time'), full_end_time: query.get('end_time'), truncated: false,
      }
    }
    return { items: [] }
  })
  const slot = { template: '<div><slot/></div>' }
  setActiveSiteContext({ site_id: 'sim', revision: 'r1' })
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: {
    ElTabs: slot,
    ElTabPane: { props: ['name'], template: '<div v-if="name === \'ground\'"><slot/></div>' },
    V2QueryToolbar: false, GroundArchiveWmeshSwitches: false,
    ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot/></select>' },
    ElOption: { props: ['value'], template: '<option :value="value">{{ value }}</option>' },
    ElInput: { props: ['modelValue'], emits: ['update:modelValue', 'change'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" @change="$emit(\'change\', $event.target.value)"/>' },
  } } })
  const panel = '[aria-label="归档 WMESH 切换证据"]'
  try {
    await flushPromises()
    expect(wrapper.find(panel).exists()).toBe(false)
    await wrapper.get('select[aria-label="数据源"]').setValue('archive')
    await flushPromises()
    expect(wrapper.find(panel + ' button').exists()).toBe(false)
    await wrapper.get('input[aria-label="MR"]').setValue('MR-A')
    await flushPromises()
    expect(calls).toHaveLength(0)
    await wrapper.get(panel + ' button').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(1)
    expect(calls[0]?.get('expected_site_id')).toBe('sim')
    expect(calls[0]?.get('mr_id')).toBe('MR-A')
    const details = wrapper.findAll(panel + ' details')
    expect(details).toHaveLength(2)
    expect(details[0]?.get('summary').text()).toContain('02:00:00:00:00:01 → 02:00:00:00:00:02')
    expect(details[0]?.text()).toContain('设备钟（归档原样）：未记载')
    expect(details[0]?.text()).toContain('archive-wmesh#15')
    expect(details[0]?.text()).toContain('角色原值：BACKUP')
    expect(details[0]?.text()).toContain('<script>not html</script>')
    expect(details[0]?.find('script').exists()).toBe(false)
    expect(details[1]?.get('summary').text()).toContain('切出/切入关系未定')
    expect(details[1]?.text()).toContain('archive-wmesh#16')
    siteMismatch = true
    await wrapper.get(panel + ' button').trigger('click')
    await flushPromises()
    expect(wrapper.get(panel + ' [role="alert"]').text()).toContain('来源或查询范围不一致')
    expect(wrapper.find(panel + ' details').exists()).toBe(false)

    siteMismatch = false
    hold = true
    await wrapper.get(panel + ' button').trigger('click')
    await flushPromises()
    expect(signal?.aborted).toBe(false)
    setActiveSiteContext({ site_id: 'other', revision: 'r2' })
    await flushPromises()
    expect(signal?.aborted).toBe(true)
    held?.()
    await flushPromises()
    expect(wrapper.find(panel + ' details').exists()).toBe(false)
  } finally {
    wrapper.unmount()
    clearSiteContext()
  }
})
