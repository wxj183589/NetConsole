<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerCatalogDevice, validIntegerId, type IntegerCatalogDevice, type IntegerCatalogDeviceDetail } from '../../api/v2IntegerCatalog'
import { cancelMeshBatch, startMeshBatch, type V2MeshBatchItemResult, type V2MeshBatchOperation, type V2MeshBatchResult } from '../../api/v2MeshBatch'
import { activeSiteContext } from '../../stores/siteContext'
import { getPlatformAdapter, getRuntimeConfig } from '../../platform/runtime'
import V2CollectionHistoryPanel from '../devices/V2CollectionHistoryPanel.vue'
import { getNativeMeshExactResult,getNativeMeshExactRaw,type ExactMeshResult,type ExactMeshResultTarget } from '../../api/v2NativeMrHistory'
import { wmeshReceivedUtc } from './nativeWmeshHistory'

const props = withDefaults(defineProps<{
  operation: V2MeshBatchOperation
  kind: 'ac' | 'mr'
  devices: readonly IntegerCatalogDevice[]
  runtimeMode: boolean
  disabled?: boolean
}>(), { disabled: false })
const emit = defineEmits<{ (event: 'finished', result: V2MeshBatchResult): void }>()
const selectedIds = ref<string[]>([])
const addressByDevice = ref<Record<string, string>>({})
const details = ref<Record<string, IntegerCatalogDeviceDetail>>({})
const items = ref<V2MeshBatchItemResult[]>([])
const historyTarget = ref<V2MeshBatchItemResult>()
const recoveryKey = ref('')
const resolving = ref(false), busy = ref(false), error = ref(''), feedback = ref('')
let generation = 0
let request: AbortController | undefined

const deviceOptions = computed(() => props.devices.filter(item => !item.retired && validIntegerId(String(item.device_id))))
const selectedDetails = computed(() => selectedIds.value.map(id => details.value[id]).filter(Boolean))
const historyScope = computed(() => {
  const binding = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  return binding && site && site.siteId === binding.siteId && site.revision === binding.launchId ? binding : undefined
})
const exactResult=ref<ExactMeshResult>(),exactError=ref(''),exactLoading=ref(false)
const rawPreview=ref(''),rawLoading=ref(false)
let evidenceRequest:AbortController|undefined,rawRequest:AbortController|undefined
const exactTarget=computed<ExactMeshResultTarget|undefined>(()=>{
  const scope=historyScope.value,item=historyTarget.value
  if(!scope||!item||!['observed','raw_only'].includes(item.status)||!validIntegerId(String(item.task_id))||
     !validIntegerId(String(item.session_id))||!item.raw_receipt_sha256||!/^[0-9a-f]{64}$/.test(item.raw_receipt_sha256)||
     (item.status==='observed'?typeof item.fact_count!=='number'||!Number.isSafeInteger(item.fact_count)||item.fact_count<1:item.fact_count!==null))return
  return {siteId:scope.siteId,launchId:scope.launchId,deviceId:item.device_id,addressId:item.address_id,address:item.address,role:item.role,
    operation:props.operation==='ac-mesh-link'?'AC_MESH_LINK':'MR_MESH_LINK',taskId:String(item.task_id),sessionId:String(item.session_id),
    receiptSha256:item.raw_receipt_sha256,outcome:item.status==='observed'?'OBSERVED':'RAW_ONLY',factCount:item.fact_count??null}
})
function resetEvidence(){
  evidenceRequest?.abort();rawRequest?.abort();evidenceRequest=rawRequest=undefined
  exactResult.value=undefined;exactError.value='';exactLoading.value=false;rawLoading.value=false;rawPreview.value=''
}
async function readBatchResult(){
  resetEvidence()
  const target=exactTarget.value
  if(!target){if(historyTarget.value)exactError.value='本批次尚无可精确核证的任务回执；可单独查询该设备历史。';return}
  const controller=evidenceRequest=new AbortController()
  exactLoading.value=true
  try{
    const result=await getNativeMeshExactResult(target,controller.signal)
    if(evidenceRequest===controller&&!controller.signal.aborted)exactResult.value=result
  }catch(cause){if(evidenceRequest===controller&&!controller.signal.aborted)exactError.value=String(cause)}
  finally{if(evidenceRequest===controller)exactLoading.value=false}
}
async function readBatchRaw(){
  const target=exactTarget.value,result=exactResult.value
  if(!target||!result||rawLoading.value)return
  rawRequest?.abort();const controller=rawRequest=new AbortController()
  rawPreview.value='';rawLoading.value=true;exactError.value=''
  try{
    const bytes=await getNativeMeshExactRaw(target,result.command.raw_sha256,controller.signal)
    if(rawRequest===controller&&!controller.signal.aborted){
      const limit=64*1024
      rawPreview.value=new TextDecoder().decode(bytes.slice(0,limit))+(bytes.length>limit?'\n【仅显示前64 KiB，完整原始响应已核证】':'')
    }
  }catch(cause){if(rawRequest===controller&&!controller.signal.aborted)exactError.value=String(cause)}
  finally{if(rawRequest===controller)rawLoading.value=false}
}
watch(historyTarget,()=>void readBatchResult(),{flush:'sync'})
watch([()=>historyScope.value?.siteId,()=>historyScope.value?.launchId],()=>{
  historyTarget.value=undefined;items.value=[];resetEvidence()
},{flush:'sync'})
onBeforeUnmount(resetEvidence)
const canStart = computed(() => props.runtimeMode && !props.disabled && !resolving.value && !busy.value
  && selectedIds.value.length > 0 && selectedIds.value.length <= 64
  && selectedIds.value.every(id => {
    const detail = details.value[id]
    const addressId = addressByDevice.value[id]
    return !!detail && !!addressId && detail.addresses.items.some(item => String(item.address_id) === addressId)
  }))

function addressesFor(deviceId: string) {
  return details.value[deviceId]?.addresses.items ?? []
}

function deviceName(deviceId: string) {
  return props.devices.find(item => String(item.device_id) === deviceId)?.name ?? deviceId
}

function clearSelectionState() {
  const kept = new Set(selectedIds.value)
  addressByDevice.value = Object.fromEntries(Object.entries(addressByDevice.value).filter(([id]) => kept.has(id)))
  details.value = Object.fromEntries(Object.entries(details.value).filter(([id]) => kept.has(id)))
  items.value = []
  historyTarget.value = undefined
  feedback.value = ''
}

function openHistory(item: V2MeshBatchItemResult) {
  if (item.status === 'observed' || item.status === 'raw_only') historyTarget.value = item
}

async function recover(item: V2MeshBatchItemResult): Promise<void> {
  if (item.status !== 'unconfirmed' || recoveryKey.value) return
  const key = `${item.device_id}:${item.address_id}`
  const adapter = getPlatformAdapter()
  if (!adapter.recoverV2NativeCollection) {
    feedback.value = '当前桌面未提供原生排空确认，请通过任务中心停止并核对。'
    return
  }
  recoveryKey.value = key
  try {
    const proof = await adapter.recoverV2NativeCollection({
      operation: props.operation, deviceId: item.device_id, addressId: item.address_id,
    })
    if (proof.status !== 'drained') {
      feedback.value = `${item.address} 仍未确认排空，禁止自动重试。`
      return
    }
    items.value = items.value.map(current => current === item ? { ...current, status: 'failed' as const } : current)
    feedback.value = `${item.address} 已确认上次采集排空；原 Task/Session/Raw 结果保持不变，可重新发起批量采集。`
  } finally {
    recoveryKey.value = ''
  }
}

async function loadSelectedDetails(ids: readonly string[]) {
  request?.abort()
  const controller = request = new AbortController()
  const revision = ++generation
  clearSelectionState()
  if (!ids.length) return
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!props.runtimeMode || !scope || !site || site.siteId !== scope.siteId || site.revision !== scope.launchId) return
  resolving.value = true; error.value = ''
  try {
    const loaded: Record<string, IntegerCatalogDeviceDetail> = {}
    for (let offset = 0; offset < ids.length; offset += 2) {
      const wave = ids.slice(offset, offset + 2)
      const results = await Promise.all(wave.map(async id => ({
        id,
        detail: await getIntegerCatalogDevice(scope.siteId, id, { signal: controller.signal }),
      })))
      if (controller.signal.aborted || revision !== generation) return
      for (const { id, detail } of results) {
        if (String(detail.site_id) !== scope.siteId || detail.launch_id !== scope.launchId
          || String(detail.device.device_id) !== id || detail.device.kind !== props.kind || detail.device.retired
          || detail.addresses.has_more || detail.addresses.items.some(item => !validIntegerId(String(item.address_id))
            || !['PRIMARY', 'BACKUP'].includes(item.role))) {
          throw new Error(`${deviceName(id)} 的管理地址目录不完整或范围变化`)
        }
        loaded[id] = detail
      }
    }
    details.value = loaded
    const nextAddresses = { ...addressByDevice.value }
    for (const id of ids) {
      const choices = loaded[id]?.addresses.items ?? []
      if (choices.length === 1) nextAddresses[id] = String(choices[0].address_id)
      else if (!choices.some(item => String(item.address_id) === nextAddresses[id])) delete nextAddresses[id]
    }
    addressByDevice.value = nextAddresses
  } catch (cause) {
    if (!controller.signal.aborted && revision === generation) error.value = String(cause)
  } finally {
    if (revision === generation) resolving.value = false
  }
}

async function collect() {
  if (!canStart.value) return
  const scope = getRuntimeConfig().integerPersistentReadOnly
  const site = activeSiteContext.value
  if (!scope || !site || site.siteId !== scope.siteId || site.revision !== scope.launchId) {
    error.value = '当前局点已变化，未提交 MESH 批次'
    return
  }
  const targets = selectedIds.value.map(deviceId => {
    const detail = details.value[deviceId]!
    const addressId = addressByDevice.value[deviceId]!
    const address = detail.addresses.items.find(item => String(item.address_id) === addressId)!
    return { device_id: deviceId, address_id: addressId, role: address.role as 'PRIMARY' | 'BACKUP', address: address.address }
  })
  busy.value = true; error.value = ''; feedback.value = ''; items.value = []
  try {
    const result = await startMeshBatch({ operation: props.operation, targets })
    if(historyScope.value?.siteId!==scope.siteId||historyScope.value?.launchId!==scope.launchId)return
    items.value = [...result.items]
    historyTarget.value = result.items.find(item => item.status === 'observed' || item.status === 'raw_only')
    emit('finished', result)
    feedback.value = result.status === 'completed'
      ? '批量采集完成；每个目标的 Raw / Facts / Tasks / History 由正式 owner 独立保留'
      : result.status === 'cancelled'
        ? result.items.length
          ? `已停止后续目标；已返回 ${result.items.length} 个目标各自的真实执行结果，请核对证据。`
          : '已取消，未提交任何 MESH 采集目标。'
      : result.status === 'unconfirmed'
        ? '批量存在未确认目标；不能确认其事实或排空，未自动重试'
        : '批量已返回逐目标结果；仅原始记录未确认结构化事实，请按目标核对证据'
  } catch (cause) {
    error.value = String(cause)
  } finally {
    busy.value = false
  }
}

async function cancel(): Promise<void> {
  if (!busy.value) return
  try {
    const result = await cancelMeshBatch()
    feedback.value = result.status === 'requested'
      ? '已请求停止后续目标；当前正在执行的目标完成后返回已落地证据。'
      : '当前批次已进入收尾，未发现可停止的后续目标。'
  } catch (cause) {
    error.value = String(cause)
  }
}

watch(selectedIds, ids => { void loadSelectedDetails(ids) }, { deep: true })
watch(() => props.devices, () => {
  const available = new Set(deviceOptions.value.map(item => String(item.device_id)))
  selectedIds.value = selectedIds.value.filter(id => available.has(id))
}, { deep: true })
</script>

<template>
  <section v-if="runtimeMode" class="mesh-batch-panel" data-testid="native-mesh-batch-panel">
    <div class="mesh-batch-heading">
      <div><strong>{{ operation === 'mr-mesh-link' ? 'MR Mesh-Link' : 'AC Mesh-Link' }} 多目标采集</strong><span>一次提交多个目标；由正式有界 Scheduler 负责跨设备并发，复用 native owner</span></div>
      <div class="mesh-batch-actions">
        <el-button type="primary" :loading="busy" :disabled="!canStart" data-testid="native-mesh-batch-start" @click="collect">提交批量采集</el-button>
        <el-button v-if="busy" data-testid="native-mesh-batch-cancel" @click="cancel">停止后续目标</el-button>
      </div>
    </div>
    <div class="mesh-batch-controls">
      <el-select v-model="selectedIds" multiple collapse-tags collapse-tags-tooltip :disabled="disabled || busy || resolving" placeholder="选择多个目标" data-testid="native-mesh-batch-devices">
        <el-option v-for="item in deviceOptions" :key="String(item.device_id)" :label="`${item.name} · ${item.device_id}`" :value="String(item.device_id)" />
      </el-select>
      <span v-if="resolving">正在读取所选目标的管理地址…</span>
      <span v-else-if="selectedIds.length">已选 {{ selectedIds.length }} 个目标</span>
    </div>
    <div v-if="selectedDetails.length" class="mesh-batch-targets">
      <div v-for="detail in selectedDetails" :key="String(detail.device.device_id)" class="mesh-batch-target">
        <span>{{ detail.device.name }} · {{ detail.device.device_id }}</span>
        <el-select v-model="addressByDevice[String(detail.device.device_id)]" :disabled="disabled || busy" placeholder="选择管理地址">
          <el-option v-for="address in detail.addresses.items" :key="String(address.address_id)" :label="`${address.role} ${address.address}`" :value="String(address.address_id)" />
        </el-select>
      </div>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert v-if="feedback" :title="feedback" type="info" :closable="false" />
    <div v-if="items.length" class="mesh-batch-results" data-testid="native-mesh-batch-results">
      <div class="mesh-batch-result-title">逐目标结果（Raw / Facts / Tasks / History 保持目标隔离）</div>
      <div v-for="item in items" :key="`${item.device_id}/${item.address_id}`" class="mesh-batch-result">
        <span>{{ deviceName(item.device_id) }} · {{ item.address }} · {{ item.role }} · Task {{ item.task_id ?? '—' }} · Session {{ item.session_id ?? '—' }} · Facts {{ item.fact_count ?? '—' }} · Raw {{ item.raw_receipt_sha256 ?? '—' }}</span>
        <el-tag :type="item.status === 'observed' ? 'success' : item.status === 'raw_only' ? 'warning' : 'danger'">{{ item.status }}</el-tag>
        <span v-if="item.reason==='target_changed'">管理地址或角色已变化，未继续采集</span>
        <span v-else-if="item.reason==='saved_credential_unavailable'">所选地址本机凭据不可用</span>
        <el-button v-if="item.status === 'observed' || item.status === 'raw_only'" link size="small" data-testid="native-mesh-batch-history" @click="openHistory(item)">查看本次采集结果</el-button>
        <el-button v-else-if="item.status === 'unconfirmed'" link size="small" data-testid="native-mesh-batch-recover" :disabled="recoveryKey !== ''" @click="recover(item)">确认该目标排空</el-button>
      </div>
    </div>
    <section v-if="historyTarget && historyScope" class="mesh-batch-history" data-testid="native-mesh-batch-history-panel">
      <h4>本次批次 · {{deviceName(historyTarget.device_id)}} · {{historyTarget.address}}（{{historyTarget.role==='BACKUP'?'备用':'主用'}}）</h4>
      <el-button size="small" :disabled="exactLoading" data-testid="native-mesh-batch-exact-refresh" @click="readBatchResult">读取本次核证结果</el-button>
      <p v-if="exactLoading" role="status">正在核对本次任务、原始响应及事实…</p>
      <el-alert v-if="exactError" :title="exactError" type="warning" :closable="false"/>
      <template v-if="exactResult">
        <p data-testid="native-mesh-batch-exact-summary">接收时间 {{wmeshReceivedUtc(exactResult.command.received_ns)}} ·
          {{exactResult.outcome==='RAW_ONLY'?'仅原始响应已核证，未确认结构化事实':`${exactResult.fact_count} 条已核证链路观察（非连接或切换事件）`}}</p>
        <ul v-if="exactResult.command.observations.length" data-testid="native-mesh-batch-exact-facts">
          <li v-for="row in exactResult.command.observations" :key="row.ordinal">
            {{row.peer_name||row.peer_mac}} · MAC {{row.peer_mac}} · {{row.reported_link_state}} · RSSI {{row.rssi??'未报告'}} ·
            <template v-if="'local_ap_name' in row">本端 {{row.local_ap_name}} · MAC {{row.local_mac}} · RX {{row.rx_packets}} / TX {{row.tx_packets}}</template>
            <template v-else>{{row.interface}} · {{row.radio_mode}} · 在线时长 {{row.reported_online_time}} · BSSID {{row.bssid}}</template>
          </li>
        </ul>
        <el-button size="small" :disabled="rawLoading" data-testid="native-mesh-batch-exact-raw" @click="readBatchRaw">回放本次核证原始响应</el-button>
        <pre v-if="rawPreview" class="mesh-batch-raw" data-testid="native-mesh-batch-exact-raw-preview">{{rawPreview}}</pre>
      </template>
      <h4>更多该设备历史（不限本批次）</h4>
      <V2CollectionHistoryPanel
        :key="`${operation}-${historyTarget.device_id}-${historyTarget.address_id}`"
        :site-id="historyScope.siteId" :launch-id="historyScope.launchId"
        :operation="operation === 'mr-mesh-link' ? 'MR_MESH_LINK' : 'AC_MESH_LINK'"
        :device-id="historyTarget.device_id" :address-id="historyTarget.address_id" :address-role="historyTarget.role" :auto-load="false" />
    </section>
  </section>
</template>

<style scoped>
.mesh-batch-panel{display:flex;flex-direction:column;gap:10px;padding:12px;border:1px solid var(--el-border-color-lighter);border-radius:8px;background:var(--el-fill-color-lighter)}
.mesh-batch-heading,.mesh-batch-controls,.mesh-batch-target,.mesh-batch-result{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.mesh-batch-heading{justify-content:space-between}.mesh-batch-actions{display:flex;gap:8px}.mesh-batch-heading strong{display:block}.mesh-batch-heading span,.mesh-batch-controls>span{font-size:12px;color:var(--el-text-color-secondary)}
.mesh-batch-controls .el-select{min-width:320px}.mesh-batch-targets,.mesh-batch-results{display:flex;flex-direction:column;gap:8px}.mesh-batch-target{justify-content:space-between;padding:8px;background:var(--el-bg-color);border-radius:6px}.mesh-batch-target .el-select{min-width:260px}.mesh-batch-result{justify-content:space-between;padding:8px;background:var(--el-bg-color);border-radius:6px}.mesh-batch-result-title{font-size:12px;color:var(--el-text-color-secondary)}
.mesh-batch-history ul{max-height:240px;overflow:auto}.mesh-batch-raw{max-height:300px;overflow:auto;white-space:pre-wrap;background:var(--el-fill-color-light);padding:10px}
</style>
