import {afterEach,expect,it,vi} from 'vitest'
import {readLiveLossGroups} from './v2UnattendedLiveGroups'
import type {IntegerUnattendedLiveTarget} from './v2IntegerUnattended'
const scope={siteId:'9',launchId:'a'.repeat(32)}
const targets:IntegerUnattendedLiveTarget[]=[
 {device_id:9,address_id:8,address:'192.0.2.8',role:'PRIMARY',kind:'QUICK_PING'},
 {device_id:1,address_id:2,address:'192.0.2.2',role:'BACKUP',kind:'HEARTBEAT'},
 {device_id:1,address_id:2,address:'192.0.2.2',role:'BACKUP',kind:'QUICK_PING'},
]
const end=1800000000000,start=end-60000
const page={model:'netconsole-v2-integer',schema_version:1,site_id:9,launch_id:scope.launchId,coverage:'COMMITTED_LOCAL_SOURCE_FACTS_ONLY',start_ms:start,end_ms:end,
 group_page:1,group_total:2,more_groups:false,groups:[
 {device_id:1,address_id:2,address:'192.0.2.2',role:'BACKUP',sources:[
 {kind:'HEARTBEAT',status:'READY',observed:0,lost:0,event_total:0,events:[]},
 {kind:'QUICK_PING',status:'READY',observed:2,lost:1,event_total:1,events:[{first_ms:start+1,last_loss_ms:start+1,recovered_ms:start+2,lost:1}]},
 ]},
 {device_id:9,address_id:8,address:'192.0.2.8',role:'PRIMARY',sources:[{kind:'QUICK_PING',status:'UNAVAILABLE',observed:null,lost:null,event_total:null,events:[]}]}
 ]}
const response=(value:unknown)=>new Response(JSON.stringify(value),{headers:{'Content-Type':'application/json'}})
afterEach(()=>vi.unstubAllGlobals())
it('groups exact addresses and retains source-specific observed versus unavailable statistics',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>response(page)))
 const result=await readLiveLossGroups(scope,targets,60,1,end,new AbortController().signal)
 expect(result.groups[0]?.sources[0]?.observed).toBe(0)
 expect(result.groups[1]?.sources[0]?.observed).toBe(null)
})
it.each([{...page,group_total:3},{...page,groups:[{...page.groups[0],role:'PRIMARY'},page.groups[1]]},
 {...page,groups:[page.groups[0],{...page.groups[1],sources:[{kind:'QUICK_PING',status:'UNAVAILABLE',observed:0,lost:0,event_total:0,events:[]}]}]}])('rejects altered scope or invented zero measurements',async(value)=>{
 vi.stubGlobal('fetch',vi.fn(async()=>response(value)))
 await expect(readLiveLossGroups(scope,targets,60,1,end,new AbortController().signal)).rejects.toThrow('实时')
})
it('checks deterministic next IP page against the still-selected plan and fixed anchor',async()=>{
 const plan:IntegerUnattendedLiveTarget[]=Array.from({length:5},(_,i)=>({device_id:i+1,address_id:i+10,address:'192.0.2.'+(i+10),role:'PRIMARY',kind:'QUICK_PING'}))
 const result={...page,group_page:2,group_total:5,groups:[{...plan[4],sources:[{kind:'QUICK_PING',status:'READY',observed:0,lost:0,event_total:0,events:[]}]}]}
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(result));vi.stubGlobal('fetch',fetchMock)
 expect((await readLiveLossGroups(scope,plan,60,2,end,new AbortController().signal)).groups).toHaveLength(1)
 const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.searchParams.get('group_page')).toBe('2')
 expect(url.searchParams.get('anchor_end_ms')).toBe(String(end))
})
