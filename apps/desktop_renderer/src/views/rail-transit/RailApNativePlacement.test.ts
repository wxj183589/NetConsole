// @vitest-environment happy-dom
import { mount,flushPromises,RouterLinkStub } from '@vue/test-utils'
import { reactive } from 'vue'
import { beforeEach,describe,it,expect,vi } from 'vitest'
import RailApNativePlacement from './RailApNativePlacement.vue'
const mocks=vi.hoisted(()=>({request:vi.fn(),status:vi.fn(),confirm:vi.fn(),binding:{siteId:'8',launchId:'a'.repeat(32)}}))
const route = reactive<{ query: Record<string, string | string[]> }>({ query: {} })
vi.mock('vue-router', () => ({ useRoute: () => route }))
vi.mock('../../platform/runtime',()=>({getRuntimeConfig:()=>({integerPersistentReadOnly:mocks.binding}),onPlatformRuntimeStatusChanged:(cb:unknown)=>{mocks.status(cb);return ()=>undefined}}))
vi.mock('../../api/client',()=>({apiRequest:mocks.request}))
vi.mock('../../components/feedback/useConfirm',()=>({useConfirm:()=>({confirm:mocks.confirm})}))
beforeEach(() => {
  route.query = {}
  mocks.request.mockReset()
  mocks.status.mockClear()
  mocks.confirm.mockReset()
})

const focusedStubs = {
  ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot/></button>' },
  ElAlert: { props: ['title'], template: '<p>{{title}}</p>' },
  RouterLink: RouterLinkStub,
}

const focusedFitAp = '9007199254740993'
const focusedQuery = () => ({ site_id: mocks.binding.siteId, requested_launch_id: mocks.binding.launchId, fit_ap_id: focusedFitAp })
const focusedData = () => ({
  site_id: mocks.binding.siteId, launch_id: mocks.binding.launchId,
  stations: [{ org_id: 1, name: '站A' }, { org_id: 2, name: '站B' }, { org_id: 3, name: '站C' }],
  segments: [{ segment_id: 4, from_org_id: 1, to_org_id: 2, direction: 'UP' },
    { segment_id: 5, from_org_id: 2, to_org_id: 1, direction: 'DOWN' },
    { segment_id: 6, from_org_id: 2, to_org_id: 3, direction: 'UP' }],
  aps: [{ device_id: focusedFitAp, name: '同名 AP' }, { device_id: '7', name: '同名 AP' }],
  placements: [{ device_id: '7', segment_id: 5 }],
})

describe('native AP engineering workspace',()=>{
  it('scopes additions and changes to the exact FIT-AP even when another AP has the same label', async () => {
    route.query = focusedQuery()
    const data = focusedData()
    const otherPlacement = data.placements[0]!
    let placements = [...data.placements]
    mocks.confirm.mockResolvedValue(true)
    mocks.request.mockImplementation(async (path: string, options?: { method?: string; body?: string }) => {
      if (path.includes('/ready')) return { ...data, status: 'ready', rail_placement_edit_enabled: true }
      if (options?.method === 'PUT') placements = [...placements, { device_id: focusedFitAp, segment_id: 4 }]
      if (options?.method === 'PATCH') placements = [otherPlacement, { device_id: focusedFitAp, segment_id: 6 }]
      if (options?.method === 'DELETE') placements = [otherPlacement]
      return { ...data, placements, removed: options?.method === 'DELETE' }
    })
    const wrapper = mount(RailApNativePlacement, { global: { stubs: focusedStubs } })
    try {
      await flushPromises()
      expect(wrapper.text()).toContain('同名 AP (#9007199254740993)')
      expect(wrapper.find('[data-testid="rail-import-open"]').exists()).toBe(false)
      expect(wrapper.findAll('.association-row')).toHaveLength(0)
      expect(wrapper.findAll('select')).toHaveLength(3)
      await wrapper.findAll('select')[2]!.setValue('4')
      await wrapper.findAll('button').find(button => button.text().includes('确认新增'))!.trigger('click')
      await flushPromises()
      expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement?'), expect.objectContaining({
        method: 'PUT', body: JSON.stringify({ device_id: focusedFitAp, segment_id: '4' }),
      }))
      expect(wrapper.get('.association-row').text()).toContain('站A → 站B')
      await wrapper.findAll('button').find(button => button.text() === '修改关联')!.trigger('click')
      const editor = wrapper.get('[data-testid="placement-editor"]')
      expect(editor.findAll('select')).toHaveLength(1)
      await editor.get('select').setValue('6')
      await editor.findAll('button').find(button => button.text() === '保存关联修改')!.trigger('click')
      await flushPromises()
      expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement?'), expect.objectContaining({
        method: 'PATCH', body: JSON.stringify({ device_id: focusedFitAp, expected_segment_id: '4', replacement_device_id: focusedFitAp, replacement_segment_id: '6' }),
      }))
      expect(wrapper.get('.association-row').text()).toContain('站B → 站C')
      await wrapper.findAll('button').find(button => button.text() === '移除关联')!.trigger('click')
      await flushPromises()
      expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining('device_id='+focusedFitAp+'&segment_id=6'),
        expect.objectContaining({ method: 'DELETE' }))
      expect(wrapper.findAll('.association-row')).toHaveLength(0)
    } finally { wrapper.unmount() }
  })

  it('invalidates an in-flight focused read on route changes and returns to the ordinary workspace', async () => {
    route.query = focusedQuery()
    const data = focusedData()
    let resolveOld!: (result: typeof data) => void
    mocks.request.mockResolvedValueOnce({ ...data, status: 'ready', rail_placement_edit_enabled: true })
      .mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
      .mockImplementation(async (path: string) => path.includes('/ready')
        ? { ...data, status: 'ready', rail_placement_edit_enabled: true } : data)
    const wrapper = mount(RailApNativePlacement, { global: { stubs: focusedStubs } })
    try {
      await flushPromises()
      route.query = { ...focusedQuery(), fit_ap_id: ['7', focusedFitAp] }
      resolveOld(data)
      await flushPromises()
      expect(wrapper.text()).toContain('AP 布点定位已失效')
      expect(wrapper.findAll('select')).toHaveLength(0)
      expect(mocks.request).toHaveBeenCalledTimes(2)
      route.query = { ...focusedQuery(), fit_ap_id: '999' }
      await flushPromises()
      expect(wrapper.text()).toContain('当前局点无法确认该 FIT-AP 的布点身份')
      expect(wrapper.findAll('select')).toHaveLength(0)
      route.query = {}
      await flushPromises()
      expect(wrapper.findAll('select')).toHaveLength(4)
      expect(wrapper.get('.association-row').text()).toContain('站B → 站A')
    } finally { wrapper.unmount() }
  })

  it.each(['siteId', 'launchId'] as const)('clears a focused association when the runtime %s changes', async key => {
    route.query = focusedQuery()
    const data = focusedData()
    data.placements = [{ device_id: focusedFitAp, segment_id: 4 }]
    mocks.request.mockImplementation(async (path: string) => path.includes('/ready')
      ? { ...data, status: 'ready', rail_placement_edit_enabled: true } : data)
    const held = mocks.binding[key]
    let approve!: (confirmed: boolean) => void
    mocks.confirm.mockReturnValue(new Promise<boolean>(resolve => { approve = resolve }))
    const wrapper = mount(RailApNativePlacement, { global: { stubs: focusedStubs } })
    try {
      await flushPromises()
      await wrapper.findAll('button').find(button => button.text() === '移除关联')!.trigger('click')
      mocks.binding[key] = key === 'siteId' ? '9' : 'b'.repeat(32)
      const notify = mocks.status.mock.calls[0]![0] as (status: { state: string }) => void
      notify({ state: 'ready' })
      approve(true)
      await flushPromises()
      expect(wrapper.text()).toContain('AP 布点定位已失效')
      expect(wrapper.findAll('.association-row')).toHaveLength(0)
      expect(wrapper.findAll('select')).toHaveLength(0)
      expect(mocks.request).toHaveBeenCalledTimes(2)
    } finally {
      wrapper.unmount()
      mocks.binding[key] = held
    }
  })
  it('distinguishes same-name stations and segments when changing an exact saved association',async()=>{
    const data={site_id:8,launch_id:mocks.binding.launchId,
      stations:[{org_id:1,name:'站A'},{org_id:2,name:'站B'},{org_id:7,name:'站A'},{org_id:8,name:'站B'}],
      segments:[{segment_id:3,from_org_id:1,to_org_id:2,direction:'UP'},{segment_id:6,from_org_id:7,to_org_id:8,direction:'UP'},{segment_id:9,from_org_id:7,to_org_id:8,direction:'up'}],
      aps:[{device_id:4,name:'AP-1'},{device_id:5,name:'AP-2'}],placements:[{device_id:4,segment_id:3},{device_id:5,segment_id:9}]}
    let placements=[...data.placements]
    mocks.request.mockClear()
    mocks.request.mockImplementation(async(path:string,options?:{method?:string;body?:string})=>{
      if(path.includes('/ready'))return {status:'ready',site_id:8,launch_id:mocks.binding.launchId,rail_placement_edit_enabled:true}
      if(options?.method==='PATCH'){
        expect(JSON.parse(options.body!)).toEqual({device_id:'4',expected_segment_id:'3',replacement_device_id:'4',replacement_segment_id:'6'})
        placements=[{device_id:4,segment_id:6},{device_id:5,segment_id:9}]
      }
      return {...data,placements}
    })
    const wrapper=mount(RailApNativePlacement,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'}}}})
    await flushPromises()
    const stations=wrapper.findAll('select')[0]!
    expect(stations.get('option[value="1"]').text()).toBe('站A (#1)')
    expect(stations.get('option[value="7"]').text()).toBe('站A (#7)')
    await stations.setValue('7')
    const segments=wrapper.findAll('select')[2]!
    expect(segments.find('option[value="3"]').exists()).toBe(false)
    expect(segments.get('option[value="6"]').text()).toBe('站A (#7) → 站B (#8) · 上行 (#6)')
    expect(segments.get('option[value="9"]').text()).toBe('站A (#7) → 站B (#8) · 上行 (#9)')
    await wrapper.findAll('button').find(button=>button.text()==='登记真实区间')!.trigger('click')
    expect(wrapper.findAll('select')[4]!.get('option[value="7"]').text()).toBe('站A (#7)')
    expect(wrapper.findAll('select')[5]!.get('option[value="8"]').text()).toBe('站B (#8)')
    await stations.setValue('')
    await wrapper.findAll('button').find(button=>button.text()==='修改关联')!.trigger('click')
    const replacement=wrapper.get('[data-testid="placement-editor"]').findAll('select')[1]!
    expect(replacement.get('option[value="6"]').text()).toBe(segments.get('option[value="6"]').text())
    await replacement.setValue('6')
    await wrapper.findAll('button').find(button=>button.text()==='保存关联修改')!.trigger('click');await flushPromises()
    expect(mocks.request.mock.calls.filter(([,options])=>options?.method==='PATCH')).toHaveLength(1)
    const rows=wrapper.findAll('.association-row').map(row=>row.text())
    expect(rows).toHaveLength(2)
    expect(rows[0]).toContain('AP-1 · 站A (#7) → 站B (#8) · 上行 (#6)')
    expect(rows[1]).toContain('AP-2 · 站A (#7) → 站B (#8) · 上行 (#9)')
    expect(wrapper.text()).toContain('布点关联已更新并重新读取')
    wrapper.unmount()
  })
  it('loads actual registered interval and saves an explicit selected association with readback',async()=>{
    const data={site_id:8,launch_id:mocks.binding.launchId,stations:[{org_id:1,name:'站A'},{org_id:2,name:'站B'}],segments:[{segment_id:3,from_org_id:1,to_org_id:2,direction:'上行'}],aps:[{device_id:4,name:'AP-1'},{device_id:5,name:'AP-2'}],placements:[]}
    mocks.request.mockImplementation(async(path:string,options?:{method?:string})=>path.includes('/ready')?{status:'ready',site_id:8,launch_id:mocks.binding.launchId,rail_placement_edit_enabled:true}:options?.method==='PUT'?{...data,placements:[{device_id:4,segment_id:3}]}:data)
    const wrapper=mount(RailApNativePlacement,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'},RailApDesignRecordTable:{props:['rows'],template:'<p v-for="row in rows">{{row.name}} {{row.interval}}</p>'}}}})
    await flushPromises()
    const selects=wrapper.findAll('select')
    await selects[0].setValue('1')
    await selects[1].setValue('上行')
    await selects[2].setValue('3')
    await selects[3].setValue('4')
    await wrapper.findAll('button').find(b=>b.text().includes('确认新增'))!.trigger('click')
    await flushPromises()
    expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement?'),expect.objectContaining({method:'PUT',body:'{"device_id":"4","segment_id":"3"}'}))
    expect(wrapper.text()).toContain('已保存并重新读取工程关联')
    expect(wrapper.text()).toContain('AP-1 · 站A → 站B · 上行')
    wrapper.unmount()
  })
  it('updates a persisted AP interval association with expected identity and can remove only that association',async()=>{
    const data={site_id:8,launch_id:mocks.binding.launchId,stations:[{org_id:1,name:'站A'},{org_id:2,name:'站B'}],segments:[{segment_id:3,from_org_id:1,to_org_id:2,direction:'UP'},{segment_id:6,from_org_id:2,to_org_id:1,direction:'DOWN'}],aps:[{device_id:4,name:'AP-1'},{device_id:5,name:'AP-2'}],placements:[{device_id:4,segment_id:3}]}
    data.aps.push({device_id:7,name:'AP-1'})
    let placements=[...data.placements]
    mocks.confirm.mockClear()
    mocks.request.mockClear()
    let finishConfirm!: (approved:boolean)=>void
    mocks.confirm.mockReturnValue(new Promise<boolean>(resolve=>{finishConfirm=resolve}))
    mocks.request.mockImplementation(async(path:string,options?:{method?:string;body?:string})=>{
      if(path.includes('/ready'))return {status:'ready',site_id:8,launch_id:mocks.binding.launchId,rail_placement_edit_enabled:true}
      if(options?.method==='PATCH'){
        const body=JSON.parse(options.body!)
        expect(body).toEqual({device_id:'4',expected_segment_id:'3',replacement_device_id:'5',replacement_segment_id:'6'})
        placements=[{device_id:5,segment_id:6}]
      }else if(options?.method==='DELETE')placements=[]
      return {...data,...(options?.method==='DELETE'?{removed:true}:{}),placements}
    })
    const wrapper=mount(RailApNativePlacement,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'}}}})
    await flushPromises()
    expect(wrapper.text()).toContain('AP-1 · 站A → 站B · 上行')
    await wrapper.findAll('button').find(button=>button.text()==='修改关联')!.trigger('click')
    const apSelect=wrapper.findAll('select').at(-2)!
    expect(apSelect.get<HTMLOptionElement>('option[value="7"]').element.disabled).toBe(true)
    expect(apSelect.get<HTMLOptionElement>('option[value="4"]').element.disabled).toBe(false)
    await apSelect.setValue('7')
    const save=wrapper.findAll('button').find(button=>button.text()==='保存关联修改')!
    expect(save.element.disabled).toBe(true)
    await save.trigger('click');await flushPromises()
    expect(mocks.request.mock.calls.some(([,opts])=>opts?.method==='PATCH')).toBe(false)
    await apSelect.setValue('5')
    await wrapper.findAll('select').at(-1)!.setValue('6')
    await wrapper.findAll('button').find(button=>button.text()==='保存关联修改')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AP-2 · 站B → 站A · 下行')
    expect(wrapper.text()).toContain('布点关联已更新并重新读取')
    const remove=wrapper.findAll('button').find(button=>button.text()==='移除关联')!
    await remove.trigger('click')
    expect(remove.element.disabled).toBe(true)
    await remove.trigger('click')
    expect(mocks.confirm).toHaveBeenCalledOnce()
    expect(mocks.request.mock.calls.some(([,opts])=>opts?.method==='DELETE')).toBe(false)
    finishConfirm(true)
    await flushPromises()
    expect(mocks.request.mock.calls.filter(([,opts])=>opts?.method==='DELETE')).toHaveLength(1)
    expect(mocks.confirm).toHaveBeenLastCalledWith(expect.objectContaining({title:'移除 AP 布点关联',confirmText:'确认移除'}))
    expect(wrapper.text()).not.toContain('AP-2 · 站B → 站A · 下行')
    expect(wrapper.text()).toContain('AP 与区间资源已保留')
    wrapper.unmount()
  })
  it('does not remove an association when the same site starts a new launch while confirmation is open',async()=>{
    const oldLaunch=mocks.binding.launchId
    const data={site_id:8,stations:[{org_id:1,name:'站A'},{org_id:2,name:'站B'}],segments:[{segment_id:3,from_org_id:1,to_org_id:2,direction:'UP'}],placements:[{device_id:4,segment_id:3}]}
    mocks.request.mockClear()
    mocks.status.mockClear()
    let approve!: (approved:boolean)=>void
    mocks.confirm.mockReturnValueOnce(new Promise<boolean>(resolve=>{approve=resolve}))
    mocks.request.mockImplementation(async(path:string)=>{
      const launch_id=mocks.binding.launchId
      if(path.includes('/ready'))return {status:'ready',site_id:8,launch_id,rail_placement_edit_enabled:true}
      return {...data,launch_id,aps:[{device_id:4,name:launch_id===oldLaunch?'旧实例 AP':'新实例 AP'}]}
    })
    const wrapper=mount(RailApNativePlacement,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'}}}})
    try{
      await flushPromises()
      expect(wrapper.text()).toContain('旧实例 AP · 站A → 站B · 上行')
      await wrapper.findAll('button').find(button=>button.text()==='移除关联')!.trigger('click')
      mocks.binding.launchId='b'.repeat(32)
      const notify=mocks.status.mock.calls[0][0] as (status:{state:string})=>void
      notify({state:'ready'})
      await flushPromises()
      expect(wrapper.text()).not.toContain('旧实例 AP')
      expect(wrapper.text()).toContain('新实例 AP · 站A → 站B · 上行')
      approve(true)
      await flushPromises()
      expect(mocks.request.mock.calls.some(([,opts])=>opts?.method==='DELETE')).toBe(false)
      expect(wrapper.text()).toContain('新实例 AP · 站A → 站B · 上行')
      expect(wrapper.findAll('button').find(button=>button.text()==='移除关联')!.element.disabled).toBe(false)
    }finally{
      wrapper.unmount()
      mocks.binding.launchId=oldLaunch
    }
  })
  it('registers an explicit directed pair without inventing station identities',async()=>{
    const data={site_id:8,launch_id:mocks.binding.launchId,stations:[{org_id:1,name:'站A'},{org_id:2,name:'站B'}],segments:[],aps:[{device_id:4,name:'AP-1'}],placements:[]}
    mocks.request.mockImplementation(async(path:string,options?:{method?:string})=>path.includes('/ready')?{status:'ready',site_id:8,launch_id:mocks.binding.launchId,rail_placement_edit_enabled:true}:options?.method==='POST'?{...data,segment_id:3,segments:[{segment_id:3,from_org_id:1,to_org_id:2,direction:'UP'}]}:data)
    const wrapper=mount(RailApNativePlacement,{global:{stubs:{ElButton:{props:['disabled'],template:'<button :disabled="disabled"><slot/></button>'},ElAlert:{props:['title'],template:'<p>{{title}}</p>'},RailApDesignRecordTable:true}}})
    await flushPromises()
    await wrapper.findAll('button').find(b=>b.text()==='登记真实区间')!.trigger('click')
    const selects=wrapper.findAll('select')
    await selects[4].setValue('1')
    await selects[5].setValue('2')
    await selects[6].setValue('UP')
    await wrapper.findAll('button').find(b=>b.text()==='确认登记区间')!.trigger('click')
    await flushPromises()
    expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining('/rail-placement/segments?'),expect.objectContaining({method:'POST',body:'{"from_org_id":"1","to_org_id":"2","direction":"UP"}'}))
    expect(wrapper.text()).toContain('已登记并核实区间')
    expect((wrapper.findAll('select')[2].element as HTMLSelectElement).value).toBe('3')
    wrapper.unmount()
  })

})
