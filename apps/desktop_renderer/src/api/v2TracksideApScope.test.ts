import { expect, it } from 'vitest'
import { assertTracksideApReportedPage, tracksideApReportedStatesPath, type TracksideApReportedPage, assertTracksideApPage, assertTracksideApSummary, assertTracksideApPlacement, tracksideApPlacementPath, tracksideApPageTsv, tracksideApWorkbookQuery, tracksideApPath, tracksideApSummaryPath, tracksideApSelectionPath, assertTracksideApSelection, type TracksideApSelection } from './v2TracksideApScope'
import type { TracksideApBusinessPage, TracksideApPlacement } from './v2TracksideApScope'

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

it('uses the exact integer organization identity for same-name stations', () => {
  const url = new URL(tracksideApPath(scope, undefined, { stationId: '9007199254740995' }), 'http://loopback')
  expect(url.searchParams.get('station_id')).toBe('9007199254740995')
  expect(url.searchParams.has('station')).toBe(false)
  expect(() => tracksideApPath(scope, undefined, { station: 'same name', stationId: 1 })).toThrow()
  expect(() => tracksideApPath(scope, undefined, { stationId: Number('9007199254740995') })).toThrow()
})

it('copies only 12 real business columns with numeric power, exact time and safe spreadsheet text', () => {
  const row = {
    fit_ap_id: '9007199254740995', ac_id: 3, planning_state: 'not_recorded', association_state: 'reported_ip_match', ap_optical_state: 'observed',
    lldp_observed_at_ns: '100', ap_optical_observed_at_ns: '101', updated_at: '101',
    site: '=1+1', device_name: '\t+TEST', switch_vendor: null, interface_name: 'GE1/0/1',
    link_status: null, ap_mac: 'aa:bb:cc:dd:ee:ff', ap_name: 'TEST\nAP', switch_rx_power: null,
    switch_optical_status: null, ap_rx_power: 0, ap_optical_status: null,
  } satisfies TracksideApBusinessPage['items'][number]
  const tsv = tracksideApPageTsv([row, { ...row, ap_rx_power: -3.5, site: '"quoted' }])
  const lines = tsv.split('\r\n').map((line) => line.split('\t'))
  expect(lines.map((cells) => cells.length)).toEqual([12, 12, 12])
  expect(lines[0][11]).toBe('业务更新时间')
  expect(lines[1].slice(0, 11)).toEqual(["'=1+1", "' +TEST", '未知', 'GE1/0/1', '未知', 'aa:bb:cc:dd:ee:ff', 'TEST AP', '未知', '未知', '0', '未知'])
  expect(lines[1][11]).toContain('101 ns')
  expect(lines[2][0]).toBe("'\"quoted")
  expect(lines[2][9]).toBe('-3.5')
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
    organization_name:'Station',include_descendants:true,role:'BACKUP',target_count:1,ready_count:1,
    items:[{device_id:'9007199254740996',name:'AP',organization_name:'Subgroup',ac_id:'5',address_id:'6',address:'192.0.2.1',state:'ready'}]}
  expect(tracksideApSelectionPath(binding, filter, 'BACKUP')).toContain('include_descendants=1&role=BACKUP')
  expect(() => tracksideApSelectionPath(binding, {}, 'PRIMARY')).toThrow()
  expect(() => assertTracksideApSelection(binding,filter,'BACKUP',value)).not.toThrow()
  for (const bad of [{...value,launch_id:'b'.repeat(32)}, {...value,role:'PRIMARY' as const}, {...value,target_count:2},
    {...value,ready_count:0}, {...value,items:[{...value.items[0],address_id:null}]},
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
})


it('accepts a global exact reported switch/interface/MAC search and binds the same scoped workbook',()=>{
  const filter={reportedQuery:'AABB.CCDD.EEFF'}
  expect(new URL(tracksideApPath(scope,undefined,filter),'http://localhost').searchParams.get('reported_query')).toBe(filter.reportedQuery)
  expect(tracksideApWorkbookQuery(scope,{filters:{},...filter})).toEqual({site_id:scope.siteId,requested_launch_id:scope.launchId,
    reported_query:filter.reportedQuery,mode:'filtered'})
  expect(()=>tracksideApWorkbookQuery(scope,{filters:{},reportedQuery:'  '})).toThrow()
  expect(()=>assertTracksideApPage(scope,{...page,scanned_count:80},undefined,{reportedQuery:'does not match'})).toThrow()
})

it('validates whole-resource AC report counts, exact cursor and unknown evidence',()=>{
  const report:TracksideApReportedPage={site_id:scope.siteId,launch_id:scope.launchId,
    inventory_count:3,reported_count:1,counts:{running:1,offline:0,other_known:0,unknown:2},
    first_observed_at_ns:'100',last_observed_at_ns:'100',next_cursor:null,items:[
      {fit_ap_id:3,ap_name:'Known',station:'station',ac_id:1,state:'running',reason:'reported',
        observed_at_ns:'100',ac_address_id:2,ac_role:'PRIMARY',ac_address:'192.0.2.50'},
      {fit_ap_id:4,ap_name:'Unknown',station:null,ac_id:null,state:'unknown',reason:'unlinked',
        observed_at_ns:null,ac_address_id:null,ac_role:null,ac_address:null}]}
  expect(new URL(tracksideApReportedStatesPath(scope,{apName:'AP'},'3'),'http://localhost').searchParams.get('after_id')).toBe('3')
  expect(()=>assertTracksideApReportedPage(scope,report)).not.toThrow()
  expect(()=>assertTracksideApReportedPage(scope,{...report,counts:{running:0,offline:1,other_known:0,unknown:2}})).toThrow()
  expect(()=>assertTracksideApReportedPage(scope,{...report,items:[report.items[0],{...report.items[1],state:'offline'}]})).toThrow()
  expect(()=>assertTracksideApReportedPage(scope,{...report,first_observed_at_ns:'101'})).toThrow()
})


it('binds optical anomaly selection and workbook to the same explicit finite Rx threshold',()=>{
  const filter={rxThresholdDbm:-13.99,opticalAnomalyOnly:true}
  const query=new URL(tracksideApPath(scope,undefined,filter),'http://localhost').searchParams
  expect(query.get('rx_threshold_dbm')).toBe('-13.99')
  expect(query.get('optical_anomaly_only')).toBe('1')
  expect(tracksideApWorkbookQuery(scope,{filters:{},...filter})).toEqual({site_id:scope.siteId,requested_launch_id:scope.launchId,mode:'filtered',
    rx_threshold_dbm:'-13.99',optical_anomaly_only:'1'})
  expect(tracksideApWorkbookQuery(scope,{ids:[1],rxThresholdDbm:-13.99}).rx_threshold_dbm).toBe('-13.99')
  expect(()=>tracksideApPath(scope,undefined,{opticalAnomalyOnly:true})).toThrow()
  expect(()=>tracksideApPath(scope,undefined,{rxThresholdDbm:Infinity})).toThrow()
  expect(()=>assertTracksideApPage(scope,{...page,rx_threshold_dbm:-14},undefined,{rxThresholdDbm:-13.99})).toThrow()
})
