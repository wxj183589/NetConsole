<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { getGroundExecutionModes, getGroundReplayPreflight, getGroundManagedRun, startGroundIsolatedStandard, startGroundMode, stopGroundManagedRun } from '../../api/groundUnattended'
import { ApiRequestError } from '../../api/client'
import type { GroundModeActionResponse, GroundExecutionMode, GroundExecutionModes, GroundManagedRunKey, GroundManagedRunStatus, GroundReplaySource, GroundReplayPreflight } from '../../types/groundUnattended'
import GroundResourceReadout from './GroundResourceReadout.vue'
import GroundTerminalRunReadout from './GroundTerminalRunReadout.vue'
import { SITE_CONTEXT_CHANGED_EVENT, LEGACY_SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const labels: Record<GroundExecutionMode, string> = {
  STANDARD: '标准采集', COLLECT_ONLY: '仅采集原始数据', OFFLINE_REPLAY: '离线重放',
}
const terminal = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
const capability = ref<GroundExecutionModes | null>(null)
const selected = ref<GroundExecutionMode>('STANDARD')
const replaySource = ref<GroundReplaySource | ''>('')
const resultSource = ref<GroundReplaySource | ''>('')
const preflight = ref<GroundReplayPreflight | null>(null)
const preflightError = ref('')
const preflighting = ref(false)
let preflightRequest: AbortController | undefined
const preflightLabels = { NEEDS_REPLAY: '原始证据已核验，尚未发布历史', PUBLISHED: '已核验并发布历史', BLOCKED: '预检未通过' }
const preflightReasons = {
  RAW_UNVERIFIED: '原始封段或回执不可核验',
  PARSER_REJECTED: '原始证据已核验，但当前解析器不支持其中的记录',
  HISTORY_UNVERIFIED: '已有历史不完整、冲突或不可读取',
}
const replayLabels: Record<GroundReplaySource, string> = { quick_ping: '快 Ping 批次', syslog: 'Syslog' }
const replaySources = computed(() => selected.value === 'OFFLINE_REPLAY'
  ? (capability.value?.v2_replay_sources || []).filter(source => source === 'quick_ping' || source === 'syslog')
  : [])
const chooseSource = computed(() => replaySources.value.length > 0)
const sourceChosen = computed(() => Boolean(replaySource.value && replaySources.value.includes(replaySource.value)))
const pending = ref(false)
const stopping = ref(false)
const error = ref('')
const runError = ref('')
const result = ref<GroundModeActionResponse | null>(null)
const runKey = ref<GroundManagedRunKey | null>(null)
const run = ref<GroundManagedRunStatus | null>(null)
const current = computed(() => capability.value?.modes.find(row => row.mode === selected.value))
const canIsolatedStandard = computed(() => selected.value === 'STANDARD' && capability.value?.isolated_standard_available === true)
const terminalMode = computed(() => {
  const mode = selected.value
  return mode !== 'STANDARD' && current.value?.can_read_terminal === true ? mode : null
})
const trackedCapability = computed(() => {
  const track = runKey.value
  if (track && capability.value?.site_id === track.site_id) return capability.value.modes.find(row => row.mode === track.mode)
})
const tracking = computed(() => Boolean(runKey.value && !terminal.has(run.value?.state || '')))
const returnBlocked = computed(() => pending.value || stopping.value || tracking.value)
const displayedProgress = computed(() => runKey.value ? run.value?.progress : result.value?.progress)
const segmentLabels = {
  SEALED: '封段完成',
  SEALED_PARTIAL: '已封存确认数据，采集未完整完成',
  NOT_SEALED: '未封段',
  SEAL_FAILED: '封段失败，已确认原始数据保留',
} as const
const transferLabels = {
  EXPORTED: '隔离导出包已写入并回读校验',
  NOT_EXPORTED: '本次未生成导出包',
  EXPORT_UNCONFIRMED: '导出未确认，封段原数据保留',
} as const
const issueLabels = new Map([
  ['CANCELLED', '采集或重放已停止'],
  ['CAPTURE_GENERATION_UNAVAILABLE', '当前采集代次已封段或无法核验，未启动该源采集'],
  ['DURABILITY_UNCONFIRMED', '本次原始数据写入未获确认'],
  ['SOURCE_DRAIN_UNCONFIRMED', '采集源未确认排空，未封段或导出'],
  ['RECEIPT_READ_FAILED', '无法读取或校验原始回执'],
  ['ANALYSIS_LEDGER_FAILED', '无法核对已有的处理记录，尚未写入本次结果'],
  ['FAILURE_RECEIPT_FAILED', '处理失败，且未能保存失败记录'],
  ['PARSE_FAILED', '解析失败'],
  ['PROJECT_FAILED', '业务结果写入失败'],
])
function issueText(code: string) { return issueLabels.get(code) ?? code }
const displayedMode = computed(() => runKey.value?.mode || result.value?.mode)
const canStop = computed(() => tracking.value && trackedCapability.value?.can_stop
  && !runError.value && (run.value?.state === 'RUNNING' || run.value?.state === 'QUEUED'))
let revision = 0
let active = false
let timer: ReturnType<typeof setTimeout> | undefined
let polling: AbortController | undefined

function haltPolling() {
  clearTimeout(timer)
  timer = undefined
  polling?.abort()
  polling = undefined
}
function sameRun(key: GroundManagedRunKey, observed: GroundManagedRunStatus) {
  return key.run_id === observed.run_id && key.site_id === observed.site_id && key.mode === observed.mode
}
function forgetRun() {
  haltPolling()
  runKey.value = null
  run.value = null
  runError.value = ''
}
async function poll() {
  const key = runKey.value
  if (!active || !key || !tracking.value || !trackedCapability.value?.can_status || polling || stopping.value) return
  const generation = revision
  const controller = new AbortController()
  polling = controller
  try {
    const observed = await getGroundManagedRun(key, controller.signal)
    if (polling !== controller || generation !== revision) return
    if (!sameRun(key, observed)) throw new Error('后台返回的任务与当前局点不符')
    run.value = observed
    runError.value = ''
  } catch (e) {
    if (polling !== controller || generation !== revision) return
    // A temporary control conflict is not proof the exact scoped run is absent.
    if (e instanceof ApiRequestError && e.status === 404 && e.code === 'GROUND_V2_RUN_NOT_FOUND') {
      forgetRun()
      runError.value = '当前局点无此任务'
      result.value = null
      return
    }
    runError.value = e instanceof Error ? e.message : '尚未更新当前任务状态'
  } finally {
    if (polling === controller) {
      polling = undefined
      if (active && generation === revision && tracking.value && trackedCapability.value?.can_status) timer = setTimeout(poll, runError.value ? 5000 : 1000)
    }
  }
}
function clearPreflight() {
  preflightRequest?.abort()
  preflightRequest = undefined
  preflight.value = null
  preflightError.value = ''
  preflighting.value = false
}
async function inspectReplay() {
  const site = capability.value?.site_id
  const source = replaySource.value
  if (!site || !source || !sourceChosen.value || pending.value || preflighting.value
    || capability.value?.v2_replay_preflight_available !== true) return
  clearPreflight()
  const request = new AbortController()
  preflightRequest = request
  preflighting.value = true
  try {
    const result = await getGroundReplayPreflight(site, source, request.signal)
    if (preflightRequest !== request) return
    if (result.site_id !== site || result.source !== source || !preflightLabels[result.state]) {
      throw new Error('该预检结果不属于已选择的来源')
    }
    preflight.value = result
  } catch {
    if (preflightRequest === request) preflightError.value = '暂时无法核验所选来源；没有启动重放。'
  } finally {
    if (preflightRequest === request) {
      preflightRequest = undefined
      preflighting.value = false
    }
  }
}
async function refresh() {
  clearPreflight()
  haltPolling()
  const generation = ++revision
  capability.value = null
  replaySource.value = ''
  error.value = ''
  try {
    const data = await getGroundExecutionModes()
    if (generation !== revision) return
    capability.value = data
    if (runKey.value && runKey.value.site_id !== data.site_id) forgetRun()
    void poll()
  } catch (e) {
    if (generation === revision) error.value = e instanceof Error ? e.message : '无法读取当前局点的执行模式'
  }
}
function siteChanged() {
  clearPreflight()
  forgetRun()
  result.value = null
  pending.value = false
  stopping.value = false
  if (active) void refresh()
  else ++revision
}
async function start() {
  const mode = selected.value
  const site = capability.value?.site_id
  const modeAccess = current.value
  if (!site || pending.value || tracking.value || preflighting.value || (chooseSource.value && !sourceChosen.value)) return
  const source = chooseSource.value ? replaySource.value : ''
  if (mode === 'STANDARD' ? !canIsolatedStandard.value : !modeAccess?.available) return
  const generation = revision
  clearPreflight()
  pending.value = true
  forgetRun()
  result.value = null
  error.value = ''
  try {
    const action = mode === 'STANDARD' ? await startGroundIsolatedStandard(site)
      : source ? await startGroundMode(mode, site, source) : await startGroundMode(mode, site)
    if (generation !== revision) return
    resultSource.value = source
    result.value = action
    if (mode !== 'STANDARD' && action.accepted && modeAccess?.can_status && /^v2run_[0-9a-f]{32}$/.test(action.run_id)) {
      runKey.value = { mode, run_id: action.run_id, site_id: site }
      void poll()
    }
  } catch (e) {
    if (generation === revision) error.value = e instanceof Error ? e.message : '任务未启动'
  } finally {
    if (generation === revision) pending.value = false
  }
}
async function stop() {
  const key = runKey.value
  if (!key || !canStop.value || stopping.value) return
  const generation = revision
  stopping.value = true
  haltPolling()
  try {
    const observed = await stopGroundManagedRun(key)
    if (generation !== revision) return
    if (!sameRun(key, observed)) throw new Error('后台返回的任务与当前局点不符')
    run.value = observed
    runError.value = ''
  } catch (e) {
    if (generation === revision) runError.value = e instanceof Error ? e.message : '未确认停止请求'
  } finally {
    if (generation === revision) {
      stopping.value = false
      if (tracking.value && trackedCapability.value?.can_status) timer = setTimeout(poll, 1000)
    }
  }
}
function activate() {
  if (active) return
  active = true
  if (!pending.value && !stopping.value) void refresh()
}
onActivated(activate)
onDeactivated(() => { active = false; clearPreflight(); haltPolling() })
onMounted(() => {
  activate()
  for (const name of [SITE_CONTEXT_CHANGED_EVENT, LEGACY_SITE_CONTEXT_CHANGED_EVENT]) window.addEventListener(name, siteChanged)
})
onBeforeUnmount(() => {
  clearPreflight()
  active = false
  haltPolling()
  ++revision
  for (const name of [SITE_CONTEXT_CHANGED_EVENT, LEGACY_SITE_CONTEXT_CHANGED_EVENT]) window.removeEventListener(name, siteChanged)
})
</script>
<template>
  <section class="mode-card">
    <header>
      <h1>地面无人值守 · 执行模式</h1>
      <RouterLink v-if="!returnBlocked" :to="{ name: 'ground-unattended' }">返回标准工作区</RouterLink>
      <span v-else data-test="return-standard-blocked" role="status">请先确认当前任务结束，再返回标准工作区。</span>
    </header>
    <p>局点：{{ capability?.site_id || '正在读取' }}</p>
    <label>运行模式
      <select v-model="selected" :disabled="!capability || pending || tracking" @change="forgetRun(); clearPreflight(); result = null; replaySource = ''; error = ''">
        <option v-for="item in capability?.modes || []" :key="item.mode" :value="item.mode">{{ labels[item.mode] }} · {{ item.mode }}</option>
      </select>
    </label>
    <p v-if="selected === 'COLLECT_ONLY'">只保存原始数据和必要运行信息，不加载业务图表。</p>
    <p v-if="selected === 'OFFLINE_REPLAY'">只处理已登记的离线输入，不发起设备采集。</p>
    <label v-if="chooseSource">离线重放来源
      <select v-model="replaySource" :disabled="pending || tracking" data-test="offline-replay-source"
              @change="clearPreflight(); result = null; error = ''">
        <option disabled value="">请选择单个来源</option>
        <option v-for="source in replaySources" :key="source" :value="source">{{ replayLabels[source] }}</option>
      </select>
    </label>
    <template v-if="chooseSource && capability?.v2_replay_preflight_available">
      <el-button data-test="inspect-offline-replay" :disabled="!sourceChosen || !current?.available || preflighting || pending"
                 :loading="preflighting" @click="inspectReplay">预检所选来源</el-button>
      <p v-if="preflightError" role="alert">{{ preflightError }}</p>
      <div v-if="preflight" data-test="replay-preflight-result" role="status">
        <p>{{ replayLabels[preflight.source] }} · {{ preflightLabels[preflight.state] }}</p>
        <p>采集运行：{{ preflight.source_run_id }}；已核验原始观测 {{ preflight.verified_observations }}/{{ preflight.expected_observations }} 条，
          已核验历史事实 {{ preflight.verified_facts }} 条。</p>
        <p v-if="preflight.issue">{{ preflightReasons[preflight.issue] }}</p>
        <p>这是只读核验，没有执行重放。</p>
      </div>
    </template>
    <p v-if="current && !current.available" role="status">{{ current.reason }}</p>
    <p v-if="canIsolatedStandard">隔离标准流程会验证持久化、解析和投影，不启动现场采集。</p>
    <el-button v-if="canIsolatedStandard" :disabled="pending || tracking" :loading="pending"
               data-test="start-isolated-standard" @click="start">执行 V2 隔离标准流程</el-button>
    <RouterLink v-if="selected === 'STANDARD' && current?.available" :to="{ name: 'ground-unattended' }">进入标准采集控制台</RouterLink>
    <el-button v-if="selected !== 'STANDARD'" type="primary" :disabled="!current?.available || pending || tracking || preflighting || (chooseSource && !sourceChosen)" :loading="pending" @click="start">执行所选模式</el-button>
    <el-button :disabled="pending || stopping" @click="refresh">刷新可用能力</el-button>
    <el-button v-if="trackedCapability?.can_stop && tracking" data-test="stop-managed" :disabled="!canStop || stopping" :loading="stopping" @click="stop">请求停止当前任务</el-button>
    <p v-if="runKey" role="status">任务 {{ runKey.run_id }} · {{ run?.state || '等待后台状态' }} <span v-if="run?.message">· {{ run.message }}</span></p>
    <p v-else-if="result" role="status"><span v-if="resultSource">{{ replayLabels[resultSource] }} · </span>{{ result.state }} · {{ result.message }} <span v-if="result.task_id">任务 {{ result.task_id }}</span></p>
    <p v-if="runError" role="alert">{{ runError }}</p>
    <dl v-if="displayedProgress" aria-label="本次任务处理计数">
      <dt>{{ displayedMode === 'OFFLINE_REPLAY' ? '已读取归档观测' : '已接收' }}</dt><dd>{{ displayedProgress.received }}</dd>
      <dt>{{ displayedMode === 'OFFLINE_REPLAY' ? '已核验原始回执' : '已确认持久化' }}</dt><dd>{{ displayedProgress.persisted }}</dd>
      <dt>已解析</dt><dd>{{ displayedProgress.parsed }}</dd>
      <dt>已投影</dt><dd>{{ displayedProgress.projected }}</dd>
      <dt>失败</dt><dd>{{ displayedProgress.failed }}</dd>
      <template v-if="displayedMode !== 'OFFLINE_REPLAY'"><dt>重复原始回执</dt><dd>{{ displayedProgress.duplicate_raw_receipts }}</dd></template>
      <template v-if="displayedProgress.raw_segment_state">
        <dt>原始数据封段</dt><dd>{{ segmentLabels[displayedProgress.raw_segment_state] }}</dd>
        <dt>导出</dt><dd>{{ displayedProgress.raw_transfer_state ? transferLabels[displayedProgress.raw_transfer_state] : '未配置导出' }}</dd>
      </template>
      <template v-if="displayedProgress.last_issue"><dt>最近问题</dt><dd :title="displayedProgress.last_issue">{{ issueText(displayedProgress.last_issue) }}</dd></template>
    </dl>
    <ul v-if="displayedProgress?.source_counts?.length" aria-label="本次任务逐源状态">
      <li v-for="source in displayedProgress.source_counts" :key="source.name">
        {{ source.name }}：已接收 {{ source.received }}，已确认持久化 {{ source.persisted }}，失败 {{ source.failed }}
        <span v-if="source.raw_segment_state"> · {{ segmentLabels[source.raw_segment_state] }}</span>
        <span v-if="source.last_issue" :title="source.last_issue"> · {{ issueText(source.last_issue) }}</span>
      </li>
    </ul>
    <p v-if="error" role="alert">{{ error }}</p>
    <GroundTerminalRunReadout
      v-if="capability?.site_id && terminalMode"
      :key="`${capability.site_id}:${terminalMode}`"
      :site-id="capability.site_id"
      :mode="terminalMode"
    />
    <GroundResourceReadout v-if="capability?.can_resources" :site-id="capability.site_id" />
  </section>
</template>
<style scoped>
.mode-card { max-width: 54rem; margin: 1.5rem auto; padding: 1.5rem; border: 1px solid var(--el-border-color); border-radius: .5rem; }
header { display: flex; align-items: baseline; justify-content: space-between; gap: 1rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem; }
dd { margin: 0; font-variant-numeric: tabular-nums; }
select { margin-inline-start: .6rem; padding: .35rem; }
</style>
