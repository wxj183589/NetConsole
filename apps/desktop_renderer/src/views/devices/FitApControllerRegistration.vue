<script setup lang="ts">
import { computed,ref,watch,onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { listIntegerInventory,saveFitApController,type InventoryDetail,type InventoryDevice } from '../../api/v2DeviceInventory'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext,siteContextState } from '../../stores/siteContext'
import { apiErrorDetail } from '../../api/client'
import { identity,inventoryFitApControllerCreateReady,inventoryFitApControllerReplaceReady } from './deviceInventoryIdentity'
import { useConfirm } from '../../components/feedback/useConfirm'
const props=defineProps<{siteId:string;launchId:string;detail:InventoryDetail;names:Map<string,string>;disabled?:boolean}>()
const emit=defineEmits<{saved:[string];refresh:[]}>()
const {confirm}=useConfirm()
const open=ref(false),busy=ref(false),selected=ref(''),notice=ref(''),needsRefresh=ref(false)
const acs=ref<InventoryDevice[]>([])
let generation=0
let request:AbortController|undefined
const siteReady=computed(()=>siteContextState.value==='ready'&&activeSiteContext.value?.siteId===props.siteId
  &&activeSiteContext.value?.revision===props.launchId)
const registeredAc = computed(() => props.detail.controller_id === null ? null : identity(props.detail.controller_id))
const replacing = computed(() => registeredAc.value !== null)
const assignmentPeriod = computed(() => {
  const period = props.detail.controller_assignment_period
  if (typeof period !== 'string' || !/^(0|[1-9][0-9]{0,18})$/.test(period)) return null
  const exactPeriod = BigInt(period)
  return exactPeriod <= 9223372036854775807n && exactPeriod.toString() === period ? period : null
})
function scope() {
  const ac = registeredAc.value, period = assignmentPeriod.value
  return {
    site: props.siteId, launch: props.launchId, ap: identity(props.detail.device.device_id), ac, stamp: generation,
    expected: ac === null || period === null ? null : { id: ac, assignmentPeriod: period },
  }
}
function active(s:ReturnType<typeof scope>){
  const r=getRuntimeConfig()
  return siteReady.value&&s.stamp===generation&&r.hostType==='electron'&&r.integerPersistentReadOnly?.siteId===s.site&&r.integerPersistentReadOnly.launchId===s.launch
    &&props.siteId===s.site&&props.launchId===s.launch&&identity(props.detail.site_id)===s.site&&props.detail.launch_id===s.launch
    &&identity(props.detail.device.device_id)===s.ap&&props.detail.device.kind==='fit_ap'&&!props.detail.device.retired
    &&registeredAc.value===s.ac&&s.ac!==''
    &&(s.ac===null||s.expected?.assignmentPeriod===assignmentPeriod.value)
}
function reset(){generation++;request?.abort();request=undefined;open.value=false;busy.value=false;selected.value='';acs.value=[];notice.value=''}
watch(()=>[props.siteId,props.launchId,props.detail.device.device_id,props.detail.device.retired,props.detail.controller_id,
  props.detail.device.name,props.detail.device.org_id,props.detail.device.kind,props.detail.controller_name,
  props.detail.controller_assignment_period,siteContextState.value,activeSiteContext.value?.siteId,activeSiteContext.value?.revision],
  () => { needsRefresh.value=false;reset() },{flush:'sync'})
onBeforeUnmount(reset)
const options=computed(()=>{
  return acs.value.map(row=>({row,label:[row.name,row.org_id===null?'未分组':props.names.get(identity(row.org_id))??'组织待核实',row.primary_address??'无主地址',row.backup_address??'','ID '+identity(row.device_id)].filter(Boolean).join(' · ')}))
})
async function load(){
  const s=scope()
  if(!active(s)||props.disabled||busy.value||needsRefresh.value)return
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
        seen.add(id);if(!row.retired&&id!==s.ac)rows.push(row)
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
  const s=scope(),choice=options.value.find(o=>identity(o.row.device_id)===selected.value),ap=props.detail.device
  if(!choice||busy.value||props.disabled||needsRefresh.value||!active(s))return
  busy.value=true;notice.value=''
  let dispatched=false
  try{
    const title = s.ac === null ? '登记所属 AC' : '更换所属 AC'
    const from = props.detail.controller_name ? `${props.detail.controller_name} · ID ${s.ac}` : `ID ${s.ac}`
    const message = s.ac === null
      ? `将 AP「${ap.name}」登记到 AC「${choice.label}」？`
      : `将 AP「${ap.name}」从 AC「${from}」更换到「${choice.label}」？后续采集将使用新的 AC。`
    if(!await confirm({type:'WARNING',title,message,confirmText:s.ac===null?'确认登记':'确认更换'}))return
    if(!active(s))return
    const ready=await getIntegerRuntimeReady()
    const canSave = s.ac === null ? inventoryFitApControllerCreateReady : inventoryFitApControllerReplaceReady
    if(!active(s)||props.disabled||!canSave(ready,s.site,s.launch))throw Error('工程归属写入不可用')
    dispatched=true
    const result = await saveFitApController(s.site, s.launch, s.ap, {
      ap_name: ap.name, ap_org_id: identity(ap.org_id) || null, ac_id: identity(choice.row.device_id),
      ac_name: choice.row.name, ac_org_id: identity(choice.row.org_id) || null,
      ac_primary_address: choice.row.primary_address, ac_backup_address: choice.row.backup_address,
    }, s.expected)
    if(!active(s))return
    if(identity(result.site_id)!==s.site||result.launch_id!==s.launch||identity(result.device_id)!==s.ap||identity(result.ac_id)!==identity(choice.row.device_id)||result.controller_name!==choice.row.name)throw Error('AC关联回执未核实')
    notice.value=`${s.ac===null?'已登记':'已更换'}并独立读回 AC ${result.controller_name}`
    ElMessage.success(notice.value);open.value=false;emit('saved',result.controller_name)
  }catch(cause){if(active(s)){
    const detail=apiErrorDetail(cause)
    if (dispatched && s.expected && detail.status === 409
        && detail.originalMessage.includes('registered FIT-AP controller changed or is missing')) {
      reset()
      needsRefresh.value = true
      notice.value = '所属 AC 已变化，请刷新设备详情后重新选择。'
      return
    }
    notice.value=detail.status===409&&detail.originalMessage.includes('already has a registered controller')?'该 AP 已有登记 AC，请刷新核对。':dispatched?'工程归属未确认，请刷新核对。':'工程归属写入不可用。'
  }}finally{if(active(s))busy.value=false}
}
</script>
<template>
  <div>
    <el-button v-if="!open" link :disabled="busy||disabled||!siteReady||registeredAc===''||(replacing&&assignmentPeriod===null)||needsRefresh" data-testid="fit-ap-controller-open" @click="load">{{ replacing ? '更换所属 AC' : '登记所属 AC' }}</el-button>
    <template v-else>
      <el-select v-model="selected" data-testid="fit-ap-controller-select" :disabled="busy" placeholder="选择已登记且在役的AC" filterable>
        <el-option v-for="o in options" :key="identity(o.row.device_id)" :label="o.label" :value="identity(o.row.device_id)"/>
      </el-select>
      <el-button data-testid="fit-ap-controller-confirm" :disabled="busy||disabled||!selected" type="primary" @click="save">{{ replacing ? '确认更换' : '确认归属' }}</el-button>
      <el-button :disabled="busy" @click="reset">取消</el-button>
    </template>
    <p v-if="notice" role="status">{{notice}}</p>
    <el-button v-if="needsRefresh" link :disabled="disabled||!siteReady" data-testid="fit-ap-controller-refresh" @click="emit('refresh')">刷新设备详情</el-button>
  </div>
</template>
