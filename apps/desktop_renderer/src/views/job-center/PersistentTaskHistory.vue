<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref } from 'vue'
import { getRuntimeConfig,downloadBackendResource } from '../../platform/runtime'
import { apiErrorDetail } from '../../api/client'
import { readPersistedTaskHistory, readExactSwitchHistory, taskHistoryOperations, taskHistoryStates, taskHistoryTimeKinds, type TaskHistoryTimeKind, type PersistedTaskRow, type TaskHistoryTarget, type ExactPortHistory } from '../../api/v2PersistentTaskHistory'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import { scopedDeviceArchiveRoute } from '../devices/deviceInventoryIdentity'

const props = defineProps<{siteId: string; launchId: string; copyReadonly?:boolean}>()
const operation = ref<keyof typeof taskHistoryOperations | ''>('')
const state = ref<keyof typeof taskHistoryStates | ''>('')
const timeKind = ref<TaskHistoryTimeKind | ''>('')
const target = ref<TaskHistoryTarget>()
const targetLabel = ref('')
const fromLocal = ref('')
const beforeLocal = ref('')
const unknownTimeCount = ref(0)
const rows = ref<PersistedTaskRow[]>([])
const next = ref<IntegerWireId | null>(null)
const cursors = ref<(IntegerWireId | null)[]>([null])
const loaded = ref(false)
const loading = ref(false)
const error = ref('')
const savingRaw=ref(''),rawNotice=ref('')
const portHistory=ref<ExactPortHistory>(),portError=ref(''),portLoading=ref(false)
let portRequest:AbortController|undefined
function clearPortHistory(){portRequest?.abort();portRequest=undefined;portHistory.value=undefined;portError.value='';portLoading.value=false}
let generation=0
let active: AbortController | undefined
function reset() {
  clearPortHistory();generation++;savingRaw.value=rawNotice.value=''
  active?.abort()
  active = undefined
  rows.value = []; next.value = null; cursors.value = [null]
  loading.value = false; loaded.value = false; error.value = ''; unknownTimeCount.value = 0
}
function selectedTime() {
  if (!timeKind.value) return undefined
  // A local calendar entry is explicitly interpreted using the workstation's
  // local zone. Send an absolute UTC time, never an unqualified date string.
  const from=new Date(fromLocal.value),before=new Date(beforeLocal.value)
  if (!Number.isFinite(from.getTime()) || !Number.isFinite(before.getTime()) || from>=before)
    throw Error('请选择有效的开始和结束时间，结束必须晚于开始。')
  return {kind:timeKind.value,from:from.toISOString(),before:before.toISOString()}
}
async function query(cursor:IntegerWireId | null, direction:'first'|'next'|'previous') {
  clearPortHistory();generation++;rawNotice.value='';savingRaw.value=''
  active?.abort()
  const controller = new AbortController()
  active = controller
  loading.value = true
  error.value = ''
  try {
    const page = await readPersistedTaskHistory(props,{operation:operation.value,state:state.value,cursor,signal:controller.signal,time:selectedTime(),target:target.value})
    if (active !== controller) return
    rows.value = page.items
    next.value = page.next_cursor
    unknownTimeCount.value = page.unknown_time_count
    loaded.value = true
    if (direction === 'first') cursors.value = [null]
    else if (direction === 'next') cursors.value.push(cursor)
    else cursors.value.pop()
  } catch (cause) {
    if (active === controller && !controller.signal.aborted) {
      rows.value = []; next.value = null; loaded.value = false
      unknownTimeCount.value = 0
      error.value = apiErrorDetail(cause).message || (cause instanceof Error ? cause.message : '历史任务读取失败，请重新查询。')
    }
  } finally {
    if (active === controller) loading.value = false
  }
}
function selectTarget(row:PersistedTaskRow, exactAddress:boolean) {
  if(loading.value||!rows.value.includes(row)||row.device_id===null||exactAddress&&(row.address_id===null||row.role===null))return
  target.value={deviceId:row.device_id,...(exactAddress?{addressId:row.address_id!,role:row.role!}:{})}
  targetLabel.value=(row.device_name||'所选历史设备')+(exactAddress?' · '+(row.current_address||'历史管理地址')+' · '+(row.role==='BACKUP'?'备用':'主用'):'（全部管理地址）')
  reset();void query(null,'first')
}
function clearTarget(){target.value=undefined;targetLabel.value='';reset();void query(null,'first')}
async function openPortHistory(row:PersistedTaskRow) {
  if(props.copyReadonly||loading.value||!rows.value.includes(row))return
  clearPortHistory();const request=portRequest=new AbortController()
  portLoading.value=true
  try {
    const result=await readExactSwitchHistory(props,row,request.signal)
    if(portRequest===request&&!request.signal.aborted)portHistory.value=result
  } catch {if(portRequest===request&&!request.signal.aborted)portError.value=row.operation==='SWITCH_LLDP'?'所选任务的 LLDP 原始邻居无法核实，未显示业务数据。':'所选任务的端口 Facts 无法核实，未显示业务数据。'}
  finally{if(portRequest===request)portLoading.value=false}
}
async function saveRaw(row:PersistedTaskRow){
  const scope=getRuntimeConfig().integerPersistentReadOnly,receipt=row.raw_receipt_sha256
  if(props.copyReadonly||savingRaw.value||loading.value||!receipt||!rows.value.includes(row)
    ||scope?.siteId!==props.siteId||scope.launchId!==props.launchId)return
  const version=generation,task=String(row.task_id)
  const current=()=>{const checked=getRuntimeConfig().integerPersistentReadOnly;return generation===version&&checked?.siteId===props.siteId&&checked.launchId===props.launchId}
  savingRaw.value=task;rawNotice.value=''
  try{
    const result=await downloadBackendResource({apiPath:`/api/v2/integer/tasks/history/${task}/raw`,
      query:{site_id:props.siteId,requested_launch_id:props.launchId,session_id:String(row.session_id),receipt_sha256:receipt},
      suggestedName:`NetConsole-V2-${row.operation}-${task}.raw`})
    if(current())rawNotice.value=result.status==='saved'?'已校验并保存所选历史 Raw':result.status==='cancelled'?'已取消保存历史 Raw':'历史 Raw 保存未确认，请核对证据。'
  }catch{if(current())rawNotice.value='历史 Raw 保存未确认，请核对证据。'}
  finally{if(current())savingRaw.value=''}
}
function displayTime(ns:IntegerWireId | null) {
  if (ns === null) return '—'
  const value = new Date(Number(BigInt(ns)/1000000n))
  return Number.isNaN(value.getTime()) ? '—' : value.toLocaleString()
}
function leave(){target.value=undefined;targetLabel.value='';reset()}
onBeforeUnmount(leave)
onDeactivated(leave)
</script>

<template>
  <section class="persisted-task-history" data-testid="v2-task-history">
    <h3>历史任务</h3>
    <template v-if="copyReadonly">
      <p>整站副本的已核验清单内历史任务；持久状态只反映复制时记录，不代表原采集电脑当前运行。本副本不提供停止、恢复或采集操作。</p>
      <p>设备名称和地址取自副本中的登记信息，不是历史地址快照，也未重新核验源电脑。每页检查最多 50 个会话，筛选后可能为空。</p>
    </template>
    <template v-else>
      <p>读取当前局点持久化任务，包含软件重启前的记录。持久状态不代表当前运行；仅当前任务区支持停止。</p>
      <p>设备名称和地址为当前登记信息，不是历史地址快照。每页检查最多 50 个会话，筛选后可能为空。</p>
    </template>
    <div class="history-controls">
      <label>业务 <select v-model="operation" :disabled="loading" @change="reset">
        <option value="">全部</option><option v-for="(label,key) in taskHistoryOperations" :key="key" :value="key">{{label}}</option>
      </select></label>
      <label>持久状态 <select v-model="state" :disabled="loading" @change="reset">
        <option value="">全部</option><option v-for="(label,key) in taskHistoryStates" :key="key" :value="key">{{label}}</option>
      </select></label>
      <label>时间依据 <select v-model="timeKind" data-testid="v2-task-history-time-kind" :disabled="loading" @change="reset">
        <option value="">不限时间</option><option v-for="(label,key) in taskHistoryTimeKinds" :key="key" :value="key">{{label}}</option>
      </select></label>
      <template v-if="timeKind">
        <label>开始（含）<input v-model="fromLocal" type="datetime-local" step="1" data-testid="v2-task-history-from" :disabled="loading" @input="reset"></label>
        <label>结束（不含）<input v-model="beforeLocal" type="datetime-local" step="1" data-testid="v2-task-history-before" :disabled="loading" @input="reset"></label>
      </template>
      <span v-if="target" data-testid="v2-task-history-target">仅 {{targetLabel}} <el-button data-testid="v2-task-history-clear-target" :disabled="loading" @click="clearTarget">清除设备筛选</el-button></span>
      <el-button data-testid="v2-task-history-query" :loading="loading" @click="query(null,'first')">查询</el-button>
      <el-button :disabled="loading || cursors.length===1" @click="query(cursors[cursors.length-2],'previous')">上一页</el-button>
      <el-button data-testid="v2-task-history-next" :disabled="loading || next===null" @click="query(next,'next')">下一页</el-button>
    </div>
    <p v-if="timeKind">按电脑本地时间选择，结束不包含在范围内。未知时间不视为匹配；探测时间仅匹配已提交的 Quick Ping 实际探测。</p>
    <p v-if="loaded && unknownTimeCount" data-testid="v2-task-history-unknown-time">本页 {{unknownTimeCount}} 条记录的所选时间未知，未列入结果。</p>
    <p v-if="rawNotice" role="status">{{rawNotice}}</p>
    <el-alert v-if="error" :title="error" type="warning" :closable="false" />
    <table v-if="rows.length" class="history-table">
      <thead><tr><th>采集业务</th><th>设备 / 地址</th><th>持久状态</th><th>提交结果</th><th>接纳时间</th><th>完成时间</th><th v-if="!copyReadonly">原始证据</th></tr></thead>
      <tbody><tr v-for="row in rows" :key="String(row.session_id)">
        <td>{{taskHistoryOperations[row.operation]}}</td>
        <td><RouterLink v-if="row.device_name && row.device_id!==null" :to="scopedDeviceArchiveRoute(siteId,row.device_id)">{{row.device_name}}</RouterLink><template v-else>{{row.device_name || (row.device_id === null ? '局点' : '无当前设备登记')}}</template><span v-if="row.current_address"> · {{row.current_address}}</span>
          <span v-if="row.role"> · {{row.role==='BACKUP'?'备用':'主用'}}</span>
          <div v-if="row.device_id!==null"><el-button data-testid="v2-task-history-filter-device" :disabled="loading" @click="selectTarget(row,false)">仅此设备</el-button><el-button v-if="row.address_id!==null&&row.role!==null" data-testid="v2-task-history-filter-address" :disabled="loading" @click="selectTarget(row,true)">仅此管理地址</el-button></div></td>
        <td>{{taskHistoryStates[row.state]}}</td><td>{{row.outcome || (row.quick_ping_fact_evidence==='COMMITTED_HISTORY'?'已提交 History':row.quick_ping_fact_evidence==='UNAVAILABLE'?'Facts 证据缺失或不一致':'—')}}<span v-if="row.fact_count!==null"> · {{row.operation==='SYSLOG'&&row.outcome==='DRAIN_UNCONFIRMED'?'已记录 Raw 条目数（未封存 / Facts 未确认）':row.operation==='SYSLOG'&&row.outcome==='RAW_ONLY'?'Raw 封段记录数（Facts 未确认）':'Facts'}} {{row.fact_count}}</span></td>
        <td>{{displayTime(row.admitted_at_ns)}}<small v-if="row.first_probe_received_at">首条探测：{{row.first_probe_received_at}}</small></td>
        <td>{{displayTime(row.completed_at_ns)}}<small v-if="row.last_probe_received_at">末条探测：{{row.last_probe_received_at}}</small></td>
        <td v-if="!copyReadonly"><el-button v-if="row.operation==='SWITCH_PORT_INVENTORY'&&row.state==='COMPLETED'&&row.outcome==='OBSERVED'&&row.raw_receipt_sha256" data-testid="v2-task-switch-port-facts" :disabled="loading||portLoading" @click="openPortHistory(row)">查看端口明细</el-button><el-button v-if="row.operation==='SWITCH_LLDP'&&row.state==='COMPLETED'&&row.outcome==='OBSERVED'&&row.raw_receipt_sha256" data-testid="v2-task-switch-lldp-neighbors" :disabled="loading||portLoading" @click="openPortHistory(row)">查看 LLDP 邻居</el-button><el-button v-if="row.raw_receipt_sha256" data-testid="v2-persisted-task-raw" :disabled="loading||!!savingRaw" :loading="savingRaw===String(row.task_id)" @click="saveRaw(row)">{{row.operation==='SYSLOG'?'校验并保存完整原始封段':row.state==='CANCELLED'?'校验并保存已取消任务 Raw':'校验并保存 Raw'}}</el-button><span v-else>{{row.operation==='QUICK_PING'?'专用探测 Facts':'未登记可核证 Raw'}}</span></td>
      </tr></tbody>
    </table>
    <p v-else-if="loaded">本页没有匹配记录。{{next!==null?'可继续查询下一页。':''}}</p>
    <p v-if="portError" role="alert">{{portError}}</p>
    <section v-if="portHistory" :data-testid="portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'?'v2-task-switch-lldp-detail':'v2-task-switch-port-detail'">
      <h4>{{portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'?'所选历史任务 LLDP 原始邻居复核（非 Current）':'所选历史任务端口明细（非 Current）'}}</h4>
      <p>{{portHistory.vendor}} · 采集时地址 {{portHistory.captured_address}} · {{portHistory.role==='PRIMARY'?'主用':'备用'}} · {{displayTime(portHistory.observed_at_ns)}} · 已核对 {{portHistory.items.length}} 条 {{portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'?'原始邻居':'Facts'}}</p>
      <el-button @click="clearPortHistory">关闭明细</el-button>
      <template v-if="portHistory.evidence==='NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS'">
        <p>原始命令回显重新解析并核对终态记录；不使用当前邻居或当前设备地址推定历史拓扑。</p>
        <p v-if="!portHistory.items.length">原始回显确认零条邻居观察。</p>
        <table v-else class="history-table"><thead><tr><th>本端接口</th><th>邻居设备</th><th>邻居接口</th><th>邻居 MAC</th><th>邻居管理地址</th></tr></thead><tbody>
          <tr v-for="(neighbor,index) in portHistory.items" :key="index"><td>{{neighbor.local_interface}}</td><td>{{neighbor.neighbor_sysname??'未报告'}}</td><td>{{neighbor.neighbor_interface??'未报告'}}</td><td>{{neighbor.neighbor_mac??'未报告'}}</td><td>{{neighbor.neighbor_ip??'未报告'}}</td></tr>
        </tbody></table>
      </template>
      <p v-else-if="!portHistory.items.length">原始回显确认零条端口观察。</p>
      <table v-else class="history-table"><thead><tr><th>接口</th><th>链路</th><th>协议</th><th>描述</th><th>接收光功率</th><th>发送光功率</th><th>邻居</th></tr></thead><tbody>
        <tr v-for="port in portHistory.items" :key="String(port.interface_name)"><td>{{port.interface_name}}</td><td>{{port.link_status??'未报告'}}</td><td>{{port.protocol_status??'未报告'}}</td><td>{{port.description??'未报告'}}</td><td>{{port.rx_power??'未报告'}}</td><td>{{port.tx_power??'未报告'}}</td><td>{{port.neighbor_sysname??'未报告'}} / {{port.neighbor_interface??'未报告'}}</td></tr>
      </tbody></table>
    </section>
  </section>
</template>

<style scoped>
.persisted-task-history { margin-top: 24px; border-top: 1px solid var(--el-border-color); padding-top: 16px; }
.history-controls { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin:12px 0; }
.history-controls select,.history-controls input { margin-left:5px; font:inherit; color:var(--el-text-color-primary); background:var(--el-fill-color-blank); border:1px solid var(--el-border-color); padding:4px; }
.history-table { width:100%; border-collapse:collapse; text-align:left; }
.history-table small { display:block; }
.history-table th,.history-table td { padding:8px; border-bottom:1px solid var(--el-border-color); }
</style>
