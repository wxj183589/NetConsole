// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'
import type { ConfigHistoryItem } from '../../api/v2ConfigSnapshot'

const m=vi.hoisted(()=>({list:vi.fn(),detail:vi.fn(),history:vi.fn(),compare:vi.fn(),content:vi.fn(),exportFile:vi.fn(),rawReceipt:vi.fn(),download:vi.fn(),clearSelection:vi.fn()}))
const site='8',launch='a'.repeat(32)
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:{siteId:'8',launchId:'a'.repeat(32)},v2RuntimeCollectionOperations:['config-snapshot']}),onPlatformRuntimeStatusChanged:()=>()=>undefined,getPlatformAdapter:()=>({downloadBackendResource:m.download})}))
vi.mock('../../api/v2DeviceInventory',()=>({listIntegerInventory:m.list,getIntegerInventoryDetail:m.detail}))
vi.mock('../../api/v2ConfigSnapshot',()=>({listNativeConfigHistory:m.history,readNativeConfigContent:m.content,readNativeConfigRawReceipt:m.rawReceipt,compareNativeConfigs:m.compare,exportNativeConfig:m.exportFile,readConfigBatch:vi.fn(),previewConfigBatch:vi.fn()}))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue',()=>({default:{name:'ConfigDiffViewer',props:['model'],template:'<div data-testid="selection-diff" />'}}))
import ConfigCollectionNativeWorkspace from './ConfigCollectionNativeWorkspace.vue'

afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks()})
function open(){
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:site,display_name:'配置选择 TEST',revision:launch})
  const devices=[1,2].map(index=>({device_id:String(index),name:'Same name',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}))
  m.list.mockResolvedValue({site_id:site,launch_id:launch,items:devices,has_more:false,next_cursor:null})
  m.detail.mockImplementation(async(_:string,id:string)=>({site_id:site,launch_id:launch,device:devices.find(row=>row.device_id===id),addresses:{items:[{address_id:'11',role:'PRIMARY',address:'192.0.2.1'},{address_id:'12',role:'BACKUP',address:'192.0.2.2'}]}}))
  m.history.mockImplementation(async()=>({items:[101,102,103].map(id=>({task_id:String(id),session_id:String(id+100),observed_at_ns:String(BigInt(id)*1000000000n),outcome:'OBSERVED',fact_count:2})),has_more:false}))
  m.compare.mockResolvedValue({left:{content:'old'},right:{content:'new'},comparison:{rows:[{left_line:1,left_text:'old',right_line:1,right_text:'new',status:'~'}],summary:{added:0,removed:0,modified:1}}})
  m.exportFile.mockResolvedValue('saved')
  const wrapper=mount(ConfigCollectionNativeWorkspace,{global:{directives:{loading:()=>undefined},stubs:{
    NcDataTable:{name:'NcDataTable',props:['data','columns','tableId'],emits:['row-click','selection-change'],setup:()=>({clearSelection:m.clearSelection}),template:'<div><div v-for="row in data" :key="row.device_id||row.task_id"><button v-if="row.device_id" :data-device="row.device_id" @click="$emit(\'row-click\',row)">{{row.name}}</button><slot v-else name="cell-actions" :row="row"/></div></div>'},
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value)"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElInput:true,ElAlert:{props:['title'],template:'<p>{{title}}</p>'},RouterLink:true,
  }}})
  const history=()=>wrapper.findAllComponents({name:'NcDataTable'}).find(table=>table.props('tableId')==='config-snapshots')!
  const rows=()=>history().props('data') as ConfigHistoryItem[]
  const check=async(values:ConfigHistoryItem[])=>{history().vm.$emit('selection-change',values);await flushPromises()}
  const click=(text:string)=>wrapper.findAll('button').find(button=>button.text()===text)!.trigger('click')
  const choose=async(id='1')=>{await wrapper.get('[data-device="'+id+'"]').trigger('click');await flushPromises()}
  return {wrapper,history,rows,check,click,choose}
}
it.each(['running','saved'] as const)('compares two checked %s snapshots and exports precisely that pair in both formats',async configType=>{
  const {wrapper,history,rows,check,click,choose}=open()
  try{
    await flushPromises();await choose()
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue(configType)
    expect(history().props('columns')).toContainEqual(expect.objectContaining({type:'selection',valueType:'selection'}))
    await check([rows()[1]!,rows()[0]!]);await click('比较左右快照');await flushPromises()
    expect(m.compare).toHaveBeenCalledWith(expect.objectContaining({deviceId:'1',addressId:'11',taskId:'102',configType}),expect.objectContaining({deviceId:'1',addressId:'11',taskId:'101',configType}),expect.any(AbortSignal))
    for(const format of ['txt','json']){
      await click('导出 '+format.toUpperCase());await flushPromises()
      expect(m.exportFile).toHaveBeenLastCalledWith(site,launch,{kind:'comparison',format,left:{deviceId:'1',addressId:'11',taskId:'102',configType},right:{deviceId:'1',addressId:'11',taskId:'101',configType}})
    }
  }finally{wrapper.unmount()}
})
it.each([1,3])('does not fall back to a manual comparison while %s history rows are checked',async count=>{
  const {wrapper,rows,check,click,choose}=open()
  try{
    await flushPromises();await choose();await click('设为左侧');await choose('2');await click('设为右侧')
    await check(rows().slice(0,count))
    expect(wrapper.findAll<HTMLButtonElement>('button').find(button=>button.text()==='比较左右快照')!.element.disabled).toBe(true)
    expect(wrapper.find('[data-testid="selection-diff"]').exists()).toBe(false)
    expect(m.compare).not.toHaveBeenCalled();expect(m.exportFile).not.toHaveBeenCalled()
    await check([]);await click('比较左右快照');await flushPromises()
    expect(m.compare).toHaveBeenCalledWith(expect.objectContaining({deviceId:'1'}),expect.objectContaining({deviceId:'2'}),expect.any(AbortSignal))
  }finally{wrapper.unmount()}
})
it.each(['device','address','type','refresh'] as const)('clears checked history rows on %s while retaining the explicit cross-device pair',async change=>{
  const {wrapper,rows,check,click,choose}=open()
  try{
    await flushPromises();await choose();await click('设为左侧');await choose('2');await click('设为右侧')
    const oldRows=rows();await check(oldRows.slice(0,2));m.clearSelection.mockClear()
    if(change==='device')await choose()
    if(change==='address')await wrapper.get('[data-testid="config-address"]').setValue('12')
    if(change==='type')await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    if(change==='refresh')await click('刷新历史')
    await flushPromises()
    expect(m.clearSelection).toHaveBeenCalled()
    await click('比较左右快照');await flushPromises()
    expect(m.compare).toHaveBeenLastCalledWith(expect.objectContaining({deviceId:'1',addressId:'11',configType:'running'}),expect.objectContaining({deviceId:'2',addressId:'11',configType:'running'}),expect.any(AbortSignal))
  }finally{wrapper.unmount()}
})
it('discards a late comparison after the checked pair is reduced to one snapshot',async()=>{
  const {wrapper,rows,check,click,choose}=open()
  let finish!:(value:unknown)=>void
  const result={left:{content:''},right:{content:''},comparison:{rows:[],summary:{added:0,removed:0,modified:0}}}
  m.compare.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}))
  try{
    await flushPromises();await choose();await check(rows().slice(0,2));await click('比较左右快照');await flushPromises()
    const signal=m.compare.mock.calls[0]![2] as AbortSignal
    await check(rows().slice(0,1));expect(signal.aborted).toBe(true)
    finish(result);await flushPromises()
    expect(wrapper.find('[data-testid="selection-diff"]').exists()).toBe(false)
    expect(wrapper.findAll('button').some(button=>button.text()==='导出 JSON')).toBe(false)
  }finally{wrapper.unmount()}
})
it.each(['stale','duplicate','incomplete'] as const)('rejects a %s checked pair without silently using manual choices',async failure=>{
  const {wrapper,rows,check,click,choose}=open()
  try{
    await flushPromises();await choose();await click('设为左侧')
    const oldRows=rows()
    if(failure==='incomplete')m.history.mockResolvedValueOnce({items:[{...oldRows[0],outcome:'RAW_ONLY',fact_count:null},oldRows[1]],has_more:false})
    await choose('2');await click('设为右侧')
    await check(failure==='stale'?oldRows.slice(0,2):failure==='duplicate'?[rows()[0]!,rows()[0]!]:rows())
    expect(wrapper.findAll<HTMLButtonElement>('button').find(button=>button.text()==='比较左右快照')!.element.disabled).toBe(true)
    expect(m.compare).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="selection-diff"]').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
it.each(['running','saved'] as const)('downloads complete history %s TXT without opening the body',async configType=>{
  const {wrapper,click,choose}=open()
  try{
    await flushPromises();await choose()
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue(configType)
    if(configType==='saved'){await choose('2');await wrapper.get('[data-testid="config-address"]').setValue('12');await flushPromises()}
    await wrapper.findAll('button').filter(button=>button.text()==='下载 TXT')[configType==='saved'?1:0]!.trigger('click');await flushPromises()
    expect(m.exportFile).toHaveBeenCalledExactlyOnceWith(site,launch,{kind:'snapshot',format:'txt',snapshot:{deviceId:configType==='saved'?'2':'1',addressId:configType==='saved'?'12':'11',taskId:configType==='saved'?'102':'101',configType}})
    expect(wrapper.find('.result-card').exists()).toBe(false);expect(m.content).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('配置证据已保存到选择的本机文件')
    await choose(configType==='saved'?'1':'2');expect(wrapper.text()).not.toContain('配置证据已保存到选择的本机文件')
  }finally{wrapper.unmount()}
})
it('does not open an incomplete observed history row',async()=>{
  const {wrapper,rows,choose}=open()
  try{
    await flushPromises();await choose();await flushPromises()
    rows()[0]!.fact_count=1
    await flushPromises()
    const view=wrapper.findAll('button').find(button=>button.text()==='查看')!
    expect(view.attributes('disabled')).toBe('')
    await view.trigger('click');await flushPromises()
    expect(m.content).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})
it('does not use an incomplete observed history row for comparison',async()=>{
  const {wrapper,rows,choose}=open()
  try{
    await flushPromises();await choose();await flushPromises()
    rows()[0]!.fact_count=1
    await flushPromises()
    const left=wrapper.findAll('button').find(button=>button.text()==='设为左侧')!
    expect(left.attributes('disabled')).toBe('')
    await left.trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('尚未选择')
    expect(m.compare).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})
it.each(['cancelled','failed','exists','rejected'] as const)('reports history save %s truthfully',async status=>{
  const {wrapper,click,choose}=open()
  try{
    await flushPromises();await choose()
    if(status==='rejected')m.exportFile.mockRejectedValueOnce(new Error('unavailable'))
    else m.exportFile.mockResolvedValueOnce(status)
    await click('下载 TXT');await flushPromises()
    expect(wrapper.text()).not.toContain('配置证据已保存到选择的本机文件')
    if(status==='cancelled')expect(wrapper.text()).not.toContain('配置导出未确认')
    if(status==='failed')expect(wrapper.text()).toContain('配置导出完整性未确认')
    if(status==='exists')expect(wrapper.text()).toContain('本机目标文件已存在')
    if(status==='rejected')expect(wrapper.text()).toContain('配置导出未确认')
  }finally{wrapper.unmount()}
})
it.each(['device','address','type','refresh','scope','row'] as const)('discards history save completion after %s changes and blocks duplicate clicks',async change=>{
  const {wrapper,rows,click,choose}=open()
  let finish!:(value:string)=>void
  m.exportFile.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}))
  try{
    await flushPromises();await choose();await click('下载 TXT');await click('下载 TXT')
    expect(m.exportFile).toHaveBeenCalledTimes(1)
    if(change==='device')await choose('2')
    if(change==='address')await wrapper.get('[data-testid="config-address"]').setValue('12')
    if(change==='type')await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    if(change==='refresh')await click('刷新历史')
    if(change==='scope')setActiveSiteContext({site_id:'9',display_name:'Other',revision:launch})
    if(change==='row')rows()[0]!.session_id='999'
    await flushPromises();finish('saved');await flushPromises()
    expect(wrapper.text()).not.toContain('配置证据已保存到选择的本机文件')
  }finally{wrapper.unmount()}
})
it.each(['RAW_ONLY','incomplete','task','session'] as const)('refuses history export and Raw actions with %s evidence',async invalid=>{
  const {wrapper,rows,click,choose}=open()
  try{
    await flushPromises();await choose()
    const row=rows()[0]!
    if(invalid==='RAW_ONLY')row.outcome='RAW_ONLY'
    if(invalid==='incomplete')row.fact_count=1
    if(invalid==='task')row.task_id='9223372036854775808'
    if(invalid==='session')row.session_id='01'
    await flushPromises();await click('下载 TXT');await flushPromises()
    expect(m.exportFile).not.toHaveBeenCalled()
    for(const action of ['preview','save']){
      const button=wrapper.findAll('[data-testid="config-history-raw-'+action+'"]')[0]!
      expect(button.attributes('disabled')).toBe('')
      await button.trigger('click')
    }
    expect(m.rawReceipt).not.toHaveBeenCalled()
  }finally{wrapper.unmount()}
})

it('drops a late native Raw save result after rebinding the site',async()=>{
  const {wrapper,choose}=open()
  let finish!:(result:{status:'saved'})=>void
  m.rawReceipt.mockResolvedValueOnce('d'.repeat(64))
  m.download.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}))
  try{
    await flushPromises();await choose()
    await wrapper.findAll('[data-testid="config-history-raw-save"]')[0]!.trigger('click')
    await flushPromises()
    expect(m.download).toHaveBeenCalledTimes(1)
    setActiveSiteContext({site_id:'9',display_name:'Other',revision:launch})
    setActiveSiteContext({site_id:site,display_name:'Returned',revision:launch})
    await flushPromises();await choose()
    finish({status:'saved'});await flushPromises()
    expect(wrapper.text()).not.toContain('已核验并保存所选配置采集 Raw')
    expect(wrapper.findAll('[data-testid="config-history-raw-save"]')[0]!.attributes('disabled')).toBeUndefined()
  }finally{wrapper.unmount()}
})
