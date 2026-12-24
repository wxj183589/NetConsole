// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { expect,it,vi } from 'vitest'
const m=vi.hoisted(()=>({api:vi.fn(),download:vi.fn(),reveal:vi.fn(),upload:vi.fn(),mkdir:vi.fn(),rename:vi.fn(),deleteFile:vi.fn(),prompt:vi.fn(),launch:'a'.repeat(32)}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({v2RuntimeTerminal:true,integerPersistentReadOnly:{siteId:'7',launchId:m.launch}}),
  getPlatformAdapter:()=>({downloadV2NativeSftp:m.download,revealV2NativeSftp:m.reveal,uploadV2NativeSftp:m.upload,mkdirV2NativeSftp:m.mkdir,renameV2NativeSftp:m.rename,deleteV2NativeSftp:m.deleteFile}),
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

it('selects several exact current files, saves sequentially and retries only unsaved files after cancellation',async()=>{
  vi.clearAllMocks()
  const scope={siteId:'7',launchId:m.launch}
  const session={session_handle:9,device_id:12,address_id:13,deviceName:'Synthetic',role:'BACKUP' as const,address:'192.0.2.1',protocol:'SSH' as const,state:'OPEN' as const}
  const file=(name:string,size=4)=>({name,remote_path:'/home/'+name,is_dir:false,file_type:'file',size,modified_time:null,permissions:'-rw-------',category:'file'})
  const files=[file('one.cfg'),file('two.cfg'),file('three.cfg'),file('oversize.bin',16*1024*1024+1)]
  const dir={name:'sub',remote_path:'/home/sub',is_dir:true,file_type:'directory',size:null,modified_time:null,permissions:'drwx------',category:'directory'}
  m.api.mockResolvedValue({site_id:'7',launch_id:m.launch,root_path:'/home',path:'/home',items:[...files,dir]})
  const wrapper=mount(NativeSftpPanel,{props:{scope,session},
    global:{stubs:{'el-button':Button,'el-input':true,'el-table':true,'el-table-column':true}}})
  const btn=(name:string)=>wrapper.findAll('button').find(item=>item.text()===name)!
  try{
    await flushPromises()
    const table=wrapper.getComponent(SftpFileTable)
    // Directory events and a forged path are not downloadable selections.
    table.vm.$emit('select',dir,true)
    table.vm.$emit('select',file('not-listed.cfg'),true)
    expect(table.props('selected')).toEqual([])
    for(const item of files.slice(0,3))table.vm.$emit('select',item,true)
    await flushPromises()
    expect(table.props('selected')).toEqual(['/home/one.cfg','/home/two.cfg','/home/three.cfg'])
    expect(btn('删除选中文件').attributes('disabled')).toBeDefined()
    expect(btn('改名选中文件').attributes('disabled')).toBeDefined()
    table.vm.$emit('select',files[3]!,true)
    await flushPromises()
    expect(btn('下载选中文件').attributes('disabled')).toBeDefined()
    table.vm.$emit('select',files[3]!,false)
    await flushPromises()
    m.download.mockResolvedValueOnce({status:'saved'}).mockResolvedValueOnce({status:'cancelled'})
    await btn('下载选中文件').trigger('click');await flushPromises()
    expect(m.download.mock.calls.map(([target])=>target)).toEqual([
      {handle:'9',remotePath:'/home/one.cfg'},{handle:'9',remotePath:'/home/two.cfg'},
    ])
    expect(wrapper.text()).toContain('one.cfg · 已校验保存')
    expect(wrapper.text()).toContain('two.cfg · 已取消')
    expect(wrapper.text()).toContain('three.cfg · 未开始')
    expect(table.props('selected')).toEqual(['/home/two.cfg','/home/three.cfg'])
    m.download.mockResolvedValueOnce({status:'saved'}).mockResolvedValueOnce({status:'saved'})
    await btn('下载选中文件').trigger('click');await flushPromises()
    expect(m.download.mock.calls.map(([target])=>target.remotePath)).toEqual(['/home/one.cfg','/home/two.cfg','/home/two.cfg','/home/three.cfg'])
    expect(wrapper.text()).toContain('所选 2 个文件已逐个校验并保存成功')
    expect(table.props('selected')).toEqual([])
  }finally{wrapper.unmount()}
})

it('stops a bounded selection on scope drift and does not present a stale save result',async()=>{
  vi.clearAllMocks()
  const scope={siteId:'7',launchId:m.launch}
  const session={session_handle:9,device_id:12,address_id:13,deviceName:'Synthetic',role:'PRIMARY' as const,address:'192.0.2.1',protocol:'SSH' as const,state:'OPEN' as const}
  const files=Array.from({length:17},(_,i)=>({name:`file-${i}.bin`,remote_path:`/home/file-${i}.bin`,is_dir:false,file_type:'file',size:4,modified_time:null,permissions:'-rw-------',category:'file'}))
  m.api.mockResolvedValue({site_id:'7',launch_id:m.launch,root_path:'/home',path:'/home',items:files})
  const wrapper=mount(NativeSftpPanel,{props:{scope,session},global:{stubs:{'el-button':Button,'el-input':true,'el-table':true,'el-table-column':true}}})
  try{
    await flushPromises()
    const table=wrapper.getComponent(SftpFileTable)
    for(const item of files)table.vm.$emit('select',item,true)
    await flushPromises()
    expect(table.props('selected')).toHaveLength(16)
    expect(wrapper.text()).toContain('每批最多选择16个文件')
    let finish!:(value:{status:string})=>void
    m.download.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await wrapper.findAll('button').find(item=>item.text()==='下载选中文件')!.trigger('click')
    await flushPromises()
    expect(m.download).toHaveBeenCalledOnce()
    expect(table.props('selectionDisabled')).toBe(true)
    expect(wrapper.get('[aria-label="关闭文件面板"]').attributes('disabled')).toBeDefined()
    await wrapper.setProps({session:{...session,session_handle:10}})
    finish({status:'saved'});await flushPromises()
    expect(m.download).toHaveBeenCalledOnce()
    expect(wrapper.text()).not.toContain('已校验保存')
    expect(table.props('selected')).toEqual([])
  }finally{wrapper.unmount()}
})

it('reads back the actual uploaded directory under the current scope, preserving truthful outcomes on readback failure or scope change',async()=>{
  vi.clearAllMocks()
  const scope={siteId:'7',launchId:m.launch}
  const session={session_handle:9,device_id:12,address_id:13,deviceName:'Synthetic',role:'PRIMARY' as const,address:'192.0.2.1',protocol:'SSH' as const,state:'OPEN' as const}
  const file={name:'uploaded.cfg',remote_path:'/home/uploaded.cfg',is_dir:false,file_type:'file',size:4,modified_time:null,permissions:'-rw-------'}
  const binding={site_id:'7',launch_id:m.launch,root_path:'/home',path:'/home'}
  m.api.mockResolvedValueOnce({...binding,items:[]}).mockResolvedValueOnce({...binding,items:[file]})
  m.upload.mockResolvedValueOnce({status:'uploaded'})
  const wrapper=mount(NativeSftpPanel,{props:{scope,session},global:{stubs:{'el-button':Button,'el-input':true,'el-table':true,'el-table-column':true}}})
  const upload=()=>wrapper.findAll('button').find(item=>item.text()==='上传新文件')!.trigger('click')
  try{
    await flushPromises()
    await upload();await flushPromises()
    expect(m.api).toHaveBeenCalledTimes(2)
    expect(wrapper.getComponent(SftpFileTable).props('entries')).toEqual([{...file,category:'file'}])
    expect(wrapper.text()).toContain('远程新文件已上传并校验')
    m.upload.mockResolvedValueOnce({status:'uploaded'})
    m.api.mockRejectedValueOnce(new Error('readback unavailable'))
    await upload();await flushPromises()
    expect(wrapper.text()).toContain('远程新文件已上传并校验')
    expect(wrapper.text()).toContain('目录读取失败')
    expect(wrapper.getComponent(SftpFileTable).props('entries')).toEqual([])
    m.upload.mockResolvedValueOnce({status:'cancelled'})
    await upload();await flushPromises()
    expect(wrapper.text()).toContain('已取消上传')
    expect(m.api).toHaveBeenCalledTimes(3)
    let complete!:(value:{status:string})=>void
    m.upload.mockImplementationOnce(()=>new Promise(resolve=>{complete=resolve}))
    await upload();await flushPromises()
    await wrapper.setProps({session:{...session,session_handle:10}})
    complete({status:'uploaded'});await flushPromises()
    expect(m.api).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).not.toContain('远程新文件已上传并校验')
  }finally{wrapper.unmount()}
})

it('locates only a verified current-session saved-file receipt and reports failure without sending a local path',async()=>{
  vi.clearAllMocks()
  const scope={siteId:'7',launchId:m.launch}
  const session={session_handle:9,device_id:12,address_id:13,deviceName:'Synthetic',role:'PRIMARY' as const,address:'192.0.2.1',protocol:'SSH' as const,state:'OPEN' as const}
  const file={name:'saved.cfg',remote_path:'/home/saved.cfg',is_dir:false,file_type:'file',size:4,modified_time:null,permissions:'-rw-------'}
  m.api.mockResolvedValue({site_id:'7',launch_id:m.launch,root_path:'/home',path:'/home',items:[file]})
  m.download.mockResolvedValueOnce({status:'saved',receipt:'b'.repeat(32)})
  m.reveal.mockResolvedValueOnce({revealed:false})
  const wrapper=mount(NativeSftpPanel,{props:{scope,session},global:{stubs:{'el-button':Button,'el-input':true,'el-table':true,'el-table-column':true}}})
  const btn=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  try{
    await flushPromises()
    wrapper.getComponent(SftpFileTable).vm.$emit('select',file,true);await flushPromises()
    expect(btn('所在目录')).toBeUndefined()
    await btn('下载选中文件').trigger('click');await flushPromises()
    expect(m.reveal).not.toHaveBeenCalled()
    await btn('所在目录').trigger('click');await flushPromises()
    expect(m.reveal).toHaveBeenCalledExactlyOnceWith({handle:'9',receipt:'b'.repeat(32)})
    expect(wrapper.text()).toContain('本次保存文件已移动或不可定位')
    await wrapper.setProps({session:{...session,session_handle:10}});await flushPromises()
    expect(btn('所在目录')).toBeUndefined()
  }finally{wrapper.unmount()}
})
