import { afterEach,expect,it,vi } from 'vitest'
import { getNativeMrHistory,type MrHistoryTarget } from './v2NativeMrHistory'
const target:MrHistoryTarget={siteId:'8',launchId:'a'.repeat(32),deviceId:'11',addressId:'22',role:'BACKUP',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
const from=BigInt(Date.parse(target.from))*1_000_000n, before=BigInt(Date.parse(target.before))*1_000_000n
const item={task_id:17,session_id:18,source_id:19,generation_id:20,received_ns:String(from+1n),terminal_at_ns:String(from+2n),observed_address:'192.0.2.1',
  observations:[{ordinal:1,peer_name:'peer',peer_mac:'0100-0200-0300',bssid:'0100-0200-0301',interface:'WLAN-MeshLink1',reported_link_state:'Active(ax)',rssi:20,radio_mode:'ax',reported_online_time:'00h 00m 01s'}]}
const page={site_id:8,launch_id:target.launchId,device_id:11,address_id:22,role:'BACKUP',from_ns:String(from),before_ns:String(before),operation:'MR_MESH_LINK',
 evidence:'MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED',items:[item],has_more:false,next_cursor:null}
const response=(value:unknown)=>new Response(JSON.stringify(value),{headers:{'Content-Type':'application/json'}})
afterEach(()=>vi.unstubAllGlobals())
it('peer command original receipt and terminal remain independent, exact route and selected role',async()=>{
 const fetchMock=vi.fn(async(_input:RequestInfo|URL)=>response(page));vi.stubGlobal('fetch',fetchMock)
 expect((await getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).items).toEqual([item])
 const url=new URL(String(fetchMock.mock.calls[0]?.[0]),'http://localhost')
 expect(url.pathname).toContain('/mr-mesh-return/observations')
 expect(url.searchParams.get('role')).toBe('BACKUP')
 expect(url.searchParams.has('limit')).toBe(false)
})
it.each([{...page,evidence:'NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED'},{...page,role:'PRIMARY'},
 {...page,items:[{...item,terminal_at_ns:String(from)}]},{...page,items:[{...item,received_ns:String(before)}]}])('rejects false peer scope or invalid original clock',async(value)=>{
 vi.stubGlobal('fetch',vi.fn(async()=>response(value)))
 await expect(getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).rejects.toThrow('MR')
})

const pageWithRawLines=(lines:readonly unknown[])=>({...page,items:[{...item,observations:lines.map((line,i)=>({
  ...item.observations[0],ordinal:i+1,raw_line_number:line,
}))}]})

it('keeps original raw line gaps without changing observation order',async()=>{
 const located=pageWithRawLines([5,7])
 vi.stubGlobal('fetch',vi.fn(async()=>response(located)))
 expect((await getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).items).toEqual(located.items)
})

it.each([[0,7],[5,5],[7,5],[5,undefined],[undefined,7],[5,'7'],[5,7.5]])('rejects invalid raw lines %s and %s',async(first,second)=>{
 vi.stubGlobal('fetch',vi.fn(async()=>response(pageWithRawLines([first,second]))))
 await expect(getNativeMrHistory(target,{peer:true,signal:new AbortController().signal})).rejects.toThrow('MR')
})
