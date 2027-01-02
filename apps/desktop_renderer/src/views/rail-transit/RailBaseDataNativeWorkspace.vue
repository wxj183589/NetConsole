<script setup lang="ts">
import { ref,shallowRef,onMounted,onBeforeUnmount,computed } from 'vue'
import { getRuntimeConfig,onPlatformRuntimeStatusChanged,downloadBackendResource } from '../../platform/runtime'
import { getIntegerRuntimeReady,type IntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { getRailBaseData,addRailVehicle,editRailVehicle,addVehicleMrAssignment,closeVehicleMrAssignment,type RailBaseData,type VehicleOperatingScope } from '../../api/v2RailBaseData'
import { renameIntegerCatalogOrganization,retireUnusedIntegerCatalogOrganization } from '../../api/v2OrganizationInventory'
import { registerRailSegment,updateRailSegmentDirection } from '../../api/v2RailPlacement'
import type { RailPlacementScope } from '../../api/v2RailPlacement'
import { identity } from '../devices/deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
const {confirm}=useConfirm()
const scope=shallowRef<RailPlacementScope>(),data=shallowRef<RailBaseData>()
const error=ref(''),notice=ref(''),busy=ref(false),editable=ref(false),editAllowed=ref(false),fleetCode=ref(''),home=ref('')
const segmentAllowed=ref(false)
const assignmentAllowed=ref(false),assignmentVehicle=ref(''),assignmentAddress=ref(''),assignmentFrom=ref('')
const endingAssignment=shallowRef<RailBaseData['vehicle_assignments'][number]>(),assignmentUntil=ref('')
const organizationRenameAllowed=ref(false),organizationRetireAllowed=ref(false)
const editing=shallowRef<RailBaseData['vehicles'][number]>()
const operatingStations=ref<string[]>([]),operatingSegments=ref<string[]>([])
const editingOrg=shallowRef<RailBaseData['stations'][number]|RailBaseData['homes'][number]>()
const editingSegment=shallowRef<RailBaseData['segments'][number]>()
const organizationName=ref(''),segmentFrom=ref(''),segmentTo=ref(''),segmentDirection=ref('UP'),replacementDirection=ref('UP')
const organizationDialogOpen=computed({get:()=>Boolean(editingOrg.value),set:(open:boolean)=>{if(!open){editingOrg.value=undefined;organizationName.value=''}}})
const segmentDialogOpen=computed({get:()=>Boolean(editingSegment.value),set:(open:boolean)=>{if(!open)editingSegment.value=undefined}})
const exportBusy=ref(false);const exportStatus=ref('')
let request:AbortController|undefined
let authorizationRequest:AbortController|undefined
let unsubscribe:(()=>void)|undefined
function clear(){request?.abort();authorizationRequest?.abort();scope.value=undefined;data.value=undefined;applyCapabilities();cancelEdit();editingOrg.value=undefined;editingSegment.value=undefined;endingAssignment.value=undefined;assignmentUntil.value='';busy.value=false;notice.value='';exportStatus.value='';exportBusy.value=false;organizationName.value='';segmentFrom.value='';segmentTo.value='';segmentDirection.value='UP';replacementDirection.value='UP';assignmentVehicle.value='';assignmentAddress.value='';assignmentFrom.value=''}
function matches(s:RailPlacementScope){const r=getRuntimeConfig().integerPersistentReadOnly;return r?.siteId===s.siteId&&r.launchId===s.launchId}
function applyCapabilities(ready?:IntegerRuntimeReady){
  editable.value=ready?.rail_vehicle_create_enabled===true;editAllowed.value=ready?.rail_vehicle_edit_enabled===true
  segmentAllowed.value=ready?.rail_placement_edit_enabled===true
  assignmentAllowed.value=ready?.rail_vehicle_assignment_write_enabled===true
  organizationRenameAllowed.value=ready?.organization_rename_enabled===true
  organizationRetireAllowed.value=ready?.organization_retire_unused_enabled===true
}
type ConfirmedAction='organization_rename_enabled'|'organization_retire_unused_enabled'|'rail_vehicle_create_enabled'|'rail_vehicle_edit_enabled'|'rail_placement_edit_enabled'|'rail_vehicle_assignment_write_enabled'
async function recheckAuthorization(current:RailPlacementScope,action:ConfirmedAction){
  const controller=authorizationRequest=new AbortController()
  const active=()=>!controller.signal.aborted&&scope.value===current&&matches(current)
  try{
    const ready=await getIntegerRuntimeReady(controller.signal)
    if(!active())return false
    if(identity(ready.site_id)!==current.siteId||ready.launch_id!==current.launchId||ready.status!=='ready')throw Error()
    applyCapabilities(ready)
    if(ready[action]!==true)throw Error()
    return true
  }catch{
    if(!active())return false
    applyCapabilities()
    throw Error('当前操作授权未确认，未执行写入。请刷新后重试。')
  }finally{if(authorizationRequest===controller)authorizationRequest=undefined}
}
function verify(s:RailPlacementScope,d:RailBaseData){
  if(identity(d.site_id)!==s.siteId||d.launch_id!==s.launchId||![d.stations,d.segments,d.homes,d.vehicles,d.vehicle_assignments,d.mr_addresses].every(Array.isArray)||typeof d.vehicle_assignment_schema_enabled!=='boolean')throw Error('基础资料范围未核实')
  const stations=new Set(d.stations.map(row=>identity(row.org_id)))
  const segments=new Set(d.segments.map(row=>identity(row.segment_id)))
  if(d.vehicles.some(row=>!validOperatingIds(row.operating_scope?.station_ids,stations)
    ||!validOperatingIds(row.operating_scope?.segment_ids,segments)))throw Error('车辆运营范围未核实')
}
function validOperatingIds(ids:VehicleOperatingScope['station_ids'],choices:Set<string>){
  return Array.isArray(ids)&&new Set(ids.map(identity)).size===ids.length&&ids.every(id=>choices.has(identity(id)))
}
function matchesOperatingScope(saved:VehicleOperatingScope, requested:VehicleOperatingScope){
  return (['station_ids','segment_ids'] as const).every(key=>saved[key].length===requested[key].length
    &&validOperatingIds(saved[key],new Set(requested[key].map(identity))))
}
async function load(){
  clear();error.value=''
  const r=getRuntimeConfig().integerPersistentReadOnly
  if(!r){error.value='局点未就绪';return}
  const current={siteId:r.siteId,launchId:r.launchId},controller=request=new AbortController()
  try{
    const ready=await getIntegerRuntimeReady(controller.signal)
    if(identity(ready.site_id)!==current.siteId||ready.launch_id!==current.launchId||ready.status!=='ready')throw Error('基础资料局点变化')
    const value=await getRailBaseData(current,controller.signal)
    verify(current,value)
    if(controller.signal.aborted||!matches(current))return
    scope.value=current;data.value=value;applyCapabilities(ready)
  }catch(cause){if(!controller.signal.aborted)error.value=String(cause)}
}
const homeOptions=computed(()=>(data.value?.homes??[]).map(row=>{
  const id=identity(row.org_id)
  return {row,id,label:`${row.parent_name?`${row.parent_name} / `:''}${row.name} (#${id})`}
}))
const homesById=computed(()=>new Map(homeOptions.value.map(option=>[option.id,option])))
const stationOptions=computed(()=>(data.value?.stations??[]).flatMap(row=>{
  const id=identity(row.org_id)
  return id?[{id,label:`${row.parent_name?`${row.parent_name} / `:''}${row.name} (#${id})`}]:[]
}))
const stationsById=computed(()=>new Map(stationOptions.value.map(option=>[option.id,option.label])))
const segmentOptions=computed(()=>(data.value?.segments??[]).map(row=>{
  const id=identity(row.segment_id)
  const start=stationsById.value.get(identity(row.from_org_id))??row.from_station
  const end=stationsById.value.get(identity(row.to_org_id))??row.to_station
  return {id,label:`${start} → ${end} / ${row.direction} (#${id})`}
}))
const segmentsById=computed(()=>new Map(segmentOptions.value.map(option=>[option.id,option.label])))
function operatingLabels(values:VehicleOperatingScope['station_ids'],labels:Map<string,string>){
  return values.map(value=>labels.get(identity(value))).join('、')||'—'
}
const selectedStations=computed(()=>{
  const from=stationOptions.value.find(row=>row.id===segmentFrom.value)
  const to=stationOptions.value.find(row=>row.id===segmentTo.value)
  return from&&to&&from.id!==to.id?{from,to}:undefined
})
const vehicleColumns:NcTableColumn<RailBaseData['vehicles'][number]>[]=[{key:'fleet_code',label:'列车/车辆编号',valueType:'text'},{key:'home_name',label:'所属车辆段/停车场',valueType:'text',displayValue:r=>homesById.value.get(identity(r.home_org_id))?.label??r.home_name??'未确认'},
  {key:'operating_stations',label:'运营站点',valueType:'text',displayValue:row=>operatingLabels(row.operating_scope.station_ids,stationsById.value)},
  {key:'operating_segments',label:'运营区间',valueType:'text',displayValue:row=>operatingLabels(row.operating_scope.segment_ids,segmentsById.value)},
  {key:'actions',label:'操作',valueType:'actions'}]
const vehicleAssignmentColumns:NcTableColumn<RailBaseData['vehicle_assignments'][number]>[]=[{key:'fleet_code',label:'车辆编号',valueType:'text'},{key:'device_name',label:'MR',valueType:'text'},{key:'address',label:'管理地址',valueType:'text'},{key:'role',label:'地址角色',valueType:'text'},{key:'effective_from',label:'生效时间',valueType:'text'},{key:'effective_until',label:'失效时间',valueType:'text',displayValue:row=>row.effective_until??'当前有效'},{key:'actions',label:'操作',valueType:'actions'}]
const stationColumns:NcTableColumn<RailBaseData['stations'][number]>[]=[{key:'name',label:'已登记车站',valueType:'text'},{key:'actions',label:'操作',valueType:'actions'}]
const homeColumns:NcTableColumn<RailBaseData['homes'][number]>[]=[{key:'name',label:'名称',valueType:'text'},{key:'kind',label:'类型',valueType:'text'},{key:'actions',label:'操作',valueType:'actions'}]
const segmentColumns:NcTableColumn<RailBaseData['segments'][number]>[]=[{key:'from_station',label:'起点站',valueType:'text'},{key:'to_station',label:'终点站',valueType:'text'},{key:'direction',label:'登记方向',valueType:'text'},{key:'actions',label:'操作',valueType:'actions'}]
function beginEdit(row:RailBaseData['vehicles'][number]){
  if(!editAllowed.value||busy.value||!scope.value||!matches(scope.value))return
  editing.value={...row};fleetCode.value=row.fleet_code;home.value=identity(row.home_org_id)||'__unknown__';notice.value='';error.value=''
  operatingStations.value=row.operating_scope.station_ids.map(identity)
  operatingSegments.value=row.operating_scope.segment_ids.map(identity)
}
function cancelEdit(){editing.value=undefined;fleetCode.value='';home.value='';operatingStations.value=[];operatingSegments.value=[]}
function beginOrganizationEdit(row:RailBaseData['stations'][number]|RailBaseData['homes'][number]){if(!organizationRenameAllowed.value||busy.value)return;editingOrg.value=row;organizationName.value=row.name}
async function saveOrganization(){
  const current=scope.value,row=editingOrg.value,name=organizationName.value.trim()
  if(!current||!matches(current)||!organizationRenameAllowed.value||busy.value||!row||!name||name===row.name)return
  busy.value=true;error.value='';notice.value=''
  try{
    if(!await confirm({type:'WARNING',title:'修改基础组织名称',message:`按整数身份修改「${row.name}」为「${name}」，保留既有关联。`,confirmText:'确认修改'}))return
    if(scope.value!==current||!matches(current)||editingOrg.value!==row)return
    if(!await recheckAuthorization(current,'organization_rename_enabled')||editingOrg.value!==row)return
    await renameIntegerCatalogOrganization(current.siteId,identity(row.org_id),{name,expected_name:row.name,expected_kind:'kind' in row?row.kind:'station',expected_parent_id:row.parent_org_id})
    if(scope.value!==current||!matches(current))return
    const refreshed=await getRailBaseData(current)
    if(scope.value!==current||!matches(current))return
    verify(current,refreshed)
    const renamed=('kind' in row?refreshed.homes:refreshed.stations).filter(item=>identity(item.org_id)===identity(row.org_id))
    if(renamed.length!==1||renamed[0].name!==name||identity(renamed[0].parent_org_id)!==identity(row.parent_org_id)
      ||('kind' in row&&(!('kind' in renamed[0])||renamed[0].kind!==row.kind)))throw Error('基础组织修改结果未核实，请刷新后确认。')
    data.value=refreshed;editingOrg.value=undefined;organizationName.value='';notice.value='基础组织已修改并重新读取'
  }catch(cause){if(scope.value===current&&matches(current))error.value=String(cause)}
  finally{if(scope.value===current)busy.value=false}
}
async function retireOrganization(row:RailBaseData['stations'][number]|RailBaseData['homes'][number]){
  const current=scope.value
  if(!current||!matches(current)||!organizationRetireAllowed.value||busy.value)return
  busy.value=true;error.value='';notice.value=''
  try{
    if(!await confirm({type:'WARNING',title:'安全退役基础组织',message:`仅在「${row.name}」无活动引用且站点没有采集证据时允许退役；线路/车辆/区间或设备引用会阻止退役。`,confirmText:'确认退役'}))return
    if(scope.value!==current||!matches(current))return
    if(!await recheckAuthorization(current,'organization_retire_unused_enabled'))return
    await retireUnusedIntegerCatalogOrganization(current.siteId,identity(row.org_id),{expected_name:row.name,expected_kind:'kind' in row?row.kind:'station',expected_parent_id:row.parent_org_id})
    if(scope.value!==current||!matches(current))return
    const refreshed=await getRailBaseData(current)
    if(scope.value!==current||!matches(current))return
    verify(current,refreshed)
    if([...refreshed.stations,...refreshed.homes].some(item=>identity(item.org_id)===identity(row.org_id)))throw Error('基础组织退役结果未核实，请刷新后确认。')
    data.value=refreshed;notice.value='基础组织已安全退役并重新读取'
  }catch(cause){if(scope.value===current&&matches(current))error.value=String(cause)}
  finally{if(scope.value===current)busy.value=false}
}
async function addSegment(){
  const current=scope.value,selected=selectedStations.value,direction=segmentDirection.value
  if(!current||!matches(current)||!segmentAllowed.value||busy.value||!selected||!['UP','DOWN'].includes(direction))return
  busy.value=true;error.value='';notice.value=''
  try{
    const {segment}=await registerRailSegment(current,selected.from.id,selected.to.id,direction)
    if(scope.value!==current||!matches(current))return
    const refreshed=await getRailBaseData(current)
    if(scope.value!==current||!matches(current))return
    verify(current,refreshed)
    if(!refreshed.segments.some(row=>identity(row.segment_id)===segment.segment_id
      &&identity(row.from_org_id)===selected.from.id&&identity(row.to_org_id)===selected.to.id&&row.direction===direction)){
      throw Error('区间登记未核实，请刷新后确认')
    }
    data.value=refreshed;segmentFrom.value='';segmentTo.value='';notice.value=`区间 ${segment.segment_id} 已登记并重新读取`
  }catch(cause){if(scope.value===current&&matches(current))error.value=String(cause)}
  finally{if(scope.value===current)busy.value=false}
}
async function addVehicleAssignment(){
  const current=scope.value,vehicleId=assignmentVehicle.value,addressId=assignmentAddress.value,effectiveFrom=assignmentFrom.value
  const target=data.value?.mr_addresses.find(row=>identity(row.address_id)===addressId)
  if(!current||!matches(current)||!assignmentAllowed.value||busy.value||!vehicleId||!target||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(effectiveFrom))return
  const deviceId=identity(target.device_id),role=target.role,expectedAddress=target.address
  busy.value=true;error.value='';notice.value=''
  try{
    if(!await confirm({type:'WARNING',title:'确认车辆 MR 地址关联',message:`将车辆 ${data.value?.vehicles.find(row=>identity(row.vehicle_id)===vehicleId)?.fleet_code??vehicleId} 与 MR ${target.device_name} ${expectedAddress} (${role}) 从 ${effectiveFrom} 起建立有效关联。`,confirmText:'确认关联'}))return
    if(scope.value!==current||!matches(current)||!await recheckAuthorization(current,'rail_vehicle_assignment_write_enabled'))return
    const refreshed=await addVehicleMrAssignment(current,{vehicle_id:vehicleId,device_id:deviceId,address_id:addressId,role,expected_address:expectedAddress,effective_from:effectiveFrom})
    if(scope.value!==current||!matches(current))return
    verify(current,refreshed)
    if(!refreshed.vehicle_assignments.some(row=>identity(row.assignment_id)===identity(refreshed.assignment_id)
      &&identity(row.vehicle_id)===vehicleId&&identity(row.device_id)===deviceId&&identity(row.address_id)===addressId
      &&row.role===role&&row.address===expectedAddress&&row.effective_from===effectiveFrom))throw Error('车辆 MR 地址关联写入结果未核实，请刷新确认。')
    data.value=refreshed;notice.value='车辆 MR 地址关联已保存并重新读取';assignmentVehicle.value='';assignmentAddress.value='';assignmentFrom.value=''
  }catch(cause){if(scope.value===current&&matches(current))error.value=String(cause)}
  finally{if(scope.value===current)busy.value=false}
}
function beginEndVehicleAssignment(row:RailBaseData['vehicle_assignments'][number]){if(!assignmentAllowed.value||busy.value)return;endingAssignment.value=row;assignmentUntil.value=row.effective_until??''}
async function endVehicleAssignment(){
  const current=scope.value,row=endingAssignment.value,effectiveUntil=assignmentUntil.value
  if(!current||!matches(current)||!assignmentAllowed.value||busy.value||!row||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(effectiveUntil))return
  busy.value=true;error.value='';notice.value=''
  try{
    if(!await confirm({type:'WARNING',title:'确认修订车辆 MR 地址关联',message:`将车辆 ${row.fleet_code} 与 MR ${row.device_name} 的关联失效时间设为 ${effectiveUntil}，保留既有历史记录。`,confirmText:'确认保存'}))return
    if(scope.value!==current||!matches(current)||endingAssignment.value!==row||!await recheckAuthorization(current,'rail_vehicle_assignment_write_enabled'))return
    const refreshed=await closeVehicleMrAssignment(current,identity(row.assignment_id),row.effective_until,effectiveUntil)
    if(scope.value!==current||!matches(current))return
    verify(current,refreshed)
    const closed=refreshed.vehicle_assignments.find(item=>identity(item.assignment_id)===identity(row.assignment_id))
    if(closed?.effective_until!==effectiveUntil)throw Error('车辆 MR 地址关联失效时间未核实，请刷新确认。')
    data.value=refreshed;endingAssignment.value=undefined;assignmentUntil.value='';notice.value='车辆 MR 地址关联失效时间已保存并重新读取'
  }catch(cause){if(scope.value===current&&matches(current))error.value=String(cause)}
  finally{if(scope.value===current)busy.value=false}
}
function beginSegmentEdit(row:RailBaseData['segments'][number]){
  if(!segmentAllowed.value||busy.value||!scope.value||!matches(scope.value))return
  editingSegment.value={...row};replacementDirection.value=row.direction;notice.value='';error.value=''
}
async function saveSegmentDirection(){
  const current=scope.value,row=editingSegment.value,direction=replacementDirection.value
  if(!current||!matches(current)||!segmentAllowed.value||busy.value||!row||!['UP','DOWN'].includes(direction)||direction===row.direction)return
  busy.value=true;error.value='';notice.value=''
  try{
    const message='按区间整数身份 '+identity(row.segment_id)+'，将「'+row.from_station+' → '+row.to_station+'」方向由「'+row.direction+'」改为「'+direction+'」。现有区间关联保持原样。'
    if(!await confirm({type:'WARNING',title:'修改区间方向',message,confirmText:'确认修改'}))return
    if(scope.value!==current||!matches(current)||editingSegment.value!==row)return
    if(!await recheckAuthorization(current,'rail_placement_edit_enabled')||editingSegment.value!==row)return
    await updateRailSegmentDirection(current,identity(row.segment_id),row.direction,direction)
    if(scope.value!==current||!matches(current))return
    const refreshed=await getRailBaseData(current)
    if(scope.value!==current||!matches(current))return
    verify(current,refreshed)
    const updated=refreshed.segments.filter(item=>identity(item.segment_id)===identity(row.segment_id))
    if(updated.length!==1||updated[0].direction!==direction||identity(updated[0].from_org_id)!==identity(row.from_org_id)||identity(updated[0].to_org_id)!==identity(row.to_org_id))throw Error('区间方向修改结果未核实，请刷新后确认。')
    data.value=refreshed;editingSegment.value=undefined;notice.value='区间 '+identity(row.segment_id)+' 方向已修改并重新读取'
  }catch(cause){if(scope.value===current&&matches(current))error.value=String(cause)}
  finally{if(scope.value===current)busy.value=false}
}
async function add(){
  const s=scope.value,code=fleetCode.value.trim()
  const prior=editing.value
  if(!s||!matches(s)||busy.value||!(prior?editAllowed.value:editable.value)||!code||code.length>80||!home.value)return
  const option=homesById.value.get(home.value)
  const homeLabel=option?.label??'未确认'
  if(home.value!=='__unknown__'&&!option)return
  const selected=option?{org_id:identity(option.row.org_id),name:option.row.name,kind:option.row.kind,parent_org_id:identity(option.row.parent_org_id)||null}:null
  const operatingScope={station_ids:[...operatingStations.value],segment_ids:[...operatingSegments.value]}
  busy.value=true;error.value='';notice.value=''
  try{
    if(!await confirm({type:'WARNING',title:'确认车辆基础信息',message:prior?`修改已登记车辆「${prior.fleet_code}」为「${code}」，归属：${homeLabel}。保持原整数身份及历史关联。`:`登记车辆「${code}」，归属：${homeLabel}。不生成车辆运行历史或质量模型。`,confirmText:prior?'确认修改':'确认登记'}))return
    if(scope.value!==s||!matches(s)||editing.value!==prior)return
    if(!await recheckAuthorization(s,prior?'rail_vehicle_edit_enabled':'rail_vehicle_create_enabled')||editing.value!==prior)return
    const value=prior?await editRailVehicle(s,identity(prior.vehicle_id),code,selected,prior.fleet_code,identity(prior.home_org_id)||null,
      operatingScope,{station_ids:prior.operating_scope.station_ids.map(identity),segment_ids:prior.operating_scope.segment_ids.map(identity)})
      :await addRailVehicle(s,code,selected,operatingScope)
    verify(s,value)
    if(prior&&identity(value.vehicle_id)!==identity(prior.vehicle_id))throw Error("车辆身份未核实")
    if(scope.value!==s||!matches(s))return
    const refreshed=await getRailBaseData(s)
    if(scope.value!==s||!matches(s))return
    verify(s,refreshed)
    if(!refreshed.vehicles.some(r=>identity(r.vehicle_id)===identity(value.vehicle_id)&&r.fleet_code===code
      &&identity(r.home_org_id)===(selected?.org_id??'')&&matchesOperatingScope(r.operating_scope,operatingScope)))throw Error('车辆登记回执未核实')
    data.value=refreshed;cancelEdit();notice.value='车辆基础信息已保存并独立读回'
  }catch(cause){if(scope.value===s)error.value=String(cause)}
  finally{if(scope.value===s)busy.value=false}
}
async function exportCategory(category:'stations'|'segments'|'vehicles'){
  const current=scope.value
  if(!current||!data.value||!matches(current)||busy.value||exportBusy.value)return
  const labels={stations:'登记车站（非站序）',segments:'方向区间',vehicles:'车辆基础信息'}
  exportBusy.value=true;exportStatus.value=''
  try{
    const result=await downloadBackendResource({apiPath:'/api/v2/integer/catalog/rail-base-data/export',
      query:{site_id:current.siteId,requested_launch_id:current.launchId,category},
      suggestedName:`NetConsole-V2-${labels[category]}.csv`,filters:[{name:'CSV 文件',extensions:['csv']}]})
    if(scope.value!==current||!matches(current))return
    if(result.status==='saved')exportStatus.value=`已保存当前局点${labels[category]}。`
    else if(result.status==='failed')exportStatus.value='导出失败，未确认保存。'
  }catch{if(scope.value===current)exportStatus.value='导出未确认。'}
  finally{if(scope.value===current)exportBusy.value=false}
}
onMounted(()=>{unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state==='ready')void load();else clear()});void load()})
onBeforeUnmount(()=>{unsubscribe?.();clear()})
</script>
<template>
  <section class="rail-native-base">
    <header><h2>轨道交通 · 基础资料</h2><el-button :disabled="busy" @click="load">刷新</el-button></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="notice" :title="notice" type="success" :closable="false"/>
    <p v-if="exportStatus" role="status">{{exportStatus}}</p>
    <template v-if="data">
      <el-tabs>
        <el-tab-pane label="车辆基础信息">
          <el-button :disabled="busy||exportBusy||!data.vehicles.length" data-testid="rail-export-vehicles" @click="exportCategory('vehicles')">导出已登记车辆</el-button>
          <p>仅显示已登记车辆编号和确认的归属；未确认归属留空。不推测车辆通信质量、MR映射或运行历史。</p>
          <div v-if="editable||editing" class="vehicle-editor">
            <label>车辆编号 <el-input v-model="fleetCode" :maxlength="80" :disabled="busy"/></label>
            <label>归属 <el-select v-model="home" data-testid="vehicle-home" filterable :disabled="busy" placeholder="请选择"><el-option label="未确认" value="__unknown__"/><el-option v-for="o in homeOptions" :key="o.id" :label="o.label" :value="o.id"/></el-select></label>
            <label>运营站点 <el-select v-model="operatingStations" data-testid="vehicle-operating-stations" multiple filterable clearable collapse-tags :disabled="busy" placeholder="选择站点"><el-option v-for="o in stationOptions" :key="o.id" :label="o.label" :value="o.id"/></el-select></label>
            <label>运营区间 <el-select v-model="operatingSegments" data-testid="vehicle-operating-segments" multiple filterable clearable collapse-tags :disabled="busy" placeholder="选择区间"><el-option v-for="o in segmentOptions" :key="o.id" :label="o.label" :value="o.id"/></el-select></label>
            <el-button data-testid="vehicle-register" :disabled="busy||!(editing?editAllowed:editable)||!fleetCode.trim()||!home" type="primary" @click="add">{{editing?'保存修改':'登记车辆'}}</el-button><el-button v-if="editing" :disabled="busy" @click="cancelEdit">取消</el-button>
          </div>
          <NcDataTable table-id="rail-base-native-homes" route-key="/rail-transit/base-data" :data="data.homes" :columns="homeColumns"><template #cell-actions="{row}"><el-button v-if="organizationRenameAllowed" :disabled="busy" link @click="beginOrganizationEdit(row)">修改名称</el-button><el-button v-if="organizationRetireAllowed" :disabled="busy" link type="danger" @click="retireOrganization(row)">安全退役</el-button></template></NcDataTable>
          <NcDataTable table-id="rail-base-native-vehicles" route-key="/rail-transit/base-data" :data="data.vehicles" :columns="vehicleColumns"><template #cell-actions="{row}"><el-button v-if="editAllowed" :disabled="busy" @click="beginEdit(row)">编辑</el-button></template></NcDataTable>
        </el-tab-pane>
        <el-tab-pane label="车站及区间">
          <el-button :disabled="busy||exportBusy||!data.stations.length" data-testid="rail-export-stations" @click="exportCategory('stations')">导出已登记车站</el-button><el-button :disabled="busy||exportBusy||!data.segments.length" data-testid="rail-export-segments" @click="exportCategory('segments')">导出方向区间</el-button>
          <p>只显示已登记真实站点及方向区间，列表顺序不表示线路站序；未确认里程/站序不推算。</p>
          <div v-if="segmentAllowed" class="vehicle-editor">
            <label>起点站 <el-select v-model="segmentFrom" data-testid="segment-from" filterable :disabled="busy" style="width: 220px">
              <el-option v-for="option in stationOptions" :key="option.id" :label="option.label" :value="option.id" :disabled="option.id===segmentTo"/>
            </el-select></label>
            <label>终点站 <el-select v-model="segmentTo" data-testid="segment-to" filterable :disabled="busy" style="width: 220px">
              <el-option v-for="option in stationOptions" :key="option.id" :label="option.label" :value="option.id" :disabled="option.id===segmentFrom"/>
            </el-select></label>
            <el-select v-model="segmentDirection" :disabled="busy"><el-option label="上行" value="UP"/><el-option label="下行" value="DOWN"/></el-select>
            <el-button type="primary" :disabled="busy||!selectedStations" @click="addSegment">登记区间</el-button>
          </div>
          <el-dialog v-model="organizationDialogOpen" title="修改基础组织名称" width="min(420px, 92vw)" :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy"><el-input v-model="organizationName" maxlength="120" :disabled="busy"/><template #footer><el-button :disabled="busy" @click="editingOrg=undefined">取消</el-button><el-button type="primary" :disabled="busy||!organizationRenameAllowed||!organizationName.trim()" @click="saveOrganization">保存名称</el-button></template></el-dialog>
          <el-dialog v-model="segmentDialogOpen" title="修改区间方向" width="min(420px, 92vw)" :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy"><el-select v-model="replacementDirection" :disabled="busy"><el-option label="上行" value="UP"/><el-option label="下行" value="DOWN"/></el-select><template #footer><el-button :disabled="busy" @click="editingSegment=undefined">取消</el-button><el-button type="primary" :disabled="busy||!segmentAllowed||!editingSegment||replacementDirection===editingSegment.direction" @click="saveSegmentDirection">保存方向</el-button></template></el-dialog>
          <NcDataTable table-id="rail-base-native-stations" route-key="/rail-transit/base-data" :data="data.stations" :columns="stationColumns"><template #cell-actions="{row}"><el-button v-if="organizationRenameAllowed" :disabled="busy" link @click="beginOrganizationEdit(row)">修改名称</el-button><el-button v-if="organizationRetireAllowed" :disabled="busy" link type="danger" @click="retireOrganization(row)">安全退役</el-button></template></NcDataTable>
          <NcDataTable table-id="rail-base-native-segments" route-key="/rail-transit/base-data" :data="data.segments" :columns="segmentColumns"><template #cell-actions="{row}"><el-button v-if="segmentAllowed" :disabled="busy" link @click="beginSegmentEdit(row)">修改方向</el-button></template></NcDataTable>
          <RouterLink :to="{name:'rail-transit-ap-design'}">维护方向区间与AP工程关联</RouterLink>
        </el-tab-pane>
        <el-tab-pane label="车辆 MR 地址关联">
          <div v-if="assignmentAllowed && data.vehicle_assignment_schema_enabled && data.vehicles.length && data.mr_addresses.length" class="vehicle-editor">
            <el-select v-model="assignmentVehicle" data-testid="assignment-vehicle" :disabled="busy" placeholder="选择车辆"><el-option v-for="row in data.vehicles" :key="row.vehicle_id" :label="row.fleet_code" :value="identity(row.vehicle_id)" /></el-select>
            <el-select v-model="assignmentAddress" data-testid="assignment-address" :disabled="busy" placeholder="选择 MR 地址"><el-option v-for="row in data.mr_addresses" :key="row.address_id" :label="`${row.device_name} / ${row.address} / ${row.role}`" :value="identity(row.address_id)" /></el-select>
            <label>生效时间 (UTC)<el-input v-model="assignmentFrom" data-testid="assignment-from" placeholder="2026-12-21T00:00:00.000Z" :disabled="busy" /></label>
            <el-button type="primary" data-testid="assignment-save" :disabled="busy||!assignmentVehicle||!assignmentAddress||!assignmentFrom" @click="addVehicleAssignment">登记关联</el-button>
          </div>
          <NcDataTable table-id="rail-base-native-vehicle-assignments" route-key="/rail-transit/base-data" :data="data.vehicle_assignments" :columns="vehicleAssignmentColumns"><template #cell-actions="{row}"><el-button v-if="assignmentAllowed" :disabled="busy" @click="beginEndVehicleAssignment(row)">修订失效时间</el-button></template></NcDataTable>
          <el-dialog :model-value="Boolean(endingAssignment)" title="设定关联失效时间" width="min(420px, 92vw)" :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy" @close="endingAssignment=undefined"><label>失效时间 (UTC)<el-input v-model="assignmentUntil" data-testid="assignment-until" placeholder="2026-12-22T00:00:00.000Z" :disabled="busy" /></label><template #footer><el-button :disabled="busy" @click="endingAssignment=undefined">取消</el-button><el-button type="primary" data-testid="assignment-end-save" :disabled="busy||!assignmentUntil" @click="endVehicleAssignment">保存失效时间</el-button></template></el-dialog>
        </el-tab-pane>
      </el-tabs>
    </template>
  </section>
</template>
<style scoped>
.rail-native-base{display:flex;flex-direction:column;gap:12px;min-height:0;overflow:auto}.rail-native-base header,.vehicle-editor{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.vehicle-editor label{display:flex;gap:8px;align-items:center}
</style>
