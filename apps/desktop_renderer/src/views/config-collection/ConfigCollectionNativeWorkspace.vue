<script setup lang="ts">
// Native body of the existing configuration center. Retains its device/snapshot
// two-pane workspace, established table and Monaco diff components.
import { computed, ref, watch, onBeforeUnmount, onMounted } from 'vue'
import { Refresh, Search, View } from '@element-plus/icons-vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import ConfigDiffViewer from '../../components/config-diff/ConfigDiffViewer.vue'
import { configCollectionDiffModel } from './configDiffAdapter'
import { activeSiteContext } from '../../stores/siteContext'
import { getRuntimeConfig } from '../../platform/runtime'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../../platform/v2NativeCollection'
import { listIntegerInventory,getIntegerInventoryDetail,type InventoryDevice,type InventoryDetail } from '../../api/v2DeviceInventory'
import { listNativeConfigHistory,readNativeConfigContent,type ConfigTarget,type ConfigHistoryItem,type NativeConfigContent } from '../../api/v2ConfigSnapshot'

const context=()=> {
  const cfg=getRuntimeConfig()
  const scope=cfg.integerPersistentReadOnly
  if (!scope || cfg.v2RuntimeCollectionOperations?.includes('config-snapshot')!==true || activeSiteContext.value?.siteId!==scope.siteId) return
  return scope
}
const available=ref(false),loading=ref(false),busy=ref(false),error=ref(''),message=ref('')
const search=ref(''),kind=ref('switch')
const devices=ref<InventoryDevice[]>([]),cursor=ref<string|number|null>(null),selected=ref<InventoryDetail>(),address=ref('')
const histories=ref<ConfigHistoryItem[]>([]),content=ref<NativeConfigContent>(),resultKind=ref<'running'|'saved'|'compare'>('running')
let generation=0,disposed=false
let listRequest:AbortController|undefined,detailRequest:AbortController|undefined,historyRequest:AbortController|undefined,contentRequest:AbortController|undefined
const addresses=computed(()=>selected.value?.addresses.items.filter(a=>a.role==='PRIMARY'||a.role==='BACKUP')??[])
function target():ConfigTarget|undefined {
  const scope=context(),device=selected.value?.device
  if (!scope||!device||device.retired||!addresses.value.some(a=>String(a.address_id)===address.value)) return
  return {siteId:scope.siteId,launchId:scope.launchId,deviceId:String(device.device_id),addressId:address.value}
}
const ready=computed(()=>{const v=target();return !!v&&canRequestV2NativeCollection('config-snapshot',v.deviceId,v.addressId)})
const same=(a:ConfigTarget)=> JSON.stringify(target())===JSON.stringify(a)
const tableColumns:NcTableColumn<InventoryDevice>[]=[
  {key:'name',label:'设备名称',valueType:'name',minWidth:170},
  {key:'primary_address',label:'主管理地址',valueType:'ip'},
  {key:'backup_address',label:'备用管理地址',valueType:'ip'},
  {key:'kind',label:'设备类型',valueType:'text',displayValue:row=>row.kind==='ac'?'无线控制器':'交换机'},
]
const historyColumns:NcTableColumn<ConfigHistoryItem>[]=[
  {key:'observed_at_ns',label:'采集时间',valueType:'text',displayValue:row=>new Date(Number(BigInt(row.observed_at_ns)/1000000n)).toLocaleString()},
  {key:'outcome',label:'状态',valueType:'text',displayValue:row=>({OBSERVED:'运行配置 + 保存配置',RAW_ONLY:'仅原始结果已保存',FAILED:'失败',CANCELLED:'取消',DRAIN_UNCONFIRMED:'未确认结束'})[row.outcome]},
  {key:'actions',label:'操作',valueType:'actions',cellKind:'actions',actionLabels:['查看'],minWidth:90},
]
const model=computed(()=> content.value?.comparison ? configCollectionDiffModel({comparisonId:content.value.task_id,
  originalLabel:'保存配置 (saved)',modifiedLabel:'运行配置 (running)',originalText:content.value.saved,modifiedText:content.value.running,
  summary:content.value.comparison.summary,rows:content.value.comparison.rows,rawDiff:''}) : undefined)
function clearEvidence() {
  historyRequest?.abort();contentRequest?.abort();histories.value=[];content.value=undefined;error.value='';message.value=''
}
function clearTarget() {
  detailRequest?.abort();selected.value=undefined;address.value='';clearEvidence()
}
function scopeSame(scope:{siteId:string;launchId:string}) {const s=context();return !disposed&&s?.siteId===scope.siteId&&s?.launchId===scope.launchId}
async function load(append=false) {
  const scope=context();available.value=!!scope
  if (!scope) return
  if (!append) {clearTarget();devices.value=[];cursor.value=null}
  listRequest?.abort();const call=listRequest=new AbortController();loading.value=true
  try {
    const page=await listIntegerInventory(scope.siteId,{search:search.value.trim(),organization:'',kind:kind.value},
      {limit:100,...(append&&cursor.value!==null?{afterId:cursor.value}:{}),signal:call.signal})
    if (!scopeSame(scope)||call.signal.aborted||listRequest!==call) return
    if (String(page.site_id)!==scope.siteId||page.launch_id!==scope.launchId)throw new Error('设备目录范围变化')
    const eligible=page.items.filter(d=>!d.retired&&['switch','ac'].includes(d.kind))
    devices.value=append?[...devices.value,...eligible]:eligible
    cursor.value=page.has_more?page.next_cursor:null
  } catch {if(scopeSame(scope)&&!call.signal.aborted)error.value='设备列表读取失败'}
  finally {if(listRequest===call)loading.value=false}
}
async function chooseDevice(row:InventoryDevice) {
  const scope=context()
  if (!scope||busy.value||row.retired)return
  clearTarget()
  const call=detailRequest=new AbortController()
  try {
    const detail=await getIntegerInventoryDetail(scope.siteId,String(row.device_id),{signal:call.signal})
    if (!scopeSame(scope)||call.signal.aborted||detailRequest!==call)return
    if (String(detail.site_id)!==scope.siteId||detail.launch_id!==scope.launchId||String(detail.device.device_id)!==String(row.device_id)||detail.device.retired)throw new Error()
    selected.value=detail
    const first=addresses.value.find(a=>a.role==='PRIMARY')??addresses.value[0]
    address.value=first?String(first.address_id):''
  }catch{if(scopeSame(scope)&&!call.signal.aborted)error.value='管理地址读取失败'}
}
async function loadHistory() {
  const scope=target()
  clearEvidence()
  if(!scope)return
  const call=historyRequest=new AbortController()
  try{
    const rows=await listNativeConfigHistory(scope,call.signal)
    if(!disposed&&same(scope)&&!call.signal.aborted&&historyRequest===call)histories.value=rows
  }catch{if(!disposed&&same(scope)&&!call.signal.aborted)error.value='配置快照历史读取失败'}
}
async function collect() {
  const scope=target()
  if (!scope||!ready.value||busy.value)return
  const current=++generation;busy.value=true;message.value='';error.value=''
  try{
    const result=await requestV2NativeCollection({operation:'config-snapshot',deviceId:scope.deviceId,addressId:scope.addressId})
    if(disposed||!same(scope)||current!==generation)return
    await loadHistory()
    if(disposed||!same(scope)||current!==generation)return
    message.value=result.status==='observed'?'运行与保存配置已写入快照历史':result.status==='raw_only'?'原始响应已保留，未确认完整配置':'未确认采集完成'
  }catch{if(!disposed&&same(scope)&&current===generation)error.value='配置采集未确认完成'}
  finally{if(current===generation)busy.value=false}
}
async function view(row:ConfigHistoryItem) {
  const scope=target()
  if(!scope||row.outcome!=='OBSERVED')return
  contentRequest?.abort();const call=contentRequest=new AbortController()
  content.value=undefined
  try{
    const value=await readNativeConfigContent(scope,row.task_id,call.signal)
    if(!disposed&&same(scope)&&!call.signal.aborted&&contentRequest===call){content.value=value;resultKind.value='running'}
  }catch{if(!disposed&&same(scope)&&!call.signal.aborted)error.value='快照完整性未确认，正文未显示'}
}
watch(address,()=>{void loadHistory()})
watch(()=>[activeSiteContext.value?.siteId,activeSiteContext.value?.revision],()=>{generation++;busy.value=false;listRequest?.abort();clearTarget();void load()},{flush:'sync'})
onMounted(()=>{void load()})
onBeforeUnmount(()=>{disposed=true;generation++;listRequest?.abort();detailRequest?.abort();historyRequest?.abort();contentRequest?.abort()})
</script>
<template>
<section class="config-collection">
  <div class="page-header"><div><h1>配置采集中心</h1><p>采集并比较 H3C 运行配置和保存配置</p></div>
    <div class="heading-actions"><el-input v-model="search" placeholder="设备名称或管理地址" @keyup.enter="load()"/><el-select v-model="kind" @change="load()"><el-option label="交换机" value="switch"/><el-option label="无线控制器" value="ac"/></el-select><el-button :icon="Search" :disabled="busy" @click="load()">筛选</el-button><el-button :icon="Refresh" :disabled="busy" @click="load()">刷新</el-button><router-link :to="{name:'tasks-backup'}">任务中心</router-link></div>
  </div>
  <el-alert v-if="!available" title="当前局点尚未启用原生配置采集。请从“文件 → 启用配置采集中心”执行受控备份升级后重新打开局点。" type="info" :closable="false"/>
  <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="message" :title="message" type="info" :closable="false"/>
  <div v-if="available" class="main-grid">
    <div class="content-card device-card">
      <div class="card-heading"><div><h2>设备选择</h2><p>选择已登记的 H3C 设备及其管理地址</p></div></div>
      <div class="heading-actions">
        <el-select v-model="address" :disabled="busy || !selected" placeholder="管理地址" data-testid="config-address"><el-option v-for="a in addresses" :key="a.address_id" :value="String(a.address_id)" :label="`${a.role==='PRIMARY'?'主':'备'} ${a.address}`"/></el-select>
        <el-button data-testid="config-collect" type="primary" :loading="busy" :disabled="!ready" @click="collect">采集 running / saved</el-button>
      </div>
      <NcDataTable v-loading="loading" :data="devices" :columns="tableColumns" table-id="config-devices" route-key="/config-collection" row-key="device_id" height="100%" @row-click="chooseDevice"/>
      <el-button v-if="cursor!==null" :disabled="loading||busy" @click="load(true)">加载更多设备</el-button>
    </div>
    <div class="content-card snapshot-card">
      <div class="card-heading"><div><h2>快照历史</h2><p>{{selected?.device.name||'请选择设备'}} · 最近 100 次采集</p></div><el-button :disabled="!selected||busy" @click="loadHistory">刷新历史</el-button></div>
      <NcDataTable :data="histories" :columns="historyColumns" table-id="config-snapshots" route-key="/config-collection" row-key="task_id" height="100%">
        <template #cell-actions="{row}"><el-button link type="primary" :icon="View" :disabled="row.outcome!=='OBSERVED'" @click="view(row)">查看</el-button></template>
      </NcDataTable>
    </div>
  </div>
  <div v-if="content" class="content-card result-card">
    <div class="card-heading"><div><h2>配置结果</h2><p>已核验的原始配置快照</p></div><div class="heading-actions">
      <el-button @click="resultKind='running'">运行配置</el-button><el-button @click="resultKind='saved'">保存配置</el-button><el-button :disabled="!model" @click="resultKind='compare'">对比差异</el-button><el-button @click="content=undefined">清空</el-button>
    </div></div>
    <el-alert v-if="!model" title="配置过大：正文可独立查看，暂不生成差异明细。" type="info" :closable="false"/>
    <ConfigDiffViewer v-if="resultKind==='compare'&&model" :model="model"/>
    <pre v-else class="code-panel">{{resultKind==='saved'?content.saved:content.running}}</pre>
  </div>
</section>
</template>
<style scoped>
.config-collection{display:flex;width:100%;height:100%;min-width:0;min-height:0;flex-direction:column;gap:12px;padding:12px;overflow:auto}
.page-header,.card-heading,.heading-actions{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.page-header h1,.card-heading h2{margin:0}.page-header p,.card-heading p{margin:4px 0;color:var(--el-text-color-secondary)}
.main-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;flex:1;min-height:420px}
.content-card{border:1px solid var(--el-border-color);border-radius:6px;padding:12px;display:flex;flex-direction:column;gap:10px;min-width:0;min-height:0}
.device-card,.snapshot-card{min-height:350px}.result-card{min-height:320px}.code-panel{max-height:520px;overflow:auto;white-space:pre-wrap;margin:0;background:var(--el-fill-color-light);padding:12px}
.heading-actions .el-input,.heading-actions .el-select{width:180px}
@media(max-width:1200px){.main-grid{grid-template-columns:1fr;min-height:0}}
</style>
