// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { createRouter,createMemoryHistory } from 'vue-router'
import { defineComponent } from 'vue'
import { afterEach,beforeAll,beforeEach,expect,it,vi } from 'vitest'
import { setSiteContextMode,clearSiteContext } from '../../stores/siteContext'
const m=vi.hoisted(()=>({api:vi.fn(),appInfo:vi.fn(),clipboard:vi.fn(),scope:'3',launch:'a'.repeat(32),runtimeState:'ready',listener:undefined as undefined|((status:{state:string})=>void)}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('../../platform/runtime',()=>({
  downloadBackendResource:vi.fn(),
  getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:{siteId:m.scope,launchId:m.launch}}),
  getPlatformAdapter:()=>({getAppInfo:m.appInfo,writeClipboardText:m.clipboard}),
  getPlatformRuntimeStatus:()=>({state:m.runtimeState}),
  onPlatformRuntimeStatusChanged:(fn:(status:{state:string})=>void)=>{m.listener=fn;return()=>{m.listener=undefined}},
}))
vi.mock('./SystemMaintenanceView.vue',()=>({default:{template:'<div data-testid="legacy">legacy</div>'}}))
import SystemMaintenanceEntry from './SystemMaintenanceEntry.vue'
const desktopInfo={version:'1.6.0-dev.7',platform:'win32',isPackaged:true}
const backendCommit='b'.repeat(40)
const backendBuild={status:'VERIFIED',buildId:'1.6.0-dev.9+'+backendCommit,version:'1.6.0-dev.9',commit:backendCommit}
const snapshot=()=>({site_id:'3',launch_id:m.launch,retention:'CURRENT_LAUNCH_BOUNDED',capacity:200,total_observed:2,items:[
  {sequence:2,observed_at:'2026-12-23T00:00:00Z',method:'GET',route_template:'/api/v2/integer/catalog/devices/{device_id}',http_status:404,completed:true,elapsed_ms:2.6},
  {sequence:1,observed_at:'2026-12-23T00:00:00Z',method:'POST',route_template:'/api/v2/integer/terminal/sessions/{handle}/input',http_status:200,completed:true,elapsed_ms:1.2},
]})
async function mounted(tab='logs'){
  const router=createRouter({history:createMemoryHistory(),routes:[
    {path:'/logs',name:'logs',component:SystemMaintenanceEntry},
    {path:'/runtime-self-check',name:'runtime-self-check',component:defineComponent({template:'<div/>'})},
  ]})
  await router.push({name:'logs',query:{tab}})
  await router.isReady()
  const view=mount(SystemMaintenanceEntry,{global:{plugins:[router],stubs:{
    ElTabs:{props:['modelValue'],template:'<div><slot/></div>'},
    ElTabPane:{props:['name','label'],template:'<section><h2>{{label}}</h2><slot/></section>'},
    ElButton:{template:'<button><slot/></button>'},ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<input :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['value','label'],template:'<option :value="value">{{label}}</option>'},
    ElAlert:{props:['title'],template:'<aside>{{title}}</aside>'},
    NcDataTable:{props:['data'],template:'<div><p v-for="row in data">{{row.route_template}} {{row.http_status}} {{row.elapsed_ms}}</p></div>'}
  },directives:{loading:()=>{}}}})
  await vi.dynamicImportSettled()
  await flushPromises()
  return {view,router}
}
// Compile the real lazy workspace before measuring user-operation assertions on cold workers.
beforeAll(async()=>{await import('./NativeMaintenanceWorkspace.vue')},15000)
beforeEach(()=>{m.scope='3';m.runtimeState='ready';m.appInfo.mockResolvedValue(desktopInfo);m.clipboard.mockResolvedValue({success:true});setSiteContextMode('legacy');m.api.mockResolvedValue(snapshot())})
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks()})
it('native route renders actual API metadata, filters errors and shows running version without legacy endpoints',async()=>{
  const {view,router}=await mounted()
  try{
    expect(view.find('[data-testid="legacy"]').exists()).toBe(false)
    expect(view.text()).toContain('当前记录 2 / 本次运行累计 2')
    expect(view.text()).toContain('devices/{device_id} 404 2.6')
    expect(view.text()).toContain('sessions/{handle}/input 200 1.2')
    expect(view.text()).toContain('不是完整应用日志')
    await view.get('select').setValue('error');await flushPromises()
    expect(view.text()).not.toContain('sessions/{handle}/input 200')
    expect(view.text()).toContain('devices/{device_id} 404')
    const tag=document.createElement('meta')
    tag.name='nc-renderer-build'
    tag.content='1.6.0-dev.8+'+'a'.repeat(40)+'-dirty'
    tag.dataset.time='2026-12-30T00:00:00Z'
    document.head.append(tag)
    await router.replace({name:'logs',query:{tab:'about'}});await flushPromises()
    tag.remove()
    expect(view.text()).toContain('应用与 Renderer 版本不一致')
    expect(view.text()).toContain('a'.repeat(40))
    expect(view.text()).toContain('当前实际应用版本：1.6.0-dev.7')
    expect(view.text()).toContain('正式随包运行')
    expect(view.get('[data-testid="backend-build-status"]').text()).toBe('Backend Build ID 未核验（UNKNOWN）')
    expect(view.find('[data-testid="backend-build-details"]').exists()).toBe(false)
    expect(m.api.mock.calls.map(([path])=>path)).toEqual([`/api/v2/integer/diagnostics/requests?site_id=3&requested_launch_id=${m.launch}`])
  }finally{view.unmount()}
})

it('shows only the current Host-verified Backend build across runtime status changes',async()=>{
  m.appInfo.mockResolvedValueOnce({...desktopInfo,backendBuild})
  const {view}=await mounted('about')
  try{
    expect(view.get('[data-testid="backend-build-status"]').text()).toBe('Backend Build ID '+backendBuild.buildId)
    expect(view.get('[data-testid="backend-build-details"]').text()).toBe('后端版本 '+backendBuild.version+' · commit '+backendCommit)

    let finish!:(value:unknown)=>void
    m.appInfo.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    m.runtimeState='starting'
    m.listener?.({state:'starting'})
    await flushPromises()
    expect(view.get('[data-testid="backend-build-status"]').text()).toContain('UNKNOWN')

    m.appInfo.mockResolvedValueOnce({...desktopInfo,backendBuild:{status:'UNKNOWN'}})
    m.runtimeState='ready'
    m.listener?.({state:'ready'})
    await flushPromises()
    finish({...desktopInfo,backendBuild})
    await flushPromises()
    expect(view.get('[data-testid="backend-build-status"]').text()).toContain('UNKNOWN')
    expect(view.find('[data-testid="backend-build-details"]').exists()).toBe(false)
    expect(m.api).not.toHaveBeenCalled()
  }finally{view.unmount()}
})

it('rejects wrong site and discards late prior-runtime diagnostics',async()=>{
  m.api.mockResolvedValue({...snapshot(),site_id:'4'})
  const {view}=await mounted()
  try{
    expect(view.text()).toContain('当前运行 API 诊断记录暂不可读')
    expect(view.text()).not.toContain('devices/{device_id}')
    let finish!:(value:unknown)=>void
    m.api.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await view.findAll('button').find(btn=>btn.text()==='刷新日志')!.trigger('click')
    m.scope='4';m.runtimeState='starting';m.listener?.({state:'starting'});finish(snapshot());await flushPromises()
    expect(view.text()).not.toContain('devices/{device_id}')
  }finally{view.unmount()}
})

it('explicitly copies only the selected validated metadata, never envelope, user keyword, or additional response fields',async()=>{
  const loaded=snapshot()
  m.api.mockResolvedValue({...loaded,private:'PRIVATE_ENVELOPE',items:loaded.items.map(item=>({...item,request_body:'PRIVATE_PAYLOAD',credential:'PRIVATE_TOKEN'}))})
  const {view}=await mounted()
  try{
    expect(m.clipboard).not.toHaveBeenCalled()
    await view.get('select').setValue('error')
    await view.get('input').setValue('catalog')
    await flushPromises()
    await view.get('[data-testid="copy-runtime-diagnostics"]').trigger('click')
    await flushPromises()
    expect(m.clipboard).toHaveBeenCalledOnce()
    const text=m.clipboard.mock.lastCall![0] as string
    const report=JSON.parse(text)
    expect(report).toMatchObject({kind:'netconsole-v2-runtime-request-diagnostics',retention:'CURRENT_LAUNCH_BOUNDED',
      capacity:200,total_observed:2,retained_count:2,selected_count:1,selection:'CURRENT_VISIBLE_FILTERED_METADATA',items:[loaded.items[0]]})
    expect(report.items).toEqual([loaded.items[0]])
    expect(report.site_id).toBeUndefined()
    expect(report.launch_id).toBeUndefined()
    expect(report.keyword).toBeUndefined()
    expect(text).not.toContain('PRIVATE_')
    expect(text).not.toContain(m.launch)
    expect(view.text()).toContain('已复制点击时筛选的 1 条诊断')
  }finally{view.unmount()}
})
it('no diagnostic export or stale refresh while runtime rebinds, and failed clipboard is not success',async()=>{
  const {view}=await mounted()
  try{
    m.clipboard.mockResolvedValueOnce({success:false})
    await view.get('[data-testid="copy-runtime-diagnostics"]').trigger('click');await flushPromises()
    expect(view.text()).toContain('复制诊断未确认')
    expect(view.text()).not.toContain('已复制点击时')
    let finish!: (value:unknown)=>void
    m.clipboard.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await view.get('[data-testid="copy-runtime-diagnostics"]').trigger('click')
    const apiCount=m.api.mock.calls.length
    m.runtimeState='starting';m.listener?.({state:'starting'})
    await flushPromises()
    await view.get('[data-testid="copy-runtime-diagnostics"]').trigger('click')
    await view.findAll('button').find(btn=>btn.text()==='刷新日志')!.trigger('click')
    finish({success:true});await flushPromises()
    expect(m.api.mock.calls.length).toBe(apiCount)
    expect(m.clipboard.mock.calls.length).toBe(2)
    expect(view.text()).not.toContain('已复制点击时')
    expect(view.text()).not.toContain('devices/{device_id}')
  }finally{view.unmount()}
})

it('opens the real built-in command reference maintenance tab without old backend access',async()=>{
  const {view}=await mounted('command-reference')
  try{
    await vi.dynamicImportSettled();await flushPromises()
    expect(view.text()).toContain('随软件内置的静态命令说明')
    expect(view.text()).toContain('已归档 90')
    expect(m.api).not.toHaveBeenCalled()
  }finally{view.unmount()}
},15000)
