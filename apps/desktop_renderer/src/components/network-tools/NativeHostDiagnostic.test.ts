// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import NativeHostDiagnostic from './NativeHostDiagnostic.vue'
const mocks=vi.hoisted(()=>({request:vi.fn(),clipboard:vi.fn(),download:vi.fn(),statusListener:undefined as undefined|((status:{state:string})=>void),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:mocks.scope}),getPlatformAdapter:()=>({writeClipboardText:mocks.clipboard}),downloadBackendResource:mocks.download,onPlatformRuntimeStatusChanged:(fn:(status:{state:string})=>void)=>{mocks.statusListener=fn;return ()=>{mocks.statusListener=undefined}}}))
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

it('runs one explicit ping at a single IP and shows actual output without treating exit as reachability', async()=>{
  mocks.request.mockReset()
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    return Promise.resolve({site_id:'8',launch_id:mocks.scope.launchId,request_token:payload.request_token,
      kind:'single_ping',target:payload.target,result:{status:'completed',returncode:0,output:'Destination host unreachable',output_truncated:false}})
  })
  const wrapper=mount(NativeHostDiagnostic,{global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{template:'<p/>'}}}})
  await wrapper.get('select').setValue('single_ping')
  expect(mocks.request).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="native-host-start"]').trigger('click')
  await flushPromises()
  expect(mocks.request.mock.calls[0][0]).toContain('/host/single_ping?')
  expect(JSON.parse(mocks.request.mock.calls[0][1].body).target).toBe('127.0.0.1')
  expect(wrapper.text()).toContain('Destination host unreachable')
  expect(wrapper.text()).toContain('系统命令已退出')
  expect(wrapper.text()).toContain('请依据实际输出判断')
  mocks.clipboard.mockResolvedValueOnce({success:false}).mockResolvedValueOnce({success:true})
  await wrapper.get('[data-testid="native-host-copy"]').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('复制失败')
  await wrapper.get('[data-testid="native-host-copy"]').trigger('click');await flushPromises()
  expect(mocks.clipboard.mock.calls.at(-1)?.[0]).toContain('目标：127.0.0.1')
  expect(mocks.clipboard.mock.calls.at(-1)?.[0]).toContain('Destination host unreachable')
  expect(wrapper.text()).toContain('已复制诊断结果')
  mocks.scope={siteId:'9',launchId:'b'.repeat(32)}
  mocks.statusListener?.({state:'ready'});await flushPromises()
  expect(wrapper.text()).not.toContain('Destination host unreachable')
  expect(wrapper.find('[data-testid="native-host-copy"]').exists()).toBe(false)
  wrapper.unmount()
  mocks.scope={siteId:'8',launchId:'a'.repeat(32)}
})

it('reads only explicit local configuration and never sends a former remote target',async()=>{
  mocks.request.mockReset()
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    return Promise.resolve({site_id:'8',launch_id:mocks.scope.launchId,request_token:payload.request_token,
      kind:'interfaces',target:payload.target,result:{status:'completed',returncode:0,output:'isolated local configuration',output_truncated:false}})
  })
  const wrapper=mount(NativeHostDiagnostic,{global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{template:'<p/>'}}}})
  await wrapper.get('select').setValue('interfaces')
  expect(wrapper.find('input').exists()).toBe(false)
  expect(mocks.request).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="native-host-start"]').trigger('click')
  await flushPromises()
  expect(mocks.request.mock.calls[0][0]).toContain('/host/interfaces?')
  expect(JSON.parse(mocks.request.mock.calls[0][1].body).target).toBe('local')
  expect(wrapper.text()).toContain('isolated local configuration')
  wrapper.unmount()
})

it('traffic workspace requires explicit per-run authorization and sends only bounded native client scope',async()=>{
  mocks.request.mockReset()
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    return Promise.resolve({site_id:'8',launch_id:mocks.scope.launchId,request_token:payload.request_token,
      kind:'iperf_client',target:payload.target,result:{status:'failed',returncode:1,output:'connection refused',output_truncated:false}})
  })
  const wrapper=mount(NativeHostDiagnostic,{props:{trafficOnly:true},global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{template:'<p/>'}}}})
  expect(wrapper.text()).toContain('历史流量任务尚未接管')
  expect(wrapper.get('[data-testid="native-host-start"]').attributes('disabled')).toBeDefined()
  expect(mocks.request).not.toHaveBeenCalled()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('input[type="number"]').setValue(5202)
  expect(wrapper.get('[data-testid="native-host-start"]').attributes('disabled')).toBeDefined()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('[data-testid="native-host-start"]').trigger('click');await flushPromises()
  expect(mocks.request.mock.calls[0][0]).toContain('/host/iperf_client?')
  expect(JSON.parse(mocks.request.mock.calls[0][1].body)).toMatchObject({target:'127.0.0.1:5202',authorized:true})
  expect(wrapper.text()).toContain('connection refused')
  expect(wrapper.text()).toContain('系统命令失败')
  expect(wrapper.get('[data-testid="native-host-start"]').attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('wireless workspace shows explicit current observations without inferring connection or complete network coverage',async()=>{
  mocks.request.mockReset()
  mocks.request.mockImplementation((path:string,opts:{body:string})=>{
    const payload=JSON.parse(opts.body)
    return Promise.resolve({site_id:'8',launch_id:mocks.scope.launchId,request_token:payload.request_token,
      kind:'wireless_scan',target:payload.target,result:{status:'completed',returncode:0,output:'actual BSSID output',output_truncated:false,
        wireless:{status:'observed',scan_ref:'c'.repeat(32),observed_at_utc:'2026-12-24T10:00:00Z',rows:[{ssid:'demo',bssid:'02:00:00:00:00:01',quality:90,channel:36,phy_type:'802.11ac',auth:'WPA2',encryption:'CCMP'},{ssid:'second',bssid:'02:00:00:00:00:02',quality:50,channel:null,phy_type:'',auth:'',encryption:''}]}}})
  })
  const wrapper=mount(NativeHostDiagnostic,{props:{wirelessOnly:true},global:{stubs:{ElCard:{template:'<section><slot name="header"/><slot/></section>'},ElInput:{template:'<input/>'},ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{template:'<p/>'},ElTable:{props:['data'],template:'<div>{{data[0].bssid}}<slot/></div>'},ElTableColumn:{template:'<div><slot :$index="0" /></div>'}}}})
  expect(wrapper.text()).toContain('AP 身份关联尚未接管')
  expect(wrapper.find('input').exists()).toBe(false)
  expect(mocks.request).not.toHaveBeenCalled()
  await wrapper.get('[data-testid="native-host-start"]').trigger('click');await flushPromises()
  expect(mocks.request.mock.calls[0][0]).toContain('/host/wireless_scan?')
  expect(JSON.parse(mocks.request.mock.calls[0][1].body).target).toBe('local')
  expect(wrapper.text()).toContain('02:00:00:00:00:01')
  expect(wrapper.text()).toContain('不代表全部无线网络')
  expect(wrapper.text()).toContain('actual BSSID output')
  await wrapper.get('input[aria-label="选择观测 1"]').trigger('change')
  mocks.download.mockReset().mockResolvedValueOnce({status:'saved'}).mockResolvedValueOnce({status:'cancelled'})
  await wrapper.get('[data-testid="native-wireless-export-csv"]').trigger('click');await flushPromises()
  expect(mocks.download.mock.calls[0][0]).toMatchObject({apiPath:'/api/v2/integer/local-diagnostic/wireless-export',
    query:{site_id:'8',requested_launch_id:'a'.repeat(32),scan_ref:'c'.repeat(32),rows:'1',format:'csv'}})
  expect(wrapper.text()).toContain('已保存选定无线观测')
  await wrapper.get('[data-testid="native-wireless-export-xlsx"]').trigger('click');await flushPromises()
  expect(mocks.download.mock.calls[1][0].query.format).toBe('xlsx')
  expect(wrapper.text()).toContain('已取消保存')
  wrapper.unmount()
})
