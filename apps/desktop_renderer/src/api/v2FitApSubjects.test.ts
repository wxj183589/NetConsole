import {beforeEach,it,expect,vi} from 'vitest'
import {apiRequest} from './client'
import {readFitApSubjects} from './v2FitApSubjects'
vi.mock('./client',()=>({apiRequest:vi.fn()}))
const scope={siteId:'1',launchId:'b'.repeat(32),acId:'7',fitApId:'8',taskId:'9',sessionId:'10',observationKind:'inventory / 原',domain:'history' as const}
const page={site_id:1,launch_id:scope.launchId,entity_kind:'FIT_AP',ac_id:7,fit_ap_id:8,task_id:9,session_id:10,observation_kind:scope.observationKind,domain:'history',items:[{observation_ordinal:'9007199254740993',raw_receipt_sha256:'a'.repeat(64)}],next_after_ordinal:null}
beforeEach(()=>vi.resetAllMocks())
it('builds exact escaped URL and preserves integer cursor',async()=>{
 vi.mocked(apiRequest).mockResolvedValue(page)
 await readFitApSubjects(scope,new AbortController().signal,1)
 const url=new URL(String(vi.mocked(apiRequest).mock.calls[0]![0]),'http://fixture')
 expect(url.pathname).toBe('/api/v2/integer/catalog/acs/7/fit-aps/8/collection-subjects/history')
 expect(url.searchParams.get('observation_kind')).toBe(scope.observationKind)
 expect(url.searchParams.get('task_id')).toBe('9');expect(url.searchParams.get('session_id')).toBe('10');expect(url.searchParams.get('after_ordinal')).toBe('1')
})
it.each([{ac_id:99},{fit_ap_id:99},{task_id:99},{session_id:99},{site_id:99},{domain:'tasks'},{next_after_ordinal:4},{items:[{observation_ordinal:1}]},{items:[page.items[0],page.items[0]]}])('rejects wrong binding %j',async change=>{
 vi.mocked(apiRequest).mockResolvedValue({...page,...change})
 await expect(readFitApSubjects(scope,new AbortController().signal)).rejects.toThrow()
})
it('does not fall back for unavailable or cancelled requests',async()=>{
 vi.mocked(apiRequest).mockRejectedValue(new Error('503'));await expect(readFitApSubjects(scope,new AbortController().signal)).rejects.toThrow('503');expect(apiRequest).toHaveBeenCalledTimes(1)
 vi.mocked(apiRequest).mockResolvedValue(page);const c=new AbortController();c.abort();await expect(readFitApSubjects(scope,c.signal)).rejects.toThrow()
})
