// @vitest-environment happy-dom
import {mount,flushPromises} from '@vue/test-utils'
import {it,expect,vi} from 'vitest'
import Parent from './PersistentTaskHistory.vue'
import Detail from './FitApSubjectDetail.vue'
import {readPersistedTaskHistory} from '../../api/v2PersistentTaskHistory'
vi.mock('../../api/v2PersistentTaskHistory',async original=>({...await original<typeof import('../../api/v2PersistentTaskHistory')>(),readPersistedTaskHistory:vi.fn()}))
it('binds subjects only to FIT operations and exact task/session, not device identity',async()=>{
 const base={device_id:777,device_name:null,address_id:null,role:null,current_address:null,state:'COMPLETED',outcome:null,fact_count:null,admitted_at_ns:null,completed_at_ns:null}
 vi.mocked(readPersistedTaskHistory).mockResolvedValue({items:['AC_FIT_AP_RESOURCES','FIT_AP_OPTICAL','QUICK_PING'].map((operation,i)=>({...base,operation,task_id:i+9,session_id:i+19})),next_cursor:null,unknown_time_count:0} as Awaited<ReturnType<typeof readPersistedTaskHistory>>)
 const w=mount(Parent,{props:{siteId:'1',launchId:'b'.repeat(32)},global:{stubs:{'el-button':{template:'<button><slot/></button>'},RouterLink:true}}})
 await w.get('[data-testid="v2-task-history-query"]').trigger('click');await flushPromises()
 const children=w.findAllComponents(Detail);expect(children).toHaveLength(2)
 expect(children[0]!.props()).toEqual({siteId:'1',launchId:'b'.repeat(32),taskId:'9',sessionId:'19'})
 expect(children[0]!.find('input').element.value).toBe('')
 await w.setProps({copyReadonly:true});expect(w.findComponent(Detail).exists()).toBe(false)
 await w.setProps({copyReadonly:false,closedRawReplay:true});expect(w.findComponent(Detail).exists()).toBe(false);w.unmount()
})
