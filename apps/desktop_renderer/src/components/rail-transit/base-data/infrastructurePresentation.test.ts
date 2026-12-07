import { describe, expect, it } from 'vitest'
import { hierarchyGroups, nodeFields, uniqueDevices } from './infrastructurePresentation'
import type { Infrastructure, InfrastructureDevice, InfrastructureNode } from '../../../api/railInfrastructure'
import type { Section } from '../../../types/railTransitBaseData'

const station = (uid: string, code: string, name: string): InfrastructureNode => ({ uid,code,name,kind:'station',source:'engineering',station:null,aliases:[],projects:[],devices:[],sections:[],ac_service_stations:[] })
const device: InfrastructureDevice = {device_uuid:'switch-stable',name:'Switch',device_role:'switch',device_type:'SW',role:'接入交换机',source:'engineering',section_uid:null}
const start=station('first','0101','正式站'), end=station('second','0102','终点站')
const up = {id:'section-up',interval_uid:'interval-stable',name:'正式站-终点站-上行',direction_role:'increasing',start_node_uid:'first',end_node_uid:'second',start_station:'正式站',end_station:'终点站',ap_count:3,line_direction:'上行',line_side:'右线'} as Section
const down = {id:'section-down',interval_uid:'interval-stable',name:'正式站-终点站-下行',direction_role:'decreasing',start_node_uid:'second',end_node_uid:'first',start_station:'终点站',end_station:'正式站',ap_count:3,line_direction:'下行',line_side:'左线'} as Section
const between: InfrastructureNode = {...station('interval-stable','','正式站-终点站'),kind:'section',sections:[up,down],devices:[device]}
const snapshot: Infrastructure={site_id:'demo',site_name:'Test',line_name:'Line',schema_available:true,unassociated_device_count:0,unresolved_binding_count:0,nodes:[start,end,between],unassociated_devices:[],device_count:1}

describe('infrastructure hierarchy presentation',()=>{
  it('includes sections in their own group without mutating facts',()=>{
    const before=JSON.stringify(snapshot)
    const groups=hierarchyGroups(snapshot,'')
    expect(groups.map(group=>group.name)).toEqual(['控制中心','正线车站','站间区间','车辆段','停车场','车载设备'])
    expect(groups[1].items.map(item=>item.uid)).toEqual(['first','second'])
    expect(groups[2].items).toEqual([between])
    expect(JSON.stringify(snapshot)).toBe(before)
  })
  it('presents one interval object with fixed increasing and decreasing directions',()=>{
    expect(nodeFields(between)).toEqual([
      {label:'稳定区间 ID',value:'interval-stable'},
      {label:'小里程端',value:'正式站'},
      {label:'大里程端',value:'终点站'},
      {label:'上行',value:'正式站 → 终点站'},
      {label:'下行',value:'终点站 → 正式站'},
    ])
  })
  it('finds stations by code while excluding section-only matches',()=>{
    expect(hierarchyGroups(snapshot,'Switch')[1].items).toEqual([])
    expect(hierarchyGroups(snapshot,'0102')[1].items).toEqual([end])
  })
  it('keeps multiple projects and active distinct engineering names while hiding null/blank fields',()=>{
    const node={...start,devices:[device,device],projects:[{project_id:'p1',stage:'一期',name:'初建'},{project_id:'p2',stage:'二期',name:'扩建'}],aliases:[
      {name:'工程名',name_type:'engineering',valid_to:null},{name:'正式站',name_type:'engineering',valid_to:null},{name:'过去工程名',name_type:'engineering',valid_to:'2020-01-01'},
    ]} as InfrastructureNode
    const fields=nodeFields(node)
    expect(fields).toContainEqual({label:'建设项目',value:'一期 初建、二期 扩建'})
    expect(fields).toContainEqual({label:'工程名称',value:'工程名'})
    expect(fields).toContainEqual({label:'下属交换机',value:'1'})
    expect(fields.find(field=>field.label==='历史名称')?.value).toContain('过去工程名')
    expect(uniqueDevices(node.devices)).toHaveLength(1)
    expect(nodeFields({...start,code:'',projects:[]})).toEqual([
      {label:'正式站名',value:'待核实'}, {label:'车站状态',value:'待核实'},
      {label:'建设阶段',value:'未指定'}, {label:'参与调试',value:'未指定'},
      {label:'下属交换机',value:'0'},
    ])
  })
  it('does not guess CT/CW assignments from device names or an absent legacy train link',()=>{
    const train={...station('train','01','列车01'),kind:'train',devices:[{...device,device_uuid:'ct',name:'当前MR',role:'MR-CT'},{...device,device_uuid:'decoy',name:'MR-CW',role:''}]} as InfrastructureNode
    expect(nodeFields(train)).toEqual([{label:'列车编号',value:'01'},{label:'MR-CT',value:'当前MR'},{label:'MR-CW',value:'未配置'},{label:'当前关系',value:'已关联'}])
    expect(nodeFields({...train,devices:[]})).toContainEqual({label:'当前关系',value:'未配置'})
  })
})
