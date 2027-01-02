import { expect, it } from 'vitest'
import { assertTracksideApPage, assertTracksideApSummary, assertTracksideApPlacement, tracksideApPlacementPath, tracksideApPageTsv, tracksideApWorkbookQuery, tracksideApPath, tracksideApSummaryPath, tracksideApSelectionPath, assertTracksideApSelection, type TracksideApSelection } from './v2TracksideApScope'
import type { TracksideApBusinessPage, TracksideApPlacement, TracksideApInventorySummary } from './v2TracksideApScope'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const page: TracksideApBusinessPage = {
  site_id: scope.siteId, launch_id: scope.launchId, items: [], next_cursor: null,
  facts_status: 'unavailable', verified_zero_switch_observations: null,
}
it('exact scope and cursor preserve wide integer identities', () => {
  expect(tracksideApPath(scope, '9007199254740995')).toContain('after_id=9007199254740995')
  expect(() => tracksideApPath({ ...scope, siteId: Number(scope.siteId) })).toThrow()
  expect(() => assertTracksideApPage(scope, page)).not.toThrow()
  expect(() => assertTracksideApPage(scope, { ...page, site_id: '9007199254740997' })).toThrow()
  expect(() => assertTracksideApPage(scope, { ...page, verified_zero_switch_observations: 0 })).toThrow()
})

it('scopes resource totals to exact site, launch and inventory filters without cursor or online inference', () => {
  const path = new URL(tracksideApSummaryPath(scope, { apName: 'AP A', station: 'TEST station' }), 'http://loopback')
  expect(path.pathname).toBe('/api/v2/integer/catalog/trackside-ap/summary')
  expect(Object.fromEntries(path.searchParams)).toEqual({ site_id: scope.siteId, requested_launch_id: scope.launchId, ap_name: 'AP A', station: 'TEST station' })
  const summary = { site_id: scope.siteId, launch_id: scope.launchId, inventory_count: 2, planned_count: 1, assigned_station_count: 1, linked_ac_count: 0 }
  expect(() => assertTracksideApSummary(scope, summary)).not.toThrow()
  expect(() => assertTracksideApSummary(scope, { ...summary, linked_ac_count: 3 })).toThrow()
  expect(() => assertTracksideApSummary(scope, { ...summary, launch_id: 'b'.repeat(32) })).toThrow()
})

it('validates last reported state totals, real sample times and unknown planning separately', () => {
  const summary: TracksideApInventorySummary = {
    site_id: scope.siteId, launch_id: scope.launchId, inventory_count: 3, planned_count: 0,
    assigned_station_count: 3, linked_ac_count: 3, status_basis: 'last_verified_observation', status_facts: 'available',
    last_reported_online_count: 1, last_reported_offline_count: 1, unknown_count: 1,
    oldest_status_observed_at_ns: '100', newest_status_observed_at_ns: '110',
    planning_target_count: null, completion_rate: null,
  }
  expect(() => assertTracksideApSummary(scope, summary)).not.toThrow()
  for (const invalid of [
    { ...summary, unknown_count: 0 }, { ...summary, last_reported_offline_count: -1 },
    { ...summary, oldest_status_observed_at_ns: '111' }, { ...summary, newest_status_observed_at_ns: null },
    { ...summary, oldest_status_observed_at_ns: null, newest_status_observed_at_ns: null },
    { ...summary, status_facts: 'unavailable' as const }, { ...summary, planning_target_count: 0 as never },
  ]) expect(() => assertTracksideApSummary(scope, invalid)).toThrow()
  expect(() => assertTracksideApSummary(scope, { ...summary, status_facts: 'unavailable',
    last_reported_online_count: 0, last_reported_offline_count: 0, unknown_count: 3,
    oldest_status_observed_at_ns: null, newest_status_observed_at_ns: null })).not.toThrow()
})

it('uses the exact integer organization identity for same-name stations', () => {
  const url = new URL(tracksideApPath(scope, undefined, { stationId: '9007199254740995' }), 'http://loopback')
  expect(url.searchParams.get('station_id')).toBe('9007199254740995')
  expect(url.searchParams.has('station')).toBe(false)
  expect(() => tracksideApPath(scope, undefined, { station: 'same name', stationId: 1 })).toThrow()
  expect(() => tracksideApPath(scope, undefined, { stationId: Number('9007199254740995') })).toThrow()
})

it('copies real business columns with numeric power, port status, exact time and safe spreadsheet text', () => {
  const row = {
    fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'reported_ip_match', ap_optical_state: 'observed',
    lldp_observed_at_ns: '100', ap_optical_observed_at_ns: '101', updated_at: '101',
    site: '=1+1', device_name: '\t+TEST', switch_vendor: null, interface_name: 'GE1/0/1',
    link_status: null, ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'TEST\nAP', switch_rx_power: null, switch_port_status: 'module_ready',
    switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null,
  } satisfies TracksideApBusinessPage['items'][number]
  const tsv = tracksideApPageTsv([row, { ...row, ap_rx_power: -3.5, site: '"quoted' }])
  const lines = tsv.split('\r\n').map((line) => line.split('\t'))
  expect(lines.map((cells) => cells.length)).toEqual([13, 13, 13])
  expect(lines[0][8]).toBe('交换机端口报告状态')
  expect(lines[1].slice(0, 11)).toEqual(["'=1+1", "' +TEST", '未知', 'GE1/0/1', '未知', 'aa:bb:cc:dd:ee:ff', 'TEST AP', '未知', 'module_ready', '未知', '0'])
  expect(lines[1][12]).toContain('101 ns')
  expect(lines[2][0]).toBe("'\"quoted")
  expect(lines[2][10]).toBe('-3.5')
  expect(tsv).not.toContain(row.fit_ap_id)
})

it('requires exact LLDP switch/address scope and independent non-older timestamp for switch-side facts', () => {
  const row: TracksideApBusinessPage['items'][number] = {
    fit_ap_id: 5, ac_id: 3, switch_device_id: 7, switch_address_id: 9,
    planning_state: 'not_recorded', association_state: 'reported_ip_match', ap_optical_state: 'not_observed',
    lldp_observed_at_ns: '101', switch_port_observed_at_ns: '102', ap_optical_observed_at_ns: null,
    site: 'TEST', device_name: 'switch', switch_vendor: null, interface_name: 'GE1/0/1', link_status: 'UP',
    ap_mac: null, ap_name: 'AP', switch_rx_power: 0, switch_optical_status: null, ap_rx_power: null,
    ap_optical_status: null, updated_at: '102',
  }
  const current: TracksideApBusinessPage = { ...page, facts_status: 'available', verified_zero_switch_observations: 0, items: [row] }
  expect(() => assertTracksideApPage(scope, current)).not.toThrow()
  const statusOnly = { ...row, link_status: null, switch_rx_power: null, switch_port_status: 'no_module', updated_at: '102' }
  expect(() => assertTracksideApPage(scope, { ...current, items: [statusOnly] })).not.toThrow()
  expect(() => assertTracksideApPage(scope, { ...current, items: [{ ...statusOnly, switch_optical_status: 'no_module' }] })).not.toThrow()
  // Business time is exactly the newest independently displayed observation,
  // never a later archive confirmation or unrelated collection time.
  for (const updated_at of ['100', '103', null]) {
    expect(() => assertTracksideApPage(scope, {...current, items:[{...row, updated_at}]})).toThrow()
  }
  const independent = {...row, ap_optical_state:'observed' as const, ap_optical_observed_at_ns:'104', ap_rx_power:-7.5}
  expect(() => assertTracksideApPage(scope, {...current,items:[{...independent, updated_at:'104'}]})).not.toThrow()
  expect(() => assertTracksideApPage(scope, {...current,items:[independent]})).toThrow()
  const confirmed={...row,switch_vendor:'Verified vendor',switch_vendor_source:'USER_CONFIRMED' as const,switch_vendor_updated_at_ns:'500'}
  expect(()=>assertTracksideApPage(scope,{...current,items:[confirmed]})).not.toThrow()
  expect(tracksideApPageTsv([confirmed]).split('\r\n')[1].split('\t')[2]).toBe('Verified vendor')
  expect(()=>assertTracksideApPage(scope,{...current,items:[{...confirmed,switch_vendor_source:null}]})).toThrow()
  expect(()=>assertTracksideApPage(scope,{...current,items:[{...confirmed,switch_vendor_updated_at_ns:'0'}]})).toThrow()
  expect(()=>assertTracksideApPage(scope,{...current,items:[{...confirmed,switch_device_id:null}]})).toThrow()

  for (const bad of [
    { ...row, switch_port_observed_at_ns: null }, { ...row, switch_port_observed_at_ns: '100' },
    { ...row, switch_address_id: null }, { ...row, link_status: 'arbitrary' },
    { ...row, updated_at: '101' }, { ...row, switch_rx_power: null, link_status: null },
  ]) expect(() => assertTracksideApPage(scope, { ...current, items: [bad] })).toThrow()
  expect(tracksideApPageTsv([row]).split('\r\n')[1].split('\t').slice(4, 8)).toEqual(['UP', '未知', 'AP', '0'])
})

it('preserves explicit organization and rail placement identities and rejects guessed endpoint matches', () => {
  const org = { org_id: '9007199254740995', name: 'Group', kind: 'other' as const }
  const filter = new URL(tracksideApSummaryPath(scope, { organizationId: org.org_id, includeDescendants: true }), 'http://loopback')
  expect(filter.searchParams.get('organization_id')).toBe(org.org_id)
  expect(filter.searchParams.get('include_descendants')).toBe('1')
  expect(() => tracksideApPath(scope, undefined, { organizationId: org.org_id, stationId: 1 })).toThrow()
  expect(() => tracksideApPath(scope, undefined, { includeDescendants: true })).toThrow()
  expect(tracksideApPlacementPath(scope, '9007199254740997', '9007199254740998')).toContain('fit_ap_id=9007199254740997')
  const placement: TracksideApPlacement = {
    site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: '9007199254740997', ap_name: 'AP',
    organization: org, planning_count: 1, next_cursor: null, items: [{
      segment_id: 5, from_organization: { org_id: 6, name: 'A', kind: 'station' },
      to_organization: { org_id: 7, name: 'B', kind: 'station' }, direction: 'up', organization_relation: 'not_endpoint',
    }],
  }
  expect(() => assertTracksideApPlacement(scope, placement.fit_ap_id, placement)).not.toThrow()
  expect(() => assertTracksideApPlacement(scope, placement.fit_ap_id, { ...placement, items: [
    { ...placement.items[0], organization_relation: 'endpoint' },
  ] })).toThrow('关系无效')
  expect(() => assertTracksideApPlacement(scope, placement.fit_ap_id, { ...placement, planning_count: 2 })).toThrow('分页不完整')
  expect(() => assertTracksideApPlacement({ ...scope, launchId: 'b'.repeat(32) }, placement.fit_ap_id, placement)).toThrow()
})

it('validates whole organization scope, role, stable targets and exact ready count without widening scope', () => {
  const binding = {siteId:'9007199254740993',launchId:'a'.repeat(32)}
  const filter = {organizationId:'9007199254740995',includeDescendants:true}
  const value: TracksideApSelection = {site_id:binding.siteId,launch_id:binding.launchId,organization_id:filter.organizationId,
    organization_name:'Station',include_descendants:true,role:'BACKUP',target_count:1,ready_count:1,preview_fingerprint:'a'.repeat(64),
    items:[{device_id:'9007199254740996',name:'AP',organization_name:'Subgroup',ac_id:'5',address_id:'6',address:'192.0.2.1',state:'ready'}]}
  expect(tracksideApSelectionPath(binding, filter, 'BACKUP')).toContain('include_descendants=1&role=BACKUP')
  expect(() => tracksideApSelectionPath(binding, {}, 'PRIMARY')).toThrow()
  expect(() => assertTracksideApSelection(binding,filter,'BACKUP',value)).not.toThrow()
  for (const bad of [{...value,launch_id:'b'.repeat(32)}, {...value,role:'PRIMARY' as const}, {...value,target_count:2},
    {...value,ready_count:0}, {...value,preview_fingerprint:'invalid'}, {...value,items:[{...value.items[0],address_id:null}]},
    {...value,target_count:2,ready_count:2,items:[value.items[0],value.items[0]]}]) {
    expect(() => assertTracksideApSelection(binding,filter,'BACKUP',bad)).toThrow()
  }
})

it('binds observed-state workbook filters to a nonempty explicit inventory scope', () => {
  expect(tracksideApWorkbookQuery(scope,{filters:{organizationId:'12',includeDescendants:true},
    opticalState:'not_observed',associationState:'ambiguous'})).toEqual({
    site_id:scope.siteId,requested_launch_id:scope.launchId,organization_id:'12',include_descendants:'1',
    optical_state:'not_observed',association_state:'ambiguous',mode:'filtered',
  })
  expect(()=>tracksideApWorkbookQuery(scope,{filters:{},opticalState:'not_observed'})).toThrow()
  expect(()=>tracksideApWorkbookQuery(scope,{filters:{station:'A'},opticalState:'offline' as never})).toThrow()
})

it('binds reports to a validated optical Settings version when the page provides one', () => {
  const version = 'e'.repeat(64)
  expect(() => assertTracksideApPage(scope, { ...page, optical_threshold_dbm: -7.5, optical_settings_version: version })).not.toThrow()
  expect(() => assertTracksideApPage(scope, { ...page, optical_threshold_dbm: -7.5 })).toThrow()
  expect(() => assertTracksideApPage(scope, { ...page, optical_settings_version: 'bad' })).toThrow()
  expect(tracksideApWorkbookQuery(scope, { ids: [7] }, version)).toMatchObject({
    mode: 'selected', selected_ids: '7', expected_optical_settings_version: version,
  })
  expect(tracksideApWorkbookQuery(scope, { filters: { apName: 'AP' } }, version)).toMatchObject({
    mode: 'filtered', ap_name: 'AP', expected_optical_settings_version: version,
  })
  expect(tracksideApWorkbookQuery(scope, { ids: [7] })).not.toHaveProperty('expected_optical_settings_version')
  expect(tracksideApWorkbookQuery(scope, { ids: [7] }, null)).toMatchObject({
    mode: 'selected', selected_ids: '7', expected_optical_settings_version: 'none',
  })
  expect(tracksideApWorkbookQuery(scope, { filters: { apName: 'AP' } }, null)).toMatchObject({
    mode: 'filtered', ap_name: 'AP', expected_optical_settings_version: 'none',
  })
  expect(tracksideApWorkbookQuery(scope, { filters: {}, opticalAnomalyOnly: true }, version)).toMatchObject({
    mode: 'filtered', optical_anomaly_only: '1', expected_optical_settings_version: version,
  })
  expect(() => tracksideApWorkbookQuery(scope, { filters: {}, opticalAnomalyOnly: true }, null)).toThrow()
})

it('carries global trackside search into paging and workbook scopes',()=>{
  const pageQuery=new URL(tracksideApPath(scope,undefined,{query:'  GE1/0/1  '}),'http://localhost').searchParams
  expect(pageQuery.get('query')).toBe('GE1/0/1')
  expect(tracksideApWorkbookQuery(scope,{filters:{},query:'aa:bb:cc:dd:ee:ff'})).toMatchObject({
    site_id:scope.siteId,requested_launch_id:scope.launchId,query:'aa:bb:cc:dd:ee:ff',mode:'filtered',
  })
  expect(()=>tracksideApPath(scope,undefined,{query:'x'.repeat(201)})).toThrow()
})

it('uses the same evidence filters for native page queries and validates scanned coverage and exact matching rows',()=>{
  const row:TracksideApBusinessPage['items'][number]={
    fit_ap_id:3,ac_id:null,planning_state:'not_recorded',association_state:'not_observed',ap_optical_state:'not_observed',
    lldp_observed_at_ns:null,ap_optical_observed_at_ns:null,updated_at:null,site:null,device_name:null,switch_vendor:null,
    interface_name:null,link_status:null,ap_mac:null,ap_name:'Unknown AP',switch_rx_power:null,switch_optical_status:null,
    ap_rx_power:null,ap_optical_status:null
  }
  const filters={opticalState:'not_observed' as const,associationState:'not_observed' as const}
  const query=new URL(tracksideApPath(scope,undefined,{...filters,organizationId:8}),'http://localhost').searchParams
  expect(query.get('optical_state')).toBe('not_observed')
  expect(query.get('association_state')).toBe('not_observed')
  const result={...page,items:[row],facts_status:'available' as const,verified_zero_switch_observations:0,scanned_count:45}
  expect(()=>assertTracksideApPage(scope,result,undefined,filters)).not.toThrow()
  expect(()=>assertTracksideApPage(scope,{...result,scanned_count:0},undefined,filters)).toThrow()
  expect(()=>assertTracksideApPage(scope,{...result,next_cursor:3},undefined,filters)).toThrow()
  expect(()=>assertTracksideApPage(scope,result,undefined,{...filters,opticalState:'ambiguous'})).toThrow()
  expect(new URL(tracksideApPath(scope,undefined,{planningState:'not_recorded'}),'http://localhost').searchParams.get('planning_state')).toBe('not_recorded')
  expect(tracksideApWorkbookQuery(scope,{filters:{},planningState:'not_recorded'})).toEqual({
    site_id:scope.siteId,requested_launch_id:scope.launchId,planning_state:'not_recorded',mode:'filtered',
  })
  expect(()=>assertTracksideApPage(scope,result,undefined,{planningState:'not_recorded'})).not.toThrow()
  expect(()=>assertTracksideApPage(scope,result,undefined,{planningState:'segment_recorded'})).toThrow()
  expect(()=>tracksideApPath(scope,undefined,{planningState:'unplanned_online' as never})).toThrow()
  expect(()=>tracksideApWorkbookQuery(scope,{filters:{},planningState:'invalid' as never})).toThrow()
})

it('keeps optical abnormal filtering page-only and verifies the existing business predicate', () => {
  const row: TracksideApBusinessPage['items'][number] = {
    fit_ap_id: 5, ac_id: 3, planning_state: 'not_recorded', association_state: 'reported_ip_match',
    ap_optical_state: 'observed', lldp_observed_at_ns: '101', ap_optical_observed_at_ns: '102',
    switch_device_id: 7, switch_address_id: 9, switch_port_observed_at_ns: '102', site: 'TEST',
    device_name: 'switch', switch_vendor: null, interface_name: 'GE1/0/1', link_status: 'UP',
    ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'AP', switch_rx_power: -8, switch_optical_status: 'abnormal',
    ap_rx_power: -6, ap_optical_status: null,
    optical_abnormal: true, updated_at: '102',
  }
  const result = { ...page, facts_status: 'available' as const, verified_zero_switch_observations: 0,
    items: [row], scanned_count: 2 }
  const query = new URL(tracksideApPath(scope, undefined, { opticalAnomalyOnly: true }), 'http://localhost').searchParams
  expect(query.get('optical_anomaly_only')).toBe('1')
  expect(() => assertTracksideApPage(scope, result, undefined, { opticalAnomalyOnly: true })).not.toThrow()
  expect(() => assertTracksideApPage(scope, { ...result, items: [{ ...row, optical_abnormal: false }] }, undefined,
    { opticalAnomalyOnly: true })).toThrow()
  expect(() => assertTracksideApPage(scope, { ...result, facts_status: 'unavailable' }, undefined,
    { opticalAnomalyOnly: true })).toThrow()
})
