// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import RailHistoryV2View from './RailHistoryV2View.vue'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { apiRequest } from '../../api/client'

vi.mock('../../api/client', async original => ({
  ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn(), getHealth: vi.fn(async () => ({ data_root: 'isolated' })),
}))

afterEach(() => { clearSiteContext(); vi.clearAllMocks() })

it('uses the real Ground archive adapter only for a selected address; rejects an old unscoped response and clears back to overview', async () => {
  const queries: URLSearchParams[] = []
  let oldReader = false
  vi.mocked(apiRequest).mockImplementation(async (url) => {
    if (!url.includes('history-v2/archive?')) return { items: [] }
    const params = new URL(url, 'http://localhost').searchParams
    queries.push(params)
    const start = params.get('start_time')!, end = params.get('end_time')!
    return {
      domain: 'ground', source_mode: 'archive-read-only', cache: 'miss',
      query: { site_id: 'sim', target_ip: oldReader ? undefined : params.get('target_ip'), start_time: start, end_time: end },
      points: [], events: [], full_start_time: start, full_end_time: end, truncated: false, next_cursor: null,
    }
  })
  setActiveSiteContext({ site_id: 'sim', revision: 'r1' })
  const slot = { template: '<div><slot/></div>' }
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: {
    ElTabs: slot, ElTabPane: { props: ['name'], template: '<div v-if="name === \'ground\'"><slot/></div>' },
    V2QueryToolbar: false,
    ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot/></select>' },
    ElOption: { props: ['value'], template: '<option :value="value">{{ value }}</option>' },
    ElInput: { props: ['modelValue'], emits: ['update:modelValue', 'change'], template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" @change="$emit(\'change\', $event.target.value)"/>' },
    ElAlert: { props: ['title'], template: '<div role="alert">{{ title }}</div>' },
  } } })
  try {
    await flushPromises()
    expect(wrapper.find('[aria-label="归档 Ping 目标 IP"]').exists()).toBe(false)
    await wrapper.get('select[aria-label="数据源"]').setValue('archive')
    await flushPromises()
    // The default 24h range still uses four 6h segments, but starts only once.
    expect(queries).toHaveLength(4)
    expect(queries[0]?.get('end_time')).toBe(queries[1]?.get('start_time'))
    expect(queries.every(q => !q.has('target_ip'))).toBe(true)
    const input = wrapper.get('input[aria-label="归档 Ping 目标 IP"]')
    queries.length = 0
    await input.setValue('192.0.2.20')
    await flushPromises()
    expect(queries.length).toBeGreaterThan(0)
    expect(queries.every(q => q.get('target_ip') === '192.0.2.20' && q.get('expected_site_id') === 'sim' && q.getAll('metric').join() === 'ping_rtt,ping_loss')).toBe(true)
    expect(wrapper.text()).toContain('无匹配不代表离线')
    oldReader = true
    await input.setValue('192.0.2.21')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('未显示未筛选的数据')
    queries.length = 0
    await input.setValue('')
    await flushPromises()
    expect(queries.length).toBeGreaterThan(0)
    expect(queries.every(q => !q.has('target_ip'))).toBe(true)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('无匹配不代表离线')
  } finally { wrapper.unmount() }
})

it('converts custom History V2 wall-clock selections through the local timezone before querying', async () => {
  const localStart = '2026-12-28T09:15:00.000'
  const localEnd = '2026-12-28T10:45:00.000'
  const datePickerStub = defineComponent({
    props: { modelValue: { type: Array, default: null }, valueFormat: { type: String, default: '' } },
    emits: ['update:modelValue'],
    setup(_props, { emit }) {
      return () => h('button', { 'data-testid': 'choose-custom-range', onClick: () => emit('update:modelValue', [localStart, localEnd]) }, 'choose')
    },
  })
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: {
    ElTabs: defineComponent({ setup(_props, { slots }) { return () => h('div', slots.default?.()) } }),
    ElTabPane: defineComponent({ props: ['name'], setup(props, { slots }) { return () => props.name === 'ground' ? h('div', slots.default?.()) : null } }),
    ElPopover: { template: '<div><slot name="reference"/><slot/></div>' },
    V2QueryToolbar: false,
    ElDatePicker: datePickerStub,
  } } })
  try {
    await flushPromises()
    ;(wrapper.vm as unknown as { timeRangeOpen: boolean }).timeRangeOpen = true
    await flushPromises()
    const picker = wrapper.findComponent(datePickerStub)
    expect(picker.exists()).toBe(true)
    expect(picker.props('valueFormat')).not.toContain('[Z]')
    await wrapper.get('[data-testid="choose-custom-range"]').trigger('click')
    await flushPromises()
    const query = (wrapper.vm as unknown as { result: { query: { start_time: string; end_time: string } } }).result.query
    expect(query.start_time).toBe(new Date(localStart).toISOString())
    expect(query.end_time).toBe(new Date(localEnd).toISOString())
  } finally { wrapper.unmount() }
})
