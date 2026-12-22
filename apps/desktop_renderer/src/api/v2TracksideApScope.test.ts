import { expect, it } from 'vitest'
import { assertTracksideApPage, assertTracksideApSummary, tracksideApPageTsv, tracksideApPath, tracksideApSummaryPath } from './v2TracksideApScope'
import type { TracksideApBusinessPage } from './v2TracksideApScope'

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
