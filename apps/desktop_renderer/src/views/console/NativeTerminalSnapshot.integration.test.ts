// @vitest-environment happy-dom
import {mount,flushPromises} from '@vue/test-utils'
import {expect,it,vi} from 'vitest'
const m=vi.hoisted(()=>({lines:[] as string[],api:vi.fn(),save:vi.fn(),success:vi.fn()}))
vi.mock('@xterm/xterm',()=>({Terminal:class {
  options={}
  buffer={active:{get length(){return m.lines.length},getLine:(index:number)=>({translateToString:()=>m.lines[index]})}}
  open(){} loadAddon(){} writeln(text:string){m.lines.push(text)} write(text:string){m.lines.push(text)}
  onKey(){} onData(){} onResize(){} focus(){} dispose(){}
}}))
vi.mock('@xterm/addon-fit',()=>({FitAddon:class {fit(){}}}))
vi.mock('@xterm/addon-search',()=>({SearchAddon:class {}}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({v2RuntimeTerminal:true,integerPersistentReadOnly:{siteId:'7',launchId:'a'.repeat(32)}}),
  getPlatformAdapter:()=>({saveV2NativeTerminalSnapshot:m.save}),
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessage:{success:m.success,error:vi.fn(),warning:vi.fn(),info:vi.fn()}}))
import TerminalPane from './TerminalPane.vue'
it('user saves only active terminal displayed cells after native read; hidden pane has no save action',async()=>{
  m.lines=[]
  m.api.mockResolvedValueOnce({site_id:'7',launch_id:'a'.repeat(32),sequence:1,data:'actual native displayed text 版本'})
    .mockImplementation(()=>new Promise(()=>{}))
  m.save.mockResolvedValue({status:'saved'})
  const wrapper=mount(TerminalPane,{props:{nativeScope:{siteId:'7',launchId:'a'.repeat(32)},active:true,workspaceVisible:true,
    session:{session_handle:9,device_id:12,address_id:13,role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN',deviceName:'Fixture'}},
    global:{stubs:{TerminalPasteDialog:true,NcContextMenu:true}}})
  try{
    await flushPromises()
    expect(m.save).not.toHaveBeenCalled()
    await wrapper.get('.terminal-buffer-save').trigger('click')
    await flushPromises()
    expect(m.save).toHaveBeenCalledExactlyOnceWith({siteId:'7',launchId:'a'.repeat(32),handle:'9',deviceId:'12',addressId:'13',role:'BACKUP',protocol:'SSH',
      text:expect.stringContaining('actual native displayed text 版本'),truncated:false})
    expect(m.success).toHaveBeenCalled()
    await wrapper.setProps({active:false})
    expect(wrapper.find('.terminal-buffer-save').exists()).toBe(false)
  }finally{wrapper.unmount()}
})
