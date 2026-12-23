<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'

import {
  getV2CollectionHistory, getV2CollectionHistoryRaw, getV2CollectionHistoryRawEvidence, getV2ImportedMrMeshHistory,
  type V2CollectionHistoryItem, type V2CollectionHistoryOperation,
} from '../../api/v2CollectionHistory'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'

const props = defineProps<{
  siteId: IntegerWireId
  launchId: string
  operation: Extract<V2CollectionHistoryOperation, 'FIT_AP_OPTICAL' | 'SWITCH_LLDP' | 'AC_MESH_LINK' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_PORT_INVENTORY'>
  deviceId: IntegerWireId
  addressId: IntegerWireId
}>()

const items = ref<V2CollectionHistoryItem[]>([])
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const error = ref('')
const replaying = ref<string>()
const rawPreview = ref<{ taskId: string; bytes: number; text: string; truncated: boolean }>()
const imported = ref(false)
const importedCursor = ref<{observed_at_ns:string;task_id:string}|null>(null)
function localTime(ms:number) {
  const date=new Date(ms)
  return new Date(ms-date.getTimezoneOffset()*60000).toISOString().slice(0,16)
}
const now=Date.now()
const rangeStart=ref(localTime(now-23*3600000))
const rangeEnd=ref(localTime(now))
let epoch=0
let controller:AbortController|null=null
function reset() {
  ++epoch; controller?.abort(); imported.value=false; importedCursor.value=null; items.value=[]; rawPreview.value=undefined
  state.value='idle'; error.value=''; replaying.value=undefined
}
watch(()=>[props.siteId,props.launchId,props.operation,props.deviceId,props.addressId],reset,{flush:'sync'})
watch([rangeStart,rangeEnd],()=>{if(imported.value)reset()},{flush:'sync'})
onBeforeUnmount(reset)


function scope() {
  return {
    siteId: String(props.siteId), launchId: props.launchId,
    operation: props.operation, deviceId: String(props.deviceId), addressId: String(props.addressId),
  } as const
}

async function load() {
  reset(); const current=epoch
  state.value = 'loading'
  error.value = ''
  rawPreview.value = undefined
  try {
    const page = await getV2CollectionHistory(scope(), { limit: 20 })
    if(current!==epoch)return
    items.value = page.items
    state.value = 'ready'
  } catch (cause) {
    if(current!==epoch)return
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : '统一采集历史读取失败'
  }
}

async function loadImported(next=false) {
  if(props.operation!=='AC_MESH_LINK')return
  const cursor=next ? importedCursor.value : null
  if(next&&!cursor)return
  const start=Date.parse(rangeStart.value),end=Date.parse(rangeEnd.value)
  if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>86400000) {
    state.value='error';error.value='请选择有效的 24 小时以内时间范围。';return
  }
  reset(); imported.value=true; state.value='loading'
  const current=epoch,key=scope(),signal=(controller=new AbortController()).signal
  const lower=BigInt(start)*1000000n,upper=BigInt(end)*1000000n
  try {
    const page=await getV2ImportedMrMeshHistory({...key,operation:'AC_MESH_LINK'},
      {afterObservedAtNs:cursor?.observed_at_ns??String(lower),beforeObservedAtNs:String(upper),afterTaskId:cursor?.task_id,signal})
    if(current!==epoch||signal.aborted)return
    if(page.evidence!=='MACHINE_RETURN_RECONCILED'||page.operation!=='AC_MESH_LINK'||String(page.site_id)!==key.siteId||page.launch_id!==key.launchId
        ||String(page.device_id)!==key.deviceId||String(page.address_id)!==key.addressId||!Array.isArray(page.items)||page.items.length>16
        ||page.items.some(row=>row.operation!=='AC_MESH_LINK'||String(row.site_id)!==key.siteId||String(row.device_id)!==key.deviceId||String(row.address_id)!==key.addressId
          ||row.outcome!=='OBSERVED'||!row.raw_locator?.startsWith('machine-transfer/')||!row.raw_receipt_sha256||!/^[0-9a-f]{64}$/.test(row.raw_receipt_sha256)))
      throw new Error('AC 回传记录范围或证据不一致。')
    const mark=page.next_cursor
    if(mark!==null&&(!/^[1-9][0-9]{0,18}$/.test(mark.task_id)||!/^[1-9][0-9]{0,18}$/.test(mark.observed_at_ns)
        ||BigInt(mark.observed_at_ns)<lower||BigInt(mark.observed_at_ns)>=upper
        ||(cursor&&(BigInt(mark.observed_at_ns)<BigInt(cursor.observed_at_ns)||(mark.observed_at_ns===cursor.observed_at_ns&&BigInt(mark.task_id)<=BigInt(cursor.task_id))))))
      throw new Error('AC 回传分页游标不一致。')
    items.value=page.items;importedCursor.value=mark;state.value='ready'
  } catch(cause) {
    if(current!==epoch||signal.aborted)return
    error.value=cause instanceof Error?cause.message:'AC 回传历史不可读。';state.value='error'
  }
}

async function replay(item: V2CollectionHistoryItem) {
  const current=epoch; const peer=imported.value
  replaying.value = item.task_id
  error.value = ''
  try {
    const payload = peer ? await getV2CollectionHistoryRawEvidence({siteId:String(props.siteId),launchId:props.launchId},item.task_id,item.raw_receipt_sha256??'',undefined,
      {deviceId:String(props.deviceId),addressId:String(props.addressId),operation:'AC_MESH_LINK'}) : await getV2CollectionHistoryRaw(
      { siteId: String(props.siteId), launchId: props.launchId }, item.task_id,
    )
    if(current!==epoch||!items.value.includes(item))return
    const previewBytes = payload.slice(0, 8192)
    rawPreview.value = {
      taskId: item.task_id, bytes: payload.byteLength,
      text: new TextDecoder().decode(previewBytes), truncated: payload.byteLength > previewBytes.byteLength,
    }
  } catch (cause) {
    if(current!==epoch)return
    error.value = cause instanceof Error ? cause.message : 'Raw 历史证据读取失败'
  } finally {
    if(current===epoch)replaying.value = undefined
  }
}
</script>

<template>
  <section class="collection-history" :aria-label="`${operation} 统一采集历史`">
    <h4>统一采集历史</h4>
    <button type="button" :disabled="state === 'loading'" @click="load">
      {{ state === 'loading' ? '读取中…' : '读取 Tasks / History' }}
    </button>
    <template v-if="operation === 'AC_MESH_LINK'">
      <label>回传历史开始 <input v-model="rangeStart" type="datetime-local" aria-label="回传历史开始" /></label>
      <label>回传历史结束 <input v-model="rangeEnd" type="datetime-local" aria-label="回传历史结束" /></label>
      <button type="button" data-testid="imported-ac-mesh-history" :disabled="state === 'loading'" @click="loadImported()">读取其他电脑回传 AC Mesh-Link 历史</button>
      <p v-if="imported && state === 'ready'">已核对回传原始命令回显及事实；每页检查 16 个历史任务。</p>
      <button v-if="imported && importedCursor" type="button" @click="loadImported(true)">下一页</button>
    </template>
    <p v-if="state === 'error'" role="alert">{{ error }}</p>
    <p v-else-if="state === 'ready' && !items.length" role="status">暂无已索引的历史任务。</p>
    <table v-else-if="items.length">
      <thead><tr><th>Task</th><th>结果</th><th>Facts</th><th>观测时间</th><th>证据</th></tr></thead>
      <tbody>
        <tr v-for="item in items" :key="item.task_id">
          <td>{{ item.task_id }}</td><td>{{ item.outcome }}</td><td>{{ item.fact_count ?? '—' }}</td><td>{{ item.observed_at_ns }}</td>
          <td><button type="button" :disabled="replaying === item.task_id" @click="replay(item)">{{ replaying === item.task_id ? '读取中…' : '回放 Raw' }}</button></td>
        </tr>
      </tbody>
    </table>
    <pre v-if="rawPreview" data-testid="collection-history-raw">Task {{ rawPreview.taskId }} · {{ rawPreview.bytes }} bytes{{ rawPreview.truncated ? ' · 仅显示前 8192 bytes' : '' }}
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
