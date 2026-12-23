// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { afterEach,expect,it,vi } from 'vitest'
import { setActiveSiteContext,clearSiteContext,setSiteContextMode } from '../../stores/siteContext'
const m=vi.hoisted(()=>({site:'8',launch:'a'.repeat(32),api:vi.fn(),request:vi.fn()}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({integerPersistentReadOnly:{siteId:m.site,launchId:m.launch},v2RuntimeCollectionOperations:['config-snapshot']}),
  getPlatformAdapter:()=>({requestV2NativeCollection:m.request}),
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('./ConfigCollectionView.vue',()=>({default:{template:'<div data-testid="legacy-config">legacy</div>'}}))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue',()=>({default:{props:['model'],template:'<div data-testid="config-diff">{{model.original.content}} → {{model.modified.content}}</div>'}}))
import ConfigCollectionEntry from './ConfigCollectionEntry.vue'
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks()})

it('selects a registered device backup address, runs ordinary native collection and opens persisted snapshot comparison',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:m.site,display_name:'测试局点',revision:m.launch})
  const scope={site_id:m.site,launch_id:m.launch,device_id:'9007199254740994',address_id:'12'}
  const device={device_id:scope.device_id,name:'Synthetic switch',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const empty={items:[],next_cursor:null,has_more:false}
  let captured=false
  m.request.mockImplementation(async()=>{captured=true;return {status:'observed'}})
  m.api.mockImplementation(async(path:string)=>{
    if(path.includes('/catalog/devices?'))return {...scope,items:[device],next_cursor:null,has_more:false}
    if(path.includes('/catalog/devices/'+device.device_id))return {...scope,device,addresses:{...empty,items:[{address_id:11,role:'PRIMARY',address:'192.0.2.1'},{address_id:12,role:'BACKUP',address:'192.0.2.2'}]},ports:empty,fit_aps:empty}
    if(path.includes('/config-snapshot?'))return {...scope,address_id:new URL(path,'http://localhost').searchParams.get('address_id'),items:captured?[{task_id:'13',session_id:'14',observed_at_ns:'1000000000000',outcome:'OBSERVED',fact_count:2}]:[]}
    if(path.includes('/config-snapshot/13?'))return {...scope,task_id:'13',observed_at_ns:'1000000000000',saved:'sysname A',running:'sysname B',comparison:{rows:[{left_line:1,left_text:'sysname A',right_line:1,right_text:'sysname B',status:'~'}],summary:{added:0,removed:0,modified:1}}}
    throw new Error('unexpected '+path)
  })
  const wrapper=mount(ConfigCollectionEntry,{global:{stubs:{
    NcDataTable:{props:['data'],emits:['row-click'],template:'<div><div v-for="row in data" :key="row.device_id||row.task_id"><button v-if="row.device_id" @click="$emit(\'row-click\',row)">{{row.name}}</button><slot v-else name="cell-actions" :row="row"/></div></div>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue','change'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value);$emit(\'change\')"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElButton:{props:['disabled'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'},
    ElInput:true,ElAlert:{props:['title'],template:'<div>{{title}}</div>'},RouterLink:true,
  },directives:{loading:()=>{}}}})
  try{
    await flushPromises()
    expect(wrapper.find('[data-testid="legacy-config"]').exists()).toBe(false)
    await wrapper.findAll('button').find(b=>b.text()==='Synthetic switch')!.trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="config-address"]').setValue('12')
    await flushPromises()
    await wrapper.get('[data-testid="config-collect"]').trigger('click')
    await flushPromises()
    expect(m.request).toHaveBeenCalledExactlyOnceWith({operation:'config-snapshot',deviceId:device.device_id,addressId:'12'})
    expect(wrapper.text()).toContain('运行与保存配置已写入快照历史')
    await wrapper.findAll('button').find(b=>b.text()==='查看')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('sysname B')
    await wrapper.findAll('button').find(b=>b.text()==='对比差异')!.trigger('click')
    expect(wrapper.get('[data-testid="config-diff"]').text()).toContain('sysname A → sysname B')
  }finally{wrapper.unmount()}
})
