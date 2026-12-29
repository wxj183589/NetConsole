// @vitest-environment happy-dom
import { mount,flushPromises } from '@vue/test-utils'
import { afterEach,expect,it,vi } from 'vitest'
import { createHash, webcrypto } from 'node:crypto'
import { setActiveSiteContext,clearSiteContext,setSiteContextMode } from '../../stores/siteContext'
const m=vi.hoisted(()=>({site:'8',launch:'a'.repeat(32),api:vi.fn(),request:vi.fn(),saveForce:vi.fn(),batch:vi.fn(),exportFile:vi.fn(),download:vi.fn(),listeners:new Set<(status:{state:string})=>void>()}))
vi.mock('../../platform/runtime',()=>({
  getRuntimeConfig:()=>({hostType:'electron',integerPersistentReadOnly:{siteId:m.site,launchId:m.launch},v2RuntimeCollectionOperations:['config-snapshot'],v2ConfigBatch:true,v2ConfigSaveForce:true}),
  resolveApiUrl:(path:string)=>'http://localhost'+path,
  onPlatformRuntimeStatusChanged:(listener:(status:{state:string})=>void)=>{m.listeners.add(listener);return ()=>m.listeners.delete(listener)},
  getPlatformAdapter:()=>({requestV2NativeCollection:m.request,startV2ConfigBatch:m.batch,startV2ConfigSaveForce:m.saveForce,exportV2ConfigSnapshot:m.exportFile,downloadBackendResource:m.download}),
}))
vi.mock('../../api/client',()=>({apiRequest:m.api}))
vi.mock('./ConfigCollectionView.vue',()=>({default:{template:'<div data-testid="legacy-config">legacy</div>'}}))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue',()=>({default:{props:['model'],template:'<div data-testid="config-diff">{{model.original.content}} → {{model.modified.content}}</div>'}}))
import ConfigCollectionEntry from './ConfigCollectionEntry.vue'
afterEach(()=>{setSiteContextMode('legacy');clearSiteContext();m.listeners.clear();vi.clearAllMocks();vi.unstubAllGlobals()})

it('selects a registered device backup address, runs ordinary native collection and opens persisted snapshot comparison',async()=>{
  setSiteContextMode('legacy');setActiveSiteContext({site_id:m.site,display_name:'测试局点',revision:m.launch})
  const scope={site_id:m.site,launch_id:m.launch,device_id:'9007199254740994',address_id:'12'}
  const device={device_id:scope.device_id,name:'Synthetic switch',kind:'switch',org_id:null,retired:false,primary_address:'192.0.2.1',backup_address:'192.0.2.2'}
  const mr={...device,device_id:'25',name:'Synthetic MR',kind:'mr',primary_address:'192.0.2.25',backup_address:null}
  const empty={items:[],next_cursor:null,has_more:false}
  let captured=false, batchStarted=false, batchStopped=false, batchCompleted=false, contentFails=false, historyMissing=false
  let terminalBatchState='raw_only'
  let deferredContent:Promise<unknown>|undefined
  let finishContent:((value:unknown)=>void)|undefined
  const batchContent={...scope,address_id:'11',task_id:'19',observed_at_ns:'3000000000000',
    saved:'sysname BatchSaved',running:'sysname BatchRunning',comparison:null}
  const batchId="b".repeat(32)
  const receipt='e'.repeat(64)
  const raw='{"commands":[{"output":"synthetic full transcript"}]}'
  const digest=createHash('sha256').update(raw).digest('hex')
  const rawResponse=(receiptHash=receipt,payloadHash=digest)=>new Response(raw,{headers:{
    'cache-control':'no-store','x-netconsole-raw-receipt-sha256':receiptHash,'x-netconsole-raw-payload-sha256':payloadHash,
  }})
  const readRaw=vi.fn((_url:string,_options:RequestInit)=>Promise.resolve(rawResponse()))
  vi.stubGlobal('crypto',webcrypto)
  vi.stubGlobal('fetch',readRaw)
  let taskAddress=12
  let displayedBatchId=batchId, observedReceipt='d'.repeat(64)
  m.batch.mockImplementation(async()=>{batchStarted=true;return {status:"accepted",batchId}})
  m.request.mockImplementation(async()=>{captured=true;return {status:'observed',task_id:'13'}})
  m.exportFile.mockResolvedValue({status:'saved'})
  m.api.mockImplementation(async(path:string)=>{
    if(path.includes('/catalog/devices?'))return {...scope,items:[path.includes('kind=mr')?mr:device],next_cursor:null,has_more:false}
    if(path.includes('/catalog/devices/'+device.device_id))return {...scope,device,addresses:{...empty,items:[{address_id:11,role:'PRIMARY',address:'192.0.2.1'},{address_id:12,role:'BACKUP',address:'192.0.2.2'}]},ports:empty,fit_aps:empty}
    if(path.includes('/catalog/devices/'+mr.device_id+'?'))return {...scope,device:mr,addresses:{...empty,items:[{address_id:26,role:'PRIMARY',address:mr.primary_address}]},ports:empty,fit_aps:empty}
    if(path.includes('/config-snapshot/batch-targets?'))return {...scope,items:[{device_id:device.device_id,name:device.name,role:'PRIMARY',address_id:'11',address:'192.0.2.1',eligible:true,reason:null}]}
    if(path.includes('/config-snapshot/batch/stop?')){
      expect(path).toContain(`batch_id=${batchId}`)
      expect(m.api.mock.calls.at(-1)?.[1]).toMatchObject({method:'POST'})
      batchStopped=true
      return {...scope,batch_id:batchId,status:'cancelled',items:[{device_id:device.device_id,address_id:'12',role:'BACKUP',address:'192.0.2.2',state:'cancelled',reason:null,task_id:'17',session_id:'18',fact_count:null,raw_receipt_sha256:null}]}
    }
    if(path.includes('/config-snapshot/batch?')){
      if(batchCompleted)return {...scope,batch_id:displayedBatchId,status:'partial',items:[
        {device_id:device.device_id,address_id:'11',role:'PRIMARY',address:'192.0.2.1',state:'observed',reason:null,task_id:'19',session_id:'20',fact_count:2,raw_receipt_sha256:observedReceipt},
        {device_id:device.device_id,address_id:'12',role:'BACKUP',address:'192.0.2.2',state:terminalBatchState,reason:null,task_id:'17',session_id:'18',fact_count:null,raw_receipt_sha256:'c'.repeat(64)},
      ]}
      return {...scope,batch_id:batchStarted?batchId:null,status:batchStarted?(batchStopped?'cancelled':'running'):'idle',items:batchStarted?[{device_id:device.device_id,address_id:'12',role:'BACKUP',address:'192.0.2.2',state:batchStopped?'cancelled':'running',reason:null,task_id:'17',session_id:'18',fact_count:batchStopped?null:2,raw_receipt_sha256:batchStopped?null:'c'.repeat(64)}]:[]}
    }
    if(path.includes('/config-snapshot/19?')){
      const query=new URL(path,'http://localhost').searchParams
      expect(query.get('device_id')).toBe(device.device_id)
      expect(query.get('address_id')).toBe('11')
      if(contentFails)return {...batchContent,address_id:'12'}
      return deferredContent??batchContent
    }
    if(path.includes('/config-snapshot?'))return {...scope,address_id:new URL(path,'http://localhost').searchParams.get('address_id'),items:captured&&!historyMissing?[{task_id:'13',session_id:'14',observed_at_ns:'2000000000000',outcome:'OBSERVED',fact_count:2},{task_id:'15',session_id:'16',observed_at_ns:'1000000000000',outcome:'OBSERVED',fact_count:2}]:[]}
    if(path.includes('/config-snapshot/compare?')){
      const query=new URL(path,'http://localhost').searchParams
      expect(query.get('task_id')).toBe('13');expect(query.get('config_type')).toBe('running')
      expect(query.get('right_task_id')).toBe('15');expect(query.get('right_config_type')).toBe('saved')
      return {...scope,left:{...scope,task_id:'13',config_type:'running',observed_at_ns:'1000000000000',content:'sysname B'},
        right:{...scope,task_id:'15',config_type:'saved',observed_at_ns:'2000000000000',content:'sysname C'},
        comparison:{rows:[{left_line:1,left_text:'sysname B',right_line:1,right_text:'sysname C',status:'~'}],summary:{added:0,removed:0,modified:1}}}
    }
    if(path.includes('/api/v2/integer/tasks/17?'))return {site_id:Number(m.site),launch_id:m.launch,task:{task_id:17,session_id:18,operation:'CONFIG_SNAPSHOT',state:'RAW_ONLY',outcome:'RAW_ONLY',fact_count:null,completed_at_ns:null}}
    if(path.includes('/api/v2/integer/tasks/history?')){
      const query=new URL(path,'http://localhost').searchParams
      expect(Object.fromEntries(query)).toEqual({site_id:m.site,requested_launch_id:m.launch,limit:'50',
        operation:'CONFIG_SNAPSHOT',state:'COMPLETED',before_session_id:'15',device_id:device.device_id,address_id:'12',role:'BACKUP'})
      return {site_id:m.site,launch_id:m.launch,next_cursor:null,unknown_time_count:0,items:[{
        task_id:13,session_id:14,operation:'CONFIG_SNAPSHOT',state:'COMPLETED',outcome:'OBSERVED',fact_count:2,
        source_id:1,generation_id:1,device_id:device.device_id,address_id:taskAddress,role:'BACKUP',
        admitted_at_ns:1000000000000,completed_at_ns:2000000000000,raw_receipt_sha256:receipt,
        quick_ping_fact_evidence:null,first_probe_received_at:null,last_probe_received_at:null,
      }]}
    }
    if(path.includes('/config-snapshot/13?'))return {...scope,task_id:'13',observed_at_ns:'1000000000000',saved:'sysname A',running:'sysname B',comparison:{rows:[{left_line:1,left_text:'sysname A',right_line:1,right_text:'sysname B',status:'~'}],summary:{added:0,removed:0,modified:1}}}
    throw new Error('unexpected '+path)
  })
  const wrapper=mount(ConfigCollectionEntry,{global:{stubs:{
    NcDataTable:{name:'NcDataTable',props:['data'],emits:['row-click','selection-change'],template:'<div><div v-for="row in data" :key="row.device_id||row.task_id"><button v-if="row.device_id" @click="$emit(\'row-click\',row)">{{row.name}}</button><slot v-else name="cell-actions" :row="row"/></div></div>'},
    ElSelect:{props:['modelValue'],emits:['update:modelValue','change'],template:'<select :value="modelValue" @change="$emit(\'update:modelValue\',$event.target.value);$emit(\'change\')"><slot/></select>'},
    ElOption:{props:['label','value'],template:'<option :value="value">{{label}}</option>'},
    ElButton:{props:['disabled'],emits:['click'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'},
    ElInput:true,ElAlert:{props:['title'],template:'<div>{{title}}</div>'},RouterLink:true,
  },directives:{loading:()=>{}}}})
  try{
    await flushPromises()
    expect(wrapper.find('[data-testid="legacy-config"]').exists()).toBe(false)
    setSiteContextMode('v2-product')
    await flushPromises()
    const devicePanelToggle=wrapper.get('button[aria-controls="config-device-selection"]')
    expect(devicePanelToggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('#config-device-selection').attributes('style')).toBeUndefined()
    await devicePanelToggle.trigger('click')
    await flushPromises()
    expect(devicePanelToggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.get('#config-device-selection').attributes('style')).toContain('display: none')
    await wrapper.get('button[aria-controls="config-device-selection"]').trigger('click')
    expect(wrapper.get('button[aria-controls="config-device-selection"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('#config-device-selection').attributes('style')).toBeUndefined()
    await wrapper.findAll('button').find(b=>b.text()==='Synthetic switch')!.trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="config-address"]').setValue('12')
    await flushPromises()
    await wrapper.get('button[aria-controls="config-device-selection"]').trigger('click')
    expect(wrapper.get('button[aria-controls="config-device-selection"]').attributes('aria-expanded')).toBe('false')
    await wrapper.get('button[aria-controls="config-device-selection"]').trigger('click')
    expect(wrapper.get('button[aria-controls="config-device-selection"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('[data-testid="config-address"]').element).toHaveProperty('value','12')
    const exactSaveResult={siteId:m.site,launchId:m.launch,deviceId:device.device_id,addressId:'12',taskId:'31',sessionId:'32'}
    m.saveForce.mockResolvedValueOnce({...exactSaveResult,status:'unconfirmed',drain:'DRAIN_PENDING',rawReceiptSha256:'f'.repeat(64)})
    await wrapper.get('[data-testid="config-save-force"]').trigger('click')
    await flushPromises()
    expect(m.saveForce).toHaveBeenCalledExactlyOnceWith({deviceId:device.device_id,addressId:'12'})
    expect(wrapper.get('[data-testid="config-save-force-result"]').text()).toContain('保存结果未确认')
    expect(wrapper.get('[data-testid="config-save-force-result"]').text()).toContain('Task 31 · Session 32')
    expect(wrapper.get('[data-testid="config-save-force-result"]').text()).toContain('Raw '+'f'.repeat(64))
    await wrapper.get('[data-testid="config-address"]').setValue('11')
    await flushPromises()
    expect(wrapper.find('[data-testid="config-save-force-result"]').exists()).toBe(false)
    await wrapper.get('[data-testid="config-address"]').setValue('12')
    await flushPromises()
    await wrapper.get('[data-testid="config-collect"]').trigger('click')
    await flushPromises()
    expect(m.request).toHaveBeenCalledExactlyOnceWith({operation:'config-snapshot',deviceId:device.device_id,addressId:'12'})
    expect(wrapper.text()).toContain('运行与保存配置已写入快照历史')
    const previewRaw=()=>wrapper.findAll('[data-testid="config-history-raw-preview"]')[0]!.trigger('click')
    const saveRaw=()=>wrapper.findAll('[data-testid="config-history-raw-save"]')[0]!.trigger('click')
    const rawPath='/api/v2/integer/tasks/history/13/raw'
    const rawQuery={site_id:m.site,requested_launch_id:m.launch,session_id:'14',receipt_sha256:receipt}
    await previewRaw();await flushPromises()
    expect(readRaw).toHaveBeenCalledExactlyOnceWith('http://localhost'+rawPath+'?'+new URLSearchParams(rawQuery),expect.any(Object))
    await vi.waitFor(()=>expect(wrapper.get('[data-testid="config-history-raw-text"]').text()).toBe(raw))
    for(const response of [rawResponse('0'.repeat(64)),rawResponse(receipt,'0'.repeat(64))]){
      readRaw.mockResolvedValueOnce(response)
      await previewRaw();await flushPromises()
      await vi.waitFor(()=>expect(wrapper.text()).toContain('配置采集 Raw 证据未核实'))
      expect(wrapper.find('[data-testid="config-history-raw-text"]').exists()).toBe(false)
    }
    taskAddress=11
    await saveRaw();await flushPromises()
    expect(m.download).not.toHaveBeenCalled()
    taskAddress=12
    m.download.mockResolvedValueOnce({status:'saved'})
    await saveRaw();await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith({apiPath:rawPath,query:rawQuery,suggestedName:'NetConsole-V2-CONFIG_SNAPSHOT-13.raw'})
    expect(wrapper.text()).toContain('已核验并保存所选配置采集 Raw')
    m.download.mockClear()
    let finishPreview!: (response:Response)=>void
    readRaw.mockClear().mockImplementationOnce(()=>new Promise(resolve=>{finishPreview=resolve}))
    await previewRaw();await flushPromises();await previewRaw();await saveRaw()
    expect(readRaw).toHaveBeenCalledTimes(1)
    expect(m.download).not.toHaveBeenCalled()
    const rawSignal=readRaw.mock.calls[0]![1].signal
    await wrapper.get('[data-testid="config-address"]').setValue('11')
    await flushPromises()
    expect(rawSignal?.aborted).toBe(true)
    finishPreview(rawResponse())
    await vi.waitFor(()=>expect(wrapper.findAll('[data-testid="config-history-raw-preview"]')[0]!.attributes('disabled')).toBeUndefined())
    expect(wrapper.find('[data-testid="config-history-raw-text"]').exists()).toBe(false)
    await wrapper.get('[data-testid="config-address"]').setValue('12')
    await flushPromises()
    await wrapper.findAll('button').find(b=>b.text()==='查看')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('sysname B')
    await wrapper.findAll('button').find(b=>b.text()==='导出 TXT')!.trigger('click')
    await flushPromises()
    expect(m.exportFile).toHaveBeenCalledWith({kind:'snapshot',format:'txt',snapshot:{deviceId:device.device_id,addressId:'12',taskId:'13',configType:'running'}})
    expect(wrapper.text()).toContain('配置证据已保存到选择的本机文件')

    await wrapper.findAll('button').find(b=>b.text()==='对比差异')!.trigger('click')
    expect(wrapper.get('[data-testid="config-diff"]').text()).toContain('sysname A → sysname B')
    await wrapper.findAll('button').filter(b=>b.text()==='设为左侧')[0]!.trigger('click')
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    await wrapper.findAll('button').filter(b=>b.text()==='设为右侧')[1]!.trigger('click')
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('运行配置')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('保存配置')
    await wrapper.findAll('button').find(b=>b.text()==='比较左右快照')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="config-diff"]').text()).toContain('sysname B → sysname C')
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('running')
    expect(wrapper.get('[data-testid="config-diff"]').text()).toContain('sysname B → sysname C')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('保存配置')
    await wrapper.findAll('button').find(b=>b.text()==='导出 JSON')!.trigger('click')
    await flushPromises()
    expect(m.exportFile).toHaveBeenLastCalledWith({kind:'comparison',format:'json',
      left:{deviceId:device.device_id,addressId:'12',taskId:'13',configType:'running'},
      right:{deviceId:device.device_id,addressId:'12',taskId:'15',configType:'saved'}})
    await wrapper.get('[data-testid="config-snapshot-type"]').setValue('saved')
    historyMissing=true
    await wrapper.get('[data-testid="config-collect"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('配置快照历史回读未确认')
    expect(wrapper.text()).not.toContain('运行与保存配置已写入快照历史')
    historyMissing=false
    m.request.mockResolvedValueOnce({status:'observed'})
    await wrapper.get('[data-testid="config-collect"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('配置快照历史回读未确认')
    expect(wrapper.text()).not.toContain('运行与保存配置已写入快照历史')
    await wrapper.findAll('button').find(b=>b.text()==='将当前设备地址加入批次')!.trigger('click')
    wrapper.findAllComponents({name:'NcDataTable'})[0]!.vm.$emit('selection-change',[device])
    await flushPromises()
    await wrapper.findAll('button').find(b=>b.text()==='加入勾选设备（1）')!.trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(b=>b.text()==='批量只读采集（2）')!.trigger('click')
    await flushPromises()
    expect(m.batch).toHaveBeenCalledExactlyOnceWith([
      {device_id:device.device_id,address_id:'12',role:'BACKUP',address:'192.0.2.2'},
      {device_id:device.device_id,address_id:'11',role:'PRIMARY',address:'192.0.2.1'},
    ])
    const batchText=wrapper.get('[data-testid="config-batch"]').text()
    expect(batchText).toContain('采集中')
    expect(batchText).toContain('Task 17')
    expect(batchText).toContain('Session 18')
    expect(batchText).toContain('Facts 2')
    expect(batchText).toContain(`Raw receipt ${'c'.repeat(64)}`)
    await wrapper.findAll('button').find(b=>b.text()==='停止批次')!.trigger('click')
    await flushPromises()
    expect(batchStopped).toBe(true)
    expect(wrapper.get('[data-testid="config-batch"]').text()).toContain('已取消')
    expect(wrapper.findAll('button').filter(b=>b.text()==='查看本次快照')).toHaveLength(0)

    batchCompleted=true
    await wrapper.findAll('button').find(b=>b.text()==='刷新批次状态')!.trigger('click')
    await flushPromises()
    const batchViews=()=>wrapper.findAll('button').filter(b=>b.text()==='查看本次快照')
    expect(batchViews()).toHaveLength(1)
    await batchViews()[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="config-address"]').element).toHaveProperty('value','12')
    expect(wrapper.text()).toContain('sysname BatchSaved')
    expect(wrapper.get('[data-testid="config-result-source"]').text()).toBe(`设备 ID ${device.device_id} · 地址 ID 11 · Task 19`)
    expect(wrapper.text()).not.toContain('sysname BatchRunning')
    await wrapper.findAll('button').find(b=>b.text()==='运行配置')!.trigger('click')
    expect(wrapper.text()).toContain('sysname BatchRunning')
    await wrapper.findAll('button').find(b=>b.text()==='导出 TXT')!.trigger('click')
    await flushPromises()
    expect(m.exportFile).toHaveBeenLastCalledWith({kind:'snapshot',format:'txt',snapshot:{deviceId:device.device_id,addressId:'11',taskId:'19',configType:'running'}})
    await wrapper.findAll('button').find(b=>b.text()==='查看任务证据')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="config-batch-task-evidence"]').text()).toContain('任务 17 · Session 18 · RAW_ONLY')
    terminalBatchState='failed'
    await wrapper.findAll('button').find(b=>b.text()==='刷新批次状态')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="config-batch-task-evidence"]').exists()).toBe(false)
    await wrapper.findAll('button').find(b=>b.text()==='查看任务证据')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="config-batch-task-evidence"]').exists()).toBe(true)
    expect(m.download).not.toHaveBeenCalled()
    m.download.mockResolvedValueOnce({status:'saved'})
    await wrapper.get('[data-testid="config-batch"]').findAll('button').filter(b=>b.text()==='保存 Raw')[1]!.trigger('click')
    await flushPromises()
    expect(m.download).toHaveBeenCalledExactlyOnceWith({
      apiPath:'/api/v2/integer/tasks/history/17/raw',
      query:{site_id:m.site,requested_launch_id:m.launch,session_id:'18',receipt_sha256:'c'.repeat(64)},
      suggestedName:'NetConsole-V2-CONFIG_SNAPSHOT-17.raw',
    })
    expect(wrapper.text()).toContain('已核验并保存所选配置采集 Raw。')
    let finishRaw!: (result: {status:string})=>void
    m.download.mockImplementationOnce(()=>new Promise(resolve=>{finishRaw=resolve}))
    await wrapper.get('[data-testid="config-batch"]').findAll('button').filter(b=>b.text()==='保存 Raw')[1]!.trigger('click')
    await flushPromises()
    expect(m.download).toHaveBeenCalledTimes(2)
    displayedBatchId='e'.repeat(32)
    await wrapper.findAll('button').find(b=>b.text()==='刷新批次状态')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="config-batch-task-evidence"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已核验并保存所选配置采集 Raw。')
    finishRaw({status:'saved'})
    await flushPromises()
    expect(wrapper.text()).not.toContain('已核验并保存所选配置采集 Raw。')
    displayedBatchId=batchId
    terminalBatchState='raw_only'
    await wrapper.findAll('button').find(b=>b.text()==='刷新批次状态')!.trigger('click')
    await flushPromises()

    const clickButton=(text:string)=>wrapper.findAll('button').find(b=>b.text()===text)!.trigger('click')
    for (const outcome of ['saved','exists','reject','unchanged'] as const) {
      let finishExport!:()=>void
      const pending=new Promise((resolve,reject)=>{
        finishExport=()=>outcome==='reject'?reject(new Error('export failed')):resolve({status:outcome==='unchanged'?'saved':outcome})
      })
      m.exportFile.mockImplementationOnce(()=>pending)
      await clickButton('导出 TXT')
      expect(m.exportFile).toHaveBeenLastCalledWith({kind:'snapshot',format:'txt',snapshot:{deviceId:device.device_id,addressId:'11',taskId:'19',configType:'running'}})
      const exportCount=m.exportFile.mock.calls.length
      if(outcome==='saved') {
        await clickButton('保存配置')
        expect(wrapper.text()).toContain('sysname BatchSaved')
      } else if(outcome!=='unchanged') {
        await wrapper.get('[data-testid="config-address"]').setValue('11')
        await flushPromises()
        await wrapper.get('[data-testid="config-address"]').setValue('12')
        await flushPromises()
        await clickButton('查看')
        await flushPromises()
        expect(wrapper.get('[data-testid="config-result-source"]').text()).toContain('地址 ID 12 · Task 13')
      }
      await clickButton('导出 JSON')
      expect(m.exportFile).toHaveBeenCalledTimes(exportCount)
      finishExport()
      await flushPromises()
      expect.soft(wrapper.text().includes('配置证据已保存到选择的本机文件'),outcome).toBe(outcome==='unchanged')
      expect.soft(wrapper.text(),outcome).not.toContain('本机目标文件已存在')
      expect.soft(wrapper.text(),outcome).not.toContain('配置导出未确认')
      if(outcome!=='unchanged') {
        await batchViews()[0]!.trigger('click')
        await flushPromises()
        await clickButton('运行配置')
      }
    }

    contentFails=true
    await batchViews()[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('快照完整性未确认，正文未显示')
    expect(wrapper.text()).not.toContain('sysname BatchRunning')
    contentFails=false

    for (const scenario of [
      {name:'unchanged identity',id:batchId,receipt:'d'.repeat(64),visible:true},
      {name:'changed batch ID only',id:'e'.repeat(32),receipt:'d'.repeat(64),visible:false},
      {name:'changed observed receipt only',id:'e'.repeat(32),receipt:'f'.repeat(64),visible:false},
    ]) {
      deferredContent=new Promise(resolve=>{finishContent=resolve})
      await batchViews()[0]!.trigger('click')
      await flushPromises()
      const [path,options]=m.api.mock.lastCall!
      const request=new URL(path,'http://localhost')
      expect(request.pathname).toMatch(/\/config-snapshot\/19$/)
      expect(request.searchParams.get('site_id')).toBe(scope.site_id)
      expect(request.searchParams.get('requested_launch_id')).toBe(scope.launch_id)
      expect(wrapper.find('[data-testid="config-result-source"]').exists()).toBe(false)

      displayedBatchId=scenario.id
      observedReceipt=scenario.receipt
      await wrapper.findAll('button').find(b=>b.text()==='刷新批次状态')!.trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="config-batch"]').text()).toContain(`Raw receipt ${scenario.receipt}`)
      expect(options.signal.aborted,scenario.name).toBe(false)
      finishContent!(batchContent)
      await flushPromises()
      expect(wrapper.find('[data-testid="config-result-source"]').exists(),scenario.name).toBe(scenario.visible)
      expect(wrapper.text().includes('sysname BatchSaved'),scenario.name).toBe(scenario.visible)
      expect(wrapper.findAll('button').some(b=>b.text()==='导出 TXT'),scenario.name).toBe(scenario.visible)
      expect(wrapper.text()).not.toContain('快照完整性未确认，正文未显示')
    }

    deferredContent=new Promise(resolve=>{finishContent=resolve})
    await batchViews()[0]!.trigger('click')
    await flushPromises()

    m.api.mockClear()
    m.launch='b'.repeat(32)
    scope.launch_id=m.launch
    for(const listener of m.listeners)listener({state:'ready'})
    finishContent?.(batchContent)
    await flushPromises()
    expect(wrapper.text()).toContain('正在等待局点重新绑定')
    expect(wrapper.text()).not.toContain('执行受控备份升级')
    expect(wrapper.find('[data-testid="config-address"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('sysname B')
    expect(wrapper.text()).not.toContain('sysname BatchRunning')
    expect(wrapper.text()).not.toContain('sysname BatchSaved')
    expect(wrapper.find('[data-testid="config-diff"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="left-snapshot-choice"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="right-snapshot-choice"]').exists()).toBe(false)
    expect(m.api).not.toHaveBeenCalled()

    setActiveSiteContext({site_id:m.site,display_name:'测试局点',revision:m.launch})
    await flushPromises()
    expect(wrapper.text()).not.toContain('正在等待局点重新绑定')
    expect(wrapper.text()).toContain('Synthetic switch')
    expect(wrapper.get('[data-testid="left-snapshot-choice"]').text()).toContain('尚未选择')
    expect(wrapper.get('[data-testid="right-snapshot-choice"]').text()).toContain('尚未选择')
    expect(m.api.mock.calls.filter(([path])=>String(path).includes('/catalog/devices?'))).toHaveLength(1)
    expect(m.api.mock.calls.filter(([path])=>String(path).includes('/config-snapshot/batch?'))).toHaveLength(1)

    m.api.mockClear()
    await wrapper.get('select[aria-label="设备类型"]').setValue('mr')
    await flushPromises()
    expect(m.api).toHaveBeenCalledWith(expect.stringContaining('kind=mr'),expect.anything())
    await wrapper.findAll('button').find(b=>b.text()==='Synthetic MR')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="config-collect"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="config-batch"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('快照历史')
    expect(m.api.mock.calls.filter(([path])=>String(path).includes('/config-snapshot?'))).toHaveLength(0)
    m.saveForce.mockResolvedValueOnce({siteId:m.site,launchId:m.launch,deviceId:'25',addressId:'26',status:'observed',taskId:'33',sessionId:'34'})
    await wrapper.get('[data-testid="config-save-force"]').trigger('click')
    await flushPromises()
    expect(m.saveForce).toHaveBeenLastCalledWith({deviceId:'25',addressId:'26'})
    expect(wrapper.get('[data-testid="config-save-force-result"]').text()).toContain('Task 33 · Session 34')
  }finally{wrapper.unmount();m.launch='a'.repeat(32)}
})
