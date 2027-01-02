<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { getIntegerHistoryIndex, type HistoryCursor, type HistoryIndexItem, type HistoryKind, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { enrolledSyslogRawDownloadRequest, getCopySyslogHistory, getEnrolledSyslogHistory, readEnrolledSyslogRaw, type CopySyslogCursor, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import { wmeshEventPosition } from '../../views/rail-transit/nativeWmeshHistory'
import { readApConnectionEvents, readApConnectionRaw, type ApConnectionCursor, type ApConnectionEvent } from '../../api/v2ApConnectionEvidence'
import { downloadBackendResource, getRuntimeConfig } from '../../platform/runtime'
import { observationPageMarkers, historyObservationKey, syslogObservationKey } from './nativeHistoryPageNavigation'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'
import GroundNativeMrHistory from './GroundNativeMrHistory.vue'
import V2SyslogRadioEventCell from '../../views/devices/V2SyslogRadioEventCell.vue'
import type { HistoryV2Event } from '../../types/historyV2'
import { formatBusinessDateTime } from '../../utils/dateTime'

type Kind = HistoryKind | 'SYSLOG'
type Cursor = HistoryCursor | CopySyslogCursor
type Target = Omit<HistorySelection, 'kind'>
type Lane = { rows: HistoryIndexItem[]; logs: MappedSyslogFact[]; next: Cursor | null; loading: boolean; error: boolean; cancelled: boolean; loaded: boolean; page: number; cursors: (Cursor | undefined)[] }
type RawResult = { key: string } & ({ status: 'loaded'; text: string; bytes: number } | { status: 'failed' })
const props = defineProps<{ target: Target; copied: boolean; mrEligible?: boolean; acEligible?: boolean; detailLoading?: boolean }>()
const emit = defineEmits<{ detail: [row: HistoryIndexItem, selection: HistorySelection]; clearDetail: [] }>()
const kinds: Kind[] = ['QUICK_PING', 'HEARTBEAT', 'SYSLOG']
const labels = { QUICK_PING: '快速 Ping', HEARTBEAT: 'Heartbeat', SYSLOG: 'Syslog' }
const empty = (): Lane => ({ rows: [], logs: [], next: null, loading: false, error: false, cancelled: false, loaded: false, page: 0, cursors: [undefined] })
const lanes = reactive<Record<Kind, Lane>>({ QUICK_PING: empty(), HEARTBEAT: empty(), SYSLOG: empty() })
const controllers = new Map<Kind, AbortController>()
const apController = shallowRef<AbortController | null>(null)
const rawController = shallowRef<AbortController | null>(null)
const rawResult = shallowRef<RawResult | null>(null)
const syslogRawSaving = ref(false)
const syslogRawSaveNotice = ref('')
const apRows = ref<ApConnectionEvent[]>([])
const positionedApRows = computed(() => apRows.value.map(row => ({
  row, position: wmeshEventPosition(row.position_evidence, row.reported_switch_position),
})))
const apNext = ref<ApConnectionCursor | null>(null)
const apCursors = ref<(ApConnectionCursor | undefined)[]>([undefined])
const apPage = ref(0)
const apLoading = ref(false)
const apError = ref(false)
const apLoaded = ref(false)
const focused = ref<string | null>(null)
const mrMarkers=ref<HistoryV2Event[]>([])
const mrLane=ref<InstanceType<typeof GroundNativeMrHistory>>()
const peerLane=ref<InstanceType<typeof GroundNativeMrHistory>>()
const peerMarkers=ref<HistoryV2Event[]>([])
const peerOpen=ref(false)
const syslogMarkerKey = (row: MappedSyslogFact) => 'SYSLOG:' + syslogObservationKey(row)
const apMarkerKey = (row: ApConnectionEvent) => `AP_CONNECTION:${row.raw_session_id}:${row.raw_stream_id}:${row.sequence}`
const apMarkers = computed(() => apRows.value.map(row => ({event_id:apMarkerKey(row),
  timestamp:new Date(Number(BigInt(row.received_ns)/1_000_000n)).toISOString(),event_type:row.event_kind ?? row.reported_event_type,
  label:(row.event_kind ?? row.reported_event_type)+' · '+(row.ap_name ?? row.peer_mac ?? row.source_ip),severity:row.evidence_state==='PARSED'?'info' as const:'warning' as const,
  source_id:String(row.source_id),time_semantic:'receive_time' as const})))
const markers = computed(() => [...kinds.flatMap(kind => lanes[kind].loading ? [] : observationPageMarkers(kind, lanes[kind].rows, lanes[kind].logs)
  .map(event => ({ ...event, event_id: kind + ':' + event.event_id }))),...(apLoading.value ? [] : apMarkers.value),...mrMarkers.value,...peerMarkers.value].sort((a,b) => a.timestamp.localeCompare(b.timestamp) || a.event_id.localeCompare(b.event_id)))
const focusedTime = computed(() => markers.value.find(event => event.event_id === focused.value)?.timestamp)
function selectEvent(key: string) {
  if (focused.value !== key && markers.value.some(event => event.event_id === key)) {
    focused.value = key
    emit('clearDetail')
  }
}
function clearRaw() {
  rawController.value?.abort()
  rawController.value = null
  rawResult.value = null
  syslogRawSaveNotice.value = ''
}
function clearLaneSelection(kind: Kind | 'AP_CONNECTION') {
  if (!focused.value?.startsWith(kind + ':')) return
  focused.value = null
  emit('clearDetail')
}
async function readRaw(key: string, read: (signal: AbortSignal) => Promise<Uint8Array>) {
  if (rawController.value) return
  selectEvent(key)
  clearRaw()
  const controller = new AbortController()
  rawController.value = controller
  try {
    const bytes = await read(controller.signal)
    if (rawController.value !== controller || controller.signal.aborted) return
    rawResult.value = { key, status: 'loaded', bytes: bytes.length, text: new TextDecoder().decode(bytes) }
  } catch {
    if (rawController.value === controller && !controller.signal.aborted) rawResult.value = { key, status: 'failed' }
  } finally {
    if (rawController.value === controller) rawController.value = null
  }
}
function readApRaw(row: ApConnectionEvent) {
  if (apLoading.value || !apRows.value.includes(row)) return
  const after = apCursors.value[apPage.value]
  return readRaw(apMarkerKey(row), signal => readApConnectionRaw({ ...props.target }, row, { after, signal }))
}
function currentSyslogRawScope(row: MappedSyslogFact) {
  const lane = lanes.SYSLOG
  if (props.copied || lane.loading || !row.raw_evidence || !lane.logs.includes(row)) return
  const after = lane.cursors[lane.page]
  if (after && !('received_ns' in after)) return
  const { role: _role, ...scope } = props.target
  return { selection: { ...scope, kind: 'SYSLOG' as const }, options: { after, limit: 32 } }
}
function readSyslogRaw(row: MappedSyslogFact) {
  const scope = currentSyslogRawScope(row)
  if (scope) return readRaw(syslogMarkerKey(row), signal => readEnrolledSyslogRaw(scope.selection, row, { ...scope.options, signal }))
}
const nativeSyslogRawSaveAvailable = () => getRuntimeConfig().hostType === 'electron'
async function saveSyslogRaw(row: MappedSyslogFact) {
  if (syslogRawSaving.value || !nativeSyslogRawSaveAvailable()) return
  const scope = currentSyslogRawScope(row)
  const preview = rawResult.value
  if (!scope || preview?.status !== 'loaded' || preview.key !== syslogMarkerKey(row) || focused.value !== preview.key) return
  syslogRawSaving.value = true
  syslogRawSaveNotice.value = ''
  const failed = 'Syslog 原始报文保存失败，可重试。'
  try {
    const result = await downloadBackendResource(enrolledSyslogRawDownloadRequest(scope.selection, row, scope.options))
    if (rawResult.value !== preview) return
    syslogRawSaveNotice.value = result.status === 'saved' ? '已核验并保存所选 Syslog 原始报文。'
      : result.status === 'cancelled' ? '已取消保存 Syslog 原始报文。'
      : result.status === 'started' ? '已发起保存，尚未确认完成。' : failed
  } catch {
    if (rawResult.value === preview) syslogRawSaveNotice.value = failed
  } finally {
    syslogRawSaving.value = false
  }
}
function showProbe(kind: HistoryKind, row: HistoryIndexItem) {
  const lane = lanes[kind]
  if (lane.loading || !lane.rows.includes(row)) return
  selectEvent(kind + ':' + historyObservationKey(row, kind))
  emit('detail', row, { ...props.target, kind })
}
function stop() {
  emit('clearDetail')
  clearRaw()
  mrLane.value?.stop(); peerLane.value?.stop()
  apController.value?.abort(); apController.value=null; apLoading.value=false
  for (const [kind, controller] of controllers) {
    controller.abort(); lanes[kind].loading = false; lanes[kind].cancelled = true
  }
  controllers.clear()
}
function clear() {
  stop(); peerOpen.value=false; peerMarkers.value=[]; mrMarkers.value=[]
  apRows.value=[]; apNext.value=null; apCursors.value=[undefined]; apPage.value=0; apError.value=false; apLoaded.value=false
  for (const kind of kinds) lanes[kind] = empty()
  focused.value = null
}
async function loadAp(page=0, after?:ApConnectionCursor) {
  clearLaneSelection('AP_CONNECTION')
  apController.value?.abort()
  const controller=new AbortController(); apController.value=controller; apLoading.value=true; apError.value=false
  try {
    const result=await readApConnectionEvents(props.target,{after,signal:controller.signal})
    if(apController.value!==controller||controller.signal.aborted)return
    apRows.value=result.items; apNext.value=result.next_cursor; apPage.value=page; apCursors.value[page]=after; apCursors.value.splice(page+1); apLoaded.value=true
  } catch {
    if(apController.value===controller&&!controller.signal.aborted)apError.value=true
  } finally {
    if(apController.value===controller){apController.value=null;apLoading.value=false}
  }
}
async function load(kind: Kind, page = 0, after?: Cursor) {
  controllers.get(kind)?.abort()
  const controller = new AbortController(); controllers.set(kind, controller)
  const target = { ...props.target }, lane = lanes[kind]
  lane.loading = true; lane.error = false; lane.cancelled = false
  clearLaneSelection(kind)
  try {
    if (kind === 'SYSLOG') {
      if (after && !('received_ns' in after)) throw new Error('cursor')
      const {role: _role, ...scope} = target
      const response = await (props.copied ? getCopySyslogHistory : getEnrolledSyslogHistory)({ ...scope, kind }, { after, limit: 32, signal: controller.signal })
      if (controllers.get(kind) !== controller || controller.signal.aborted) return
      lane.logs = response.items
      lane.next = response.next_cursor
    } else {
      if (after && !('received_utc' in after)) throw new Error('cursor')
      const response = await getIntegerHistoryIndex({ ...target, kind }, { after, limit: 32, signal: controller.signal })
      if (controllers.get(kind) !== controller || controller.signal.aborted) return
      lane.rows = response.items
      lane.next = response.next_cursor
    }
    lane.loaded = true; lane.page = page; lane.cursors[page] = after; lane.cursors.splice(page + 1)
  } catch {
    if (controllers.get(kind) === controller && !controller.signal.aborted) lane.error = true
  } finally {
    if (controllers.get(kind) === controller) { lane.loading = false; controllers.delete(kind) }
  }
}
function start() { clear(); mrLane.value?.restart(); for (const kind of kinds) void load(kind); if((props.mrEligible||props.acEligible)&&!props.copied)void loadAp() }
watch(() => [props.target.siteId, props.target.launchId, props.target.deviceId, props.target.addressId, props.target.role, props.target.from, props.target.before, props.copied, props.mrEligible, props.acEligible], start, { immediate: true, flush: 'sync' })
watch(focused, clearRaw, { flush: 'sync' })
onBeforeUnmount(stop)
const loading = computed(() => kinds.some(kind => lanes[kind].loading) || apLoading.value || !!rawController.value || !!mrLane.value?.loading || !!peerLane.value?.loading || props.detailLoading)
const time = (stamp: string) => formatBusinessDateTime(stamp) + '.' + String(new Date(stamp).getUTCMilliseconds()).padStart(3,'0')
function apTime(ns:string) { const received=BigInt(ns); return time(new Date(Number(received/1_000_000n)).toISOString())+String(received%1_000_000n).padStart(6,'0') }
function logTime(ns: string) { const n=BigInt(ns); return time(new Date(Number(n/1_000_000n)).toISOString()) + String(n%1_000_000n).padStart(6,'0') }
</script>
<template>
  <section class="combined" aria-label="多来源历史回放">
    <h3>同地址多来源接收时间轴</h3>
    <p>当前选择的管理地址角色：{{target.role === 'PRIMARY' ? '主' : '备'}}。各来源独立分页，当前每页最多 32 条；时间轴只显示各来源当前页，不代表完整区间。缺少观测不表示丢包或离线，不推断事件因果。</p>
    <p>快速 Ping / Heartbeat 为已提交索引，点击查看采样可独立核对原始证据。Syslog 为已保存映射日志，无线事件只依据已核证原始报文，不推断历史角色或连续状态。{{copied ? '副本依据已验证清单。' : '回传日志按原始源站与本机映射核验。'}} <template v-if="(!mrEligible && !acEligible) || copied">MR/MESH 独立结构化事件历史暂未接入此视图。</template><template v-else>AP 接入事件和 Mesh-Link 原始命令观测分别列出，不推断 AP 历史身份、连接状态或事件因果。</template></p>
    <el-button v-if="loading" @click="stop">停止多来源查询</el-button><el-button @click="start">重新查询全部来源</el-button>
    <HistoryV2TimeNavigator :full-start="target.from" :full-end="target.before" :viewport="null" :events="markers" :selected-time="focusedTime" markers-only @select-event="selectEvent"/>
    <section v-if="(mrEligible || acEligible) && !copied" class="lane ap-lane" aria-label="AP 接入事件">
      <h4>AP 接入事件</h4>
      <p v-if="apLoading" role="status">正在读取</p>
      <p v-if="apError" role="alert">AP 接入事件读取失败，此来源未载入</p>
      <p v-if="apLoaded && !apRows.length">该页没有已提交并核验的 AP 接入事件。</p>
      <p v-if="!apLoaded && !apLoading && !apError">尚未读取或已停止。</p>
      <ul>
        <li v-for="{row,position} in positionedApRows" :key="apMarkerKey(row)" :class="{focused:focused===apMarkerKey(row)}">
          接收时间：{{apTime(row.received_ns)}} · {{row.event_kind ?? row.reported_event_type}} · {{row.ap_name ?? row.peer_mac ?? row.source_ip}} · {{row.evidence_state}}
          <span> · 设备自报时间：{{row.device_time_with_offset ?? '未确认'}}</span>
          <span v-if="row.reporter_vehicle_location"> · 接收时车辆归属：{{row.reporter_vehicle_location.fleet_code ?? '未确认'}}</span>
          <span v-if="row.reported_switch_vehicle?.status==='MATCHED'"> · 报告时间对应车辆：{{row.reported_switch_vehicle.fleet_code}}</span>
          <span v-if="position" :title="position.reasonLabel ?? undefined"> · {{position.summary}}</span>
          <span>Raw {{row.raw_session_id}} / {{row.raw_stream_id}} / {{row.sequence}}</span>
          <el-button link :disabled="apLoading || !!rawController" data-testid="combined-ap-raw-read" @click="readApRaw(row)">读取原始报文</el-button>
          <span v-if="rawController && focused === apMarkerKey(row)" role="status">正在核证原始报文</span>
          <template v-if="rawResult?.key === apMarkerKey(row)">
            <template v-if="rawResult.status === 'loaded'">
              <span data-testid="combined-ap-raw-bytes">已核证 {{rawResult.bytes}} 字节 · UTF-8 预览</span>
              <pre class="raw-preview" data-testid="combined-ap-raw-preview">{{rawResult.text}}</pre>
            </template>
            <span v-else role="alert" data-testid="combined-ap-raw-error">未能核证所选 AP 原始报文。</span>
          </template>
        </li>
      </ul>
      <el-button :disabled="apLoading || apPage===0" @click="loadAp(apPage-1,apCursors[apPage-1])">上一页</el-button>
      <el-button data-testid="ap-events-next" :disabled="apLoading || !apNext" @click="loadAp(apPage+1,apNext ?? undefined)">下一页</el-button>
    </section>
    <GroundNativeMrHistory ref="mrLane" v-if="(mrEligible || acEligible) && !copied" :ac="acEligible" :target="target" :focused="focused" @markers="mrMarkers=$event" />
    <el-button v-if="(mrEligible || acEligible) && !copied && !peerOpen" :disabled="loading" @click="peerOpen=true">读取其他电脑回传 Mesh-Link 观测</el-button>
    <GroundNativeMrHistory v-if="peerOpen && (mrEligible || acEligible) && !copied" ref="peerLane" :ac="acEligible" peer :target="target" :focused="focused" @markers="peerMarkers=$event" />
    <section v-for="kind in kinds" :key="kind" class="lane">
      <h4>{{labels[kind]}}</h4>
      <p v-if="lanes[kind].loading">正在读取</p>
      <p v-if="lanes[kind].cancelled" role="status">已停止该来源读取；若有显示，仅为此前已读取页。</p>
      <p v-if="lanes[kind].error" role="alert">本来源该页读取失败；不会用其他来源替代。</p>
      <p v-if="lanes[kind].loaded && !lanes[kind].rows.length && !lanes[kind].logs.length">该页没有已提交匹配事实。</p>
      <p v-if="!lanes[kind].loaded && !lanes[kind].loading && !lanes[kind].error">尚未读取或已停止。</p>
      <ul v-if="kind !== 'SYSLOG'">
        <li v-for="row in lanes[kind].rows" :key="historyObservationKey(row,kind)" :class="{focused: focused===kind+':'+historyObservationKey(row,kind)}">
          {{time(row.received_utc)}} · 来源 {{row.source_id}} / 代次 {{row.generation_id}} · {{row.role === 'PRIMARY' ? '主管理地址' : '备用管理地址'}}
          <el-button link :disabled="lanes[kind].loading" @click="showProbe(kind, row)">查看采样证据</el-button>
        </li>
      </ul>
      <ul v-else>
        <li v-for="row in lanes.SYSLOG.logs" :key="syslogMarkerKey(row)" :class="{focused: focused === syslogMarkerKey(row)}">
          {{logTime(row.received_ns)}} · {{row.source_ip}} · {{row.transport}} · {{row.origin==='MACHINE_RETURN'?'其他电脑回传':row.origin==='NATIVE_CAPTURE'?'本机采集':'来源性质未标记'}} · {{row.message ?? '未解析'}}
          <V2SyslogRadioEventCell :event="row.radio_event" />
          <span v-if="row.reported_time_text">设备钟原文：{{row.reported_time_text}}</span>
          <el-button v-if="!copied && row.raw_evidence" link :disabled="lanes.SYSLOG.loading || !!rawController" data-testid="combined-syslog-raw-read" @click="readSyslogRaw(row)">读取原始报文</el-button>
          <span v-if="rawController && focused === syslogMarkerKey(row)" role="status">正在核证原始报文</span>
          <template v-if="rawResult?.key === syslogMarkerKey(row)">
            <template v-if="rawResult.status === 'loaded'">
              <span>已核证 {{rawResult.bytes}} 字节 · UTF-8 预览</span>
              <pre class="raw-preview" data-testid="combined-syslog-raw-preview">{{rawResult.text}}</pre>
              <el-button v-if="nativeSyslogRawSaveAvailable()" link :disabled="syslogRawSaving" :loading="syslogRawSaving"
                data-testid="combined-syslog-raw-save" @click="saveSyslogRaw(row)">另存原始报文</el-button>
              <p v-if="syslogRawSaveNotice" role="status" data-testid="combined-syslog-raw-save-status">{{syslogRawSaveNotice}}</p>
            </template>
            <span v-else role="alert" data-testid="combined-syslog-raw-error">未能核证所选 Syslog 原始报文。</span>
          </template>
        </li>
      </ul>
      <el-button :disabled="lanes[kind].loading || lanes[kind].page===0" @click="load(kind,lanes[kind].page-1,lanes[kind].cursors[lanes[kind].page-1])">上一页</el-button>
      <span>第 {{lanes[kind].page+1}} 页</span>
      <el-button :disabled="lanes[kind].loading || !lanes[kind].next" @click="load(kind,lanes[kind].page+1,lanes[kind].next ?? undefined)">下一页</el-button>
    </section>
  </section>
</template>
<style scoped>
.raw-preview { white-space: pre-wrap; overflow-wrap: anywhere; }
.combined,.lane{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.combined{display:grid;gap:12px}.lane ul{max-height:270px;overflow:auto;margin:0 0 8px;padding-left:20px;overflow-wrap:anywhere}.lane li{padding:4px}.focused{background:var(--el-color-primary-light-9)}.combined p{margin:0;font-size:13px;color:var(--el-text-color-secondary)}
</style>
