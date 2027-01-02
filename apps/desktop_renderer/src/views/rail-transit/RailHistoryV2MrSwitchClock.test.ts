// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import RailHistoryV2View from './RailHistoryV2View.vue'
import HistoryV2TimeNavigator from '../../components/charts/HistoryV2TimeNavigator.vue'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { apiRequest } from '../../api/client'

vi.mock('../../api/client', async original => ({
  ...await original<typeof import('../../api/client')>(), apiRequest: vi.fn(), getHealth: vi.fn(async () => ({ data_root: 'isolated' })),
}))

afterEach(() => { clearSiteContext(); vi.clearAllMocks() })

it('shows an unplaced switch with original clock evidence in the real view but not the navigator', async () => {
  vi.mocked(apiRequest).mockImplementation(async (url) => {
    if (url.endsWith('/sessions/current')) return { data: {
      session_id: 'test-mr', site_id: 'sim', mr_name: 'TEST MR', device_id: 'mr-test',
      started_at: '2026-12-10T00:00:00Z', session_path_reference: 'archive://test-mr',
    } }
    if (url.includes('/test-mr/timeline?')) return { data: [{
      event_id: 'uncertain', source: 'switch_history', event_type: 'link_switch', title: '测试切换',
      local_time: '2026-12-10 08:10:00', device_time: '2026-12-10 08:10:01', severity: 'info', payload: {},
    }] }
    if (url.startsWith('/api/online-mr/')) return { data: [] }
    return { items: [] }
  })
  setActiveSiteContext({ site_id: 'sim', revision: 'r1' })
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: {
    ElTabs: {
      props: ['modelValue'], emits: ['update:modelValue'],
      template: '<div><button data-test="mr" @click="$emit(\'update:modelValue\', \'online-mr\')">MR</button><slot /></div>',
    },
    ElTabPane: { props: ['name'], template: '<div v-if="name === \'online-mr\'"><slot /></div>' },
    V2QueryToolbar: false,
  } } })
  try {
    await flushPromises()
    await wrapper.get('[data-test="mr"]').trigger('click')
    await flushPromises()
    const evidence = wrapper.get('details').text()
    for (const phrase of ['测试切换', '08:10:00', '08:10:01', '#event=uncertain', '未放入时间轴']) {
      expect(evidence).toContain(phrase)
    }
    expect(wrapper.getComponent(HistoryV2TimeNavigator).props('events')).toEqual([])
  } finally {
    wrapper.unmount()
  }
})
