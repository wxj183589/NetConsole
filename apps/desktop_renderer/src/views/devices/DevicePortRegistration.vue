<script setup lang="ts">
import { computed,ref,watch,onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { getRuntimeConfig } from '../../platform/runtime'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { addRegisteredDevicePort,addRegisteredDevicePorts,type InventoryDetail } from '../../api/v2DeviceInventory'
import { apiErrorDetail } from '../../api/client'
import { identity,inventoryPortCreateReady,inventoryPortBatchCreateReady } from './deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
const props=defineProps<{siteId:string;launchId:string;detail:InventoryDetail;disabled?:boolean}>()
const emit=defineEmits<{created:[string]}>()
const {confirm}=useConfirm()
const allowed=ref(false),open=ref(false),busy=ref(false),name=ref(''),notice=ref('')
const batchAllowed=ref(false),batchOpen=ref(false),batchText=ref('')
const batchNames=computed(()=>batchText.value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean))
const batchValid=computed(()=>batchText.value.length<=26000&&batchNames.value.length>0&&batchNames.value.length<=100
  &&batchNames.value.every(port=>port.length<=255&&!/[\x00-\x1f\x7f]/.test(port))&&new Set(batchNames.value.map(p=>p.toLowerCase())).size===batchNames.value.length)
let generation=0
let controller:AbortController|undefined
function active(site:string,launch:string,device:string,stamp:number){
  const runtime=getRuntimeConfig()
  return stamp===generation&&runtime.hostType==='electron'&&runtime.integerPersistentReadOnly?.siteId===site&&runtime.integerPersistentReadOnly.launchId===launch
    &&props.siteId===site&&props.launchId===launch&&identity(props.detail.site_id)===site&&props.detail.launch_id===launch&&identity(props.detail.device.device_id)===device&&!props.detail.device.retired
}
function matchesConfirmedDevice(row:InventoryDetail['device']){
  const current=props.detail.device
  return !props.disabled&&current.name===row.name&&current.kind===row.kind&&identity(current.org_id)===identity(row.org_id)
}
function reset(){
  generation++;controller?.abort();allowed.value=false;batchAllowed.value=false;open.value=false;batchOpen.value=false;busy.value=false;name.value='';batchText.value='';notice.value=''
}
async function refresh(){
  reset()
  const site=props.siteId,launch=props.launchId,device=identity(props.detail.device.device_id),stamp=generation
  if(!active(site,launch,device,stamp))return
  const req=controller=new AbortController()
  try{
    const ready=await getIntegerRuntimeReady(req.signal)
    if(!req.signal.aborted&&active(site,launch,device,stamp)){allowed.value=inventoryPortCreateReady(ready,site,launch);batchAllowed.value=inventoryPortBatchCreateReady(ready,site,launch)}
  }catch{/* read-only until explicit capability */}
}
watch(()=>[props.siteId,props.launchId,props.detail.device.device_id,props.detail.device.retired],refresh,{immediate:true})
onBeforeUnmount(reset)
async function save(){
  const port=name.value.trim(),site=props.siteId,launch=props.launchId,stamp=generation
  const row={...props.detail.device},device=identity(row.device_id)
  if(!allowed.value||busy.value||props.disabled||!port||port.length>255||/[\x00-\x1f\x7f]/.test(port)||!active(site,launch,device,stamp))return
  busy.value=true;notice.value=''
  let dispatched=false
  try{
    if(!await confirm({type:'WARNING',title:'登记设备端口',message:`在「${row.name}」登记已确认端口「${port}」？仅保存基础资料，不连接设备、不创建现场配置，也不修改已有端口及历史。`,confirmText:'确认登记'}))return
    if(!active(site,launch,device,stamp))return
    if(!matchesConfirmedDevice(row))throw Error('设备资料或操作状态已变化')
    const request=controller=new AbortController()
    const ready=await getIntegerRuntimeReady(request.signal)
    if(request.signal.aborted||!active(site,launch,device,stamp))return
    if(!matchesConfirmedDevice(row)||!inventoryPortCreateReady(ready,site,launch))throw Error('端口登记能力失效')
    dispatched=true
    const result=await addRegisteredDevicePort(site,launch,device,row.name,row.kind,identity(row.org_id)||null,port)
    if(!active(site,launch,device,stamp))return
    if(identity(result.site_id)!==site||result.launch_id!==launch||identity(result.device_id)!==device||!identity(result.port_id)||result.name!==port)throw Error('端口登记回执未核实')
    notice.value=`已登记并独立读回端口 ${port}`;ElMessage.success(notice.value);open.value=false;name.value='';emit('created',port)
  }catch(cause){if(active(site,launch,device,stamp)){
    const detail=apiErrorDetail(cause)
    if (dispatched && detail.status === 409 && detail.code === 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED') {
      notice.value = '基础资料超过快照容量上限，端口未写入。'
      return
    }
    notice.value=detail.status===409&&detail.originalMessage.includes('registered port or recognized alias already exists')?'该端口或已识别的别名已登记，未重复生成。':dispatched?'端口结果未确认，请刷新核对，不要重复提交。':'端口未登记。'
  }}finally{if(active(site,launch,device,stamp))busy.value=false}
}
async function saveBatch(){
  const ports=[...batchNames.value],site=props.siteId,launch=props.launchId,stamp=generation,row={...props.detail.device},device=identity(row.device_id)
  if(!batchAllowed.value||!batchValid.value||busy.value||props.disabled||!active(site,launch,device,stamp))return
  busy.value=true;notice.value='';let dispatched=false
  try{
    if(!await confirm({type:'WARNING',title:'批量登记端口',message:`在「${row.name}」一次登记以上 ${ports.length} 个已核实端口？`,detail:'仅写入新基础资料；已有端口、历史和现场配置不修改。任一名称或别名冲突时整批拒绝。',confirmText:'确认整批登记'}))return
    if(!active(site,launch,device,stamp))return
    if(!matchesConfirmedDevice(row))throw Error('设备资料或操作状态已变化')
    const request=controller=new AbortController()
    const ready=await getIntegerRuntimeReady(request.signal)
    if(request.signal.aborted||!active(site,launch,device,stamp))return
    if(!matchesConfirmedDevice(row)||!inventoryPortBatchCreateReady(ready,site,launch))throw Error('批量登记能力失效')
    dispatched=true
    const result=await addRegisteredDevicePorts(site,launch,device,row.name,row.kind,identity(row.org_id)||null,ports)
    if(!active(site,launch,device,stamp))return
    if(identity(result.site_id)!==site||result.launch_id!==launch||identity(result.device_id)!==device||!Array.isArray(result.ports)
      ||result.ports.length!==ports.length||new Set(result.ports.map(p=>identity(p.port_id))).size!==ports.length
      ||result.ports.some((p,index)=>!identity(p.port_id)||p.name!==ports[index]))throw Error('整批登记回执未核实')
    notice.value=`已登记并独立读回 ${ports.length} 个端口`;ElMessage.success(notice.value);batchOpen.value=false;batchText.value='';emit('created',ports.join(', '))
  }catch(cause){if(active(site,launch,device,stamp)){
    const error=apiErrorDetail(cause)
    if (dispatched && error.status === 409 && error.code === 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED') {
      notice.value = '基础资料超过快照容量上限，整批未写入。'
      return
    }
    notice.value=error.status===409&&(/duplicate|alias already exists/.test(error.originalMessage))?'存在重复端口或已识别别名，整批未写入。':dispatched?'整批结果未确认，请刷新核对，不要重复提交。':'端口未登记。'
  }}finally{if(active(site,launch,device,stamp))busy.value=false}
}
</script>
<template>
  <div v-if="(allowed||batchAllowed)&&!detail.device.retired">
    <el-button v-if="allowed&&!open&&!batchOpen" link :disabled="disabled||busy" data-testid="device-port-open" @click="open=true">登记已确认端口</el-button>
    <template v-if="open">
      <el-input v-model="name" maxlength="255" data-testid="device-port-name" :disabled="busy" placeholder="端口名称，例如 GE1/0/1"/>
      <el-button data-testid="device-port-register" :disabled="busy||disabled||!name.trim()" type="primary" @click="save">确认登记端口</el-button>
      <el-button :disabled="busy" @click="open=false;name=''">取消</el-button>
    </template>
    <el-button v-if="batchAllowed&&!open&&!batchOpen" link data-testid="device-port-batch-open" :disabled="disabled||busy" @click="batchOpen=true">批量登记端口</el-button>
    <template v-if="batchOpen">
      <el-input v-model="batchText" type="textarea" :rows="5" maxlength="26000" data-testid="device-port-batch-text" :disabled="busy" placeholder="每行一个已核实端口名称，最多100个，不支持范围推断"/>
      <p>待登记 {{batchNames.length}} 个端口：</p>
      <ol v-if="batchNames.length<=100"><li v-for="(port,index) in batchNames" :key="index">{{port}}</li></ol>
      <p v-if="batchText&&!batchValid" role="alert">请检查名称、重复项及100个上限。</p>
      <el-button data-testid="device-port-batch-register" :disabled="busy||disabled||!batchValid" type="primary" @click="saveBatch">确认整批登记</el-button>
      <el-button :disabled="busy" @click="batchOpen=false;batchText=''">取消</el-button>
    </template>
    <p v-if="notice" role="status">{{notice}}</p>
  </div>
</template>
