// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setSiteContextMode, clearSiteContext } from '../../stores/siteContext'
import { UNATTENDED_OWNERS } from '../../api/v2IntegerUnattended'
const m = vi.hoisted(() => ({
  launch:'a'.repeat(32), scope:'3', api:vi.fn(), old:vi.fn(() => { throw Error('legacy') }), websocket:vi.fn(() => { throw Error('legacy') }),
  listener:undefined as undefined|(()=>void),
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('../../api/systemSettings',()=>({getRuntimeSelfCheck:m.old}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:{siteId:m.scope,launchId:m.launch}}),
  getPlatformAdapter:()=>({getAppInfo:async()=>({version:'1.6.0-dev.0',platform:'win32',isPackaged:false})}),
  resolveWebSocketUrl:m.websocket,
  onPlatformRuntimeStatusChanged:(fn:()=>void)=>{m.listener=fn;return()=>{m.listener=undefined}},
}))
import RuntimeSelfCheckView from './RuntimeSelfCheckView.vue'
const binding=()=>({site_id:3,launch_id:m.launch,model:'netconsole-v2-integer',schema_version:1})
const ready=()=>({...binding(),status:'ready',profile:'persistent-readonly',
  collection_finite_budget:{dispatched_slots:1,pending_tickets:2,parked_native_slots:1,max_active_slots:2,max_admitted_tickets:4,reserved_raw_bytes:4*1048576,raw_budget_bytes:16*1048576,admission_closed:false},
  collection_disk_resources:{free_bytes:1073741824,minimum_remaining_bytes:536870912,host_cpu_percent:7.5,backend_rss_bytes:1048576,action:'HOLD_NEW_CAPTURE',reasons:[]}})
const aggregate=()=>({...binding(),state:'OPEN',availability:'ALL_CONFIGURED',terminal_for_launch:false,aggregate_start_available:true,
  owners:Object.fromEntries(UNATTENDED_OWNERS.map(name=>[name,{configured:true,state:name==='config_snapshot'?'DRAIN_UNCONFIRMED':'READY',drain:name==='config_snapshot'?'UNCONFIRMED':'NOT_PROBED'}]))})
const wrapper=()=>mount(RuntimeSelfCheckView,{global:{stubs:{
  ElTag:{template:'<span><slot/></span>'},ElButton:{template:'<button><slot/></button>'},ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'},
}}})
beforeEach(()=>{m.scope='3';setSiteContextMode('legacy');m.api.mockImplementation(async(path:string)=>path.endsWith('/ready')?ready():aggregate())})
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks()})
it('opens mature self-check with real native route contracts even before site context and never claims integrity/drain success',async()=>{
  const view=wrapper()
  try{
    await flushPromises()
    expect(m.api.mock.calls.map(call=>call[0])).toEqual(['/api/v2/integer/ready',`/api/v2/integer/unattended/status?site_id=3&launch_id=${m.launch}`])
    expect(view.text()).toContain('1.6.0-dev.0')
    expect(view.text()).toContain('未释放槽 1')
    expect(view.text()).toContain('暂缓新采集')
    expect(view.text()).toContain('主机 CPU 7.5%')
    expect(view.text()).toContain('尚未探测排空 9')
    expect(view.text()).toContain('本次只读运行自检未主动执行四库完整性')
    expect(m.old).not.toHaveBeenCalled()
    expect(m.websocket).not.toHaveBeenCalled()
  }finally{view.unmount()}
})
it('keeps mismatched native binding from presenting another site resource or drain evidence',async()=>{
  m.api.mockImplementation(async(path:string)=>path.endsWith('/ready')?{...ready(),site_id:4}:aggregate())
  const view=wrapper()
  try{
    await flushPromises()
    expect(view.text()).toContain('未取得当前正式整数后端的有效绑定')
    expect(view.text()).not.toContain('未释放槽 1')
    expect(view.text()).not.toContain('主机 CPU 7.5%')
    expect(m.old).not.toHaveBeenCalled()
  }finally{view.unmount()}
})
it('invalidates an in-flight native refresh after runtime switch, never revives prior data on late completion',async()=>{
  let resolve!: (value:unknown)=>void
  m.api.mockImplementation((path:string)=>path.endsWith('/ready')?new Promise(r=>{resolve=r}):Promise.resolve(aggregate()))
  const view=wrapper()
  try{
    await flushPromises()
    m.scope='4'; m.listener?.()
    resolve(ready());await flushPromises()
    expect(view.text()).not.toContain('未释放槽 1')
    expect(view.text()).not.toContain('1.6.0-dev.0')
    expect(m.old).not.toHaveBeenCalled()
  }finally{view.unmount()}
})

it('checks independently opened manifest-bound copies without contacting or claiming live acquisition owners',async()=>{
  m.api.mockImplementation(async(path:string)=>{
    if(!path.endsWith('/ready'))throw Error('copy cannot call a live owner')
    return {...binding(),status:'ready',profile:'persistent-readonly',stopped_copy_readonly:true,
      copy_verification:{scope:'STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN',manifest_sha256:'c'.repeat(64),file_count:9,directory_count:4,total_bytes:1024}}
  })
  const view=wrapper()
  try{
    await flushPromises()
    expect(m.api.mock.calls.map(call=>call[0])).toEqual(['/api/v2/integer/ready'])
    expect(view.text()).toContain('独立整站副本运行绑定')
    expect(view.text()).toContain('已经独立打开的只读副本')
    expect(view.text()).toContain('已取得本次打开时的真实源清单核验证据')
    expect(view.text()).toContain('不适用')
    expect(view.text()).toContain('不连接原采集电脑')
    expect(view.text()).toContain('不等于四库逻辑一致性')
    expect(view.text()).not.toContain('未取得当前局点的有效采集状态')
    expect(view.text()).not.toContain('错误')
    expect(m.old).not.toHaveBeenCalled()
    expect(m.websocket).not.toHaveBeenCalled()
  }finally{view.unmount()}
})

it('reports incorrect copy scope or malformed manifest evidence as an actual error without live fallback',async()=>{
  m.api.mockImplementation(async()=>({...binding(),site_id:4,status:'ready',profile:'persistent-readonly',stopped_copy_readonly:true,
    copy_verification:{scope:'STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN',manifest_sha256:'c'.repeat(64),file_count:9,directory_count:4,total_bytes:1024}}))
  const view=wrapper()
  try {
    await flushPromises()
    expect(view.text()).toContain('副本运行绑定不一致')
    expect(view.text()).toContain('不认定核验成功')
    expect(view.text()).toContain('错误')
    expect(view.text()).not.toContain('已取得本次打开时的真实源清单核验证据')
    m.api.mockResolvedValue({...binding(),status:'ready',profile:'persistent-readonly',stopped_copy_readonly:true,
      copy_verification:{scope:'STOPPED_SOURCE_MANIFEST_VERIFIED_ON_OPEN',manifest_sha256:'bad',file_count:0,directory_count:0,total_bytes:-1}})
    await view.get('[data-testid="runtime-self-check"]').trigger('click');await flushPromises()
    expect(view.text()).toContain('当前窗口与已经独立打开的只读副本绑定一致')
    expect(view.text()).toContain('不认定核验成功')
    expect(view.text()).toContain('错误')
    expect(m.api.mock.calls.map(call=>call[0])).toEqual(['/api/v2/integer/ready','/api/v2/integer/ready'])
  }finally{view.unmount()}
})
