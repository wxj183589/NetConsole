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
