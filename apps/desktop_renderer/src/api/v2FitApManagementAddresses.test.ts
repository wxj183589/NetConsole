import {beforeEach,it,expect,vi} from 'vitest'
import {apiRequest} from './client'
import {getFitApManagementAddresses as read} from './v2FitApManagementAddresses'
vi.mock('./client',()=>({apiRequest:vi.fn()}))
const scope={siteId:'1',acId:'2',launchId:'b'.repeat(32)}
const item={entity_kind:'FIT_AP',address_id:'9007199254740993',role:'PRIMARY',address:'192.0.2.10'}
const page={site_id:1,ac_id:2,fit_ap_id:3,launch_id:scope.launchId,entity_kind:'FIT_AP',items:[item]}
beforeEach(()=>vi.resetAllMocks())
it('uses only the selected typed scope and preserves large address IDs',async()=>{
 vi.mocked(apiRequest).mockResolvedValue(page);const signal=new AbortController().signal
 expect(await read(scope,'3',signal)).toEqual(page)
 expect(apiRequest).toHaveBeenCalledExactlyOnceWith('/api/v2/integer/catalog/acs/2/fit-aps/3/management-addresses?site_id=1&requested_launch_id='+scope.launchId,{signal,coalesce:false})
})
it.each([{site_id:2},{ac_id:3},{fit_ap_id:4},{launch_id:'c'.repeat(32)},{entity_kind:'DEVICE'},{device_id:3},{items:[item,item]},{items:[{...item,address_id:0}]},{items:[{...item,role:'OTHER'}]},{items:[{...item,device_id:3}]},{items:[{...item,address:'<script>'}]}])('rejects malformed or foreign response %j',async change=>{
 vi.mocked(apiRequest).mockResolvedValue({...page,...change});await expect(read(scope,'3',new AbortController().signal)).rejects.toThrow()
})
it('keeps verified empty distinct from unavailable and never falls back',async()=>{
 vi.mocked(apiRequest).mockResolvedValueOnce({...page,items:[]}).mockRejectedValueOnce(Error('503'))
 expect((await read(scope,'3',new AbortController().signal)).items).toEqual([])
 await expect(read(scope,'3',new AbortController().signal)).rejects.toThrow('503');expect(apiRequest).toHaveBeenCalledTimes(2)
})
it('rejects invalid request without issuing network work',async()=>{
 await expect(read(scope,'0',new AbortController().signal)).rejects.toThrow();expect(apiRequest).not.toHaveBeenCalled()
})
it('rejects a response delivered after cancellation',async()=>{
 const controller=new AbortController();vi.mocked(apiRequest).mockImplementation(async()=>{controller.abort();return page as never})
 await expect(read(scope,'3',controller.signal)).rejects.toThrow()
})
