<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
import { getRuntimeConfig, onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { useConfirm } from '../../components/feedback/useConfirm'
import { getRailPlacement, addRailPlacement, removeRailPlacement, replaceRailPlacement, registerRailSegment, type RailPlacement, type RailPlacementScope } from '../../api/v2RailPlacement'
import RailPlacementImportDialog from "./RailPlacementImportDialog.vue"

const {confirm}=useConfirm()
const data=shallowRef<RailPlacement>()
const scope=shallowRef<RailPlacementScope>()
const importOpen=ref(false)
const editable=ref(false),busy=ref(false),error=ref(''),notice=ref('')
const station=ref(''),direction=ref(''),segment=ref(''),ap=ref('')
const showRegister=ref(false),startStation=ref(''),endStation=ref(''),newDirection=ref('')
const editingPlacement=shallowRef<{device_id:string;segment_id:string}>()
const replacementAp=ref(''),replacementSegment=ref('')
let request:AbortController|undefined
let unsubscribe:(()=>void)|undefined
function clear() {
  importOpen.value=false
  request?.abort();request=undefined;data.value=undefined;scope.value=undefined;editable.value=false;busy.value=false
  station.value='';direction.value='';segment.value='';ap.value='';notice.value=''
  showRegister.value=false;startStation.value='';endStation.value='';newDirection.value=''
  editingPlacement.value=undefined;replacementAp.value='';replacementSegment.value=''
}
function matches(current:RailPlacementScope) {
  const active=getRuntimeConfig().integerPersistentReadOnly
  return active?.siteId===current.siteId&&active.launchId===current.launchId
}
async function load() {
  clear();error.value=''
  const active=getRuntimeConfig().integerPersistentReadOnly
  if(!active) {error.value='工程局点未就绪';return}
  const current={siteId:active.siteId,launchId:active.launchId}
  const controller=request=new AbortController()
  try {
    const ready=await getIntegerRuntimeReady(controller.signal)
    if(String(ready.site_id)!==current.siteId||ready.launch_id!==current.launchId||ready.status!=='ready') throw new Error('工程局点已变化')
    const result=await getRailPlacement(current,controller.signal)
    if(controller.signal.aborted||!matches(current)) return
    scope.value=current;data.value=result;editable.value=ready.rail_placement_edit_enabled===true
  } catch(cause) {if(!controller.signal.aborted) error.value=String(cause)}
}
const stationNames=computed(()=>{
  const counts=new Map<string,number>()
  for(const s of data.value?.stations||[])counts.set(s.name,(counts.get(s.name)||0)+1)
  return new Map(data.value?.stations.map(s=>[s.org_id,(counts.get(s.name)||0)>1?`${s.name} (#${s.org_id})`:s.name]))
})
function apLabel(a:RailPlacement['aps'][number]) {return [a.name,a.organization,a.controller].filter(Boolean).join(' · ')}
const apNames=computed(()=>new Map(data.value?.aps.map(a=>[a.device_id,apLabel(a)])))
const ambiguousAps=computed(()=>{
  const labels=new Map<string,number>()
  for(const a of data.value?.aps||[]) labels.set(apLabel(a),(labels.get(apLabel(a))||0)+1)
  return new Set([...labels].filter(([,count])=>count>1).map(([label])=>label))
})
const segments=computed(()=>data.value?.segments.filter(s=>!station.value||s.from_org_id===station.value||s.to_org_id===station.value)||[])
function directionLabel(d:string){return d.toUpperCase()==='UP'?'上行':d.toUpperCase()==='DOWN'?'下行':d}
const directions=computed(()=>[...new Set(segments.value.map(s=>s.direction))])
const filtered=computed(()=>segments.value.filter(s=>!direction.value||s.direction===direction.value))
const segmentNames=computed(()=>{
  const labels=(data.value?.segments||[]).map(s=>({id:s.segment_id,label:`${stationNames.value.get(s.from_org_id)} → ${stationNames.value.get(s.to_org_id)} · ${directionLabel(s.direction)}`}))
  const counts=new Map<string,number>()
  for(const s of labels)counts.set(s.label,(counts.get(s.label)||0)+1)
  return new Map(labels.map(s=>[s.id,(counts.get(s.label)||0)>1?`${s.label} (#${s.id})`:s.label]))
})
type Row={name:string;interval:string;direction:string;key:string}
const rows=computed<Row[]>(()=> {
  const bySegment=new Map(filtered.value.map(s=>[s.segment_id,s]))
  return (data.value?.placements||[]).flatMap(p=> {
    const s=bySegment.get(p.segment_id)
    return s?[{name:apNames.value.get(p.device_id)||'',interval:segmentNames.value.get(p.segment_id)||'',direction:directionLabel(s.direction),key:`${p.device_id}:${p.segment_id}`}]:[]
  })
})
const already=computed(()=>data.value?.placements.some(p=>p.device_id===ap.value&&p.segment_id===segment.value))
async function save() {
  const current=scope.value
  if(!current||!matches(current)||!editable.value||busy.value||already.value||!ap.value||ambiguousAps.value.has(apNames.value.get(ap.value)||'')||!filtered.value.some(s=>s.segment_id===segment.value)) return
  busy.value=true;error.value='';notice.value=''
  try {
    const value=await addRailPlacement(current,ap.value,segment.value)
    if(scope.value!==current||!matches(current)) return
    data.value=value;notice.value='已保存并重新读取工程关联'
  } catch(cause) {if(scope.value===current) error.value=String(cause)}
  finally {if(scope.value===current)busy.value=false}
}
function beginEditPlacement(row:Row) {
  const [deviceId,segmentId]=row.key.split(':')
  if(!editable.value||busy.value||!data.value||!data.value.aps.some(a=>a.device_id===deviceId)||!data.value.segments.some(s=>s.segment_id===segmentId)) return
  editingPlacement.value={device_id:deviceId!,segment_id:segmentId!}
  replacementAp.value=deviceId!
  replacementSegment.value=segmentId!
}
function cancelEditPlacement() {editingPlacement.value=undefined;replacementAp.value='';replacementSegment.value=''}
function isAmbiguousReplacement(candidate:RailPlacement['aps'][number]) {
  return candidate.device_id!==editingPlacement.value?.device_id&&ambiguousAps.value.has(apLabel(candidate))
}
const validReplacement=computed(()=>!!editingPlacement.value
  &&data.value?.aps.some(a=>a.device_id===replacementAp.value&&!isAmbiguousReplacement(a))
  &&data.value.segments.some(s=>s.segment_id===replacementSegment.value))
async function saveEditPlacement() {
  const current=scope.value,prior=editingPlacement.value,deviceId=replacementAp.value,segmentId=replacementSegment.value
  if(!current||!prior||!matches(current)||!editable.value||busy.value||!validReplacement.value) return
  busy.value=true;error.value='';notice.value=''
  try {
    const value=await replaceRailPlacement(current,prior.device_id,prior.segment_id,deviceId,segmentId)
    if(scope.value!==current||!matches(current)) return
    data.value=value;cancelEditPlacement();notice.value='布点关联已更新并重新读取'
  } catch(cause) {if(scope.value===current) error.value=String(cause)}
  finally {if(scope.value===current)busy.value=false}
}
async function removePlacement(row:Row) {
  const current=scope.value,[deviceId,segmentId]=row.key.split(':')
  if(!current||!matches(current)||!editable.value||busy.value||!data.value?.placements.some(p=>p.device_id===deviceId&&p.segment_id===segmentId)) return
  busy.value=true;error.value='';notice.value=''
  try {
    if(!await confirm({type:'WARNING',title:'移除 AP 布点关联',message:`仅移除「${row.name}」与「${row.interval}」的工程关联；不会删除 AP 或区间。`,confirmText:'确认移除'})) return
    if(scope.value!==current||!matches(current)||!editable.value||!data.value?.placements.some(p=>p.device_id===deviceId&&p.segment_id===segmentId)) return
    const value=await removeRailPlacement(current,deviceId!,segmentId!)
    if(scope.value!==current||!matches(current)) return
    data.value=value;if(editingPlacement.value?.device_id===deviceId&&editingPlacement.value.segment_id===segmentId)cancelEditPlacement()
    notice.value='布点关联已移除，AP 与区间资源已保留'
  } catch(cause) {if(scope.value===current) error.value=String(cause)}
  finally {if(scope.value===current)busy.value=false}
}
async function createSegment() {
  const current=scope.value
  if(!current||!matches(current)||!editable.value||busy.value||!startStation.value||!endStation.value||startStation.value===endStation.value||!['UP','DOWN'].includes(newDirection.value)) return
  busy.value=true;notice.value='';error.value=''
  try {
    const result=await registerRailSegment(current,startStation.value,endStation.value,newDirection.value)
    if(scope.value!==current||!matches(current)) return
    data.value=result.value;station.value=startStation.value;direction.value=result.segment.direction;segment.value=result.segment.segment_id
    showRegister.value=false;startStation.value='';endStation.value='';newDirection.value='';notice.value='已登记并核实区间，可继续关联 AP'
  } catch(cause) {if(scope.value===current) error.value=String(cause)}
  finally {if(scope.value===current)busy.value=false}
}
onMounted(()=>{unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state==='ready')void load();else clear()});void load()})
onBeforeUnmount(()=>{unsubscribe?.();clear()})
</script>
<template>
  <section class="native-rail-placement" aria-label="AP 布点设计">
    <header class="design-header"><h2>AP 布点设计 · 区间工程关联</h2><el-button :disabled="busy" @click="load">刷新</el-button></header>
    <p>仅使用当前局点已登记的站、区间、方向及 AP。CAD 坐标、里程、工程版本与自动布点尚未接管，不推算缺失资料。</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <el-alert v-if="notice" :title="notice" type="success" :closable="false"/>
    <RailPlacementImportDialog v-if="importOpen&&scope" v-model="importOpen" :scope="scope" @created="()=>{importOpen=false;load()}"/>
    <template v-if="data">
      <el-button v-if="editable" data-testid="rail-import-open" :disabled="busy" @click="importOpen=true">批量导入工程关联</el-button>
      <div class="placement-controls">
        <label>车站 <select v-model="station" :disabled="busy" @change="direction='';segment=''"><option value="">所有车站</option><option v-for="s in data.stations" :key="s.org_id" :value="s.org_id">{{stationNames.get(s.org_id)}}</option></select></label>
        <label>方向 <select v-model="direction" :disabled="busy" @change="segment=''"><option value="">所有方向</option><option v-for="d in directions" :key="d" :value="d">{{directionLabel(d)}}</option></select></label>
        <label>区间 <select v-model="segment" :disabled="busy"><option value="">请选择已登记区间</option><option v-for="s in filtered" :key="s.segment_id" :value="s.segment_id">{{segmentNames.get(s.segment_id)}}</option></select></label>
        <label>AP <select v-model="ap" :disabled="busy"><option value="">请选择已登记 AP</option><option v-for="a in data.aps" :key="a.device_id" :value="a.device_id" :disabled="ambiguousAps.has(apLabel(a))">{{apLabel(a)}}{{ambiguousAps.has(apLabel(a)) ? "（身份待核对）" : ""}}</option></select></label>
        <el-button v-if="editable" type="primary" :disabled="busy||!segment||!ap||already" @click="save">确认新增区间布点关联</el-button>
      </div>
      <div v-if="editable" class="placement-controls">
        <el-button :disabled="busy" @click="showRegister=!showRegister">{{showRegister?'取消登记':'登记真实区间'}}</el-button>
        <template v-if="showRegister">
          <label>起点站 <select v-model="startStation" :disabled="busy"><option value="">请选择</option><option v-for="s in data.stations" :key="s.org_id" :value="s.org_id">{{stationNames.get(s.org_id)}}</option></select></label>
          <label>终点站 <select v-model="endStation" :disabled="busy"><option value="">请选择</option><option v-for="s in data.stations" :key="s.org_id" :value="s.org_id" :disabled="s.org_id===startStation">{{stationNames.get(s.org_id)}}</option></select></label>
          <label>实际方向 <select v-model="newDirection" :disabled="busy"><option value="">请选择</option><option value="UP">上行</option><option value="DOWN">下行</option></select></label>
          <el-button type="primary" :disabled="busy||!startStation||!endStation||startStation===endStation||!newDirection" @click="createSegment">确认登记区间</el-button>
        </template>
      </div>
      <p v-if="!editable">当前局点仅允许读取工程关联。</p>
      <p v-if="already">所选 AP 与区间已关联。</p>
      <div v-if="editingPlacement" class="placement-controls" data-testid="placement-editor">
        <strong>修改既有布点关联</strong>
        <label>改为 AP <select v-model="replacementAp" :disabled="busy"><option v-for="a in data.aps" :key="a.device_id" :value="a.device_id" :disabled="isAmbiguousReplacement(a)">{{apLabel(a)}}{{isAmbiguousReplacement(a) ? '（身份待核对）' : ''}}</option></select></label>
        <label>改为区间 <select v-model="replacementSegment" :disabled="busy"><option v-for="s in data.segments" :key="s.segment_id" :value="s.segment_id">{{segmentNames.get(s.segment_id)}}</option></select></label>
        <el-button type="primary" :disabled="busy||!validReplacement" @click="saveEditPlacement">保存关联修改</el-button>
        <el-button :disabled="busy" @click="cancelEditPlacement">取消</el-button>
      </div>
      <section class="association-list" aria-label="已保存区间布点">
        <h3>已保存区间布点</h3>
        <p v-if="!rows.length">当前筛选范围内没有已保存布点关联。</p>
        <div v-for="row in rows" :key="row.key" class="association-row">
          <span>{{row.name}} · {{row.interval}} · {{row.direction}}</span>
          <div v-if="editable" class="heading-actions">
            <el-button :disabled="busy" @click="beginEditPlacement(row)">修改关联</el-button>
            <el-button type="danger" plain :disabled="busy" @click="removePlacement(row)">移除关联</el-button>
          </div>
        </div>
      </section>
    </template>
  </section>
</template>
<style scoped>
.native-rail-placement{display:flex;flex-direction:column;gap:8px;min-height:0;height:100%;overflow:auto}
.design-header,.placement-controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.placement-controls label{display:flex;gap:6px;align-items:center}
.placement-controls select{max-width:320px;color:var(--nc-text-primary);background:var(--nc-surface)}
.association-list{display:flex;flex-direction:column;gap:8px;min-width:0}
.association-list h3{margin:0;font-size:14px}
.association-row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 10px;border-bottom:1px solid var(--nc-divider)}
</style>
