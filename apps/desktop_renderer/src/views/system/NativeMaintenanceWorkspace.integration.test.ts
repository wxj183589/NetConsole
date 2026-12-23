// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { createRouter,createMemoryHistory } from 'vue-router'
import { defineComponent } from 'vue'
import { afterEach,beforeAll,beforeEach,expect,it,vi } from 'vitest'
import { setSiteContextMode,clearSiteContext } from '../../stores/siteContext'
const m=vi.hoisted(()=>({api:vi.fn(),scope:'3',launch:'a'.repeat(32),listener:undefined as undefined|(()=>void)}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:{siteId:m.scope,launchId:m.launch}}),
  getPlatformAdapter:()=>({getAppInfo:async()=>({version:'1.6.0-dev.7',platform:'win32',isPackaged:true})}),
  onPlatformRuntimeStatusChanged:(fn:()=>void)=>{m.listener=fn;return()=>{m.listener=undefined}},
}))
vi.mock('./SystemMaintenanceView.vue',()=>({default:{template:'<div data-testid="legacy">legacy</div>'}}))
import SystemMaintenanceEntry from './SystemMaintenanceEntry.vue'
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
beforeEach(()=>{m.scope='3';setSiteContextMode('legacy');m.api.mockResolvedValue(snapshot())})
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
    await router.replace({name:'logs',query:{tab:'about'}});await flushPromises()
    expect(view.text()).toContain('当前实际应用版本：1.6.0-dev.7')
    expect(view.text()).toContain('正式随包运行')
    expect(m.api.mock.calls.map(([path])=>path)).toEqual([`/api/v2/integer/diagnostics/requests?site_id=3&requested_launch_id=${m.launch}`])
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
    m.scope='4';m.listener?.();finish(snapshot());await flushPromises()
    expect(view.text()).not.toContain('devices/{device_id}')
  }finally{view.unmount()}
})
