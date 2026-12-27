// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
const m=vi.hoisted(()=>({api:vi.fn()}))
const site='8',launch='a'.repeat(32)
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:{siteId:'8',launchId:'a'.repeat(32)},v2RuntimeCollectionOperations:['config-snapshot']}),
  onPlatformRuntimeStatusChanged:()=>()=>undefined,getPlatformAdapter:()=>({}),
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue',()=>({default:{props:['model'],template:'<div data-testid="diff">{{model.original.content}} → {{model.modified.content}}</div>'}}))
import Workspace from './ConfigCollectionNativeWorkspace.vue'
afterEach(()=>{clearSiteContext();setSiteContextMode('legacy');vi.clearAllMocks()})
const binding={site_id:site,launch_id:launch,device_id:'9',address_id:'10'}
const full={task_id:'12',session_id:'13',observed_at_ns:'2000',outcome:'OBSERVED',fact_count:2}
const content={...binding,task_id:'12',observed_at_ns:'2000',running:'new',saved:'old',comparison:{
  rows:[{left_line:1,left_text:'old',right_line:1,right_text:'new',status:'~'}],summary:{added:0,removed:0,modified:1},
}}
function open(){
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:site,display_name:'Test',revision:launch})
  const device={device_id:'9',name:'Switch',kind:'switch',org_id:null,retired:false}
  const empty={items:[],next_cursor:null,has_more:false}
  m.api.mockReset().mockImplementation(async(path:string)=>{
    if(path.includes('/devices?'))return {...binding,...empty,items:[device]}
    if(path.includes('/devices/9?'))return {...binding,device,addresses:{...empty,items:[{address_id:'10',role:'PRIMARY',address:'192.0.2.1'}]},ports:empty,fit_aps:empty}
    if(path.includes('/config-snapshot?'))return {...binding,items:[]}
    throw Error(path)
  })
  const wrapper=mount(Workspace,{global:{directives:{loading:()=>undefined},stubs:{
    NcDataTable:{props:['data'],emits:['row-click'],template:`<button v-for="row in data" @click="$emit('row-click',row)">{{row.name}}</button>`},
    ElButton:{props:['disabled'],emits:['click'],template:`<button :disabled="disabled" @click="$emit('click')"><slot/></button>`},
    ElSelect:true,ElOption:true,ElInput:true,ElAlert:{props:['title'],template:'<p>{{title}}</p>'},RouterLink:true,
  }}})
  const click=(label:string)=>wrapper.findAll('button').find(button=>button.text()===label)!.trigger('click')
  return {wrapper,click}
}
it('opens the latest complete saved-to-running comparison after newer raw-only pages',async()=>{
  const {wrapper,click}=open()
  try{
    await flushPromises();await click('Switch');await flushPromises()
    const raw=Array.from({length:100},(_,i)=>({...full,task_id:String(300-i),observed_at_ns:String(4000-i),outcome:'RAW_ONLY',fact_count:null}))
    m.api.mockResolvedValueOnce({...binding,items:raw}).mockResolvedValueOnce({...binding,items:[full]}).mockResolvedValueOnce(content)
    await click('最新差异');await flushPromises()
    expect(wrapper.get('[data-testid="diff"]').text()).toBe('old → new')
    expect(m.api.mock.calls.at(-2)?.[0]).toContain('before_task_id=201')
    expect(m.api.mock.lastCall?.[0]).toContain('/config-snapshot/12?')
    expect(m.api.mock.lastCall?.[0]).toContain('address_id=10')
  }finally{wrapper.unmount()}
})
it('keeps the loaded history and its pagination cursor after showing the latest diff',async()=>{
  const {wrapper,click}=open()
  try{
    await flushPromises();await click('Switch');await flushPromises()
    const older={...full,task_id:'11',observed_at_ns:'1000'}
    m.api.mockResolvedValueOnce({...binding,items:[full],has_more:true})
    await click('刷新历史');await flushPromises()
    m.api.mockResolvedValueOnce({...binding,items:[older],has_more:true})
    await click('加载更早历史');await flushPromises()
    expect(wrapper.text()).toContain('2 次采集')

    m.api.mockResolvedValueOnce({...binding,items:[full],has_more:true}).mockResolvedValueOnce(content)
    await click('最新差异');await flushPromises()
    expect(wrapper.get('[data-testid="diff"]').text()).toBe('old → new')
    expect(wrapper.text()).toContain('2 次采集')

    m.api.mockResolvedValueOnce({...binding,items:[],has_more:false})
    await click('加载更早历史');await flushPromises()
    expect(m.api.mock.lastCall?.[0]).toContain('before_task_id=11')
    expect(wrapper.text()).toContain('2 次采集')
    expect(wrapper.find('[data-testid="config-history-more"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
it('cancels a latest comparison when the selected site is left and ignores the late content',async()=>{
  const {wrapper,click}=open()
  try{
    await flushPromises();await click('Switch');await flushPromises()
    let finish!:(value:unknown)=>void
    m.api.mockResolvedValueOnce({...binding,items:[full]}).mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await click('最新差异');await flushPromises()
    const signal=m.api.mock.lastCall?.[1].signal as AbortSignal
    setActiveSiteContext({site_id:'7',display_name:'Other',revision:launch});await flushPromises()
    expect(signal.aborted).toBe(true)
    finish(content);await flushPromises()
    expect(wrapper.find('[data-testid="diff"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
it('keeps verified content available when the backend cannot produce a bounded comparison',async()=>{
  const {wrapper,click}=open()
  try{
    await flushPromises();await click('Switch');await flushPromises()
    m.api.mockResolvedValueOnce({...binding,items:[full]}).mockResolvedValueOnce({...content,comparison:null})
    await click('最新差异');await flushPromises()
    expect(wrapper.text()).toContain('配置规模超出差异计算上限')
    expect(wrapper.get('pre').text()).toBe('new')
    expect(wrapper.find('[data-testid="diff"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
it.each(['empty','failed'])('shows an explicit %s result and permits a user retry',async outcome=>{
  const {wrapper,click}=open()
  try{
    await flushPromises();await click('Switch');await flushPromises()
    if(outcome==='empty')m.api.mockResolvedValueOnce({...binding,items:[]})
    else m.api.mockRejectedValueOnce(Error('unavailable'))
    await click('最新差异');await flushPromises()
    expect(wrapper.text()).toContain(outcome==='empty'?'暂无完整配置快照':'最新配置差异未能核实')
    expect(wrapper.find('[data-testid="diff"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="config-latest-diff"]').attributes('disabled')).toBeUndefined()
    m.api.mockResolvedValueOnce({...binding,items:[full]}).mockResolvedValueOnce(content)
    await click('最新差异');await flushPromises()
    expect(wrapper.get('[data-testid="diff"]').text()).toBe('old → new')
  }finally{wrapper.unmount()}
})
