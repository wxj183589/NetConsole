<script setup lang="ts">
import { ref,shallowRef,onMounted,onBeforeUnmount,computed } from 'vue'
import { getRuntimeConfig,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { getRailBaseData,addRailVehicle,type RailBaseData } from '../../api/v2RailBaseData'
import type { RailPlacementScope } from '../../api/v2RailPlacement'
import { identity } from '../devices/deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
const {confirm}=useConfirm()
const scope=shallowRef<RailPlacementScope>(),data=shallowRef<RailBaseData>()
const error=ref(''),notice=ref(''),busy=ref(false),editable=ref(false),fleetCode=ref(''),home=ref('')
let request:AbortController|undefined
let unsubscribe:(()=>void)|undefined
function clear(){request?.abort();scope.value=undefined;data.value=undefined;editable.value=false;busy.value=false;notice.value='';fleetCode.value='';home.value=''}
function matches(s:RailPlacementScope){const r=getRuntimeConfig().integerPersistentReadOnly;return r?.siteId===s.siteId&&r.launchId===s.launchId}
function verify(s:RailPlacementScope,d:RailBaseData){
  if(identity(d.site_id)!==s.siteId||d.launch_id!==s.launchId||![d.stations,d.segments,d.homes,d.vehicles].every(Array.isArray))throw Error('基础资料范围未核实')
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
    scope.value=current;data.value=value;editable.value=ready.rail_vehicle_create_enabled===true
  }catch(cause){if(!controller.signal.aborted)error.value=String(cause)}
}
const homeOptions=computed(()=>{
  const counts=new Map<string,number>()
  const rows=data.value?.homes??[]
  for(const r of rows)counts.set(r.name,(counts.get(r.name)??0)+1)
  return rows.map(r=>({row:r,valid:counts.get(r.name)===1}))
})
const vehicleColumns:NcTableColumn<RailBaseData['vehicles'][number]>[]=[{key:'fleet_code',label:'列车/车辆编号',valueType:'text'},{key:'home_name',label:'所属车辆段/停车场',valueType:'text',displayValue:r=>r.home_name??'未确认'}]
const stationColumns:NcTableColumn<RailBaseData['stations'][number]>[]=[{key:'name',label:'已登记车站',valueType:'text'}]
const segmentColumns:NcTableColumn<RailBaseData['segments'][number]>[]=[{key:'from_station',label:'起点站',valueType:'text'},{key:'to_station',label:'终点站',valueType:'text'},{key:'direction',label:'登记方向',valueType:'text'}]
async function add(){
  const s=scope.value,code=fleetCode.value.trim()
  if(!s||!matches(s)||busy.value||!editable.value||!code||code.length>80||!home.value)return
  const option=homeOptions.value.find(o=>identity(o.row.org_id)===home.value&&o.valid)
  if(home.value!=='__unknown__'&&!option)return
  const selected=option?{org_id:identity(option.row.org_id),name:option.row.name,kind:option.row.kind,parent_org_id:identity(option.row.parent_org_id)||null}:null
  busy.value=true;error.value='';notice.value=''
  try{
    if(!await confirm({type:'WARNING',title:'确认车辆基础信息',message:`登记车辆「${code}」，归属：${option?.row.name??'未确认'}。不生成车辆运行历史或质量模型。`,confirmText:'确认登记'}))return
    if(scope.value!==s||!matches(s))return
    const value=await addRailVehicle(s,code,selected);verify(s,value)
    if(scope.value!==s||!matches(s))return
    if(!value.vehicles.some(r=>identity(r.vehicle_id)===identity(value.vehicle_id)&&r.fleet_code===code&&identity(r.home_org_id)===(selected?.org_id??'')))throw Error('车辆登记回执未核实')
    data.value=value;fleetCode.value='';home.value='';notice.value='车辆基础信息已保存并独立读回'
  }catch(cause){if(scope.value===s)error.value=String(cause)}
  finally{if(scope.value===s)busy.value=false}
}
onMounted(()=>{unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state==='ready')void load();else clear()});void load()})
onBeforeUnmount(()=>{unsubscribe?.();clear()})
</script>
<template>
  <section class="rail-native-base">
    <header><h2>轨道交通 · 基础资料</h2><el-button :disabled="busy" @click="load">刷新</el-button></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="notice" :title="notice" type="success" :closable="false"/>
    <template v-if="data">
      <el-tabs>
        <el-tab-pane label="车辆基础信息">
          <p>仅显示已登记车辆编号和确认的归属；未确认归属留空。不推测车辆通信质量、MR映射或运行历史。</p>
          <div v-if="editable" class="vehicle-editor">
            <label>车辆编号 <el-input v-model="fleetCode" :maxlength="80" :disabled="busy"/></label>
            <label>归属 <el-select v-model="home" data-testid="vehicle-home" :disabled="busy" placeholder="请选择"><el-option label="未确认" value="__unknown__"/><el-option v-for="o in homeOptions" :key="identity(o.row.org_id)" :label="o.row.name" :disabled="!o.valid" :value="identity(o.row.org_id)"/></el-select></label>
            <el-button data-testid="vehicle-register" :disabled="busy||!fleetCode.trim()||!home" type="primary" @click="add">登记车辆</el-button>
          </div>
          <NcDataTable table-id="rail-base-native-vehicles" route-key="/rail-transit/base-data" :data="data.vehicles" :columns="vehicleColumns"/>
        </el-tab-pane>
        <el-tab-pane label="车站及区间">
          <p>只显示已登记真实站点及方向区间，列表顺序不表示线路站序；未确认里程/站序不推算。</p>
          <NcDataTable table-id="rail-base-native-stations" route-key="/rail-transit/base-data" :data="data.stations" :columns="stationColumns"/>
          <NcDataTable table-id="rail-base-native-segments" route-key="/rail-transit/base-data" :data="data.segments" :columns="segmentColumns"/>
          <RouterLink :to="{name:'rail-transit-ap-design'}">维护方向区间与AP工程关联</RouterLink>
        </el-tab-pane>
      </el-tabs>
    </template>
  </section>
</template>
<style scoped>
.rail-native-base{display:flex;flex-direction:column;gap:12px;min-height:0;overflow:auto}.rail-native-base header,.vehicle-editor{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.vehicle-editor label{display:flex;gap:8px;align-items:center}
</style>
