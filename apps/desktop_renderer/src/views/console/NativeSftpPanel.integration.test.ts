// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { expect,it,vi } from 'vitest'
const m=vi.hoisted(()=>({api:vi.fn(),download:vi.fn(),upload:vi.fn(),mkdir:vi.fn(),rename:vi.fn(),deleteFile:vi.fn(),prompt:vi.fn(),launch:'a'.repeat(32)}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({v2RuntimeTerminal:true,integerPersistentReadOnly:{siteId:'7',launchId:m.launch}}),
  getPlatformAdapter:()=>({downloadV2NativeSftp:m.download,uploadV2NativeSftp:m.upload,mkdirV2NativeSftp:m.mkdir,renameV2NativeSftp:m.rename,deleteV2NativeSftp:m.deleteFile}),
}))
vi.mock('element-plus',async original=>({...await original<typeof import('element-plus')>(),ElMessageBox:{prompt:m.prompt}}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
import NativeSftpPanel from './NativeSftpPanel.vue'
import SftpFileTable from './SftpFileTable.vue'
const Button=defineComponent({props:{disabled:Boolean,loading:Boolean},emits:['click'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'})
it('uses original mature file table and exact native SSH scope for browse then selected safe download and upload',async()=>{
  const scope={siteId:'7',launchId:m.launch}
  const file={name:'fixture.bin',remote_path:'/home/fixture.bin',is_dir:false,file_type:'file',size:4,modified_time:null,permissions:'-rw-------'}
  const dir={name:'sub',remote_path:'/home/sub',is_dir:true,file_type:'directory',size:null,modified_time:null,permissions:'drwx------'}
  const binding={site_id:'7',launch_id:m.launch,root_path:'/home'}
  m.api.mockImplementation(async(path:string)=>{
    if(path.includes('remote_path=%2Fhome%2Fsub'))return {...binding,path:'/home/sub',items:[]}
    return {...binding,path:'/home',items:[file,dir]}
  })
  m.download.mockResolvedValue({status:'saved'})
  m.upload.mockResolvedValue({status:'uploaded'})
  const wrapper=mount(NativeSftpPanel,{props:{scope,session:{session_handle:9,device_id:12,address_id:13,deviceName:'Synthetic',role:'BACKUP',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}},
    global:{stubs:{'el-button':Button,'el-input':true,'el-table':true,'el-table-column':true}}})
  try{
    await flushPromises()
    const table=wrapper.getComponent(SftpFileTable)
    expect(table.props('entries').length).toBe(2)
    table.vm.$emit('open',{...dir,category:'directory'})
    await flushPromises()
    expect(table.props('entries')).toEqual([])
    expect(m.api.mock.calls.at(-1)?.[0]).toContain('/terminal/sessions/9/sftp?site_id=7&requested_launch_id='+m.launch+'&remote_path=%2Fhome%2Fsub')
    await wrapper.get('[title="上级目录"]').trigger('click')
    await flushPromises()
    table.vm.$emit('select',{...file,category:'file'},true)
    await flushPromises()
    let finishDownload!:(value:{status:string})=>void
    m.download.mockImplementationOnce(()=>new Promise(resolve=>{finishDownload=resolve}))
    await wrapper.findAll('button').find(button=>button.text()==='下载选中文件')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[aria-label="关闭文件面板"]').attributes('disabled')).toBeDefined()
    expect(wrapper.emitted('busy')?.at(-1)).toEqual([true])
    finishDownload({status:'saved'})
    await flushPromises()
    expect(wrapper.get('[aria-label="关闭文件面板"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.emitted('busy')?.at(-1)).toEqual([false])
    expect(m.download).toHaveBeenCalledExactlyOnceWith({handle:'9',remotePath:'/home/fixture.bin'})
    expect(wrapper.text()).toContain('文件校验并保存成功')
    await wrapper.findAll('button').find(button=>button.text()==='上传新文件')!.trigger('click')
    await flushPromises()
    expect(m.upload).toHaveBeenCalledExactlyOnceWith({handle:'9',remoteDirectory:'/home'})
    expect(wrapper.text()).toContain('远程新文件已上传并校验')
    m.prompt.mockResolvedValue({value:'new dir'})
    m.mkdir.mockResolvedValue({status:'created'})
    await wrapper.findAll('button').find(button=>button.text()==='新建目录')!.trigger('click')
    await flushPromises()
    expect(m.mkdir).toHaveBeenCalledExactlyOnceWith({handle:'9',remoteDirectory:'/home',name:'new dir'})
    expect(wrapper.text()).toContain('远程新目录已创建并确认')
    m.prompt.mockRejectedValueOnce('cancel')
    await wrapper.findAll('button').find(button=>button.text()==='新建目录')!.trigger('click')
    await flushPromises()
    expect(m.mkdir).toHaveBeenCalledTimes(1)
    table.vm.$emit('select',{...file,category:'file'},true)
    await flushPromises()
    m.prompt.mockResolvedValue({value:'renamed.bin'})
    m.rename.mockResolvedValue({status:'renamed'})
    await wrapper.findAll('button').find(button=>button.text()==='改名选中文件')!.trigger('click')
    await flushPromises()
    expect(m.rename).toHaveBeenCalledExactlyOnceWith({handle:'9',remoteSource:'/home/fixture.bin',name:'renamed.bin'})
    expect(wrapper.text()).toContain('远程文件已改名并确认')
    table.vm.$emit('select',{...file,category:'file'},true)
    await flushPromises()
    m.deleteFile.mockResolvedValueOnce({status:'cancelled'})
    await wrapper.findAll('button').find(button=>button.text()==='删除选中文件')!.trigger('click')
    await flushPromises()
    expect(m.deleteFile).toHaveBeenCalledExactlyOnceWith({handle:'9',remoteSource:'/home/fixture.bin'})
    m.deleteFile.mockResolvedValueOnce({status:'deleted'})
    await wrapper.findAll('button').find(button=>button.text()==='删除选中文件')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('远程文件已删除并确认')
    let finishPrompt!:(value:{value:string})=>void
    m.prompt.mockImplementationOnce(()=>new Promise(resolve=>{finishPrompt=resolve}))
    await wrapper.findAll('button').find(button=>button.text()==='新建目录')!.trigger('click')
    await wrapper.setProps({scope:{siteId:'8',launchId:'d'.repeat(32)}})
    finishPrompt({value:'stale dir'})
    await flushPromises()
    expect(m.mkdir).toHaveBeenCalledTimes(1)


  }finally{wrapper.unmount()}
})
