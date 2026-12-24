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
const missingCloseProof = 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING'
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
it('explains the read-only fallback for the bound product session', async () => {
  m.api.mockImplementation(async (path: string) => path.endsWith('/ready')
    ? { ...binding(), status: 'ready', profile: 'persistent-readonly', launch_fallback_reason: missingCloseProof }
    : Promise.reject(new Error('no enrolled collection owners')))
  const view = wrapper()
  try {
    await flushPromises()
    expect(view.text()).toContain('缺少上一次正式运行的停机证明，当前局点只能读取。')
    expect(view.text()).toContain('请保留数据和日志，并联系维护人员。')
    expect(view.text()).toContain('已确认当前正式整数后端与窗口局点绑定一致。')
    expect(m.old).not.toHaveBeenCalled()
  } finally { view.unmount() }
})
it.each([{site_id:4},{launch_id:'b'.repeat(32)}])('hides diagnostics that do not match the current product binding (%j)',async(scopeMismatch)=>{
  m.api.mockImplementation(async(path:string)=>path.endsWith('/ready')?{...ready(),...scopeMismatch,launch_fallback_reason:missingCloseProof}:aggregate())
  const view=wrapper()
  try{
    await flushPromises()
    expect(view.text()).toContain('未取得当前正式整数后端的有效绑定')
    expect(view.text()).not.toContain('未释放槽 1')
    expect(view.text()).not.toContain('主机 CPU 7.5%')
    expect(view.text()).not.toContain('停机证明')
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
