// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import NativeTcpDiagnostic from './NativeTcpDiagnostic.vue'
const mocks=vi.hoisted(()=>({request:vi.fn(),clipboard:vi.fn(),listener:undefined as undefined|((status:{state:string})=>void),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:mocks.scope}),getPlatformAdapter:()=>({writeClipboardText:mocks.clipboard}),onPlatformRuntimeStatusChanged:(fn:(status:{state:string})=>void)=>{mocks.listener=fn;return ()=>{mocks.listener=undefined}}}))
vi.mock('../../api/client',()=>({apiRequest:mocks.request}))
it('sends a single explicit request and waits for the exact stopped connection outcome',async()=>{
  let finish!:()=>void
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    const envelope={site_id:'8',launch_id:mocks.scope.launchId,request_token:payload.request_token}
    if(path.includes('/stop?'))return Promise.resolve({...envelope,stop_requested:true})
    return new Promise(resolve=>{finish=()=>resolve({...envelope,result:{target:payload.target,port:payload.port,status:'cancelled',resolved_ip:payload.target,timestamp:'',latency_ms:null,error:''}})})
  })
  const wrapper=mount(NativeTcpDiagnostic,{global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElInputNumber:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},NcDataTable:{props:['data'],template:'<p>{{data[0].status}}</p>'},ElAlert:{template:'<p/>'}}}})
  expect(mocks.request).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="native-tcp-start"]').trigger('click')
  expect(mocks.request).toHaveBeenCalledTimes(1)
  const request=JSON.parse(mocks.request.mock.calls[0][1].body)
  expect(request).toMatchObject({target:'127.0.0.1',port:443,timeout_ms:1000})
  await wrapper.get('[data-testid="native-tcp-stop"]').trigger('click')
  await flushPromises()
  expect(JSON.parse(mocks.request.mock.calls[1][1].body)).toEqual({request_token:request.request_token})
  expect(wrapper.text()).toContain('正在停止，等待连接关闭')
  finish()
  await flushPromises()
  expect(wrapper.text()).toContain('cancelled')
  expect(wrapper.find('[data-testid="native-tcp-stop"]').exists()).toBe(false)
  wrapper.unmount()
})

it('copies only the verified TCP result, preserves unknown timing and clears the former scope',async()=>{
  mocks.request.mockReset();mocks.clipboard.mockReset()
  let malformed=false
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    return Promise.resolve({site_id:mocks.scope.siteId,launch_id:mocks.scope.launchId,request_token:payload.request_token,result:{
      target:payload.target,port:payload.port,resolved_ip:'',status:'closed',latency_ms:malformed?0:null,timestamp:'2026-12-24T08:00:00Z',error:'Connection refused',
    }})
  })
  const wrapper=mount(NativeTcpDiagnostic,{global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElInputNumber:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},NcDataTable:{props:['data'],template:'<p>{{data[0].status}}</p>'},ElAlert:{template:'<p/>'}}}})
  try{
    expect(wrapper.find('[data-testid="native-tcp-copy"]').exists()).toBe(false)
    await wrapper.get('[data-testid="native-tcp-start"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('closed')
    mocks.clipboard.mockResolvedValueOnce({success:false}).mockResolvedValueOnce({success:true})
    await wrapper.get('[data-testid="native-tcp-copy"]').trigger('click');await flushPromises()
    expect(wrapper.text()).toContain('复制失败')
    await wrapper.get('[data-testid="native-tcp-copy"]').trigger('click');await flushPromises()
    const text=mocks.clipboard.mock.calls.at(-1)?.[0]
    expect(text).toContain('目标：127.0.0.1:443')
    expect(text).toContain('实际连接 IP：未确认')
    expect(text).toContain('状态：连接被拒绝')
    expect(text).toContain('连接时延：未确认')
    expect(text).toContain('2026-12-24T08:00:00Z')
    expect(text).toContain('Connection refused')
    expect(wrapper.text()).toContain('已复制本次 TCP 诊断结果')
    mocks.scope={siteId:'9',launchId:'b'.repeat(32)}
    mocks.listener?.({state:'ready'});await flushPromises()
    expect(wrapper.find('[data-testid="native-tcp-copy"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('closed')
    malformed=true
    await wrapper.get('[data-testid="native-tcp-start"]').trigger('click');await flushPromises()
    expect(wrapper.find('[data-testid="native-tcp-copy"]').exists()).toBe(false)
  }finally{wrapper.unmount();mocks.scope={siteId:'8',launchId:'a'.repeat(32)}}
})
