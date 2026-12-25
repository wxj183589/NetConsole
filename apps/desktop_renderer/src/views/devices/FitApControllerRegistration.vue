<script setup lang="ts">
import { computed,ref,watch,onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { listIntegerInventory,addFitApController,type InventoryDetail,type InventoryDevice } from '../../api/v2DeviceInventory'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext,siteContextState } from '../../stores/siteContext'
import { apiErrorDetail } from '../../api/client'
import { identity,inventoryFitApControllerCreateReady } from './deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
const props=defineProps<{siteId:string;launchId:string;detail:InventoryDetail;names:Map<string,string>;disabled?:boolean}>()
const emit=defineEmits<{created:[string]}>()
const {confirm}=useConfirm()
const open=ref(false),busy=ref(false),selected=ref(''),notice=ref('')
const acs=ref<InventoryDevice[]>([])
let generation=0
let request:AbortController|undefined
const siteReady=computed(()=>siteContextState.value==='ready'&&activeSiteContext.value?.siteId===props.siteId
  &&activeSiteContext.value?.revision===props.launchId)
function scope(){return {site:props.siteId,launch:props.launchId,ap:identity(props.detail.device.device_id),stamp:generation}}
function active(s:ReturnType<typeof scope>){
  const r=getRuntimeConfig()
  return siteReady.value&&s.stamp===generation&&r.hostType==='electron'&&r.integerPersistentReadOnly?.siteId===s.site&&r.integerPersistentReadOnly.launchId===s.launch
    &&props.siteId===s.site&&props.launchId===s.launch&&identity(props.detail.site_id)===s.site&&props.detail.launch_id===s.launch
    &&identity(props.detail.device.device_id)===s.ap&&props.detail.device.kind==='fit_ap'&&!props.detail.device.retired&&props.detail.controller_id===null
}
function reset(){generation++;request?.abort();request=undefined;open.value=false;busy.value=false;selected.value='';acs.value=[];notice.value=''}
watch(()=>[props.siteId,props.launchId,props.detail.device.device_id,props.detail.device.retired,props.detail.controller_id,
  siteContextState.value,activeSiteContext.value?.siteId,activeSiteContext.value?.revision],reset,{flush:'sync'})
onBeforeUnmount(reset)
const options=computed(()=>{
  const list=acs.value.map(row=>({row,label:[row.name,row.org_id===null?'未分组':props.names.get(identity(row.org_id))??'组织待核实',row.primary_address??'无主地址',row.backup_address??''].filter(Boolean).join(' · ')}))
  const counts=new Map<string,number>()
  for(const o of list)counts.set(o.label,(counts.get(o.label)??0)+1)
  return list.map(o=>({...o,valid:counts.get(o.label)===1}))
})
async function load(){
  const s=scope()
  if(!active(s)||props.disabled||busy.value)return
  open.value=true;busy.value=true;notice.value='';selected.value=''
  const controller=request=new AbortController()
  try{
    const rows:InventoryDevice[]=[],seen=new Set<string>()
    let cursor:string|undefined
    for(let page=0;page<11;page++){
      const value=await listIntegerInventory(s.site,{search:'',organization:'',kind:'ac'},{limit:500,afterId:cursor,signal:controller.signal})
      if(controller.signal.aborted||!active(s))return
      if(identity(value.site_id)!==s.site||value.launch_id!==s.launch||value.items.some(row=>row.kind!=='ac'))throw Error('AC列表范围未核实')
      for(const row of value.items){
        const id=identity(row.device_id)
        if(seen.has(id))throw Error('AC列表identity重复')
        seen.add(id);if(!row.retired)rows.push(row)
      }
      if(seen.size>5000)throw Error('AC列表超过5000条')
      if(!value.has_more){acs.value=rows;return}
      const next=identity(value.next_cursor)
      if(!next||next===cursor)throw Error('AC列表游标无效')
      cursor=next
    }
    throw Error('AC列表范围未完成')
  }catch(cause){if(active(s)){acs.value=[];notice.value=String(cause)}}
  finally{if(active(s))busy.value=false}
}
async function save(){
  const s=scope(),choice=options.value.find(o=>o.valid&&identity(o.row.device_id)===selected.value),ap=props.detail.device
  if(!choice||busy.value||props.disabled||!active(s))return
  busy.value=true;notice.value=''
  let dispatched=false
  try{
    if(!await confirm({type:'WARNING',title:'登记FIT-AP工程归属',message:`确认已核实 AP「${ap.name}」所属 AC「${choice.label}」？仅新增基础工程关联，不覆盖已有关系，不修改现场。`,confirmText:'确认登记'}))return
    if(!active(s))return
    const ready=await getIntegerRuntimeReady()
    if(!active(s)||!inventoryFitApControllerCreateReady(ready,s.site,s.launch))throw Error('工程登记能力失效')
    dispatched=true
    const result=await addFitApController(s.site,s.launch,s.ap,ap.name,identity(ap.org_id)||null,identity(choice.row.device_id),choice.row.name,identity(choice.row.org_id)||null,choice.row.primary_address,choice.row.backup_address)
    if(!active(s))return
    if(identity(result.site_id)!==s.site||result.launch_id!==s.launch||identity(result.device_id)!==s.ap||identity(result.ac_id)!==identity(choice.row.device_id)||result.controller_name!==choice.row.name)throw Error('AC关联回执未核实')
    notice.value=`已登记并独立读回 AC ${result.controller_name}`;ElMessage.success(notice.value);open.value=false;emit('created',result.controller_name)
  }catch(cause){if(active(s)){
    const detail=apiErrorDetail(cause)
    notice.value=detail.status===409&&detail.originalMessage.includes('already has a registered controller')?'该AP已有登记AC，不覆盖或重复关联。':dispatched?'工程归属未确认，请刷新核对，不要重复提交。':'未执行工程归属写入。'
  }}finally{if(active(s))busy.value=false}
}
</script>
<template>
  <div>
    <el-button v-if="!open" link :disabled="busy||disabled||!siteReady" data-testid="fit-ap-controller-open" @click="load">登记所属 AC</el-button>
    <template v-else>
      <el-select v-model="selected" data-testid="fit-ap-controller-select" :disabled="busy" placeholder="选择已登记且在役的AC" filterable>
        <el-option v-for="o in options" :key="identity(o.row.device_id)" :label="o.label" :value="identity(o.row.device_id)" :disabled="!o.valid"/>
      </el-select>
      <el-button data-testid="fit-ap-controller-confirm" :disabled="busy||disabled||!selected" type="primary" @click="save">确认归属</el-button>
      <el-button :disabled="busy" @click="reset">取消</el-button>
    </template>
    <p v-if="notice" role="status">{{notice}}</p>
  </div>
</template>
