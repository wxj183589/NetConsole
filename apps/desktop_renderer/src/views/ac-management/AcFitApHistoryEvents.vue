<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getAcFitApHistoryEventPage, type AcFitApHistoryEvent, type AcFitApHistoryEventPage, type AcFitApHistoryRawPair,
} from '../../api/v2AcFitApHistoryEvents'
import { connectionHistoryMac, getAcFitApConnectionHistoryPage, type AcFitApConnectionObservation } from '../../api/v2AcFitApConnectionHistory'
import { getV2PersistedTaskRawEvidence } from '../../api/v2CollectionHistory'
import AcFitApClosedHistoryEnd from './AcFitApClosedHistoryEnd.vue'

const props = defineProps<{
  siteId: string | number
  launchId: string
  acId: string | number
  addressId: string | number
  closedAtNs?: string
}>()

const inventoryCommand = 'display wlan ap all'
const connectionRecordCommand = 'display wlan ap all connection-record'
const rawPreviewLimit = 8192
const dayMs = 86_400_000
type RawCommand = typeof inventoryCommand | typeof connectionRecordCommand

const visible = ref(false)
const loading = ref(false)
const error = ref('')
const page = ref<AcFitApHistoryEventPage>()
const pages = ref<AcFitApHistoryEventPage[]>([])
const capwapUpdates = computed(() => pages.value.flatMap(item => item.capwap_establishment_updates ?? []))
const rawPreview = ref<{ snapshot: string; taskId: string; sessionId: string; outputs: Partial<Record<RawCommand, string>> }>()
const rawCommand = ref<RawCommand>(inventoryCommand)
const rawOffset = ref(0)
const rawOutput = computed(() => rawPreview.value?.outputs[rawCommand.value])
const rawPage = computed(() => rawOutput.value?.slice(rawOffset.value, rawOffset.value + rawPreviewLimit))
const connectionObservation = ref<AcFitApConnectionObservation>()
const rawLoading = ref(false)
const rawError = ref('')
const days = ref(1)
const closedHistoryEnd = ref<string>()
const fromNs = ref<number | string>()
const beforeNs = ref<number | string>()
const loadedDays = ref<number>()
const loadedClosedEnd = ref<string>()
let controller: AbortController | undefined
let rawController: AbortController | undefined
let requestVersion = 0

const endpointReasonLabels = new Map([
  ['AC_ENDPOINT_CHANGED', '采集时的 AC 地址或主备角色变化'],
  ['AC_ENDPOINT_UNPROVEN', '无法核实当次 AC 采集地址或角色'],
  ['FIT_AP_ASSIGNMENT_CHANGED', '两次采集的 FIT-AP 身份或归属代次不同'],
])

const stateLabel = (state: string) => state === 'online' ? '运行' : state === 'offline' ? '离线' : '未知'
const eventLabel = (event: AcFitApHistoryEvent) => `${stateLabel(event.previous_state)} → ${stateLabel(event.state)}`
const timeLabel = (value: string) => {
  const milliseconds = Number(BigInt(value) / 1_000_000n)
  return Number.isFinite(milliseconds) ? new Date(milliseconds).toLocaleString() : '时间无效'
}

async function load(next = false) {
  const previousPages = pages.value
  const previousPage = page.value
  const previousFromNs = fromNs.value
  const previousBeforeNs = beforeNs.value
  const closedEnd = closedHistoryEnd.value ?? props.closedAtNs
  const sameWindowRefresh = !next && previousPages.length > 0 && loadedDays.value === days.value
    && loadedClosedEnd.value === closedEnd
  controller?.abort()
  controller = new AbortController()
  const activeController = controller
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try {
    const prior = next ? pages.value.at(-1) : undefined
    if (!next) {
      if (!sameWindowRefresh) clearRaw()
      pages.value = []
      page.value = undefined
      if (closedEnd === undefined) {
        beforeNs.value = Date.now()
        fromNs.value = beforeNs.value - days.value * dayMs
      } else {
        const start = BigInt(closedEnd) - BigInt(days.value * dayMs) * 1_000_000n
        beforeNs.value = closedEnd
        fromNs.value = String(start > 0n ? start : 0n)
      }
    }
    if (fromNs.value === undefined || beforeNs.value === undefined) return
    const result = await getAcFitApHistoryEventPage({
      siteId: props.siteId, launchId: props.launchId, acId: props.acId, addressId: props.addressId,
    }, {
      fromNs: fromNs.value, beforeNs: beforeNs.value,
      after: prior?.next_cursor ?? undefined, signal: activeController.signal,
    })
    if (version !== requestVersion) return
    pages.value.push(result)
    page.value = result
    loadedDays.value = days.value
    loadedClosedEnd.value = closedEnd
    if (!next) clearRaw()
  } catch (cause) {
    if (version === requestVersion && !activeController.signal.aborted) {
      if (sameWindowRefresh) {
        pages.value = previousPages
        page.value = previousPage
        fromNs.value = previousFromNs
        beforeNs.value = previousBeforeNs
      }
      error.value = 'AC FIT-AP 状态历史读取失败。请确认所选 AC 管理地址和采集数据。'
      ElMessage.error(error.value)
    }
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function open() {
  visible.value = true
  void load()
}

function clearRaw() {
  rawController?.abort()
  rawController = undefined
  rawPreview.value = undefined
  connectionObservation.value = undefined
  rawError.value = ''
  rawLoading.value = false
}

function selectRawCommand(command: RawCommand) {
  rawCommand.value = command
  rawOffset.value = 0
}

async function openRaw(event: AcFitApHistoryRawPair, previous: boolean, command: RawCommand) {
  const session = previous ? event.previous_session_id : event.session_id
  if (session === undefined) return
  clearRaw()
  const request = rawController = new AbortController()
  const scope = { siteId: String(props.siteId), launchId: props.launchId }
  const taskId = String(previous ? event.previous_task_id : event.task_id)
  const sessionId = String(session)
  const receipt = previous ? event.previous_raw_receipt_sha256 : event.raw_receipt_sha256
  rawLoading.value = true
  try {
    const payload = await getV2PersistedTaskRawEvidence(scope, taskId, sessionId, receipt, request.signal)
    if (rawController !== request) return
    const outputs: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(payload))
    if (!outputs || typeof outputs !== 'object' || Array.isArray(outputs)) throw new Error('AC Raw 命令封装无效')
    const selected: Partial<Record<RawCommand, string>> = {}
    const commands: RawCommand[] = command === inventoryCommand ? [inventoryCommand, connectionRecordCommand] : [connectionRecordCommand]
    for (const name of commands) {
      const text = (outputs as Record<string, unknown>)[name]
      if (text !== undefined && typeof text !== 'string') throw new Error('AC 命令回显无效')
      selected[name] = text
    }
    selectRawCommand(command)
    rawPreview.value = {
      snapshot: previous ? '前一快照' : '当前快照', taskId, sessionId,
      outputs: selected,
    }
  } catch (cause) {
    if (rawController === request) rawError.value = cause instanceof Error ? cause.message : 'AC 连接记录 Raw 读取失败'
  } finally {
    if (rawController === request) {
      rawController = undefined
      rawLoading.value = false
    }
  }
}

async function openConnectionRecord(event: AcFitApHistoryEvent) {
  const { role, address } = event
  const apMac = connectionHistoryMac(event.ap_mac ?? '')
  const siteId = String(props.siteId), launchId = props.launchId
  const acId = String(props.acId), addressId = String(props.addressId)
  if (!visible.value || !role || !address || !apMac || event.session_id === undefined || !pages.value.some(page =>
    String(page.site_id) === siteId && page.launch_id === launchId && String(page.ac_id) === acId
      && String(page.address_id) === addressId && page.events.includes(event),
  )) return

  clearRaw()
  const request = rawController = new AbortController()
  const fromNs = event.observed_at_ns
  const previousId = BigInt(event.task_id) - 1n
  const after = previousId > 0n ? {
    observed_at_ns: fromNs,
    task_id: previousId > BigInt(Number.MAX_SAFE_INTEGER) ? String(previousId) : Number(previousId),
  } : undefined
  rawLoading.value = true
  try {
    const result = await getAcFitApConnectionHistoryPage(
      { siteId, launchId, acId, addressId, role, address, apMac },
      { fromNs, beforeNs: String(BigInt(fromNs) + 1n), after, signal: request.signal },
    )
    if (rawController !== request) return
    const matches = result.observations.filter(row => row.task_id === String(event.task_id)
      && row.session_id === String(event.session_id) && row.observed_at_ns === fromNs
      && row.raw_receipt_sha256 === event.raw_receipt_sha256 && row.reason === null
      && (event.fit_ap_id === undefined || String(row.fit_ap_id) === String(event.fit_ap_id))
      && (event.fit_ap_assignment_period === undefined || String(row.fit_ap_assignment_period) === String(event.fit_ap_assignment_period))
      && row.record?.apid === String(event.apid))
    if (matches.length !== 1) throw new Error('未核实所选快照的 AP 连接记录。')
    connectionObservation.value = matches[0]
  } catch (cause) {
    if (rawController === request) rawError.value = cause instanceof Error ? cause.message : 'AC 连接记录读取失败'
  } finally {
    if (rawController === request) {
      rawController = undefined
      rawLoading.value = false
    }
  }
}

watch([days, closedHistoryEnd], () => {
  if (visible.value) void load()
})

watch(visible, value => {
  if (value) return
  controller?.abort()
  requestVersion++
  loading.value = false
  clearRaw()
})

watch(() => [props.siteId, props.launchId, props.acId, props.addressId], () => {
  controller?.abort()
  clearRaw()
  requestVersion++
  pages.value = []
  fromNs.value = undefined
  beforeNs.value = undefined
  page.value = undefined
  error.value = ''
  loading.value = false
})

onBeforeUnmount(() => {
  requestVersion++
  controller?.abort()
  rawController?.abort()
  rawController = undefined
})
</script>

<template>
  <el-button data-testid="ac-fit-ap-history-events-open" @click="open">查询 AC/FIT-AP 历史</el-button>
  <el-dialog v-model="visible" title="AC/FIT-AP 历史" width="min(960px, 92vw)">
    <AcFitApClosedHistoryEnd v-if="visible && closedAtNs" v-model="closedHistoryEnd" :closed-at-ns="closedAtNs" />
    <label v-if="visible" class="history-range">
      观测范围
      <select v-model.number="days">
        <option :value="1">近 24 小时</option>
        <option :value="7">近 7 天</option>
        <option :value="31">近 31 天</option>
      </select>
    </label>
    <div v-loading="loading" data-testid="ac-fit-ap-history-events">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <p class="coverage-note">仅使用完整已提交快照和 Raw 回执生成 APID 明确的状态变化。AP 缺席不会生成离线事件；来源或 generation 改变时会列为无法确认。</p>
      <el-table :data="pages.flatMap(item => item.events)" size="small" empty-text="所选时间窗内没有可核验的状态变化">
        <el-table-column label="采集时间" min-width="190">
          <template #default="{ row }">
            <div :title="row.observed_at_ns">{{ timeLabel(row.observed_at_ns) }}</div>
            <div v-if="row.previous_observed_at_ns" :title="row.previous_observed_at_ns">前次 {{ timeLabel(row.previous_observed_at_ns) }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="apid" label="APID" width="110" />
        <el-table-column label="AP" min-width="150">
          <template #default="{ row }">
            <div>{{ row.ap_name || '—' }}</div>
            <div v-if="row.fit_ap_id !== undefined">FIT-AP ID {{ row.fit_ap_id }}<template
              v-if="row.fit_ap_assignment_period !== undefined"> · 归属期 {{ row.fit_ap_assignment_period }}</template></div>
            <div v-else>档案身份未核实</div>
          </template>
        </el-table-column>
        <el-table-column label="AC 报告状态" min-width="140"><template #default="scope">{{ eventLabel(scope.row) }}</template></el-table-column>
        <el-table-column label="证据任务" min-width="180"><template #default="scope">{{ scope.row.previous_task_id }} → {{ scope.row.task_id }}</template></el-table-column>
      </el-table>
      <section v-if="pages.some(item => item.events.length)" class="event-evidence">
        <h4>Raw 摘要</h4>
        <p v-for="event in pages.flatMap(item => item.events)" :key="`${event.task_id}:${event.apid}`">
          <template v-if="event.role && event.address">
            AC ID {{ event.ac_id }} · 地址 ID {{ event.address_id }} · {{ event.role === 'PRIMARY' ? '主管理' : '备用' }} {{ event.address }} ·
          </template>
          APID {{ event.apid }} · 前一快照 {{ event.previous_raw_sha256 }} · 当前快照 {{ event.raw_sha256 }}
          <el-button v-if="event.previous_session_id !== undefined" link type="primary" data-testid="ac-fit-ap-history-previous-raw" :disabled="rawLoading"
            @click="openRaw(event, true, inventoryCommand)">前一快照清单</el-button>
          <el-button v-if="event.session_id !== undefined" link type="primary" data-testid="ac-fit-ap-history-current-raw" :disabled="rawLoading"
            @click="openRaw(event, false, inventoryCommand)">当前快照清单</el-button>
          <el-button v-if="event.role && event.address && event.session_id !== undefined && connectionHistoryMac(event.ap_mac ?? '')"
            link type="primary" data-testid="ac-fit-ap-history-connection-record" :disabled="rawLoading"
            @click="openConnectionRecord(event)">查看当次连接记录</el-button>
        </p>
      </section>
      <section v-if="capwapUpdates.length" class="event-evidence" data-testid="ac-fit-ap-capwap-time-updates">
        <h4>最近接入时刻更新</h4>
        <p v-for="update in capwapUpdates" :key="`${update.task_id}:${update.apid}`">
          {{ update.ap_name }} · APID {{ update.apid }}<template
            v-if="update.fit_ap_id !== undefined"> · FIT-AP ID {{ update.fit_ap_id }}<template
              v-if="update.fit_ap_assignment_period !== undefined"> · 归属期 {{ update.fit_ap_assignment_period }}</template></template>
          · {{ update.role === 'PRIMARY' ? '主用' : '备用' }} {{ update.address }}
          <br>设备记录时间 {{ update.previous_device_time }} → {{ update.device_time }}
          <br>采集时间 {{ timeLabel(update.previous_observed_at_ns) }} → {{ timeLabel(update.observed_at_ns) }}
          <el-button link type="primary" data-testid="ac-fit-ap-capwap-previous-raw" :disabled="rawLoading"
            @click="openRaw(update, true, connectionRecordCommand)">前一快照回显</el-button>
          <el-button link type="primary" data-testid="ac-fit-ap-capwap-current-raw" :disabled="rawLoading"
            @click="openRaw(update, false, connectionRecordCommand)">当前快照回显</el-button>
        </p>
      </section>
      <section v-if="rawLoading || rawError || connectionObservation || rawPreview" class="event-evidence">
        <p v-if="rawLoading" role="status">正在核验连接记录证据…</p>
        <el-alert v-if="rawError" :title="rawError" type="error" :closable="false" show-icon />
        <div v-if="connectionObservation?.record" data-testid="ac-fit-ap-history-connection-observation">
          <p>
            {{ connectionObservation.record.ap_name }} · APID {{ connectionObservation.record.apid }} · {{ connectionObservation.record.state }}<template
              v-if="connectionObservation.fit_ap_id !== undefined"> · FIT-AP ID {{ connectionObservation.fit_ap_id }}<template
                v-if="connectionObservation.fit_ap_assignment_period !== undefined"> · 归属期 {{ connectionObservation.fit_ap_assignment_period }}</template></template>
          </p>
          <p>设备记录时间 {{ connectionObservation.record.device_time }}<template v-if="connectionObservation.record.ip"> · {{ connectionObservation.record.ip }}</template></p>
        </div>
        <div v-if="rawPreview" class="event-raw-preview" data-testid="ac-fit-ap-history-raw-preview">
          <p>{{ rawPreview.snapshot }} · 任务 {{ rawPreview.taskId }} · 会话 {{ rawPreview.sessionId }}</p>
          <p><code>{{ rawCommand }}</code></p>
          <el-button v-if="rawCommand === inventoryCommand && rawPreview.outputs[connectionRecordCommand] !== undefined"
            link type="primary" data-testid="ac-fit-ap-history-raw-connection-output"
            @click="selectRawCommand(connectionRecordCommand)">连接记录回显</el-button>
          <el-button v-if="rawCommand === connectionRecordCommand && rawPreview.outputs[inventoryCommand] !== undefined"
            link type="primary" @click="selectRawCommand(inventoryCommand)">AP 清单回显</el-button>
          <p v-if="rawOutput === undefined">该快照未采集此命令。</p>
          <p v-else-if="rawOutput === ''">命令回显为空。</p>
          <pre v-else>{{ rawPage }}</pre>
          <div v-if="rawOutput && rawOutput.length > rawPreviewLimit" class="event-actions">
            <span>{{ rawOffset + 1 }}–{{ Math.min(rawOffset + rawPreviewLimit, rawOutput.length) }} / {{ rawOutput.length }} 字符</span>
            <el-button v-if="rawOffset > 0" link type="primary" @click="rawOffset -= rawPreviewLimit">上一段回显</el-button>
            <el-button v-if="rawOffset + rawPreviewLimit < rawOutput.length" link type="primary" @click="rawOffset += rawPreviewLimit">下一段回显</el-button>
          </div>
        </div>
      </section>
      <section v-if="pages.some(item => item.unresolved.length)" class="event-unresolved">
        <h4>无法确认的记录</h4>
        <p v-for="(item, index) in pages.flatMap(item => item.unresolved)" :key="`${item.task_id}:${item.apid ?? index}:${item.reason}`">
          任务 {{ item.task_id }} · {{ item.apid ? `APID ${item.apid} · ` : '' }}{{ endpointReasonLabels.get(item.reason) ?? item.reason }}
        </p>
      </section>
      <div class="event-actions">
        <span>已读取 {{ pages.reduce((count, item) => count + item.scanned_snapshots, 0) }} 个完整快照</span>
        <el-button v-if="page?.has_more" :disabled="loading" @click="load(true)">读取下一页</el-button>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.history-range { display: inline-flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.coverage-note { color: var(--el-text-color-secondary); line-height: 1.5; margin: 0 0 12px; }
.event-evidence, .event-unresolved { margin-top: 14px; overflow-wrap: anywhere; }
.event-evidence h4, .event-unresolved h4 { margin: 0 0 6px; }
.event-evidence p, .event-unresolved p { font-family: var(--el-font-family); font-size: 12px; margin: 4px 0; }
.event-raw-preview pre { max-height: 20rem; overflow: auto; white-space: pre-wrap; }
.event-actions { align-items: center; display: flex; justify-content: space-between; margin-top: 12px; }
</style>
