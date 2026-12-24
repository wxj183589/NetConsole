<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerCatalogDevice, getIntegerQuickPingApprovedTarget, integerQuickPingIdText, listIntegerCatalogOrganizations } from '../../api/v2IntegerCatalog'
import type { IntegerCatalogOrganization, IntegerWireId } from '../../api/v2IntegerCatalog'
import { listIntegerInventory } from '../../api/v2DeviceInventory'
import type { InventoryDevice } from '../../api/v2DeviceInventory'
import type { IntegerUnattendedScope } from '../../api/v2IntegerUnattended'

type Target = {device_id:string;address_id:string;label:string}
type Operation = 'quick_ping'|'heartbeat'|'both'
type Role = 'PRIMARY'|'BACKUP'
type Problem = {label:string;reason:string}
const props=defineProps<{scope?:IntegerUnattendedScope;disabled:boolean;ping:Target[];heartbeat:Target[]}>()
const emit=defineEmits<{add:[operation:Operation,targets:Target[]]}>()
const PAGE=24, MAX_DEVICES=32, MAX_ADDRESSES=64, DETAIL_PARALLEL=4
const open=ref(false), loading=ref(false), orgLoading=ref(false), checking=ref(false)
const orgs=ref<IntegerCatalogOrganization[]>([]), orgNext=ref<IntegerWireId|null>(null)
const organization=ref(''), search=ref(''), applied=ref<{organization:string;search:string}>()
const devices=ref<InventoryDevice[]>([]), next=ref<IntegerWireId|null>(null)
const selected=ref<Map<string,InventoryDevice>>(new Map())
const role=ref<'PRIMARY'|'BACKUP'|'both'|''>(''), operation=ref<Operation|''>('')
const prepared=ref<Target[]>([]), skips=ref<Problem[]>([]), reviewed=ref(false)
const error=ref(''), orgError=ref('')
let orgRequest:AbortController|undefined, pageRequest:AbortController|undefined, detailRequest:AbortController|undefined
const scopeKey=computed(()=>props.scope?String(props.scope.siteId)+'/'+props.scope.launchId:'')
const scopeMatches=(scope:IntegerUnattendedScope,response:{site_id:IntegerWireId;launch_id:string})=>
  integerQuickPingIdText(response.site_id)===String(scope.siteId) && response.launch_id===scope.launchId
  && scopeKey.value===String(scope.siteId)+'/'+scope.launchId
const targetKey=(value:Target)=>value.device_id+'/'+value.address_id
const newCount=(existing:Target[])=> {
  const keys=new Set(existing.map(targetKey))
  return prepared.value.filter(item=>!keys.has(targetKey(item))).length
}
const pingCount=computed(()=>operation.value==='quick_ping'||operation.value==='both'?newCount(props.ping):0)
const heartbeatCount=computed(()=>operation.value==='heartbeat'||operation.value==='both'?newCount(props.heartbeat):0)
const overflow=computed(()=>props.ping.length+pingCount.value>MAX_ADDRESSES||props.heartbeat.length+heartbeatCount.value>MAX_ADDRESSES)
const canAdd=computed(()=>!props.disabled&&!checking.value&&reviewed.value&&operation.value&&prepared.value.length>0
  && pingCount.value+heartbeatCount.value>0&&!overflow.value)
function validCursorPage<T>(items:T[],hasMore:boolean,cursor:IntegerWireId|null,after:IntegerWireId|undefined,maximum:number,id:(item:T)=>IntegerWireId){
  if(!Array.isArray(items)||items.length>maximum||typeof hasMore!=='boolean')return false
  let previous=after===undefined?'0':integerQuickPingIdText(after)
  for(const item of items){
    const current=integerQuickPingIdText(id(item))
    if(current===null||previous===null||BigInt(current)<=BigInt(previous))return false
    previous=current
  }
  return hasMore?items.length>0&&integerQuickPingIdText(cursor??'')===previous:cursor===null
}
function invalidatePreview(){
  detailRequest?.abort();detailRequest=undefined;checking.value=false
  reviewed.value=false;prepared.value=[];skips.value=[]
}
function clearSelection(){
  selected.value=new Map();invalidatePreview()
}
function reset(){
  orgRequest?.abort();pageRequest?.abort()
  orgRequest=undefined;pageRequest=undefined
  orgLoading.value=false;loading.value=false
  open.value=false;orgs.value=[];orgNext.value=null;organization.value='';search.value='';applied.value=undefined
  devices.value=[];next.value=null;role.value='';operation.value='';error.value='';orgError.value=''
  clearSelection()
}
watch(scopeKey,reset)
onBeforeUnmount(reset)
watch([role,operation],invalidatePreview,{flush:'sync'})
watch([organization,search],()=>{
  pageRequest?.abort();pageRequest=undefined;loading.value=false
  applied.value=undefined;devices.value=[];next.value=null;clearSelection()
},{flush:'sync'})
async function loadOrganizations(more=false){
  const scope=props.scope;if(!scope)return
  orgRequest?.abort();const request=orgRequest=new AbortController()
  orgLoading.value=true;orgError.value=''
  const after=more?orgNext.value??undefined:undefined
  if(!more){orgs.value=[];orgNext.value=null}
  try{
    const page=await listIntegerCatalogOrganizations(String(scope.siteId),{afterId:after,signal:request.signal})
    if(request!==orgRequest||!scopeMatches(scope,page))return
    if(!validCursorPage(page.items,page.has_more,page.next_cursor,after,100,item=>item.org_id))throw new Error()
    orgs.value=[...orgs.value,...page.items.filter(item=>item.retired!==true)]
    orgNext.value=page.has_more?page.next_cursor:null
  }catch{if(request===orgRequest&&!request.signal.aborted)orgError.value='组织目录未能读取；可刷新或明确选择当前局点。'}
  finally{if(request===orgRequest){orgRequest=undefined;orgLoading.value=false}}
}
function show(){
  open.value=!open.value
  if(open.value&&!orgs.value.length)void loadOrganizations()
}
async function loadPage(more=false){
  const scope=props.scope
  if(!scope||!organization.value||props.disabled)return
  if(more&&(!applied.value||next.value===null))return
  const filters={organization:organization.value==='site'?'':organization.value,search:search.value.trim(),kind:''}
  if(!more){clearSelection();applied.value={organization:organization.value,search:search.value.trim()};next.value=null}
  invalidatePreview()
  pageRequest?.abort();const request=pageRequest=new AbortController()
  const after=more?next.value??undefined:undefined
  loading.value=true;error.value='';devices.value=[]
  try{
    const page=await listIntegerInventory(String(scope.siteId),filters,{limit:PAGE,afterId:after,signal:request.signal})
    if(request!==pageRequest||!scopeMatches(scope,page))return
    if(!validCursorPage(page.items,page.has_more,page.next_cursor,after,PAGE,item=>item.device_id)
      ||page.items.some(item=>typeof item.name!=='string'||typeof item.retired!=='boolean'
        ||(item.primary_address!==null&&typeof item.primary_address!=='string')
        ||(item.backup_address!==null&&typeof item.backup_address!=='string')))throw new Error()
    devices.value=page.items;next.value=page.has_more?page.next_cursor:null
  }catch{if(request===pageRequest&&!request.signal.aborted){error.value='本页设备目录读取未确认，请重查范围。';next.value=null}}
  finally{if(request===pageRequest){loading.value=false;pageRequest=undefined}}
}
function toggle(item:InventoryDevice,on:boolean){
  const id=integerQuickPingIdText(item.device_id)
  if(id===null||item.retired||props.disabled||loading.value||checking.value)return
  const copy=new Map(selected.value)
  if(on&&copy.size<MAX_DEVICES)copy.set(id,item)
  else if(!on)copy.delete(id)
  selected.value=copy;invalidatePreview()
}
function roleLabel(value:Role){return value==='PRIMARY'?'主管理地址':'备用管理地址'}
function nameForOrg(item:IntegerCatalogOrganization){return item.name+' · '+item.kind}
async function preview(){
  const scope=props.scope, requestedRole=role.value
  if(!scope||!requestedRole||!operation.value||!selected.value.size||props.disabled||loading.value||checking.value)return
  invalidatePreview()
  const request=detailRequest=new AbortController()
  checking.value=true;error.value=''
  const rows=[...selected.value.entries()]
  const wanted:Role[]=requestedRole==='both'?['PRIMARY','BACKUP']:[requestedRole]
  const result:Array<{targets:Target[];problems:Problem[]}>=new Array(rows.length)
  let position=0
  const worker=async()=>{
    while(position<rows.length&&!request.signal.aborted){
      const index=position++
      const [id,item]=rows[index]!
      const targets:Target[]=[],problems:Problem[]=[]
      result[index]={targets,problems}
      try{
        const detail=await getIntegerCatalogDevice(String(scope.siteId),id,{signal:request.signal})
        if(!scopeMatches(scope,detail)||integerQuickPingIdText(detail.device.device_id)!==id
          ||detail.device.retired||detail.device.name!==item.name||String(detail.device.org_id)!==String(item.org_id)
          ||detail.device.kind!==item.kind||!Array.isArray(detail.addresses.items)||detail.addresses.has_more!==false)
          throw new Error('设备范围或地址列表未确认')
        for(const currentRole of wanted){
          const label=item.name+' · '+roleLabel(currentRole)
          const matches=detail.addresses.items.filter(address=>address.role===currentRole)
          const expected=currentRole==='PRIMARY'?item.primary_address:item.backup_address
          const match=matches[0],addressId=integerQuickPingIdText(match?.address_id??'')
          if(matches.length===0&&!expected){problems.push({label,reason:'未登记该角色地址'});continue}
          if(matches.length!==1||addressId===null||!expected||match?.address!==expected){
            problems.push({label,reason:'地址已变更、重复或未核实，请重查目录'});continue
          }
          try{
            // The same read-only runtime target preview used by aggregate
            // preflight rejects unusable addresses. Never send a probe here.
            const native=await getIntegerQuickPingApprovedTarget(String(scope.siteId),scope.launchId,request.signal,{deviceId:id,addressId})
            if(!scopeMatches(scope,native)||native.model!=='netconsole-v2-integer'||native.schema_version!==1
              ||integerQuickPingIdText(native.device_id)!==id||integerQuickPingIdText(native.address_id)!==addressId
              ||native.role!==currentRole||native.address!==expected)throw new Error()
            targets.push({device_id:id,address_id:addressId,label:label+' '+expected})
          }catch{if(!request.signal.aborted)problems.push({label,reason:'当前原生采集目标未通过核对，未加入'})}
        }
      }catch{if(!request.signal.aborted)problems.push({label:item.name,reason:'设备资料、局点或地址范围未核实，未加入采集'})}
    }
  }
  try{
    await Promise.all(Array.from({length:Math.min(DETAIL_PARALLEL,rows.length)},worker))
    if(detailRequest!==request||request.signal.aborted||scopeKey.value!==String(scope.siteId)+'/'+scope.launchId)return
    const confirmed=result.flatMap(item=>item.targets)
    if(new Set(confirmed.map(targetKey)).size!==confirmed.length||confirmed.length>MAX_ADDRESSES)throw new Error()
    prepared.value=confirmed;skips.value=result.flatMap(item=>item.problems);reviewed.value=true
  }catch{if(detailRequest===request&&!request.signal.aborted)error.value='批量目标核对未确认，请重新选择。'}
  finally{if(detailRequest===request){detailRequest=undefined;checking.value=false}}
}
function add(){
  if(!canAdd.value||!operation.value)return
  emit('add',operation.value,prepared.value.map(item=>({...item})))
  clearSelection()
}
</script>

<template>
  <section class="ground-batch">
    <button type="button" :disabled="disabled" data-testid="ground-batch-toggle" @click="show">按局点 / 组织批量选择设备</button>
    <div v-if="open" class="ground-batch-panel">
      <p>只读取当前局点已登记资料；每页最多 {{PAGE}} 台，最多手选 {{MAX_DEVICES}} 台。不会自动选择整个局点或执行采集。</p>
      <label>范围
        <select v-model="organization" :disabled="disabled" data-testid="ground-batch-org">
          <option value="">请选择范围</option><option value="site">当前局点（按页手选）</option>
          <option v-for="item in orgs" :key="String(item.org_id)" :value="integerQuickPingIdText(item.org_id)">{{nameForOrg(item)}}（含下级）</option>
        </select>
      </label>
      <button v-if="orgNext!==null" type="button" :disabled="orgLoading||disabled" @click="loadOrganizations(true)">更多组织</button>
      <button v-if="orgError" type="button" :disabled="orgLoading||disabled" @click="loadOrganizations()">刷新组织</button>
      <span v-if="orgError" role="alert">{{orgError}}</span>
      <label>名称 / 管理地址 <input v-model="search" maxlength="100" :disabled="disabled" /></label>
      <button type="button" :disabled="!organization||loading||disabled" data-testid="ground-batch-query" @click="loadPage()">查询范围</button>
      <div v-if="applied" class="ground-batch-panel">
        <strong>跨页已手选 {{selected.size}}/{{MAX_DEVICES}} 台</strong>
        <div v-for="device in devices" :key="String(device.device_id)">
          <label>
            <input type="checkbox" :checked="selected.has(String(device.device_id))"
              :disabled="disabled||checking||device.retired||!selected.has(String(device.device_id))&&selected.size>=MAX_DEVICES"
              :data-testid="'ground-batch-device-'+String(device.device_id)"
              @change="toggle(device,($event.target as HTMLInputElement).checked)" />
            {{device.name}} · 主管理 {{device.primary_address||'未登记'}} · 备用 {{device.backup_address||'未登记'}}
            <span v-if="device.retired">（已退役，不可选）</span>
          </label>
        </div>
        <span v-if="!devices.length&&!loading">本页无可显示设备</span>
        <div><button v-if="next!==null" type="button" :disabled="loading||checking||disabled" data-testid="ground-batch-next" @click="loadPage(true)">下一批设备</button>
        <button type="button" :disabled="!selected.size||disabled" @click="clearSelection">清空已选设备</button></div>
      </div>
      <label>采集地址角色
        <select v-model="role" :disabled="disabled" data-testid="ground-batch-role">
          <option value="">请选择角色</option><option value="PRIMARY">仅主管理地址</option><option value="BACKUP">仅备用管理地址</option><option value="both">主备分别采集</option>
        </select>
      </label>
      <label>业务
        <select v-model="operation" :disabled="disabled" data-testid="ground-batch-operation">
          <option value="">请选择业务</option><option value="quick_ping">快速 Ping</option><option value="heartbeat">Heartbeat</option><option value="both">快速 Ping 与 Heartbeat</option>
        </select>
      </label>
      <button type="button" :disabled="disabled||!selected.size||!role||!operation||loading||checking" data-testid="ground-batch-preview" @click="preview">核对所选目标</button>
      <div v-if="checking" role="status">正在核对已手选资料，不执行网络采集。</div>
      <div v-if="reviewed" data-testid="ground-batch-reviewed">
        <strong>核实 {{prepared.length}} 个地址 · 跳过 {{skips.length}} 项；新增快速 Ping {{pingCount}}、Heartbeat {{heartbeatCount}}</strong>
        <div v-for="target in prepared" :key="targetKey(target)">{{target.label}}</div>
        <div v-for="(item,index) in skips" :key="index">跳过 {{item.label}} · {{item.reason}}</div>
        <p v-if="overflow" role="alert">超过每项业务 {{MAX_ADDRESSES}} 个地址上限，请减少选择，不自动截断。</p>
        <button type="button" :disabled="!canAdd" data-testid="ground-batch-add" @click="add">确认加入所示目标（不启动）</button>
      </div>
      <p v-if="error" role="alert">{{error}}</p>
    </div>
  </section>
</template>

<style scoped>
.ground-batch,.ground-batch-panel{display:grid;gap:6px}
.ground-batch-panel{padding:8px;border:1px solid var(--nc-border);border-radius:6px}
.ground-batch-panel p{margin:0}
</style>
