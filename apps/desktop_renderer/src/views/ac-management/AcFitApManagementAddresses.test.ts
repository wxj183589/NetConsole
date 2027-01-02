// @vitest-environment happy-dom
import {mount,flushPromises} from '@vue/test-utils'
import {beforeEach,it,expect,vi} from 'vitest'
import Component from './AcFitApManagementAddresses.vue'
import {getFitApManagementAddresses as read,type FitApManagementAddresses} from '../../api/v2FitApManagementAddresses'
vi.mock('../../api/v2FitApManagementAddresses',()=>({getFitApManagementAddresses:vi.fn()}))
const scope={siteId:'1',acId:'2',launchId:'b'.repeat(32)}
const page:FitApManagementAddresses={site_id:1,ac_id:2,fit_ap_id:3,launch_id:scope.launchId,entity_kind:'FIT_AP',items:[{entity_kind:'FIT_AP',address_id:4,role:'PRIMARY',address:'192.0.2.10'},{entity_kind:'FIT_AP',address_id:5,role:'BACKUP',address:'2001:db8::10'}]}
const render=()=>mount(Component,{props:{scope,fitApId:'3'}})
beforeEach(()=>vi.resetAllMocks())
it('loads automatic exact selection and renders independent primary/backup addresses',async()=>{
 vi.mocked(read).mockResolvedValue(page);const w=render();expect(w.find('[role="status"]').exists()).toBe(true);await flushPromises()
 expect(read).toHaveBeenCalledWith(scope,'3',expect.any(AbortSignal));expect(w.text()).toContain('主地址');expect(w.text()).toContain('备地址');expect(w.text()).toContain('192.0.2.10');expect(w.text()).toContain('2001:db8::10');expect(w.find('input').exists()).toBe(false);w.unmount()
})
it('distinguishes successful empty from capability failure and clears stale values on refresh',async()=>{
 vi.mocked(read).mockResolvedValueOnce(page).mockRejectedValueOnce(Error('503')).mockResolvedValueOnce({...page,items:[]})
 const w=render();await flushPromises();await w.get('button').trigger('click');await flushPromises()
 expect(w.get('[role="alert"]').text()).toContain('未知不代表');expect(w.text()).not.toContain('192.0.2.10');expect(w.text()).not.toContain('尚未登记独立')
 await w.get('button').trigger('click');await flushPromises();expect(w.text()).toContain('尚未登记独立');expect(w.find('[role="alert"]').exists()).toBe(false);w.unmount()
})
it.each(['success','error'])('isolates late %s after AC/AP and launch switches',async outcome=>{
 let resolve!:(value:FitApManagementAddresses)=>void,reject!:(error:Error)=>void
 vi.mocked(read).mockReturnValueOnce(new Promise((yes,no)=>{resolve=yes;reject=no})).mockResolvedValueOnce({...page,ac_id:8,fit_ap_id:9,items:[]})
 const w=render();const signal=vi.mocked(read).mock.calls[0]![2]
 await w.setProps({scope:{...scope,acId:'8',launchId:'c'.repeat(32)},fitApId:'9'});await flushPromises();expect(signal.aborted).toBe(true)
 if(outcome==='success')resolve(page);else reject(Error('late503'));await flushPromises()
 expect(w.text()).not.toContain('192.0.2.10');expect(w.find('[role="alert"]').exists()).toBe(false);expect(w.text()).toContain('尚未登记独立');w.unmount()
})
it('cancels pending work on exit',()=>{
 vi.mocked(read).mockReturnValue(new Promise(()=>{}));const w=render();const signal=vi.mocked(read).mock.calls[0]![2];w.unmount();expect(signal.aborted).toBe(true)
})
