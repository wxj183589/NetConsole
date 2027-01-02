// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import RailPlacementImportDialog from './RailPlacementImportDialog.vue'
const m=vi.hoisted(()=>({preview:vi.fn(),commit:vi.fn(),ready:vi.fn(),confirm:vi.fn(),scope:{siteId:'8',launchId:'a'.repeat(32)}}))
vi.mock('../../api/v2RailPlacement',()=>({previewRailImport:m.preview,commitRailImport:m.commit}))
vi.mock('../../api/v2IntegerCatalog',()=>({getIntegerRuntimeReady:m.ready}))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:m.scope})}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:m.confirm})}))
it('previews existing integer engineering matches then explicitly confirms exact batch',async()=>{
  const binding={site_id:8,launch_id:m.scope.launchId},row={line:2,device_id:11,segment_id:12,ap_name:'AP1',organization:'A',controller:'AC1',from_station:'A',to_station:'B',direction:'UP',existing_count:0}
  m.preview.mockResolvedValueOnce({...binding,rows:[],errors:[{line:2,message:'身份不唯一'}],preview_digest:null}).mockResolvedValueOnce({...binding,rows:[row],errors:[],preview_digest:'1'.repeat(64)})
  m.commit.mockResolvedValue({...binding,rows:[row]})
  m.ready.mockResolvedValue({...binding,rail_placement_edit_enabled:true});m.confirm.mockResolvedValue(true)
  const w=mount(RailPlacementImportDialog,{props:{modelValue:true,scope:m.scope},global:{stubs:{
    ElDialog:{template:'<section><slot/><slot name="footer"/></section>'},
    ElInput:{props:['modelValue'],emits:['update:modelValue'],template:'<textarea :value="modelValue" @input="$emit(\'update:modelValue\',$event.target.value)"/>'},
    ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},
    ElAlert:{props:['title'],template:'<p>{{title}}</p>'},ElTable:true,ElTableColumn:true}}})
  const text='AP名称\tAP组织\tAC名称\t起点站\t终点站\t方向\nAP1\tA\tAC1\tA\tB\tUP'
  await w.get('[data-testid="rail-import-text"]').setValue(text)
  await w.get('[data-testid="rail-import-preview"]').trigger('click');await flushPromises()
  expect(w.text()).toContain('身份不唯一');expect(w.get('[data-testid="rail-import-confirm"]').attributes('disabled')).toBeDefined()
  await w.get('[data-testid="rail-import-preview"]').trigger('click');await flushPromises()
  await w.get('[data-testid="rail-import-confirm"]').trigger('click');await flushPromises()
  expect(m.commit).toHaveBeenCalledExactlyOnceWith(m.scope,text,'1'.repeat(64))
  expect(w.text()).toContain('已独立读回 1 条工程关联');expect(w.emitted('created')).toEqual([[1]])
  w.unmount()
})
