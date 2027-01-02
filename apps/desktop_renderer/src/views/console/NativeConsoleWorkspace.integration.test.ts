// @vitest-environment happy-dom
import { mount, flushPromises } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { vi, it, expect, afterEach } from 'vitest'
import { setActiveSiteContext, setSiteContextMode, clearSiteContext,markSiteContextSwitching,markSiteContextRollback } from '../../stores/siteContext'

const m=vi.hoisted(()=>({
  launch:'a'.repeat(32), site:'7', api:vi.fn(), open:vi.fn(), incoming:undefined as undefined|((data:string)=>void),
  resize:undefined as undefined|((dimensions:{cols:number;rows:number})=>void), written:[] as string[], disposed:0,
}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',v2RuntimeTerminal:true,integerPersistentReadOnly:{siteId:m.site,launchId:m.launch}}),
  getPlatformAdapter:()=>({requestV2NativeTerminal:m.open}),
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('../../api/terminal',()=>({
  issueTerminalTicket:vi.fn(()=>{throw new Error('legacy terminal must not be called')}),
  terminalWebSocketUrl:vi.fn(()=>{throw new Error('legacy terminal must not be called')}),
  getTerminalHighlightRules:vi.fn(()=>{throw new Error('legacy terminal must not be called')}),
  replaceTerminalHighlightRules:vi.fn(()=>{throw new Error('legacy terminal must not be called')}),
}))
vi.mock('./ConsoleWorkspaceView.vue',()=>({default:{template:'<div data-testid="legacy-terminal">legacy</div>'}}))
vi.mock('@xterm/xterm',()=>({Terminal:class {
  options={};cols=100;rows=32
  loadAddon(){} open(){} focus(){} onKey(){}
  onData(fn:(data:string)=>void){m.incoming=fn}
  onResize(fn:(value:{cols:number;rows:number})=>void){m.resize=fn}
  writeln(value:string){m.written.push(value)}
  write(value:string){m.written.push(value)}
  dispose(){m.disposed+=1}
}}))
vi.mock('@xterm/addon-fit',()=>({FitAddon:class {fit(){}}}))
vi.mock('@xterm/addon-search',()=>({SearchAddon:class {}}))
import ConsoleEntry from './ConsoleEntry.vue'
import FileManagerEntry from '../file-management/FileManagerEntry.vue'
import NativeSftpPanel from './NativeSftpPanel.vue'
import SftpFileTable from './SftpFileTable.vue'
vi.mock('../file-management/DeviceFileTransferView.vue',()=>({default:{template:'<div data-testid="legacy-files">legacy</div>'}}))
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();vi.clearAllMocks()})

it('uses mature xterm pane for integer selected backup Telnet, receives output, sends explicit input then closes',async()=>{
  setSiteContextMode('legacy')
  setActiveSiteContext({site_id:m.site,display_name:'测试局点',revision:m.launch})
  m.written=[];m.disposed=0
  const binding={site_id:m.site,launch_id:m.launch}
  const device={device_id:'9007199254740994',name:'Synthetic switch',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const empty={items:[],next_cursor:null,has_more:false}
  m.open.mockResolvedValue({status:'opened',session:{session_handle:1,device_id:device.device_id,address_id:'12',role:'BACKUP',address:'192.0.2.2',protocol:'TELNET',state:'OPEN'}})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/catalog/devices?'))return {...binding,items:[device],next_cursor:null,has_more:false}
    if(path.includes('/catalog/devices/'+device.device_id))return {...binding,device,addresses:{...empty,items:[{address_id:11,role:'PRIMARY',address:'192.0.2.1'},{address_id:12,role:'BACKUP',address:'192.0.2.2'}]},ports:empty,fit_aps:empty}
    if(path.includes('/1/output?'))return path.includes('after_sequence=0')?{...binding,sequence:1,data:'<synthetic>'}:{...binding,sequence:1,data:''}
    if(path.includes('/1/input?')||path.includes('/1/resize?'))return {...binding,status:'accepted'}
    if(path.includes('/terminal/sessions/1?')&&options.method==='DELETE')return {...binding,status:'closed'}
    throw new Error('unexpected '+path)
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/console', name: 'device-console', component: ConsoleEntry },
  ] })
  await router.push({ name: 'device-console', query: {
    site_id: m.site, terminal_launch: m.launch, terminal_device: device.device_id, terminal_role: 'BACKUP',
  } })
  const wrapper=mount(ConsoleEntry,{global:{plugins:[router]}})
  try {
    await flushPromises()
    expect(wrapper.find('[data-testid="legacy-terminal"]').exists()).toBe(false)
    setSiteContextMode('v2-product')
    await flushPromises()
    const fields=wrapper.findAll('select')
    expect((fields[0]!.element as HTMLSelectElement).value).toBe('12')
    await fields[1]!.setValue('TELNET')
    await wrapper.findAll('button').find(button=>button.text()==='连接控制台')!.trigger('click')
    await flushPromises()
    expect(m.open).toHaveBeenCalledExactlyOnceWith({deviceId:device.device_id,addressId:'12',protocol:'TELNET'})
    expect(wrapper.find('.terminal-host').exists()).toBe(true)
    expect(m.written).toContain('<synthetic>')
    markSiteContextSwitching();await flushPromises()
    expect(wrapper.find('.terminal-host').exists()).toBe(true)
    expect(m.api.mock.calls.some(([url,opts])=>url.includes('/terminal/sessions/1?')&&opts?.method==='DELETE')).toBe(false)
    markSiteContextRollback();await flushPromises()
    expect(wrapper.find('.terminal-host').exists()).toBe(true)
    m.incoming?.('show interface\r')
    m.resize?.({cols:90,rows:24})
    await flushPromises()
    expect(m.api.mock.calls.some(([url,opts])=>url.includes('/1/input?')&&JSON.parse(opts.body).data==='show interface\r')).toBe(true)
    expect(m.api.mock.calls.some(([url,opts])=>url.includes('/1/resize?')&&JSON.parse(opts.body).cols===90)).toBe(true)
    const button = (label: string) => wrapper.findAll('button').find(item => item.text() === label)!
    await button('断开连接').trigger('click')
    await flushPromises()
    expect(wrapper.find('.terminal-host').exists()).toBe(false)
    expect(m.api.mock.calls.some(([url,opts])=>url.includes('/terminal/sessions/1?')&&opts.method==='DELETE')).toBe(true)
    expect(m.disposed).toBe(1)
    const first = await m.open.mock.results[0]!.value
    m.open.mockResolvedValueOnce({ ...first, session: { ...first.session, session_handle: 2 } })
    m.api.mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url.includes('/2/output?')) return { ...binding, sequence: 0, data: '' }
      if (url.includes('/terminal/sessions/2?') && opts?.method === 'DELETE') return { ...binding, status: 'closed' }
      throw new Error('unexpected ' + url)
    })
    await button('重新连接').trigger('click')
    await flushPromises()
    expect(m.open).toHaveBeenNthCalledWith(2, { deviceId: device.device_id, addressId: '12', protocol: 'TELNET' })
    expect(wrapper.find('.terminal-host').exists()).toBe(true)
    expect(wrapper.findAll('[aria-label="关闭终端"]')).toHaveLength(1)
    await wrapper.get('[aria-label="关闭终端"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.terminal-host').exists()).toBe(false)
    expect(m.api.mock.calls.some(([url, opts]) => url.includes('/terminal/sessions/2?') && opts.method === 'DELETE')).toBe(true)
  } finally {wrapper.unmount()}
})

it('retries the exact pending terminal close without credentials and discards the handle on site replacement', async () => {
  const originalSite = m.site, originalLaunch = m.launch
  const selectSite = () => setActiveSiteContext({site_id:m.site,display_name:'Synthetic',revision:m.launch})
  setSiteContextMode('v2-product')
  selectSite()
  const device = {device_id:10,name:'Synthetic switch',kind:'switch',org_id:null,retired:false,
    primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const empty = {items:[],next_cursor:null,has_more:false}
  const binding = {site_id:m.site,launch_id:m.launch}
  const drain = {...binding,session_handle:'9007199254740993',device_id:'10',address_id:'12',
    role:'BACKUP',address:'192.0.2.2',protocol:'SSH',state:'DRAIN_UNCONFIRMED'}
  const exactClosePath = `/api/v2/integer/terminal/sessions/${drain.session_handle}?site_id=${m.site}&requested_launch_id=${m.launch}`
  const openedPath = `/api/v2/integer/terminal/sessions/16?site_id=${m.site}&requested_launch_id=${m.launch}`
  let closeCalls = 0
  let finishClose: (result:unknown) => void = () => undefined
  m.api.mockImplementation(async (path:string, options:RequestInit={}) => {
    const current = {site_id:m.site,launch_id:m.launch}
    if (path.includes('/catalog/devices?')) return {...current,items:[device],next_cursor:null,has_more:false}
    if (path.includes('/catalog/devices/10')) return {...current,device,ports:empty,fit_aps:empty,
      addresses:{...empty,items:[{address_id:12,role:'BACKUP',address:drain.address}]}}
    if (path === exactClosePath && options.method === 'DELETE') {
      if (++closeCalls === 1) return {...binding,status:'drain_pending'}
      return new Promise(resolve => {finishClose=resolve})
    }
    if (path.includes('/16/output?')) return {...binding,sequence:0,data:''}
    if (path === openedPath && options.method === 'DELETE') return {...binding,status:'closed'}
    throw new Error('unexpected '+path)
  })
  const wrapper = mount(ConsoleEntry)
  const button = (label:string) => wrapper.findAll('button').find(item => item.text() === label)!
  try {
    await flushPromises()
    await wrapper.get('.native-console-device').trigger('click')
    await flushPromises()
    m.open.mockResolvedValueOnce({status:'unconfirmed', drain:{...drain,launch_id:'f'.repeat(32)}})
    await button('连接控制台').trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="关闭未确认的终端"]').exists()).toBe(false)
    expect(closeCalls).toBe(0)

    m.open.mockResolvedValue({status:'unconfirmed',drain})
    await button('连接控制台').trigger('click')
    await flushPromises()
    expect(wrapper.get('[aria-label="关闭未确认的终端"]').text()).toContain('Synthetic switch · 192.0.2.2 · SSH')
    expect(button('连接控制台').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.terminal-host').exists()).toBe(false)
    expect(wrapper.findComponent(NativeSftpPanel).exists()).toBe(false)
    await button('重试关闭').trigger('click')
    await flushPromises()
    expect(button('重试关闭')).toBeDefined()
    expect(closeCalls).toBe(1)
    await button('重试关闭').trigger('click')
    await flushPromises()
    expect(button('正在关闭…').attributes('disabled')).toBeDefined()
    expect(closeCalls).toBe(2)
    expect(m.open).toHaveBeenCalledTimes(2)
    finishClose({...binding,status:'closed'})
    await flushPromises()
    expect(wrapper.find('[aria-label="关闭未确认的终端"]').exists()).toBe(false)
    expect(button('连接控制台').attributes('disabled')).toBeUndefined()

    m.open.mockResolvedValueOnce({status:'opened',session:{session_handle:16,device_id:10,address_id:12,
      role:'BACKUP',address:drain.address,protocol:'SSH',state:'OPEN'}})
    await button('连接控制台').trigger('click')
    await flushPromises()
    expect(wrapper.find('.terminal-host').exists()).toBe(true)
    await wrapper.get('[aria-label="关闭终端"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.terminal-host').exists()).toBe(false)
    expect(m.api.mock.calls).toContainEqual([openedPath,{method:'DELETE'}])

    await button('连接控制台').trigger('click')
    await flushPromises()
    await button('重试关闭').trigger('click')
    await flushPromises()
    expect(closeCalls).toBe(3)
    m.site='8';m.launch='b'.repeat(32)
    selectSite()
    await flushPromises()
    finishClose({...binding,status:'closed'})
    await flushPromises()
    expect(wrapper.find('[aria-label="关闭未确认的终端"]').exists()).toBe(false)
    expect(m.api.mock.calls.filter(([path])=>path.includes(`/terminal/sessions/${drain.session_handle}`))).toEqual(
      Array.from({length:3}, () => [exactClosePath,{method:'DELETE'}]),
    )
  } finally {
    wrapper.unmount()
    m.site=originalSite;m.launch=originalLaunch
  }
})

it('opens the retained SFTP file browser only for an active native SSH session',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:m.site,display_name:'测试局点',revision:m.launch})
  const binding={site_id:m.site,launch_id:m.launch}
  const device={device_id:10,name:'Synthetic SSH',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:null}
  const empty={items:[],next_cursor:null,has_more:false}
  m.open.mockResolvedValue({status:'opened',session:{session_handle:2,device_id:10,address_id:11,role:'PRIMARY',address:'192.0.2.1',protocol:'SSH',state:'OPEN'}})
  let closeStatus='busy'
  let terminalCloseStatus='closed'
  let holdListing=false
  let finishListing!:(result:unknown)=>void
  let finishTerminalClose!:(result:unknown)=>void
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/catalog/devices?'))return {...binding,items:[device],next_cursor:null,has_more:false}
    if(path.includes('/catalog/devices/10'))return {...binding,device,addresses:{...empty,items:[{address_id:11,role:'PRIMARY',address:'192.0.2.1'}]},ports:empty,fit_aps:empty}
    if(path.includes('/2/output?'))return {...binding,sequence:0,data:''}
    if(path.includes('/2/sftp?')){
      if(options.method==='DELETE')return {...binding,status:closeStatus}
      if(holdListing)return new Promise(resolve=>{finishListing=resolve})
      return {...binding,root_path:'/home',path:'/home',items:[]}
    }
    if(path.includes('/terminal/sessions/2?'))return terminalCloseStatus==='held'?new Promise(resolve=>{finishTerminalClose=resolve}):{...binding,status:'closed'}
    throw new Error('unexpected '+path)
  })
  const wrapper=mount(ConsoleEntry,{global:{stubs:{'el-button':true,'el-input':true,'el-table':true,'el-table-column':true}}})
  try{
    await flushPromises()
    expect(wrapper.findAll('button').some(button=>button.text()==='SFTP')).toBe(false)
    await wrapper.get('.native-console-device').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(button=>button.text()==='连接控制台')!.trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(button=>button.text()==='SFTP')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="SFTP 远程文件"]').exists()).toBe(true)
    expect(m.api.mock.calls.some(([path])=>path.includes('/2/sftp?'))).toBe(true)
    const toggle=()=>wrapper.findAll('button').find(button=>button.text()==='SFTP')!
    await toggle().trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="SFTP 远程文件"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('SFTP 正在处理请求')
    closeStatus='closed'
    await toggle().trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="SFTP 远程文件"]').exists()).toBe(false)
    expect(wrapper.find('.terminal-host').exists()).toBe(true)
    expect(m.api.mock.calls.filter(([path,options])=>path.includes('/2/sftp?')&&options?.method==='DELETE')).toHaveLength(2)
    expect(m.api.mock.calls.filter(([path,options])=>path.includes('/terminal/sessions/2?')&&options?.method==='DELETE')).toHaveLength(0)
    holdListing=true
    await toggle().trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="SFTP 远程文件"]').exists()).toBe(true)
    const close=wrapper.get('[aria-label="关闭终端"]')
    expect(close.attributes('disabled')).toBeDefined()
    await close.trigger('click')
    expect(m.api.mock.calls.filter(([path,options])=>path.includes('/terminal/sessions/2?')&&options?.method==='DELETE')).toHaveLength(0)
    holdListing=false
    finishListing({...binding,root_path:'/home',path:'/home',items:[]})
    await flushPromises()
    expect(close.attributes('disabled')).toBeUndefined()
    terminalCloseStatus='held'
    await close.trigger('click')
    await flushPromises()
    expect(toggle().attributes('disabled')).toBeDefined()
    expect(wrapper.getComponent((await import('./NativeSftpPanel.vue')).default).props('closing')).toBe(true)
    finishTerminalClose({...binding,status:'closed'})
    await flushPromises()
    expect(wrapper.find('[aria-label="SFTP 远程文件"]').exists()).toBe(false)
    expect(wrapper.find('.terminal-host').exists()).toBe(false)
    expect(m.api.mock.calls.some(([path])=>path.includes('/api/terminal/'))).toBe(false)
  }finally{wrapper.unmount()}
})

it('opens the mature independent file manager via exact SSH backup identity and reads the original SFTP table, then releases the session',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:m.site,display_name:'Synthetic',revision:m.launch})
  const binding={site_id:m.site,launch_id:m.launch}
  const device={device_id:10,name:'Synthetic SSH',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const empty={items:[],next_cursor:null,has_more:false}
  const file={name:'file.cfg',remote_path:'/home/file.cfg',is_dir:false,file_type:'file',size:4,modified_time:null,permissions:'-rw-------'}
  m.open.mockResolvedValue({status:'opened',session:{session_handle:5,device_id:10,address_id:12,role:'BACKUP',address:'192.0.2.2',protocol:'SSH',state:'OPEN'}})
  m.api.mockImplementation(async(path:string,options:RequestInit={})=>{
    if(path.includes('/catalog/devices?'))return {...binding,items:[device],next_cursor:null,has_more:false}
    if(path.includes('/catalog/devices/10'))return {...binding,device,addresses:{...empty,items:[{address_id:11,role:'PRIMARY',address:'192.0.2.1'},{address_id:12,role:'BACKUP',address:'192.0.2.2'}]},ports:empty,fit_aps:empty}
    if(path.includes('/5/output?'))return {...binding,sequence:0,data:''}
    if(path.includes('/5/sftp?')&&options.method==='DELETE')return {...binding,status:'closed'}
    if(path.includes('/5/sftp?'))return {...binding,root_path:'/home',path:'/home',items:[file]}
    if(path.includes('/terminal/sessions/5?')&&options.method==='DELETE')return {...binding,status:'closed'}
    throw new Error('unexpected '+path)
  })
  const router=createRouter({history:createMemoryHistory(),routes:[{path:'/file-manager',name:'device-file-manager',component:FileManagerEntry}]})
  await router.push('/file-manager')
  const wrapper=mount(FileManagerEntry,{global:{plugins:[router],stubs:{'el-button':true,'el-input':true,'el-table':true,'el-table-column':true}}})
  const button=(label:string)=>wrapper.findAll('button').find(item=>item.text()===label)!
  try{
    await flushPromises()
    expect(wrapper.find('[data-testid="legacy-files"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('本地目录及历史下载尚未接管')
    expect(m.open).not.toHaveBeenCalled()
    await wrapper.get('.native-console-device').trigger('click');await flushPromises()
    await wrapper.get('.native-console-connect select').setValue('12')
    await button('连接远程文件管理').trigger('click');await flushPromises()
    expect(m.open).toHaveBeenCalledExactlyOnceWith({deviceId:'10',addressId:'12',protocol:'SSH'})
    expect(wrapper.getComponent(NativeSftpPanel).getComponent(SftpFileTable).props('entries')).toEqual([{...file,category:'file'}])
    expect(button('连接远程文件管理').attributes('disabled')).toBeDefined()
    await button('SFTP').trigger('click');await flushPromises()
    expect(wrapper.findComponent(NativeSftpPanel).exists()).toBe(false)
    expect(m.api.mock.calls.some(([url,opts])=>url.includes('/5/sftp?')&&opts.method==='DELETE')).toBe(true)
    await button('断开连接').trigger('click');await flushPromises()
    expect(m.api.mock.calls.some(([url,opts])=>url.includes('/terminal/sessions/5?')&&opts.method==='DELETE')).toBe(true)
  }finally{wrapper.unmount()}
})

it('rejects conflicting or stale native terminal link without retaining a prior connectable device',async()=>{
  setSiteContextMode('v2-product');setActiveSiteContext({site_id:m.site,display_name:'测试局点',revision:m.launch})
  const originalSite=m.site,originalLaunch=m.launch
  const device={device_id:10,name:'Synthetic switch',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const empty={items:[],next_cursor:null,has_more:false}
  m.api.mockImplementation(async(path:string)=>{
    const binding={site_id:m.site,launch_id:m.launch}
    if(path.includes('/catalog/devices?'))return {...binding,items:[device],next_cursor:null,has_more:false}
    if(path.includes('/catalog/devices/10'))return {...binding,device:{...device,name:m.site===originalSite?'Synthetic switch':'Other site switch'},addresses:{...empty,items:[{address_id:11,role:'PRIMARY',address:'192.0.2.1'},{address_id:12,role:'BACKUP',address:'192.0.2.2'}]},ports:empty,fit_aps:empty}
    throw new Error('unexpected '+path)
  })
  const router=createRouter({history:createMemoryHistory(),routes:[{path:'/console',name:'device-console',component:ConsoleEntry}]})
  const query={site_id:m.site,terminal_launch:m.launch,terminal_device:'10',terminal_address:'12',terminal_role:'BACKUP'}
  await router.push({name:'device-console',query})
  const wrapper=mount(ConsoleEntry,{global:{plugins:[router]}})
  const button=()=>wrapper.findAll('button').find(button=>button.text()==='连接控制台')
  try{
    await flushPromises()
    expect((wrapper.get('.native-console-connect select').element as HTMLSelectElement).value).toBe('12')
    await router.push({name:'device-console',query:{...query,terminal_role:'PRIMARY'}});await flushPromises()
    expect(button()?.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('所选管理地址不可用')
    await router.push({name:'device-console',query});await flushPromises()
    expect(button()?.attributes('disabled')).toBeUndefined()
    for(const change of [{terminal_launch:'b'.repeat(32)},{terminal_role:'UNKNOWN'},{terminal_device:'9223372036854775808'},{site_id:'8'}]){
      await router.push({name:'device-console',query:{...query,...change}});await flushPromises()
      expect(wrapper.find('.native-console-connect').exists()).toBe(false)
      expect(wrapper.text()).toContain('终端入口目标无效')
      expect(m.open).not.toHaveBeenCalled()
      await router.push({name:'device-console',query});await flushPromises()
      expect((wrapper.get('.native-console-connect select').element as HTMLSelectElement).value).toBe('12')
    }
    await router.push({name:'device-console',query:{site_id:m.site,device_uuid:'legacy-uuid'}});await flushPromises()
    expect(wrapper.find('.native-console-connect').exists()).toBe(false)
    expect(m.open).not.toHaveBeenCalled()
    await router.push({name:'device-console',query});await flushPromises()
    expect(wrapper.text()).toContain('Synthetic switch')
    m.site='8';m.launch='b'.repeat(32)
    setActiveSiteContext({site_id:m.site,display_name:'第二局点',revision:m.launch})
    await flushPromises()
    expect(wrapper.find('.native-console-connect').exists()).toBe(false)
    expect(m.open).not.toHaveBeenCalled()
    await router.push({name:'device-console',query:{...query,site_id:m.site,terminal_launch:m.launch}});await flushPromises()
    expect(wrapper.get('.native-console-connect').text()).toContain('Other site switch')
    expect((wrapper.get('.native-console-connect select').element as HTMLSelectElement).value).toBe('12')
    expect(m.open).not.toHaveBeenCalled()
  }finally{wrapper.unmount();m.site=originalSite;m.launch=originalLaunch}
})

it('selects an exact address beyond the first device detail page', async () => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: m.site, revision: m.launch })
  const binding = { site_id: m.site, launch_id: m.launch }
  const device = { device_id: 10, name: 'Many-address switch', kind: 'switch', org_id: null, retired: false }
  const empty = { items: [], next_cursor: null, has_more: false }
  const target = { address_id: '9223372036854775807', role: 'BACKUP', address: '198.51.100.7' }
  const firstPage = { has_more: true, next_cursor: 100, items: Array.from({ length: 100 }, (_, index) => ({
    address_id: index + 1, role: 'PRIMARY', address: '192.0.2.' + (index + 1),
  })) }
  m.api.mockImplementation(async (path: string) => {
    const url = new URL(path, 'http://localhost')
    if (url.pathname.endsWith('/catalog/devices')) return { ...binding, ...empty, items: [device] }
    if (url.pathname.endsWith('/catalog/devices/10')) {
      const after = url.searchParams.get('after_address_id')
      if (after !== null) expect(after).toBe('9223372036854775806')
      return { ...binding, device, ports: empty, fit_aps: empty,
        addresses: after === null ? firstPage : { ...empty, items: [target] } }
    }
    throw new Error('unexpected ' + path)
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/console', name: 'device-console', component: ConsoleEntry }] })
  const query = { site_id: m.site, terminal_launch: m.launch, terminal_device: '10', terminal_address: target.address_id, terminal_role: target.role }
  await router.push({ name: 'device-console', query })
  const wrapper = mount(ConsoleEntry, { global: { plugins: [router] } })
  try {
    await flushPromises()
    expect((wrapper.get('.native-console-connect select').element as HTMLSelectElement).value).toBe(target.address_id)
    m.open.mockResolvedValue({ status: 'cancelled' })
    await wrapper.findAll('button').find(button => button.text() === '连接控制台')!.trigger('click')
    expect(m.open).toHaveBeenCalledExactlyOnceWith({ deviceId: '10', addressId: target.address_id, protocol: 'SSH' })

    await router.push({ name: 'device-console', query: { ...query, terminal_role: 'PRIMARY' } }); await flushPromises()
    expect((wrapper.get('.native-console-connect select').element as HTMLSelectElement).value).toBe('')
    expect(wrapper.findAll('button').find(button => button.text() === '连接控制台')?.attributes('disabled')).toBeDefined()
  } finally { wrapper.unmount() }
})
