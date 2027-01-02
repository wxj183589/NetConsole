// @vitest-environment happy-dom
import {mount,flushPromises} from '@vue/test-utils'
import {beforeEach,it,expect,vi} from 'vitest'
import Component from './FitApSubjectDetail.vue'
import {readFitApSubjects} from '../../api/v2FitApSubjects'
vi.mock('../../api/v2FitApSubjects',()=>({readFitApSubjects:vi.fn()}))
const page={site_id:1,launch_id:'b'.repeat(32),entity_kind:'FIT_AP' as const,ac_id:7,fit_ap_id:8,task_id:9,session_id:10,observation_kind:'inventory',domain:'history' as const,items:[{observation_ordinal:1,raw_receipt_sha256:'a'.repeat(64)}],next_after_ordinal:1}
const render=()=>mount(Component,{props:{siteId:'1',launchId:page.launch_id,taskId:'9',sessionId:'10'}})
async function fill(w:ReturnType<typeof render>){await w.get('[aria-label="记录原 AC ID"]').setValue('7');await w.get('[aria-label="FIT-AP ID"]').setValue('8');await w.get('[aria-label="观测类型"]').setValue('inventory')}
beforeEach(()=>vi.resetAllMocks())
it('switches to Tasks without stale History and aborts on unmount',async()=>{
 vi.mocked(readFitApSubjects).mockResolvedValueOnce(page)
 const w=render();await fill(w);await w.get('form').trigger('submit');await flushPromises()
 await w.get('[aria-label="记录库"]').setValue('tasks');expect(w.find('section').exists()).toBe(false)
 vi.mocked(readFitApSubjects).mockImplementation(()=>new Promise(()=>{}))
 await w.get('form').trigger('submit');expect(readFitApSubjects).toHaveBeenLastCalledWith(expect.objectContaining({domain:'tasks'}),expect.any(AbortSignal),undefined)
 const signal=vi.mocked(readFitApSubjects).mock.calls[1]![1];w.unmount();expect(signal.aborted).toBe(true)
})
it('loads explicit original identities, pages and displays verified empty',async()=>{
 vi.mocked(readFitApSubjects).mockResolvedValueOnce(page).mockResolvedValueOnce({...page,items:[],next_after_ordinal:null})
 const w=render();await fill(w);await w.get('form').trigger('submit');await flushPromises()
 expect(w.text()).toContain('记录原 AC 7');expect(w.text()).toContain('Raw receipt');expect(readFitApSubjects).toHaveBeenCalledWith(expect.objectContaining({acId:'7',fitApId:'8',taskId:'9',sessionId:'10'}),expect.any(AbortSignal),undefined)
 await w.get('section button').trigger('click');await flushPromises();expect(readFitApSubjects).toHaveBeenLastCalledWith(expect.anything(),expect.any(AbortSignal),1);expect(w.text()).toContain('本页无匹配');w.unmount()
})
it('distinguishes unavailable and loading from empty',async()=>{
 let reject!:(reason:Error)=>void;vi.mocked(readFitApSubjects).mockImplementation(()=>new Promise((_,r)=>reject=r))
 const w=render();await fill(w);await w.get('form').trigger('submit');expect(w.get('[role="status"]').text()).toContain('正在读取')
 reject(new Error('503'));await flushPromises();expect(w.get('[role="alert"]').text()).toContain('暂不可用');expect(w.text()).not.toContain('本页无匹配');w.unmount()
})
it('aborts on input/task/scope switch and ignores late old response',async()=>{
 let resolve!:(value:typeof page)=>void;vi.mocked(readFitApSubjects).mockImplementation(()=>new Promise(r=>resolve=r))
 const w=render();await fill(w);await w.get('form').trigger('submit');const signal=vi.mocked(readFitApSubjects).mock.calls[0]![1]
 await w.setProps({taskId:'11',launchId:'c'.repeat(32)});expect(signal.aborted).toBe(true);resolve(page);await flushPromises();expect(w.find('section').exists()).toBe(false)
 await w.get('form').trigger('submit');const next=vi.mocked(readFitApSubjects).mock.calls[1]![1];await w.get('[aria-label="FIT-AP ID"]').setValue('12');expect(next.aborted).toBe(true);w.unmount()
})
