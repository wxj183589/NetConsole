// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import RailHistoryV2View from './RailHistoryV2View.vue'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { apiRequest } from '../../api/client'

it('loads earlier MESH sessions from the next backend page', async () => {
  const requests: URL[] = []
  const firstPage = Array.from({ length: 100 }, (_, index) => ({
    session_id: 'mesh-' + (index + 1),
    site_id: 'sim',
    mr_name: 'MR-' + (index + 1),
    train_name: 'Train',
    mr_role: 'CT',
    original_filename: 'mesh-' + (index + 1) + '.log',
  }))
  vi.mocked(apiRequest).mockImplementation(async (path) => {
    const url = new URL(String(path), 'http://localhost')
    if (url.pathname.endsWith('/rail-transit/mesh-analysis/sessions')) {
      requests.push(url)
      const page = Number(url.searchParams.get('page'))
      return page === 1
        ? { items: firstPage, total: 101, page, page_size: 100 }
        : { items: [{ ...firstPage[0], session_id: 'mesh-101', mr_name: 'MR-101', original_filename: 'mesh-101.log' }], total: 101, page, page_size: 100 }
    }
    return { items: [], total: 0 }
  })
  setActiveSiteContext({ site_id: 'sim', revision: 'r1' })
  const wrapper = shallowMount(RailHistoryV2View, { global: { stubs: {
    ElTabs: { emits: ['update:modelValue'], template: '<div><button id="mesh-tab" @click="$emit(\'update:modelValue\', \'mesh\')">MESH</button><slot/></div>' },
    ElTabPane: { props: ['name'], template: '<div v-if="name === \'mesh\'"><slot/></div>' },
    ElSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :aria-label="$attrs[\'aria-label\']" :value="modelValue"><slot/></select>' },
    ElOption: { props: ['label', 'value'], template: '<option :value="value">{{ label }}</option>' },
    ElButton: { template: '<button><slot/></button>' },
    V2QueryToolbar: false,
    ArchiveMeshApEvidence: false,
  } } })
  try {
    await flushPromises()
    await wrapper.get('#mesh-tab').trigger('click')
    await flushPromises()
    expect(requests.map((url) => url.searchParams.get('page'))).toEqual(['1'])
    expect(wrapper.get('select[aria-label="MESH 会话"]').findAll('option')).toHaveLength(100)
    const loadEarlier = wrapper.findAll('button').find((button) => button.text() === '加载更早会话')
    expect(loadEarlier).toBeDefined()
    await loadEarlier!.trigger('click')
    await flushPromises()
    expect(requests.map((url) => url.searchParams.get('page'))).toEqual(['1', '2'])
    expect(requests[1]?.searchParams.get('page_size')).toBe('100')
    expect(wrapper.get('select[aria-label="MESH 会话"]').findAll('option')).toHaveLength(101)
    expect(wrapper.findAll('button').some((button) => button.text() === '加载更早会话')).toBe(false)
  } finally {
    wrapper.unmount()
    clearSiteContext()
  }
})
vi.mock('../../api/client', async orig => ({
  ...await orig<typeof import('../../api/client')>(), apiRequest: vi.fn(), getHealth: vi.fn(async () => ({data_root:'isolated'})),
}))
it('opens the actual mesh archive event table and inspects only the selected record on demand', async () => {
  const requests: string[] = []
  const archiveQueries: string[] = []
  const row = {id:9, snapshot_id:3, session_id:'S', train_id:'train-Q', status:'Blocking', ac_time:'2026-11-20 11:11:11',raw_reference:'raw.log',rssi:0}
  const anchor = {link_id:9, snapshot_id:3, session_id:'S', site_id:'sim', train_id:'train-Q', ac_time:row.ac_time, resolution:'matched', entity_id:'ap-Q', identity_source:'index', identity_revision:4, section:'A/B'}
  vi.mocked(apiRequest).mockImplementation(async url => {
    if (url.includes('/archive/links/')) {
      requests.push(url)
      if (url.includes('/vehicle-ap-context?')) return {...anchor, source_type:'AC_MESH_LINK_ARCHIVE', truncated:true, section_label_status:'archive_labels_disagree', items:[
        {link_id:9, car_end_label:'TC1', link_status:'Blocking', rssi:0, scope_status:'same_mapping',
          section_label:'A/B', section_label_status:'archive_labels_disagree'},
        {link_id:10, car_end_label:null, link_status:'Forwarding', rssi:null, scope_status:'unlocated',
          section_label:null, section_label_status:'archive_label_missing'},
        {link_id:11, car_end_label:'TC2', link_status:'Blocking', rssi:18, scope_status:'other_mapping',
          section_label:'<未证区间>', section_label_status:'archive_labels_disagree'},
        {link_id:12, car_end_label:'TC1', link_status:'Forwarding', rssi:23, scope_status:'other_mapping',
          section_label:'C/D', section_label_status:'archive_label_only'},
      ]}
      return anchor
    }
    if (url.includes('/archive/links?')) {
      archiveQueries.push(url)
      return {site_id:'sim',items:[row], total:1, next_cursor:null}
    }
    return {items:[]}
  })
  setActiveSiteContext({site_id:'sim',revision:'r1'})
  const w = shallowMount(RailHistoryV2View, {global:{config:{warnHandler:()=>{}},stubs:{
    ElTabs:{emits:['update:modelValue'],template:'<div><button id="mesh-tab" @click="$emit(\'update:modelValue\',\'mesh\')">MESH</button><slot/></div>'},
    ElTabPane:{props:['name'],template:'<div v-if="name === \'mesh\'"><slot/></div>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot/></select>'},
    ElOption:{props:['value'],template:'<option :value="value">{{value}}</option>'},V2QueryToolbar:false,ArchiveMeshApEvidence:false,
    ElButton:{template:'<button><slot/></button>'},
    ElTable:{props:['data'],emits:['row-click'],template:'<div><button v-for="r in data" :key="r.event_id" class="observation" @click="$emit(\'row-click\',r)">{{r.label}}</button></div>'},
  }}})
  try {
    await flushPromises(); await w.get('#mesh-tab').trigger('click'); await flushPromises()
    const source = w.get('select[aria-label="数据源"]')
    const clockNotice = '时间按 AC 原样钟值以 UTC+08:00 展示，未经跨源校准'
    expect(w.text()).not.toContain(clockNotice)
    await source.setValue('archive'); await flushPromises()
    expect(archiveQueries).toHaveLength(1)
    const notice = w.findAll('[role="status"]').find(node => node.text().includes(clockNotice))
    expect(notice?.text()).toContain('不表示事件已对齐，也不能据此判断切换或丢包原因')
    await w.get('.track-toolbar-actions button').trigger('click'); await flushPromises()
    await w.get('.events-panel .observation').trigger('click'); await flushPromises()
    expect(requests).toEqual([])
    await w.findAll('[aria-label="归档 AP 身份证据"] button')[0]!.trigger('click'); await flushPromises()
    expect(requests).toHaveLength(1); expect(requests[0]).toContain('links/9/ap-evidence?')
    expect(w.text()).toContain('AP 实体：ap-Q'); expect(w.text()).toContain('当时的区间标签：A/B')
    expect(w.find('[aria-label="同批车辆链路"]').exists()).toBe(false)
    await w.findAll('[aria-label="归档 AP 身份证据"] button')[1]!.trigger('click'); await flushPromises()
    expect(requests[1]).toContain('links/9/vehicle-ap-context?expected_site_id=sim&snapshot_id=3&session_id=S')
    const context = w.get('[aria-label="同批车辆链路"]')
    expect(context.text()).toContain('train-Q · ap-Q')
    expect(context.text()).toContain('锚点归档标签：A/B · 工程区间未确认')
    expect(context.get('[role="status"]').text()).toContain('归档标签不一致')
    expect(context.text()).toContain(row.ac_time)
    expect(context.text()).toContain('只显示前 100 条')
    expect(context.findAll('tbody tr')[0]!.findAll('td')[3]!.text()).toBe('0')
    const visible = context.findAll('tbody tr')
    expect(visible[0]!.text()).toContain('A/B · 同一 AP 的归档标签不一致')
    expect(visible[1]!.text()).toContain('未定位，不归入此 AP 或区间标签')
    expect(visible[1]!.text()).toContain('未记录可用标签')
    expect(visible[2]!.text()).toContain('<未证区间> · 同一 AP 的归档标签不一致')
    expect(visible[2]!.html()).toContain('&lt;未证区间&gt;')
    expect(visible[3]!.text()).toContain('C/D · 仅有归档标签')
    const scope = context.get('select[aria-label="链路证据范围"]')
    expect(scope.findAll('option').map(option => option.text())).toEqual([
      '全部已返回（4）', '同一归档 AP 映射及标签（1）', '其他归档映射或标签（2）', '未定位（1）',
    ])
    await scope.setValue('same_mapping')
    expect(context.findAll('tbody tr').map(row => row.get('td').text())).toEqual(['9'])
    expect(context.get('[aria-live="polite"]').text()).toContain('1 / 4')
    expect(context.get('[role="status"]').text()).toContain('归档标签不一致')
    expect(context.text()).toContain('筛选不包含未返回的记录')
    await scope.setValue('other_mapping')
    expect(context.findAll('tbody tr').map(row => row.get('td').text())).toEqual(['11', '12'])
    await scope.setValue('unlocated')
    expect(context.findAll('tbody tr').map(row => row.get('td').text())).toEqual(['10'])
    await scope.setValue('all')
    expect(context.findAll('tbody tr').map(row => row.get('td').text())).toEqual(['9', '10', '11', '12'])
    expect(requests).toHaveLength(2)
    await source.setValue('business'); await flushPromises()
    expect(w.text()).not.toContain(clockNotice)
  } finally { w.unmount(); clearSiteContext() }
})
