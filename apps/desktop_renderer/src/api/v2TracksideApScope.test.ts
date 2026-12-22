import { expect, it } from 'vitest'
import { assertTracksideApPage, tracksideApPath } from './v2TracksideApScope'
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
