import { expect,it } from 'vitest'
import { historyObservationKey, observationPageMarkers, observationMarkerDomain, observedPageWindow, aroundObservedTime, sameReplayTarget } from './nativeHistoryPageNavigation'
import type { MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import type { HistoryIndexItem } from '../../api/v2IntegerHistoryIndex'

const row:HistoryIndexItem={session_id:'9007199254740993',run_id:null,sequence:0,task_id:6,capture_launch_id:'b'.repeat(32),source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:'2026-12-21T08:00:01.123+08:00',received_utc:'2026-12-21T00:00:01.123Z',vehicle_location:{status:'UNLOCATED',vehicle_id:null,fleet_code:null}}
it('keeps same-time 64-bit distinct observations and real receive semantics, no inferred loss or severity',()=>{
  const other={...row,session_id:'9007199254740994'}
  const events=observationPageMarkers('QUICK_PING',[row,other],[])
  expect(events.map(event=>event.event_id)).toEqual([historyObservationKey(row,'QUICK_PING'),historyObservationKey(other,'QUICK_PING')])
  expect(events[0]!.event_id).not.toBe(events[1]!.event_id)
  expect(events.every(event=>event.timestamp===row.received_utc && event.time_semantic==='receive_time' && event.severity==='info')).toBe(true)
  expect(events.every(event=>event.details===undefined)).toBe(true)
  const domain=observationMarkerDomain(events)!
  expect(Date.parse(domain.end)-Date.parse(domain.start)).toBe(2000)
  expect(observationMarkerDomain([])).toBeUndefined()
})

it('keeps exact Syslog identity even where the visual millisecond marker overlaps',()=>{
  const ns=BigInt(Date.parse(row.received_utc))*1_000_000n
  const log:MappedSyslogFact={received_ns:String(ns+1n),session_id:8,raw_stream_id:9,sequence:1,run_id:4,segment_id:5,transport:'TCP',source_ip:'10.0.0.3',source_port:514,parse_state:'PARSED',format:'RFC5424',priority:1,message:'observed',reported_time_text:null,device_time_with_offset:null,device_id:17,address_id:13,mapping_state:'MAPPED'}
  const markers=observationPageMarkers('SYSLOG',[],[log,{...log,received_ns:String(ns+2n),sequence:2}])
  expect(markers.map(marker=>marker.timestamp)).toEqual([row.received_utc,row.received_utc])
  expect(markers[0]!.event_id).not.toBe(markers[1]!.event_id)
  expect(markers.every(marker=>marker.severity==='info' && marker.time_semantic==='receive_time')).toBe(true)
})

const scope={siteId:'19',launchId:'a'.repeat(32),kind:'QUICK_PING' as const,deviceId:'17',addressId:'13',role:'BACKUP' as const,from:'2026-12-21T00:00:00.000Z',before:'2026-12-21T00:15:00.000Z'}
it('drills down actual page times and observed anchor only within the prior successful range',()=>{
  const events=observationPageMarkers('QUICK_PING',[row,{...row,received_utc:'2026-12-21T00:00:10.123Z'}],[])
  expect(observedPageWindow(scope,events)).toEqual({from:row.received_utc,before:'2026-12-21T00:00:10.124Z'})
  expect(aroundObservedTime(scope,row.received_utc,30_000)).toEqual({from:scope.from,before:'2026-12-21T00:00:31.123Z'})
  expect(aroundObservedTime(scope,scope.before,300_000)).toBeUndefined()
  expect(observedPageWindow({...scope,from:row.received_utc,before:'2026-12-21T00:00:10.124Z'},events)).toBeUndefined()
  expect(sameReplayTarget(scope,{...scope,from:row.received_utc})).toBe(true)
  expect(sameReplayTarget(scope,{...scope,role:'PRIMARY'})).toBe(false)
  expect(sameReplayTarget(scope,{...scope,launchId:'b'.repeat(32)})).toBe(false)
  expect(sameReplayTarget(scope,{...scope,siteId:'20'})).toBe(false)
})
