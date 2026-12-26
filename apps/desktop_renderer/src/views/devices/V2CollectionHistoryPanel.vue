<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  getV2CollectionHistory, getV2CollectionHistoryRawEvidence, getV2ImportedMrMeshHistory, getV2ImportedResourceHistory,
  type V2CollectionHistoryItem, type V2CollectionHistoryOperation, type V2ImportedResourceHistoryItem,
} from '../../api/v2CollectionHistory'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import GroundNativeMrHistory from '../../components/ground-unattended/GroundNativeMrHistory.vue'
import type { MrHistoryTarget } from '../../api/v2NativeMrHistory'
import { downloadBackendResource } from '../../platform/runtime'

const props = withDefaults(defineProps<{
  siteId: IntegerWireId
  launchId: string
  operation: Extract<V2CollectionHistoryOperation, 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'MR_MESH_LINK' | 'AC_MESH_LINK' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY'>
  deviceId: IntegerWireId
  addressId: IntegerWireId
  addressRole?: string
  autoLoad?: boolean
}>(), { autoLoad: false })

const items = ref<V2CollectionHistoryItem[]>([])
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const error = ref('')
const replaying = ref<string>()
const rawSaving = ref<string>()
const rawSaveNotice = ref('')
const rawPreview = ref<{ taskId: string; bytes: number; text: string; truncated: boolean }>()
const imported = ref(false)
const sourceChoice=ref("")
const returnedSources=ref<Array<{source_id:string;name:string}>>([])
const peerRows=ref<V2ImportedResourceHistoryItem[]>([])
const importedCursor = ref<{observed_at_ns:string;task_id:string}|null>(null)
const formalCursor = ref<{observed_at_ns:string;task_id:string}|null>(null)
const labels:Record<string,string>={
  interface:'接口',interface_name:'接口',status:'状态',rx_dbm:'接收光功率(dBm)',tx_dbm:'发送光功率(dBm)',
  name:'名称',ap_name:'AP 名称',mac:'MAC',mac_address:'MAC',ip:'IP 地址',ip_address:'IP 地址',online:'在线',
  local_interface:'本端接口',neighbor_sysname:'邻居设备',neighbor_interface:'邻居接口',management_address:'邻居管理地址',
  updated_at:'原处理时间（非设备回显）',collected_at:'采集时间',description:'描述',speed:'速率',duplex:'双工',model:'型号',serial_number:'序列号',
}
function displayField(field:string|number) { return labels[String(field)]??String(field) }
const operationLabels:Record<string,string>={
  MR_MESH_LINK:'MR Mesh-Link',AC_MESH_LINK:'AC Mesh-Link',FIT_AP_OPTICAL:'FIT-AP 光衰',
  SWITCH_LLDP:'交换机 LLDP',SWITCH_PORT_INVENTORY:'交换机端口',AC_FIT_AP_RESOURCES:'AC/FIT-AP 资源',
}
const operationLabel=computed(()=>operationLabels[props.operation]??props.operation)
function localTime(ms:number) {
  const date=new Date(ms)
  return new Date(ms-date.getTimezoneOffset()*60000).toISOString().slice(0,16)
}
const now=Date.now()
const rangeStart=ref(localTime(now-23*3600000))
const rangeEnd=ref(localTime(now))
const meshMode=ref<'local'|'peer'|null>(null)
const meshTarget=computed<MrHistoryTarget|undefined>(()=>{
  const role=props.addressRole,start=Date.parse(rangeStart.value),end=Date.parse(rangeEnd.value)
  if(!['AC_MESH_LINK','MR_MESH_LINK'].includes(props.operation)||(role!=='PRIMARY'&&role!=='BACKUP')||!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>31*86400000)return undefined
  return {siteId:String(props.siteId),launchId:props.launchId,deviceId:String(props.deviceId),addressId:String(props.addressId),
          role,from:new Date(start).toISOString(),before:new Date(end).toISOString()}
})
function openMeshMode(mode:'local'|'peer'){if(meshTarget.value){reset();meshMode.value=mode}}

let epoch=0
let controller:AbortController|null=null
function reset(keepSources=false) {
  meshMode.value=null
  if(!keepSources){sourceChoice.value='';returnedSources.value=[]}
  peerRows.value=[]
  ++epoch; controller?.abort(); imported.value=false; importedCursor.value=null; formalCursor.value=null; items.value=[]; rawPreview.value=undefined
  state.value='idle'; error.value=''; replaying.value=undefined; rawSaving.value=undefined; rawSaveNotice.value=''
}
watch(()=>[props.siteId,props.launchId,props.operation,props.deviceId,props.addressId,props.addressRole],()=>reset(),{flush:'sync'})
watch([rangeStart,rangeEnd],()=>{if(imported.value||meshMode.value)reset()},{flush:'sync'})
onBeforeUnmount(()=>reset())


function scope() {
  return {
    siteId: String(props.siteId), launchId: props.launchId,
    operation: props.operation, deviceId: String(props.deviceId), addressId: String(props.addressId),
  } as const
}

async function load(next=false) {
  const cursor=next?formalCursor.value:null
  if(next&&!cursor)return
  reset(); formalCursor.value=cursor; const current=epoch
  state.value = 'loading'
  error.value = ''
  rawPreview.value = undefined
  try {
    const page = await getV2CollectionHistory(scope(), {
      ...(cursor?{afterObservedAtNs:cursor.observed_at_ns,afterTaskId:cursor.task_id}:{}), limit: 20,
    })
    if(current!==epoch)return
    const idText=(value:unknown):string|null=>typeof value==='number'&&Number.isSafeInteger(value)&&value>0?String(value):typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n?value:null
    if(page.evidence!=='COMMITTED_RAW_AND_CURRENT_INDEX'||String(page.site_id)!==scope().siteId||page.launch_id!==scope().launchId
      ||page.operation!==scope().operation||String(page.device_id??'')!==String(scope().deviceId??'')
      ||String(page.address_id??'')!==String(scope().addressId??'')||!Array.isArray(page.items)||page.items.length>20
      ||page.items.some(row=>row.operation!==scope().operation||String(row.site_id)!==scope().siteId
        ||String(row.device_id??'')!==String(scope().deviceId??'')||String(row.address_id??'')!==String(scope().addressId??'')
        ||!idText(row.task_id)||!idText(row.observed_at_ns))) throw new Error('统一采集历史范围或证据不一致。')
    let previous=cursor?BigInt(cursor.observed_at_ns):0n
    let previousTask=cursor?BigInt(cursor.task_id):0n
    for(const row of page.items){
      const observed=BigInt(row.observed_at_ns),task=BigInt(row.task_id)
      if(observed<previous||observed===previous&&task<=previousTask)throw new Error('统一采集历史分页顺序不一致。')
      previous=observed;previousTask=task
    }
    if(page.next_cursor!=null&&(!idText(page.next_cursor.observed_at_ns)||!idText(page.next_cursor.task_id))) throw new Error('统一采集历史游标不一致。')
    items.value = page.items
    formalCursor.value = page.next_cursor ?? null
    state.value = 'ready'
  } catch (cause) {
    if(current!==epoch)return
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : '统一采集历史读取失败'
  }
}

onMounted(() => { if (props.autoLoad) void load() })

async function loadImported(next=false) {
  const mesh=props.operation==='AC_MESH_LINK'||props.operation==='MR_MESH_LINK'
  const meshOperation=props.operation==='AC_MESH_LINK'?'AC_MESH_LINK':'MR_MESH_LINK'
  const mrRole=props.operation==='MR_MESH_LINK' ? props.addressRole : undefined
  if (props.operation==='MR_MESH_LINK' && mrRole!=='PRIMARY' && mrRole!=='BACKUP') {
    reset(); state.value='error'; error.value='无法确认管理地址角色，未读取回传历史。'; return
  }
  const cursor=next ? importedCursor.value : null
  if(next&&!cursor)return
  const start=Date.parse(rangeStart.value),end=Date.parse(rangeEnd.value)
  if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>86400000) {
    state.value='error';error.value='请选择有效的 24 小时以内时间范围。';return
  }
  const previousPage=cursor ? { items:items.value, peerRows:peerRows.value } : null
  reset(true); imported.value=true; state.value='loading'
  const current=epoch,key=scope(),signal=(controller=new AbortController()).signal
  const lower=BigInt(start)*1000000n,upper=BigInt(end)*1000000n
  try {
    const range={afterObservedAtNs:cursor?.observed_at_ns??String(lower),beforeObservedAtNs:String(upper),afterTaskId:cursor?.task_id,signal}
    const page=mesh ? await getV2ImportedMrMeshHistory({...key,operation:meshOperation,...(mrRole==='PRIMARY'||mrRole==='BACKUP'?{role:mrRole}:{})},range) : await getV2ImportedResourceHistory(key,{...range,sourceId:sourceChoice.value||undefined})
    if(current!==epoch||signal.aborted)return
    if(page.evidence!==(mesh?'MACHINE_RETURN_RECONCILED':'MACHINE_RESOURCE_RETURN_RECONCILED')||page.operation!==key.operation||String(page.site_id)!==key.siteId||page.launch_id!==key.launchId
        ||String(page.device_id)!==key.deviceId||String(page.address_id)!==key.addressId||mrRole&&(!('role' in page)||page.role!==mrRole)||!Array.isArray(page.items)||page.items.length>16
        ||page.items.some(row=>row.operation!==key.operation||String(row.site_id)!==key.siteId||String(row.device_id)!==key.deviceId||String(row.address_id)!==key.addressId
          ||mrRole&&row.role!==mrRole||row.outcome!=='OBSERVED'||!row.raw_locator?.startsWith('machine-transfer/')||!row.raw_receipt_sha256||!/^[0-9a-f]{64}$/.test(row.raw_receipt_sha256)))
      throw new Error('回传记录范围或证据不一致。')
    let previousObserved=cursor?BigInt(cursor.observed_at_ns):lower
    let previousTask=cursor?BigInt(cursor.task_id):undefined
    for(const row of page.items){
      if(!/^[1-9][0-9]{0,18}$/.test(row.observed_at_ns)||BigInt(row.observed_at_ns)>9223372036854775807n
          ||!/^[1-9][0-9]{0,18}$/.test(row.task_id)||BigInt(row.task_id)>9223372036854775807n)throw new Error('回传记录时间或任务身份无效。')
      const observed=BigInt(row.observed_at_ns),task=BigInt(row.task_id)
      if(observed<lower||observed>=upper||previousTask!==undefined&&(observed<previousObserved||observed===previousObserved&&task<=previousTask))
        throw new Error('回传记录超出所选时间窗或分页顺序不一致。')
      previousObserved=observed;previousTask=task
    }
    const mark=page.next_cursor
    if(mark!==null&&(!/^[1-9][0-9]{0,18}$/.test(mark.task_id)||BigInt(mark.task_id)>9223372036854775807n
        ||!/^[1-9][0-9]{0,18}$/.test(mark.observed_at_ns)||BigInt(mark.observed_at_ns)>9223372036854775807n
        ||BigInt(mark.observed_at_ns)<lower||BigInt(mark.observed_at_ns)>=upper
        ||(cursor&&(BigInt(mark.observed_at_ns)<BigInt(cursor.observed_at_ns)||(mark.observed_at_ns===cursor.observed_at_ns&&BigInt(mark.task_id)<=BigInt(cursor.task_id))))))
      throw new Error('AC 回传分页游标不一致。')
    if('sources' in page) {
      if(!Array.isArray(page.sources)||page.sources.length>16||page.sources.some(source=>typeof source.name!=='string'||!source.name||source.name.length>255||!/^[1-9][0-9]{0,18}$/.test(source.source_id)))
        throw new Error('回传来源无效。')
      const sources=[...returnedSources.value]
      for(const source of page.sources) {
        const existing=sources.find(row=>row.source_id===source.source_id)
        if(existing&&existing.name!==source.name)throw new Error('回传来源变化，请重新打开。')
        if(!existing)sources.push(source)
      }
      if(page.items.some(row=>!Array.isArray(row.observations)||row.observations.length!==row.fact_count||
        !page.sources.some(source=>source.source_id===row.source_id&&source.name===row.source_name)||
        !/^[1-9][0-9]{0,18}$/.test(row.capture_at_ns)||
        (sourceChoice.value&&row.source_id!==sourceChoice.value)||
        !['COMMITTED_FACTS_NATIVE_RAW_REPARSED','COMMITTED_FACTS_RAW_UNREPARSED','ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX'].includes(row.resource_evidence)))
        throw new Error('回传事实证据不一致。')
      returnedSources.value=sources
      peerRows.value=page.items
    }
    items.value=page.items;importedCursor.value=mark;state.value='ready'
  } catch(cause) {
    if(current!==epoch||signal.aborted)return
    error.value=cause instanceof Error?cause.message:'AC 回传历史不可读。'
    if(previousPage){
      items.value=previousPage.items;peerRows.value=previousPage.peerRows;importedCursor.value=cursor
    }
    state.value='error'
  }
}

async function replay(item: V2CollectionHistoryItem) {
  const current=epoch; const peer=imported.value
  replaying.value = item.task_id
  error.value = ''
  try {
    if (!item.raw_receipt_sha256) throw new Error('未登记 Raw 收据摘要，不读取该证据。')
    const payload = await getV2CollectionHistoryRawEvidence({siteId:String(props.siteId),launchId:props.launchId},item.task_id,item.raw_receipt_sha256,undefined,
      peer ? {deviceId:String(props.deviceId),addressId:String(props.addressId),operation:props.operation} : undefined)
    if(current!==epoch||!items.value.includes(item))return
    const previewText = decodeV2HistoryRawText(payload)
    rawPreview.value = {
      taskId: item.task_id, bytes: payload.byteLength,
      text: previewText.slice(0, 8192), truncated: previewText.length > 8192,
    }
  } catch (cause) {
    if(current!==epoch)return
    error.value = cause instanceof Error ? cause.message : 'Raw 历史证据读取失败'
  } finally {
    if(current===epoch)replaying.value = undefined
  }
}

async function saveRaw(item: V2CollectionHistoryItem) {
  const current=epoch
  if(imported.value||!items.value.includes(item)||!item.raw_receipt_sha256||rawSaving.value)return
  rawSaving.value=item.task_id; rawSaveNotice.value=''; error.value=''
  try {
    const result=await downloadBackendResource({
      apiPath:'/api/v2/integer/collection-history/'+encodeURIComponent(item.task_id)+'/raw',
      query:{site_id:String(props.siteId),requested_launch_id:props.launchId},
      suggestedName:'netconsole-v2-task-'+item.task_id+'.raw',
      filters:[{name:'V2 Raw 文件',extensions:['raw']}],
    })
    if(current!==epoch)return
    if(result.status==='saved')rawSaveNotice.value='Raw 已保存。'
    else if(result.status==='started')rawSaveNotice.value='浏览器已开始下载。'
    else if(result.status==='failed')error.value=result.error||'Raw 保存失败，可重试。'
  } catch(cause) {
    if(current===epoch)error.value=cause instanceof Error?cause.message:'Raw 保存失败，可重试。'
  } finally {
    if(current===epoch)rawSaving.value=undefined
  }
}
</script>

<template>
  <section class="collection-history" :aria-label="`${operation} 统一采集历史`">
    <h4>统一采集历史</h4>
    <button type="button" :disabled="state === 'loading'" @click="load()">
      {{ state === 'loading' ? '读取中…' : '读取 Tasks / History' }}
    </button>
    <div class="peer-history-controls">
      <label>回传历史开始 <input v-model="rangeStart" type="datetime-local" aria-label="回传历史开始" /></label>
      <label>回传历史结束 <input v-model="rangeEnd" type="datetime-local" aria-label="回传历史结束" /></label>
      <label v-if="operation !== 'AC_MESH_LINK' && returnedSources.length">回传来源（本窗口已核对来源）
        <select v-model="sourceChoice" @change="loadImported()" :disabled="state === 'loading'"><option value="">全部来源</option>
          <option v-for="source in returnedSources" :key="source.source_id" :value="source.source_id">{{ source.name }}</option>
        </select>
      </label>
      <template v-if="['AC_MESH_LINK','MR_MESH_LINK'].includes(operation) && addressRole">
        <button type="button" :data-testid="operation === 'AC_MESH_LINK' ? 'ac-complete-local-history' : 'mr-complete-local-history'" :disabled="!meshTarget" @click="openMeshMode('local')">本机选定接收时间窗观测</button>
        <button type="button" :data-testid="operation === 'AC_MESH_LINK' ? 'ac-complete-peer-history' : 'mr-complete-peer-history'" :disabled="!meshTarget" @click="openMeshMode('peer')">回传选定接收时间窗观测</button>
      </template>
      <button type="button" :data-testid="operation === 'AC_MESH_LINK' ? 'imported-ac-mesh-history' : operation === 'MR_MESH_LINK' ? 'imported-mr-mesh-history' : 'imported-resource-history'" :disabled="state === 'loading'" @click="loadImported()">读取其他电脑回传历史</button>
      <p v-if="imported && state === 'ready'">已核对回传原始命令回显及事实；每页检查 16 个历史任务，未枚举后续页不得当作完整范围。</p>
      <button v-if="imported && importedCursor" type="button" data-testid="collection-history-imported-next" @click="loadImported(true)">下一页</button>
      <button v-if="!imported && formalCursor" type="button" data-testid="collection-history-next" :disabled="state === 'loading'" @click="load(true)">下一页</button>
    </div>
    <GroundNativeMrHistory v-if="meshMode && meshTarget" :key="meshMode" :target="meshTarget" :focused="null" :ac="operation === 'AC_MESH_LINK'" :peer="meshMode==='peer'" />
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="rawSaveNotice" role="status">{{ rawSaveNotice }}</p>
    <p v-else-if="state === 'ready' && !items.length" role="status">{{ imported ? '本页暂无匹配来源的已核对回传任务。' : '暂无已索引的历史任务。' }}</p>
    <table v-else-if="items.length">
      <thead><tr><th>语义</th><th>Task</th><th>Session</th><th>结果</th><th>Facts</th><th>Raw receipt SHA-256</th><th>观测时间</th><th>证据</th></tr></thead>
      <tbody>
        <tr v-for="item in items" :key="item.task_id">
          <td>{{ operationLabel }}</td><td>{{ item.task_id }}</td><td>{{ item.session_id }}</td><td>{{ item.outcome }}</td><td>{{ item.fact_count ?? '—' }}</td><td>{{ item.raw_receipt_sha256 ?? '—' }}</td><td>{{ item.observed_at_ns }}</td>
          <td><button type="button" :disabled="replaying === item.task_id || !item.raw_receipt_sha256" @click="replay(item)">{{ replaying === item.task_id ? '读取中…' : '回放 Raw' }}</button>
            <button v-if="!imported" type="button" :disabled="rawSaving !== undefined || !item.raw_receipt_sha256" @click="saveRaw(item)">{{ rawSaving === item.task_id ? '保存中…' : '保存 Raw' }}</button>
          </td>
        </tr>
      </tbody>
    </table>
    <details v-for="row in peerRows" :key="`peer-${row.task_id}`">
      <summary>{{ row.source_name }} · {{ row.resource_evidence === 'COMMITTED_FACTS_NATIVE_RAW_REPARSED' ? '已提交业务事实（原始回显重新解析一致）' : row.resource_evidence === 'COMMITTED_FACTS_RAW_UNREPARSED' ? '已提交历史事实（旧 V2 原始格式不可重新解析）' : '原始回显重新解析（非历史事实表）' }} · {{ new Date(Number(BigInt(row.capture_at_ns)/1000000n)).toLocaleString() }}</summary>
      <p v-if="!row.observations.length">原始回显确认零条观察。</p>
      <dl v-for="(observation,index) in row.observations" :key="index">
        <template v-for="(value,field) in observation" :key="field"><dt>{{ displayField(field) }}</dt><dd>{{ value === true ? '是' : value === false ? '否' : value ?? '未报告' }}</dd></template>
      </dl>
    </details>
    <pre v-if="rawPreview" data-testid="collection-history-raw">Task {{ rawPreview.taskId }} · {{ rawPreview.bytes }} bytes{{ rawPreview.truncated ? ' · 仅显示前 8192 个字符' : '' }}
{{ rawPreview.text }}</pre>
  </section>
</template>

<style scoped>
.collection-history { display: grid; gap: 8px; margin-top: 12px; }
.collection-history h4 { margin: 0; }
.collection-history table { width: 100%; border-collapse: collapse; }
.collection-history th, .collection-history td { padding: 6px; border-bottom: 1px solid var(--el-border-color); text-align: left; }
.collection-history pre { max-height: 220px; overflow: auto; padding: 8px; white-space: pre-wrap; background: var(--el-fill-color-light); }
</style>
