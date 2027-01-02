import { expect, it } from 'vitest'
import { nearbyHistoryDisplay, nearbyHistorySelection, nearbySyslogSelection, nearbySyslogDelta, lossSideSyslogSelection } from './nativeHistoryNeighbors'
import type { HistoryIndexItem, HistorySelection } from '../../api/v2IntegerHistoryIndex'

const selection: HistorySelection = {siteId:'19', launchId:'a'.repeat(32), kind:'QUICK_PING', deviceId:'17', addressId:'13', role:'BACKUP', from:'2026-12-21T00:00:00.000Z', before:'2026-12-21T00:00:10.000Z'}
const anchor: HistoryIndexItem = {session_id:'9007199254740993',run_id:null, sequence:0,task_id:6,capture_launch_id:'b'.repeat(32),source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:'2026-12-21T08:00:01.123+08:00',received_utc:'2026-12-21T00:00:01.123Z',vehicle_location:{status:'UNLOCATED',vehicle_id:null,fleet_code:null}}
it('clips real ±5s to exact selected approved device/address/role and rejects stale target', () => {
  expect(nearbyHistorySelection(selection,anchor)).toEqual({...selection,from:selection.from,before:'2026-12-21T00:00:06.124Z'})
  expect(() => nearbyHistorySelection(selection,{...anchor,role:'PRIMARY'})).toThrow()
  expect(() => nearbyHistorySelection(selection,{...anchor,received_utc:selection.before})).toThrow()
})
it('distinguishes same-timestamp distinct 64-bit event identities and displays actual relative receive times', () => {
  expect(nearbyHistoryDisplay(selection, anchor, anchor)).toEqual({selected:true,deltaMs:0})
  expect(nearbyHistoryDisplay(selection,anchor,{...anchor,session_id:'9007199254740994'})).toEqual({selected:false,deltaMs:0})
  expect(nearbyHistoryDisplay(selection,anchor,{...anchor,received_utc:'2026-12-21T00:00:00.123Z'})).toEqual({selected:false,deltaMs:-1000})
})

it('clips each side independently and does not request an empty or out-of-range interval', () => {
  const safe = {siteId:selection.siteId,launchId:selection.launchId,kind:'SYSLOG',deviceId:'17',addressId:'13'}
  expect(lossSideSyslogSelection(selection,anchor.received_utc,'before')).toEqual({...safe,from:selection.from,before:anchor.received_utc})
  expect(lossSideSyslogSelection(selection,'2026-12-21T00:00:08.000Z','after')).toEqual({...safe,from:'2026-12-21T00:00:08.000Z',before:selection.before})
  expect(lossSideSyslogSelection(selection,selection.from,'before')).toBeUndefined()
  expect(lossSideSyslogSelection(selection,selection.before,'after')).toBeUndefined()
})

it('joins Syslog only by identical saved device/address and time, without manufacturing its role', () => {
  expect(nearbySyslogSelection(selection,anchor)).toEqual({siteId:selection.siteId,launchId:selection.launchId,kind:'SYSLOG',deviceId:selection.deviceId,addressId:selection.addressId,from:selection.from,before:'2026-12-21T00:00:06.123Z'})
  const ns = BigInt(Date.parse(anchor.received_utc))*1_000_000n
  expect(nearbySyslogDelta(anchor,String(ns-1n))).toBe('-0.000001 ms')
  expect(nearbySyslogDelta(anchor,String(ns+1_500_001n))).toBe('+1.500001 ms')
  expect(nearbySyslogDelta(anchor,String(ns))).toBe('0 ms')
})
