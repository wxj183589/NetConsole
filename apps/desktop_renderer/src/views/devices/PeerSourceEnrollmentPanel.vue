<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { getPlatformAdapter } from '../../platform/runtime'

const props=defineProps<{siteId:string;launchId:string;deviceId:string;name:string;kind:string;retired?:boolean;
  addresses: Array<{address_id:string|number;role:string;address:string}>}>()
type Descriptor=Record<string,unknown>
const mode=ref<'issue'|'accept'|'describe'|'bind'>('issue')
const peerName=ref(''), selectedAddress=ref('')
const descriptor=ref<Descriptor|null>(null)
const unsaved=shallowRef<{descriptor:Descriptor;action:'issue'|'describe'}|null>(null)
const confirmed=ref(false),busy=ref(false),message=ref(''),error=ref('')
let epoch=0,fileSelection=0
let controller:AbortController|null=null
const scopeKey=computed(()=>[props.siteId,props.launchId,props.deviceId].join(':'))
type SourceMapping={source_name:string;generation:string;current:boolean;binding_count:number}
const mappingRows=ref<SourceMapping[]|null>(null),mappingMore=ref(false),mappingLoading=ref(false),mappingError=ref('')
let mappingRead:AbortController|null=null
function invalidateMappings(){
  mappingRead?.abort();mappingRead=null;mappingRows.value=null;mappingMore.value=false;mappingLoading.value=false;mappingError.value=''
}
watch(scopeKey,invalidateMappings,{flush:'sync'})
onBeforeUnmount(invalidateMappings)
async function readMappings(){
  if(busy.value||mappingLoading.value)return
  invalidateMappings()
  const request=mappingRead=new AbortController(),key=scopeKey.value
  const params=new URLSearchParams({site_id:props.siteId,requested_launch_id:props.launchId,device_id:props.deviceId})
  mappingLoading.value=true
  try{
    const response=await apiRequest<{site_id:string;launch_id:string;device_id:string;result:{items:SourceMapping[];has_more:boolean}}>(
      `/api/v2/integer/runtime/peer-source?${params}`,{signal:request.signal,coalesce:false})
    if(request!==mappingRead||request.signal.aborted||key!==scopeKey.value)return
    const result=response.result
    if(response.site_id!==props.siteId||response.launch_id!==props.launchId||response.device_id!==props.deviceId||!result
      ||!Array.isArray(result.items)||result.items.length>100||typeof result.has_more!=='boolean'
      ||result.items.some(row=>!row||typeof row.source_name!=='string'||!row.source_name.length||row.source_name.length>255
        ||typeof row.generation!=='string'||!/^[1-9][0-9]{0,18}$/.test(row.generation)||typeof row.current!=='boolean'
        ||!Number.isSafeInteger(row.binding_count)||row.binding_count<1))throw new Error('来源身份读回不一致')
    mappingRows.value=result.items;mappingMore.value=result.has_more
  }catch{
    if(request===mappingRead&&!request.signal.aborted)mappingError.value='未能核实当前设备的来源映射；请重新读取，不能认定尚未配对。'
  }finally{
    if(request===mappingRead){mappingRead=null;mappingLoading.value=false}
  }
}

function clear() {
  ++epoch;++fileSelection;controller?.abort();descriptor.value=null;unsaved.value=null;confirmed.value=false;busy.value=false;message.value='';error.value=''
  selectedAddress.value='';peerName.value=''
}
watch(scopeKey,clear,{flush:'sync'})
watch(mode,clear,{flush:'sync'})
watch(()=>props.retired,clear,{flush:'sync'})
watch(selectedAddress,()=>{confirmed.value=false},{flush:'sync'})
watch(peerName,()=>{confirmed.value=false},{flush:'sync'})
onBeforeUnmount(clear)
const review=computed(()=>mode.value==='bind' && descriptor.value?.review && typeof descriptor.value.review==='object'
  ? descriptor.value.review as {name?:string;kind?:string;addresses?:Record<string,string>} : null)
const localAddresses=computed(()=>props.addresses.filter(address=>address.role==='PRIMARY'||address.role==='BACKUP'))
const roleLabel=(role:string)=>role==='BACKUP'?'备用':'主'
const comparison=computed(()=>{
  if(!review.value)return null
  const {name,kind,addresses}=review.value
  const problems:string[]=[],missing:string[]=[]
  if(typeof name!=='string'||name!==props.name)problems.push('设备名称不一致')
  if(typeof kind!=='string'||kind!==props.kind)problems.push('设备类型不一致')
  if(!addresses||typeof addresses!=='object'||Array.isArray(addresses))return {problems:[...problems,'文件缺少有效管理地址'],missing}
  const remote=Object.entries(addresses)
  if(!remote.length||remote.some(([role,address])=>!['PRIMARY','BACKUP'].includes(role)||typeof address!=='string'||!address))
    return {problems:[...problems,'文件管理地址或角色不可识别'],missing}
  if(localAddresses.value.length!==props.addresses.length||new Set(localAddresses.value.map(address=>address.role)).size!==localAddresses.value.length)
    problems.push('本机设备管理地址角色不明确')
  let matched=false
  for(const [role,address] of remote){
    const local=localAddresses.value.find(item=>item.role===role)
    if(!local)missing.push(roleLabel(role)+'地址 '+address)
    else if(local.address!==address)problems.push(roleLabel(role)+'地址不一致')
    else matched=true
  }
  if(!matched)problems.push('没有同角色且相同的管理地址')
  return {problems,missing}
})
const localReviewKey=computed(()=>JSON.stringify([props.name,props.kind,props.addresses]))
watch(localReviewKey,()=>{
  confirmed.value=false
  if(!localAddresses.value.some(address=>String(address.address_id)===selectedAddress.value))selectedAddress.value=''
},{flush:'sync'})
const canRun=computed(()=>!props.retired&&confirmed.value&&!busy.value&&!unsaved.value&&(mode.value==='issue'?peerName.value.trim().length>0:
  mode.value==='accept'?!!descriptor.value&&localAddresses.value.some(address=>String(address.address_id)===selectedAddress.value):
  mode.value==='bind'?comparison.value!==null&&comparison.value.problems.length===0:
  localAddresses.value.length>0&&localAddresses.value.length===props.addresses.length&&new Set(localAddresses.value.map(address=>address.role)).size===localAddresses.value.length))
async function choose(event:Event) {
  const current=epoch,selection=++fileSelection
  descriptor.value=null;confirmed.value=false;error.value='';message.value=''
  const file=(event.target as HTMLInputElement).files?.[0]
  if(!file)return
  try{
    if(file.size>16384)throw new Error('请选择小型来源登记或设备配对文件，不是采集回传包。')
    const value=JSON.parse(await file.text())
    if(current!==epoch||selection!==fileSelection)return
    const kind=mode.value==='accept'?'netconsole-v2-peer-source':'netconsole-v2-peer-device-review'
    if(!value||typeof value!=='object'||value.kind!==kind||value.site_id!==props.siteId)throw new Error('文件用途或局点不一致。')
    descriptor.value=value
  }catch(cause){if(current===epoch&&selection===fileSelection)error.value=cause instanceof Error?cause.message:'文件读取失败。'}
}
async function savePending() {
  const pending=unsaved.value
  if(!pending)return
  const current=epoch,key=scopeKey.value
  const prefix=pending.action==='issue'?'来源已登记，但文件未保存。':'配对文件已生成，但未保存。'
  error.value='';message.value=''
  try{
    const action=getPlatformAdapter().saveV2PeerDescriptor
    if(!action)throw new Error('当前正式产品缺少原生文件保存能力。')
    const result=await action({siteId:props.siteId,launchId:props.launchId,descriptor:pending.descriptor})
    if(current!==epoch||scopeKey.value!==key||unsaved.value!==pending)return
    if(result.status==='saved'){
      unsaved.value=null
      message.value='登记文件已保存，请通过独立可信的电脑间传输交给对应设备。'
    }else{
      message.value=prefix
      if(result.status!=='cancelled')error.value=result.status==='exists'?'目标文件已存在，请选择另一个新文件。':'保存失败，请重新保存当前文件。'
    }
  }catch{
    if(current===epoch&&scopeKey.value===key){
      message.value=prefix;error.value='原生保存失败，请重新保存当前文件。'
    }
  }
}
async function retrySave(){
  if(!unsaved.value||busy.value)return
  const current=epoch;busy.value=true
  try{await savePending()}finally{if(current===epoch)busy.value=false}
}
async function run() {
  if(!canRun.value)return
  const current=epoch,key=scopeKey.value,action=mode.value
  const signal=(controller=new AbortController()).signal
  const body={confirmed:true,action,...(action==='issue'?{name:peerName.value.trim()}:
    action==='accept'?{descriptor:descriptor.value,device_id:props.deviceId,address_id:selectedAddress.value}:
      action==='bind'?{descriptor:descriptor.value,device_id:props.deviceId}:{device_id:props.deviceId})}
  invalidateMappings();busy.value=true;error.value='';message.value=''
  try{
    const params=new URLSearchParams({site_id:props.siteId,requested_launch_id:props.launchId})
    const response=await apiRequest<{site_id:string;launch_id:string;result:Descriptor}>(`/api/v2/integer/runtime/peer-source?${params}`,
      {method:'POST',body:JSON.stringify(body),signal,coalesce:false})
    if(signal.aborted||current!==epoch||scopeKey.value!==key)return
    if(String(response.site_id)!==props.siteId||response.launch_id!==props.launchId||!response.result)throw new Error('返回的局点或运行范围不一致。')
    const result=response.result
    if(action==='issue'||action==='describe'){
      if(result.kind!==(action==='issue'?'netconsole-v2-peer-source':'netconsole-v2-peer-device-review'))throw new Error('登记文件用途不一致。')
      unsaved.value={descriptor:result,action}
      confirmed.value=false
      await savePending()
    }else{
      if(result.status!==(action==='accept'?'registered':'bound'))throw new Error('登记结果未确认。')
      message.value=action==='accept'?'本机来源已登记并确认；可以正常开始采集。':'所选设备配对已保存；已有历史和身份未改写。'
    }
    confirmed.value=false
  }catch(cause){
    if(!signal.aborted&&current===epoch)error.value=action==='accept'?'来源登记结果未确认。可重试完全相同的登记文件、设备及管理地址；不同来源或地址不能覆盖已登记身份。':'操作结果未确认。请核对真实来源、局点及所选设备；已登记来源或历史不会自动改编号。存在冲突时请使用独立整站 Data 分析。'
  }finally{if(current===epoch)busy.value=false}
}
</script>
<template>
  <section class="peer-source-panel" aria-label="多电脑来源登记">
    <h3>多电脑来源登记与设备配对</h3>
    <p>主机先分配来源文件，尚未采集的新电脑接受该文件。已采集或身份冲突的电脑不能自动改编号。</p>
    <div aria-label="已登记来源映射">
      <button type="button" data-testid="peer-mappings-read" :disabled="busy||mappingLoading" @click="readMappings">{{mappingLoading?'读取中…':'读取当前设备的来源映射'}}</button>
      <p v-if="mappingError" role="alert">{{mappingError}}</p>
      <template v-if="mappingRows!==null">
        <p v-if="!mappingRows.length">已核实：当前设备暂无来源映射。</p>
        <ul v-else>
          <li v-for="(row,index) in mappingRows" :key="index">{{row.source_name}} · 第 {{row.generation}} 代 · {{row.current?'当前登记代次':'历史登记代次'}}（{{row.binding_count}} 项设备身份关联）</li>
        </ul>
        <p v-if="mappingMore">仅显示前 100 项映射；仍有其他映射未显示。</p>
        <p>以上只代表已持久化的设备来源身份关联，不证明来自本机或从机，也不代表管理地址、原始数据或回传任务已核实完成。</p>
      </template>
    </div>
    <p v-if="retired">设备已退役：保留已登记历史来源映射，只读核对，不进行新的来源登记或配对。</p>
    <template v-else>
    <label>操作
      <select v-model="mode" :disabled="busy||!!unsaved" aria-label="来源登记操作">
        <option value="issue">主机：分配从机来源</option>
        <option value="accept">从机：接受主机来源</option>
        <option value="describe">从机：导出当前设备配对文件</option>
        <option value="bind">主机：确认当前设备配对</option>
      </select>
    </label>
    <label v-if="mode==='issue'">从机真实名称 <input v-model="peerName" maxlength="200" placeholder="例如 现场测试电脑" :disabled="busy||!!unsaved" /></label>
    <template v-if="mode==='accept'||mode==='bind'">
      <label>选择已核实来源的登记文件 <input data-testid="peer-descriptor-file" type="file" accept=".json,application/json" :disabled="busy" @change="choose" /></label>
      <p v-if="descriptor">文件来源：{{ descriptor.name ?? descriptor.source_name }}</p>
    </template>
    <label v-if="mode==='accept'">本机采集设备管理地址
      <select v-model="selectedAddress" :disabled="busy"><option value="">请选择</option>
        <option v-for="address in localAddresses" :key="String(address.address_id)" :value="String(address.address_id)">{{ address.role==='BACKUP'?'备用':'主' }} {{ address.address }}</option>
      </select>
    </label>
    <div v-if="mode==='bind'&&review">
      <p>现场设备：{{ review.name }} · {{ review.kind }}</p>
      <p v-for="(address,role) in review.addresses" :key="role">{{ role==='BACKUP'?'备用':'主' }} {{ address }}</p>
      <p>本机已选设备：{{ name }} · {{ kind }}</p>
      <p v-for="address in addresses" :key="String(address.address_id)">{{ address.role==='BACKUP'?'备用':'主' }} {{ address.address }}</p>
      <p>请独立确认确实是同一业务设备；不会按编号或 IP 自动推断。若主机缺少该设备（如从机新增 FIT-AP），请先通过设备管理新增经核实的设备及管理地址，再选择该设备执行配对。</p>
      <ul v-if="comparison?.problems.length" role="alert" aria-label="配对资料不一致"><li v-for="problem in comparison.problems" :key="problem">{{ problem }}</li></ul>
      <p v-if="comparison?.missing.length" role="status">本机尚未登记：{{ comparison.missing.join('、') }}。可配对已匹配身份；涉及缺失地址的回传需先核实并补充该地址，不能自动代用其他地址。</p>
      <p v-if="comparison && !comparison.problems.length && !comparison.missing.length">名称、类型及文件中的管理地址角色均吻合，仍需人工确认真实设备身份。</p>
    </div>
    <label><input v-model="confirmed" type="checkbox" :disabled="busy||!!unsaved" /> 我已核实真实电脑身份、文件来源和本次操作。</label>
    <button type="button" :disabled="!canRun" data-testid="peer-source-confirm" @click="run">{{ busy?'处理中…':'确认执行' }}</button>
    <p v-if="unsaved">待保存来源：{{ unsaved.descriptor.name ?? unsaved.descriptor.source_name }}</p>
    <button v-if="unsaved" type="button" :disabled="busy" data-testid="peer-source-resave" @click="retrySave">重新保存当前文件</button>
    <p v-if="message" role="status">{{ message }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    </template>
  </section>
</template>
<style scoped>
.peer-source-panel { display:grid;gap:8px; }
.peer-source-panel h3,.peer-source-panel p { margin:0; }
.peer-source-panel label { display:flex;align-items:center;gap:8px;flex-wrap:wrap; }
</style>
