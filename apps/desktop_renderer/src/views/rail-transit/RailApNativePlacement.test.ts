// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { describe,it,expect,vi } from 'vitest'
import RailApNativePlacement from './RailApNativePlacement.vue'
const mocks=vi.hoisted(()=>({request:vi.fn(),status:vi.fn(),binding:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:mocks.binding}),onPlatformRuntimeStatusChanged:(cb:unknown)=>{mocks.status(cb);return ()=>undefined}}))
vi.mock('../../api/client',()=>({apiRequest:mocks.request}))
describe('native AP engineering workspace',()=>{
  it('loads actual registered interval and saves an explicit selected association with readback',async()=>{
    const data={site_id:8,launch_id:mocks.binding.launchId,stations:[{org_id:1,name:'站A'},{org_id:2,name:'站B'}],segments:[{segment_id:3,from_org_id:1,to_org_id:2,direction:'上行'}],aps:[{device_id:4,name:'AP-1'}],placements:[]}
    mocks.request.mockImplementation(async(path:string,options?:{method?:string})=>path.includes('/ready')?{status:'ready',site_id:8,launch_id:mocks.binding.launchId,rail_placement_edit_enabled:true}:options?.method==='PUT'?{...data,placements:[{device_id:4,segment_id:3}]}:data)
    const wrapper=mount(RailApNativePlacement,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'},RailApDesignRecordTable:{props:['rows'],template:'<p v-for="row in rows">{{row.name}} {{row.interval}}</p>'}}}})
    await flushPromises()
    const selects=wrapper.findAll('select')
    await selects[0].setValue('1')
    await selects[1].setValue('上行')
    await selects[2].setValue('3')
    await selects[3].setValue('4')
    await wrapper.findAll('button').find(b=>b.text().includes('确认新增'))!.trigger('click')
    await flushPromises()
    expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement?'),expect.objectContaining({method:'PUT',body:'{"device_id":"4","segment_id":"3"}'}))
    expect(wrapper.text()).toContain('已保存并重新读取工程关联')
    expect(wrapper.text()).toContain('AP-1 站A → 站B')
    wrapper.unmount()
  })
})
