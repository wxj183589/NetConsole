<script setup lang="ts">
import { ref,watch,onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { getRuntimeConfig } from '../../platform/runtime'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { addRegisteredDevicePort,type InventoryDetail } from '../../api/v2DeviceInventory'
import { apiErrorDetail } from '../../api/client'
import { identity,inventoryPortCreateReady } from './deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
const props=defineProps<{siteId:string;launchId:string;detail:InventoryDetail;disabled?:boolean}>()
const emit=defineEmits<{created:[string]}>()
const {confirm}=useConfirm()
const allowed=ref(false),open=ref(false),busy=ref(false),name=ref(''),notice=ref('')
let generation=0
let controller:AbortController|undefined
function active(site:string,launch:string,device:string,stamp:number){
  const runtime=getRuntimeConfig()
  return stamp===generation&&runtime.hostType==='electron'&&runtime.integerPersistentReadOnly?.siteId===site&&runtime.integerPersistentReadOnly.launchId===launch
    &&props.siteId===site&&props.launchId===launch&&identity(props.detail.site_id)===site&&props.detail.launch_id===launch&&identity(props.detail.device.device_id)===device&&!props.detail.device.retired
}
function reset(){
  generation++;controller?.abort();allowed.value=false;open.value=false;busy.value=false;name.value='';notice.value=''
}
async function refresh(){
  reset()
  const site=props.siteId,launch=props.launchId,device=identity(props.detail.device.device_id),stamp=generation
  if(!active(site,launch,device,stamp))return
  const req=controller=new AbortController()
  try{
    const ready=await getIntegerRuntimeReady(req.signal)
    if(!req.signal.aborted&&active(site,launch,device,stamp))allowed.value=inventoryPortCreateReady(ready,site,launch)
  }catch{/* read-only until explicit capability */}
}
watch(()=>[props.siteId,props.launchId,props.detail.device.device_id,props.detail.device.retired],refresh,{immediate:true})
onBeforeUnmount(reset)
async function save(){
  const port=name.value.trim(),site=props.siteId,launch=props.launchId,stamp=generation
  const row=props.detail.device,device=identity(row.device_id)
  if(!allowed.value||busy.value||props.disabled||!port||port.length>255||/[\x00-\x1f\x7f]/.test(port)||!active(site,launch,device,stamp))return
  busy.value=true;notice.value=''
  let dispatched=false
  try{
    if(!await confirm({type:'WARNING',title:'登记设备端口',message:`在「${row.name}」登记已确认端口「${port}」？仅保存基础资料，不连接设备、不创建现场配置，也不修改已有端口及历史。`,confirmText:'确认登记'}))return
    if(!active(site,launch,device,stamp))return
    const ready=await getIntegerRuntimeReady()
    if(!active(site,launch,device,stamp)||!inventoryPortCreateReady(ready,site,launch))throw Error('端口登记能力失效')
    dispatched=true
    const result=await addRegisteredDevicePort(site,launch,device,row.name,row.kind,identity(row.org_id)||null,port)
    if(!active(site,launch,device,stamp))return
    if(identity(result.site_id)!==site||result.launch_id!==launch||identity(result.device_id)!==device||!identity(result.port_id)||result.name!==port)throw Error('端口登记回执未核实')
    notice.value=`已登记并独立读回端口 ${port}`;ElMessage.success(notice.value);open.value=false;name.value='';emit('created',port)
  }catch(cause){if(active(site,launch,device,stamp)){
    const detail=apiErrorDetail(cause)
    notice.value=detail.status===409&&detail.originalMessage.includes('registered port or recognized alias already exists')?'该端口或已识别的别名已登记，未重复生成。':dispatched?'端口结果未确认，请刷新核对，不要重复提交。':'端口未登记。'
  }}finally{if(active(site,launch,device,stamp))busy.value=false}
}
</script>
<template>
  <div v-if="allowed&&!detail.device.retired">
    <el-button v-if="!open" link :disabled="disabled||busy" data-testid="device-port-open" @click="open=true">登记已确认端口</el-button>
    <template v-else>
      <el-input v-model="name" maxlength="255" data-testid="device-port-name" :disabled="busy" placeholder="端口名称，例如 GE1/0/1"/>
      <el-button data-testid="device-port-register" :disabled="busy||disabled||!name.trim()" type="primary" @click="save">确认登记端口</el-button>
      <el-button :disabled="busy" @click="open=false;name=''">取消</el-button>
    </template>
    <p v-if="notice" role="status">{{notice}}</p>
  </div>
</template>
