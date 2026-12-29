// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { apiRequest } from '../../api/client'
import { ArchiveMeshDataAdapter, defaultHistoryV2Query } from '../../adapters/historyV2'
import Evidence from './ArchiveMeshApEvidence.vue'
vi.mock('../../api/client', () => ({ apiRequest: vi.fn() }))
it('opens only a proven archive row and drops stale or conflicting detail, not another same-clock link', async () => {
  const api = vi.mocked(apiRequest)
  const item = {ac_time:'2026-11-10 11:11:11', status:'Blocking', rssi:0, raw_reference:'raw',
    snapshot_id:2, session_id:'session-A', train_id:'train'}
  const query = {...defaultHistoryV2Query('mesh'), site_id:'sim'}
  const page = {site_id:'sim', items:[{...item,id:1},{...item,id:2}], total:2, next_cursor:null}
  api.mockResolvedValueOnce(page)
  const result = await new ArchiveMeshDataAdapter().query(query)
  const [a,b] = result.events
  const wrapper = mount(Evidence, {props:{event:a!, siteId:'sim'}})
  let finish!: (data:unknown)=>void
  api.mockImplementationOnce(async () => new Promise(r => {finish=r}))
  await wrapper.get('button').trigger('click')
  expect(api.mock.lastCall?.[0]).toContain('/1/ap-evidence?expected_site_id=sim&snapshot_id=2&session_id=session-A')
  expect(api.mock.lastCall?.[1]?.cache).toBe('no-store')
  await wrapper.setProps({event:b!})
  const data = {site_id:'sim', session_id:item.session_id, snapshot_id:2, link_id:2, train_id:'train', ac_time:item.ac_time,
    resolution:'matched', entity_id:'stable-B', section:null, identity_revision:7, identity_source:'inventory'}
  api.mockResolvedValueOnce(data)
  await wrapper.get('button').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('AP 实体：stable-B')
  expect(wrapper.text()).toContain('当时的区间标签：未记录')
  expect(wrapper.text()).not.toContain('查看该车同批链路')
  finish({...data,link_id:1,entity_id:'stable-A'}); await flushPromises()
  expect(wrapper.text()).not.toContain('stable-A')
  api.mockResolvedValueOnce({...data, site_id:'wrong'})
  await wrapper.get('button').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('归档记录已变化'); expect(wrapper.text()).not.toContain('stable-B')
  api.mockResolvedValueOnce({...data, resolution:'ambiguous'})
  await wrapper.get('button').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('多个身份候选'); expect(wrapper.text()).not.toContain('stable-B')
  await wrapper.setProps({siteId:'other'})
  expect(wrapper.find('button').exists()).toBe(false)
  api.mockResolvedValueOnce({...page,site_id:undefined})
  const old = await new ArchiveMeshDataAdapter().query(query)
  await wrapper.setProps({siteId:'sim',event:old.events[0]!})
  expect(wrapper.find('button').exists()).toBe(false)
  api.mockResolvedValueOnce({...page,site_id:'other'})
  await expect(new ArchiveMeshDataAdapter().query(query)).rejects.toThrow('局点已切换')
})

it('rejects a changed identity revision and discards a late context when site changes', async () => {
  const api = vi.mocked(apiRequest)
  const clock = '2026-11-10 11:11:11'
  const page = {site_id:'sim', total:1, next_cursor:null, items:[{
    id:5, snapshot_id:2, session_id:'session-A', train_id:'train', ac_time:clock,
    status:'Blocking', rssi:0, raw_reference:'raw',
  }]}
  api.mockResolvedValueOnce(page)
  const result = await new ArchiveMeshDataAdapter().query({...defaultHistoryV2Query('mesh'), site_id:'sim'})
  const wrapper = mount(Evidence, {props:{event:result.events[0]!, siteId:'sim'}})
  try {
    const anchor = {
      site_id:'sim', link_id:5, session_id:'session-A', snapshot_id:2, train_id:'train', ac_time:clock,
      resolution:'matched', entity_id:'A', section:'U/V', identity_revision:7, identity_source:'inventory',
    }
    api.mockResolvedValueOnce(anchor)
    await wrapper.get('button').trigger('click'); await flushPromises()
    const read = () => wrapper.findAll('button')[1]!.trigger('click')
    const reply = {...anchor, source_type:'AC_MESH_LINK_ARCHIVE', items:[], truncated:false}
    api.mockResolvedValueOnce({...reply, identity_revision:8})
    await read(); await flushPromises()
    expect(wrapper.text()).toContain('车辆链路范围或映射证据已变化')
    expect(wrapper.find('[aria-label="同批车辆链路"]').exists()).toBe(false)
    const link = {link_id:5, scope_status:'same_mapping'}
    for (const items of [
      [link, {...link, scope_status:'other_mapping'}],
      ...[0, -1, 1.5, '5', Number.MAX_SAFE_INTEGER + 1].map(link_id => [{...link, link_id}]),
    ]) {
      api.mockResolvedValueOnce({...reply, items})
      await read(); await flushPromises()
      expect(wrapper.get('[role="alert"]').text()).toContain('车辆链路范围或映射证据已变化')
      expect(wrapper.find('[aria-label="同批车辆链路"]').exists()).toBe(false)
    }
    api.mockResolvedValueOnce({...reply, items:[
      {link_id:5, car_end_label:null, link_status:'Blocking', rssi:0, scope_status:'same_mapping'},
    ]})
    await read(); await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    const oldContext = wrapper.get('[aria-label="同批车辆链路"]')
    expect(oldContext.text()).toContain('工程区间未确认')
    expect(oldContext.text()).toContain('未返回逐行标签证据')
    expect(oldContext.find('[role="status"]').exists()).toBe(false)
    await oldContext.get('select').setValue('unlocated')
    expect(oldContext.text()).toContain('此范围在已返回记录中没有链路观测')
    expect(oldContext.find('tbody').exists()).toBe(false)
    api.mockResolvedValueOnce({...reply, items:[
      {link_id:6, scope_status:'unlocated', section_label:null, section_label_status:'archive_label_missing',
        ap_identity_status:'archive_match_without_label'},
      {link_id:7, scope_status:'unlocated', section_label:null, section_label_status:'archive_label_missing'},
      {link_id:8, scope_status:'unlocated', section_label:null, section_label_status:'archive_label_missing',
        ap_identity_status:'unknown_future_value'},
    ]})
    await read(); await flushPromises()
    const scoped = wrapper.get('[aria-label="同批车辆链路"]')
    await scoped.get('select').setValue('unlocated')
    expect(scoped.text()).toContain('未定位（3）')
    const [confirmed, legacy, unknown] = scoped.findAll('tbody tr')
    expect(confirmed!.text()).toContain('归档 AP 身份已匹配，未记录区间标签；不计入锚点范围')
    expect(confirmed!.text()).not.toContain('同一归档 AP')
    expect(legacy!.text()).toContain('未定位，不归入此 AP 或区间标签')
    expect(unknown!.text()).toContain('未定位，不归入此 AP 或区间标签')
    api.mockResolvedValueOnce(reply)
    await read(); await flushPromises()
    expect((wrapper.get('[aria-label="同批车辆链路"] select').element as HTMLSelectElement).value).toBe('all')
    expect(wrapper.text()).toContain('显示 0 / 0 条已返回链路观测')
    let resolve!: (value:unknown)=>void
    api.mockImplementationOnce(async () => new Promise(r => { resolve = r }))
    await read()
    expect(api.mock.lastCall?.[1]?.cache).toBe('no-store')
    await wrapper.setProps({siteId:'other'})
    resolve(reply); await flushPromises()
    expect(wrapper.find('[aria-label="同批车辆链路"]').exists()).toBe(false)
    expect(wrapper.find('button').exists()).toBe(false)
  } finally { wrapper.unmount() }
})
