<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { getIntegerHistoryIndex, type HistoryCursor, type HistoryIndexItem, type HistoryKind, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { getCopySyslogHistory, getEnrolledSyslogHistory, type CopySyslogCursor, type MappedSyslogFact } from '../../api/v2CopySyslogHistory'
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
const props = defineProps<{ target: Target; copied: boolean; mrEligible?: boolean; acEligible?: boolean }>()
const emit = defineEmits<{ detail: [row: HistoryIndexItem, selection: HistorySelection]; clearDetail: [] }>()
const kinds: Kind[] = ['QUICK_PING', 'HEARTBEAT', 'SYSLOG']
const labels = { QUICK_PING: '快速 Ping', HEARTBEAT: 'Heartbeat', SYSLOG: 'Syslog' }
const empty = (): Lane => ({ rows: [], logs: [], next: null, loading: false, error: false, cancelled: false, loaded: false, page: 0, cursors: [undefined] })
const lanes = reactive<Record<Kind, Lane>>({ QUICK_PING: empty(), HEARTBEAT: empty(), SYSLOG: empty() })
const controllers = new Map<Kind, AbortController>()
const focused = ref<string | null>(null)
const mrMarkers=ref<HistoryV2Event[]>([])
const mrLane=ref<InstanceType<typeof GroundNativeMrHistory>>()
const peerLane=ref<InstanceType<typeof GroundNativeMrHistory>>()
const peerMarkers=ref<HistoryV2Event[]>([])
const peerOpen=ref(false)
const markers = computed(() => [...kinds.flatMap(kind => lanes[kind].loading ? [] : observationPageMarkers(kind, lanes[kind].rows, lanes[kind].logs)
  .map(event => ({ ...event, event_id: kind + ':' + event.event_id }))),...mrMarkers.value,...peerMarkers.value].sort((a,b) => a.timestamp.localeCompare(b.timestamp) || a.event_id.localeCompare(b.event_id)))
const focusedTime = computed(() => markers.value.find(event => event.event_id === focused.value)?.timestamp)
function selectEvent(key: string) {
  if (markers.value.some(event => event.event_id === key)) focused.value = key
}
function showProbe(kind: HistoryKind, row: HistoryIndexItem) {
  const lane = lanes[kind]
  if (lane.loading || !lane.rows.includes(row)) return
  selectEvent(kind + ':' + historyObservationKey(row, kind))
  emit('detail', row, { ...props.target, kind })
}
function stop() {
  mrLane.value?.stop(); peerLane.value?.stop()
  for (const [kind, controller] of controllers) {
    controller.abort(); lanes[kind].loading = false; lanes[kind].cancelled = true
  }
  controllers.clear()
}
function clear() {
  stop(); peerOpen.value=false; peerMarkers.value=[]
  for (const kind of kinds) lanes[kind] = empty()
  focused.value = null
}
async function load(kind: Kind, page = 0, after?: Cursor) {
  controllers.get(kind)?.abort()
  const controller = new AbortController(); controllers.set(kind, controller)
  const target = { ...props.target }, lane = lanes[kind]
  lane.loading = true; lane.error = false; lane.cancelled = false; focused.value = null; emit('clearDetail')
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
function start() { clear(); mrLane.value?.restart(); for (const kind of kinds) void load(kind) }
watch(() => [props.target.siteId, props.target.launchId, props.target.deviceId, props.target.addressId, props.target.role, props.target.from, props.target.before, props.copied], start, { immediate: true, flush: 'sync' })
onBeforeUnmount(stop)
const loading = computed(() => kinds.some(kind => lanes[kind].loading) || !!mrLane.value?.loading || !!peerLane.value?.loading)
const time = (stamp: string) => formatBusinessDateTime(stamp) + '.' + String(new Date(stamp).getUTCMilliseconds()).padStart(3,'0')
function logTime(ns: string) { const n=BigInt(ns); return time(new Date(Number(n/1_000_000n)).toISOString()) + String(n%1_000_000n).padStart(6,'0') }
</script>
<template>
  <section class="combined" aria-label="多来源历史回放">
    <h3>同地址多来源接收时间轴</h3>
    <p>当前选择的管理地址角色：{{target.role === 'PRIMARY' ? '主' : '备'}}。各来源独立分页，当前每页最多 32 条；时间轴只显示各来源当前页，不代表完整区间。缺少观测不表示丢包或离线，不推断事件因果。</p>
    <p>快速 Ping / Heartbeat 为已提交索引，点击查看采样可独立核对原始证据。Syslog 为已保存映射日志，无线事件只依据已核证原始报文，不推断历史角色或连续状态。{{copied ? '副本依据已验证清单。' : '回传日志按原始源站与本机映射核验。'}} <template v-if="(!mrEligible && !acEligible) || copied">MR/MESH 独立结构化事件历史暂未接入此视图。</template><template v-else>当前设备可查看本机及已验证回传的原始 Mesh-Link 命令观测；不推断结构化切换事件。</template></p>
    <el-button v-if="loading" @click="stop">停止多来源查询</el-button><el-button @click="start">重新查询全部来源</el-button>
    <HistoryV2TimeNavigator :full-start="target.from" :full-end="target.before" :viewport="null" :events="markers" :selected-time="focusedTime" markers-only @select-event="selectEvent"/>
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
        <li v-for="row in lanes.SYSLOG.logs" :key="syslogObservationKey(row)" :class="{focused:focused==='SYSLOG:'+syslogObservationKey(row)}">
          {{logTime(row.received_ns)}} · {{row.source_ip}} · {{row.transport}} · {{row.origin==='MACHINE_RETURN'?'其他电脑回传':row.origin==='NATIVE_CAPTURE'?'本机采集':'来源性质未标记'}} · {{row.message ?? '未解析'}}
          <V2SyslogRadioEventCell :event="row.radio_event" />
          <span v-if="row.reported_time_text">设备钟原文：{{row.reported_time_text}}</span>
        </li>
      </ul>
      <el-button :disabled="lanes[kind].loading || lanes[kind].page===0" @click="load(kind,lanes[kind].page-1,lanes[kind].cursors[lanes[kind].page-1])">上一页</el-button>
      <span>第 {{lanes[kind].page+1}} 页</span>
      <el-button :disabled="lanes[kind].loading || !lanes[kind].next" @click="load(kind,lanes[kind].page+1,lanes[kind].next ?? undefined)">下一页</el-button>
    </section>
  </section>
</template>
<style scoped>
.combined,.lane{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.combined{display:grid;gap:12px}.lane ul{max-height:270px;overflow:auto;margin:0 0 8px;padding-left:20px;overflow-wrap:anywhere}.lane li{padding:4px}.focused{background:var(--el-color-primary-light-9)}.combined p{margin:0;font-size:13px;color:var(--el-text-color-secondary)}
</style>
