import {afterEach,expect,it,vi} from 'vitest'
import {historyPlacementContains,readHistoryLocations,readHistoryLocationDevices,readHistoryLocationAddresses} from './v2HistoryLocationScope'
const scope={siteId:'8',launchId:'a'.repeat(32)}
const binding={site_id:8,launch_id:scope.launchId,evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY'}
const location={kind:'SEGMENT' as const,id:'5',label:'A → B'}
const locations={...binding,stations:[{org_id:1,name:'A'},{org_id:2,name:'B'}],segments:[{segment_id:5,from_org_id:1,to_org_id:2,direction:'UP'}]}
const devices={...binding,kind:'SEGMENT',location_id:5,items:[{device_id:12,name:'AP-A',kind:'fit_ap',org_id:1,retired:false}],has_more:false,next_cursor:null}
const response=(value:unknown)=>new Response(JSON.stringify(value),{headers:{'Content-Type':'application/json'}})
afterEach(()=>vi.unstubAllGlobals())

it('verifies the requested temporal station scope and the placement evidence cutoff', async () => {
  const station = { kind:'STATION' as const, id:'1', label:'A' }
  const moment = new Date('2026-12-21T12:00:00Z')
  const opened = new Date('2026-12-21T00:00:00Z')
  const verified = new Date('2026-12-22T00:00:00Z')
  const ns = (date:Date) => String(BigInt(date.getTime()) * 1_000_000n)
  const item = { ...devices.items[0], kind:'switch', placement_from_ns:ns(opened), placement_until_ns:null,
    placement_verified_through_ns:ns(verified) }
  const page = { ...devices, evidence:'RECORDED_STATION_ASSIGNMENT_AT_TIME', at:moment.toISOString(),
    kind:'STATION', location_id:1, items:[item] }
  const request = { at:moment.toISOString(), signal:new AbortController().signal }
  const fetchMock = vi.fn().mockResolvedValueOnce(response(page)).mockResolvedValueOnce(response({ ...page, at: opened.toISOString() }))
  vi.stubGlobal('fetch', fetchMock)
  expect((await readHistoryLocationDevices(scope,station,request)).items).toEqual([item])
  expect(new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost').searchParams.get('at')).toBe(request.at)
  await expect(readHistoryLocationDevices(scope,station,request)).rejects.toThrow('范围')
  expect(historyPlacementContains(item,opened,verified)).toBe(true)
  expect(historyPlacementContains(item,opened,new Date(verified.getTime()+1))).toBe(false)
})
it('uses registered station names and actual explicit segment direction; filters device page exactly',async()=>{
 const fetchMock=vi.fn().mockResolvedValueOnce(response(locations)).mockResolvedValueOnce(response(devices));vi.stubGlobal('fetch',fetchMock)
 const controller=new AbortController()
 expect((await readHistoryLocations(scope,controller.signal)).at(-1)).toEqual({kind:'SEGMENT',id:'5',label:'区间 · A → B · 上行'})
 expect((await readHistoryLocationDevices(scope,location,{signal:controller.signal})).items).toEqual(devices.items)
 const url=new URL(String(fetchMock.mock.calls[1]?.[0]),'http://localhost')
 expect(Object.fromEntries(url.searchParams)).toMatchObject({site_id:'8',requested_launch_id:scope.launchId,kind:'SEGMENT',location_id:'5',limit:'100'})
})
it('rejects a device of another kind in an explicit segment and a changed site',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>response({...devices,items:[{...devices.items[0],kind:'mr'}]})))
 await expect(readHistoryLocationDevices(scope,location,{signal:new AbortController().signal})).rejects.toThrow('身份')
 vi.stubGlobal('fetch',vi.fn(async()=>response({...locations,site_id:9})))
 await expect(readHistoryLocations(scope,new AbortController().signal)).rejects.toThrow('局点')
})

it('checks exact registered address scope, role, monotonic cursor and segment device kind',async()=>{
  const item={address_id:11,device_id:12,name:'AP-A',kind:'fit_ap',retired:false,role:'BACKUP',address:'192.0.2.32',address_closed:false}
  const page={...binding,kind:'SEGMENT',location_id:5,role:'BACKUP',items:[item],has_more:false,next_cursor:null}
  const fetchMock=vi.fn().mockResolvedValueOnce(response(page));vi.stubGlobal('fetch',fetchMock)
  const request={role:'BACKUP' as const,afterId:10,signal:new AbortController().signal}
  expect((await readHistoryLocationAddresses(scope,location,request)).items).toEqual([item])
  const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
  expect(Object.fromEntries(url.searchParams)).toMatchObject({kind:'SEGMENT',location_id:'5',limit:'32',role:'BACKUP',after_id:'10'})
  for(const wrong of [{...item,role:'PRIMARY'},{...item,kind:'mr'},{...item,address_id:10},{...item,address_closed:undefined}]){
    vi.stubGlobal('fetch',vi.fn(async()=>response({...page,items:[wrong]})))
    await expect(readHistoryLocationAddresses(scope,location,request)).rejects.toThrow('身份')
  }
  vi.stubGlobal('fetch',vi.fn(async()=>response({...page,role:null})))
  await expect(readHistoryLocationAddresses(scope,location,request)).rejects.toThrow('范围')
})
