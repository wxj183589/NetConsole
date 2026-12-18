// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import RailHistoryV2View from './RailHistoryV2View.vue'
import { clearSiteContext, setActiveSiteContext } from '../../stores/siteContext'
import { apiRequest } from '../../api/client'
vi.mock('../../api/client', async orig => ({
  ...await orig<typeof import('../../api/client')>(), apiRequest: vi.fn(), getHealth: vi.fn(async () => ({data_root:'isolated'})),
}))
it('opens the actual mesh archive event table and inspects only the selected record on demand', async () => {
  const requests: string[] = []
  const row = {id:9, snapshot_id:3, session_id:'S', train_id:'train-Q', status:'Blocking', ac_time:'2026-11-20 11:11:11',raw_reference:'raw.log',rssi:0}
  vi.mocked(apiRequest).mockImplementation(async url => {
    if (url.includes('/archive/links/')) {
      requests.push(url)
      return {link_id:9, snapshot_id:3, session_id:'S', site_id:'sim', train_id:'train-Q', ac_time:row.ac_time, resolution:'matched', entity_id:'ap-Q', identity_source:'index', identity_revision:4, section:'A/B'}
    }
    if (url.includes('/archive/links?')) return {site_id:'sim',items:[row], total:1, next_cursor:null}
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
    await w.get('select[aria-label="数据源"]').setValue('archive'); await flushPromises()
    await w.get('.track-toolbar-actions button').trigger('click'); await flushPromises()
    await w.get('.events-panel .observation').trigger('click'); await flushPromises()
    expect(requests).toEqual([])
    await w.get('[aria-label="归档 AP 身份证据"] button').trigger('click'); await flushPromises()
    expect(requests).toHaveLength(1); expect(requests[0]).toContain('links/9/ap-evidence?')
    expect(w.text()).toContain('AP 实体：ap-Q'); expect(w.text()).toContain('当时的区间标签：A/B')
  } finally { w.unmount(); clearSiteContext() }
})
