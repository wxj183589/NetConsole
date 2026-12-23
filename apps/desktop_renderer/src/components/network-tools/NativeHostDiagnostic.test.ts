// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import NativeHostDiagnostic from './NativeHostDiagnostic.vue'
const mocks=vi.hoisted(()=>({request:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:mocks.scope}),onPlatformRuntimeStatusChanged:()=>()=>undefined}))
vi.mock('../../api/client',()=>({apiRequest:mocks.request,ApiRequestError:class extends Error{status=422}}))
it('executes explicit DNS and preserves exact process-stop scope until drain is confirmed',async()=>{
  let finish!:()=>void
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    const envelope={site_id:'8',launch_id:mocks.scope.launchId,request_token:payload.request_token,kind:'dns'}
    if(path.includes('/stop?'))return Promise.resolve({...envelope,status:mocks.request.mock.calls.length===2?'requested':'drained'})
    return new Promise(resolve=>{finish=()=>resolve({...envelope,target:payload.target,result:{status:'drain_unconfirmed',returncode:null,output:'pending native exit',output_truncated:false}})})
  })
  const wrapper=mount(NativeHostDiagnostic,{global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{template:'<p/>'}}}})
  expect(mocks.request).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="native-host-start"]').trigger('click')
  expect(mocks.request.mock.calls[0][0]).toContain('/host/dns?')
  const payload=JSON.parse(mocks.request.mock.calls[0][1].body)
  expect(payload.target).toBe('localhost')
  await wrapper.get('[data-testid="native-host-stop"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('等待原进程退出')
  expect(JSON.parse(mocks.request.mock.calls[1][1].body)).toEqual({request_token:payload.request_token})
  finish();await flushPromises()
  expect(wrapper.text()).toContain('原进程退出尚未确认')
  expect(wrapper.get('[data-testid="native-host-start"]').attributes('disabled')).toBeDefined()
  await wrapper.get('[data-testid="native-host-stop"]').trigger('click');await flushPromises()
  expect(JSON.parse(mocks.request.mock.calls[2][1].body)).toEqual({request_token:payload.request_token})
  expect(wrapper.text()).toContain('原进程退出及输出排空已确认')
  expect(wrapper.find('[data-testid="native-host-stop"]').exists()).toBe(false)
  wrapper.unmount()
})
