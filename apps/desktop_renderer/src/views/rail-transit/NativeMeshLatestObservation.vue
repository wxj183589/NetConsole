<script setup lang="ts">
import { computed,onBeforeUnmount,ref,watch } from 'vue'
import { activeSiteContext,siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig,downloadBackendResource } from '../../platform/runtime'
import { getNativeMeshLatest,getNativeMeshExactResult,getNativeMeshExactRaw,meshExactRawDownloadRequest,type NativeMeshLatestTarget,type ExactMeshResultTarget } from '../../api/v2NativeMrHistory'
import { wmeshReceivedUtc } from './nativeWmeshHistory'
import NcDataTable from '../../components/table/NcDataTable.vue'

const props=defineProps<{operation:'MR_MESH_LINK'|'AC_MESH_LINK';target?:{deviceId:string;addressId:string;address:string;name:string;role:string};refreshKey?:string;exact?:ExactMeshResultTarget;historical?:boolean}>()
const selected=computed<NativeMeshLatestTarget|undefined>(()=>{
  const scope=getRuntimeConfig().integerPersistentReadOnly,site=activeSiteContext.value,t=props.target
  if(props.exact){
    const e=props.exact
    return scope&&site&&siteContextState.value==='ready'&&site.siteId===scope.siteId&&site.revision===scope.launchId&&e.siteId===scope.siteId&&e.launchId===scope.launchId&&e.operation===props.operation?e:undefined
  }
  if(!scope||!site||siteContextState.value!=='ready'||site.siteId!==scope.siteId||site.revision!==scope.launchId||!t||
    (t.role!=='PRIMARY'&&t.role!=='BACKUP'))return
  return {siteId:scope.siteId,launchId:scope.launchId,deviceId:t.deviceId,addressId:t.addressId,address:t.address,role:t.role,operation:props.operation}
})
const current=ref<Awaited<ReturnType<typeof getNativeMeshLatest>>>(),loading=ref(false),error=ref(''),rawText=ref(''),rawLoading=ref(false),saving=ref(false),saveNotice=ref('')
let request:AbortController|undefined,rawRequest:AbortController|undefined,epoch=0
function reset(){
  request?.abort();rawRequest?.abort();++epoch;current.value=undefined;error.value='';rawText.value='';loading.value=false;rawLoading.value=false;saveNotice.value=''
}
async function load(){
  reset();const target=selected.value
  if(!target)return
  const controller=request=new AbortController();loading.value=true
  try{
    const exact=props.exact
    const result=exact?{result:await getNativeMeshExactResult(exact,controller.signal),exact}:await getNativeMeshLatest(target,controller.signal)
    if(request===controller&&!controller.signal.aborted)current.value=result
  }catch(cause){if(request===controller&&!controller.signal.aborted)error.value=String(cause)}
  finally{if(request===controller)loading.value=false}
}
async function readRaw(){
  if(!current.value||rawLoading.value)return
  const selectedResult=current.value;rawRequest?.abort()
  const controller=rawRequest=new AbortController();rawLoading.value=true;error.value=''
  try{
    const bytes=await getNativeMeshExactRaw(selectedResult.exact,selectedResult.result.command.raw_sha256,controller.signal)
    if(rawRequest===controller&&!controller.signal.aborted){
      rawText.value=new TextDecoder().decode(bytes.slice(0,64*1024))+(bytes.length>64*1024?'\n【仅显示前64 KiB，完整原始响应已核证】':'')
    }
  }catch(cause){if(rawRequest===controller&&!controller.signal.aborted)error.value=(rawText.value?'重新读取失败，保留上次核证的原始响应。':'')+String(cause)}
  finally{if(rawRequest===controller)rawLoading.value=false}
}
async function saveRaw(){
  if(!current.value||saving.value)return
  const selectedResult=current.value,generation=epoch;saving.value=true;saveNotice.value=''
  try{
    const saved=await downloadBackendResource(meshExactRawDownloadRequest(selectedResult.exact))
    if(generation===epoch)saveNotice.value=saved.status==='saved'?'完整原始响应已保存。':saved.status==='cancelled'?'已取消保存。':'未确认保存成功。'
  }catch{if(generation===epoch)saveNotice.value='保存失败，请重试。'}
  finally{saving.value=false}
}
const columns=computed(()=>props.operation==='AC_MESH_LINK'?[
  {key:'local_ap_name',label:'本端 AP',minWidth:150},{key:'peer_name',label:'MR / 对端',minWidth:150},{key:'peer_mac',label:'对端 MAC',minWidth:135},
  {key:'local_mac',label:'本端 MAC',minWidth:135},{key:'reported_link_state',label:'报告状态',minWidth:110},{key:'rssi',label:'RSSI',width:80},
  {key:'rx_packets',label:'RX',width:90},{key:'tx_packets',label:'TX',width:90},{key:'device_clock',label:'设备原始时间',minWidth:140},
]:[
  {key:'peer_name',label:'对端名称',minWidth:150},{key:'peer_mac',label:'对端 MAC',minWidth:135},{key:'bssid',label:'BSSID',minWidth:135},
  {key:'interface',label:'接口',minWidth:115},{key:'reported_link_state',label:'报告状态',minWidth:110},{key:'rssi',label:'RSSI',width:80},
  {key:'radio_mode',label:'Radio 模式',minWidth:105},{key:'reported_online_time',label:'报告在线时间',minWidth:145},
])
watch([()=>selected.value?JSON.stringify(selected.value):'',()=>props.refreshKey],()=>void load(),{immediate:true})
onBeforeUnmount(reset)
</script>
<template>
  <section v-if="selected" class="mesh-latest" data-testid="mesh-latest">
    <h3>{{historical?'所选轮次证据':exact?'本周期最近已核证命令':'最近一次已核证采集'}}</h3>
    <p>{{historical?'按所选轮次的 Task、Session 及收据读取已保存命令':exact?'按该周期实际 Task、Session 及收据读取已保存命令（含仅原始响应）':'读取本机当前登记来源的最近已保存命令（含仅原始响应）'}}；这是采集时设备报告，不代表此刻实时链路。</p>
    <el-button size="small" :disabled="loading" data-testid="mesh-latest-refresh" @click="load">{{historical?'重新核证轮次':'刷新最近一次采集'}}</el-button>
    <p v-if="loading" role="status">正在核证最近保存的命令…</p>
    <el-alert v-if="error" :title="error" type="warning" :closable="false"/>
    <p v-if="current===null" role="status">当前管理地址暂无已核证的本机命令。</p>
    <template v-if="current">
      <p data-testid="mesh-latest-summary">接收时间 {{wmeshReceivedUtc(current.result.command.received_ns)}} ·
        {{current.result.outcome==='RAW_ONLY'?'仅原始响应，未确认结构化事实':`${current.result.fact_count} 条设备报告观测`}}</p>
      <NcDataTable v-if="current.result.command.observations.length" :table-id="operation==='AC_MESH_LINK'?'native-ac-latest-observations':'native-mr-latest-observations'"
        :route-key="operation==='AC_MESH_LINK'?'ground-ac':'ground-mr'" :data="current.result.command.observations" :columns="columns" compact />
      <el-button size="small" :disabled="rawLoading" data-testid="mesh-latest-raw" @click="readRaw">查看核证原始响应</el-button>
      <el-button size="small" :disabled="saving" @click="saveRaw">保存完整原始响应</el-button>
      <p v-if="saveNotice" role="status">{{saveNotice}}</p>
      <pre v-if="rawText" class="latest-raw">{{rawText}}</pre>
    </template>
  </section>
</template>
<style scoped>.mesh-latest{border:1px solid var(--el-border-color-light);border-radius:8px;padding:12px}.mesh-latest h3{margin:0}.latest-raw{max-height:280px;overflow:auto;white-space:pre-wrap;background:var(--el-fill-color-light);padding:10px}</style>
