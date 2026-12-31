<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiErrorDetail } from '../../api/client'
import type { IntegerWireId } from '../../api/v2IntegerCatalog'
import {
  UNATTENDED_OWNERS, getIntegerUnattendedStatus, getIntegerUnattendedTasks, stopIntegerUnattended,
  type IntegerUnattendedStatus, type IntegerUnattendedTasks, type UnattendedOwner,
} from '../../api/v2IntegerUnattended'
import NcStatusTag from '../../components/NcStatusTag.vue'

const props = defineProps<{ siteId: IntegerWireId; launchId: string }>()
const status = ref<IntegerUnattendedStatus>()
const tasks = ref<IntegerUnattendedTasks>()
const busy = ref<'status' | 'stop' | 'tasks'>()
const error = ref('')
const confirming = ref(false)
let request: AbortController | undefined

const names: Record<UnattendedOwner, string> = {
  quick_ping: 'Quick Ping', syslog: 'Syslog', heartbeat: 'Heartbeat',
  fit_ap_optical: 'FIT-AP 光衰', switch_lldp: '交换机 LLDP',
  switch_port_inventory: '交换机端口', config_snapshot: '配置采集', ac_fit_ap_resources: 'AC/FIT-AP 资源', mr_mesh_link: 'MR Mesh-Link', ac_mesh_link: 'AC Mesh-Link', device_diagnostic: 'Device diagnostic',
}
const aggregateLabels: Record<IntegerUnattendedStatus['state'], string> = {
  EMPTY: '没有已绑定的采集所有者', OPEN: '当前会话开放（不代表正在采集）',
  DRAIN_PENDING: '已请求停止，排空尚未确认', DRAINED: '已确认所有已绑定的所有者排空',
  DRAIN_FAILED: '资源释放已确认，但持久化收尾失败',
}
const availabilityLabels: Record<IntegerUnattendedStatus['availability'], string> = {
  EMPTY: '无已绑定所有者', PARTIAL: '仅部分所有者已绑定', ALL_CONFIGURED: '全部列出的所有者已绑定',
}
const ownerLabels: Record<IntegerUnattendedStatus['owners'][UnattendedOwner]['state'], string> = {
  NOT_CONFIGURED: '未绑定', NOT_STARTED: '未启动', ATTEMPTED: '曾尝试执行（非完成证明）',
  OWNED: '仍持有所有者', QUEUED: '等待调度（未启动）', BUSY: '操作处理中（可能为查询）', UNKNOWN: '未知',
  READY: '就绪', RUNNING: '运行中', PARTIAL: '部分可用', STOPPED: '已停止',
  UNAVAILABLE: '不可用', COMPLETED: '已完成', CANCELLED: '已取消', FAILED: '失败', DRAIN_UNCONFIRMED: '排空未确认',
}
const drainLabels: Record<IntegerUnattendedStatus['owners'][UnattendedOwner]['drain'], string> = {
  NOT_CONFIGURED: '不适用', NOT_PROBED: '尚未检查', DRAINED: '已确认排空',
  UNCONFIRMED: '未确认排空', FINALIZATION_FAILED: '持久化收尾失败',
}
const taskReadLabels: Record<IntegerUnattendedTasks['quick_ping_task']['status'], string> = {
  NOT_BOUND: '未绑定当前任务批准', NOT_AUTHORIZED: '读取批准已失效',
  BUSY: '所有者仍在执行，等待后读取', UNAVAILABLE: '当前 Tasks 存储暂不可读取', READ: '已读取实际 Tasks 记录',
}
const taskBindingLabels: Record<'NOT_STARTED' | 'READ' | 'UNAVAILABLE', string> = {
  NOT_STARTED: '尚未产生 Tasks 记录', READ: '已关联实际 Tasks 记录', UNAVAILABLE: 'Tasks 记录暂不可读取',
}
const canStop = computed(() => !busy.value && Boolean(status.value
  && (status.value.state === 'OPEN' || status.value.state === 'DRAIN_PENDING')))

function reset() {
  request?.abort()
  request = undefined
  busy.value = undefined
  status.value = undefined
  tasks.value = undefined
  confirming.value = false
  error.value = ''
}

async function perform(operation: 'status' | 'stop' | 'tasks') {
  if (busy.value || (operation === 'stop' && (!confirming.value || !canStop.value))) return
  confirming.value = false
  const current = new AbortController()
  request = current
  const scope = { siteId: props.siteId, launchId: props.launchId }
  const previousStatus = status.value
  const previousTasks = tasks.value
  const active = () => request === current && !current.signal.aborted
    && String(props.siteId) === String(scope.siteId) && props.launchId === scope.launchId
  busy.value = operation
  error.value = ''
  status.value = undefined
  tasks.value = undefined
  try {
    let result: IntegerUnattendedStatus
    if (operation === 'stop') {
      try {
        result = await stopIntegerUnattended(scope, current.signal)
      } catch (cause) {
        if (!active()) return
        // A terminal durable-finalization failure is returned as HTTP 503.
        // Read the authoritative status once; never retry the mutating POST.
        if (apiErrorDetail(cause).status !== 503) throw cause
        result = await getIntegerUnattendedStatus(scope, current.signal)
        if (!active()) return
        if (result.state === 'OPEN' || result.state === 'EMPTY') {
          error.value = '停止请求未获确认，请核对当前状态后再操作。'
        }
      }
    } else if (operation === 'tasks') {
      const read = await getIntegerUnattendedTasks(scope, current.signal)
      if (active()) tasks.value = read
      result = read
    } else {
      result = await getIntegerUnattendedStatus(scope, current.signal)
    }
    if (active()) status.value = result
  } catch (cause) {
    if (!active()) return
    if (previousStatus) status.value = previousStatus
    if (previousTasks) tasks.value = previousTasks
    const detail = apiErrorDetail(cause)
    error.value = detail.status === 401 ? 'Desktop 会话未认证，未取得当前状态。'
      : detail.status === 409 ? '当前局点或会话已变化，未取得有效状态。'
        : operation === 'stop' ? '停止请求未获确认，不能认定已经排空。请刷新 Host 状态。'
          : '当前状态不可用，请重新刷新。'
  } finally {
    if (request === current) {
      request = undefined
      busy.value = undefined
    }
  }
}

watch(() => [props.siteId, props.launchId], () => {
  reset()
  void perform('status')
}, { immediate: true })
onBeforeUnmount(reset)
</script>

<template>
  <section class="integer-unattended" aria-label="V2 无人值守">
    <h2>无人值守 · 统一状态与停止</h2>
    <p>仅观察当前会话已绑定的采集业务。{{ status?.aggregate_start_available ? "统一启动请在地面无人值守工作区配置所选业务。" : "当前各业务需独立启动。" }} 不提供自动续跑。</p>
    <div class="controls">
      <button type="button" data-testid="unattended-refresh" :disabled="Boolean(busy)" @click="perform('status')">刷新状态</button>
      <button type="button" data-testid="unattended-tasks" :disabled="Boolean(busy)" @click="perform('tasks')">读取当前任务记录</button>
      <button type="button" data-testid="unattended-stop" :disabled="!canStop || confirming" @click="confirming = true">
        {{ status?.state === 'DRAIN_PENDING' ? '再次确认排空' : '停止当前会话全部采集' }}
      </button>
    </div>
    <div v-if="confirming" role="group" aria-label="确认统一停止" class="confirmation">
      <p>此操作会停止并锁定本次 Host 会话的所有采集入口，不能在本会话重新启动。确定继续？</p>
      <button type="button" data-testid="unattended-confirm" @click="perform('stop')">确认停止</button>
      <button type="button" data-testid="unattended-cancel" @click="confirming = false">取消</button>
    </div>
    <p v-if="busy" role="status">{{ busy === 'stop' ? '正在请求停止并排空…' : '正在读取当前状态…' }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-if="status" data-testid="unattended-state">
      <p><NcStatusTag :status="status.state" :label="aggregateLabels[status.state]" /> · <NcStatusTag :status="status.availability" :label="availabilityLabels[status.availability]" /></p>
      <p v-if="status.terminal_for_launch">当前会话已禁止继续启动采集；状态刷新不会恢复采集权限。</p>
      <p v-if="status.state === 'DRAIN_PENDING'">请刷新状态或手动再次确认排空，尚未确认所有资源释放。</p>
      <p v-if="status.state === 'DRAIN_FAILED'" role="alert">不得认定为成功归档，请保留数据并检查收尾失败。</p>
      <table>
        <thead><tr><th>业务</th><th>所有者状态</th><th>排空证据</th></tr></thead>
        <tbody>
          <tr v-for="name in UNATTENDED_OWNERS" :key="name" :data-testid="'unattended-owner-' + name">
            <th scope="row">{{ names[name] }}</th>
            <td><NcStatusTag :status="status.owners[name].state" :label="ownerLabels[status.owners[name].state]" /></td>
            <td><NcStatusTag :status="status.owners[name].drain" :label="drainLabels[status.owners[name].drain]" /></td>
          </tr>
        </tbody>
      </table>
      <p>排空只表示 Host 确认的资源与收尾状态，不等同于全部业务已完成或全部历史已归档。</p>
      <section v-if="tasks" data-testid="unattended-task-evidence" aria-label="当前任务证据">
        <h3>当前 Host 任务记录（非全局历史）</h3>
        <p>Quick Ping：{{ taskReadLabels[tasks.quick_ping_task.status] }}</p>
        <div v-if="tasks.quick_ping_task.task">
          <p>Task ID：{{ tasks.quick_ping_task.task.task_id }} · Session ID：{{ tasks.quick_ping_task.task.session_id }}</p>
          <p>Tasks 库状态：<NcStatusTag :status="tasks.quick_ping_task.task.persisted_state" /></p>
          <p v-if="tasks.quick_ping_task.task.fact_evidence === 'VERIFIED'">已核验 Facts：{{ tasks.quick_ping_task.task.verified_facts }}</p>
          <p v-else-if="tasks.quick_ping_task.task.fact_evidence === 'UNCONFIRMED'" role="alert">Tasks 记为完成，但 Facts 尚未核验，不得视为完成。</p>
          <p v-else>未获得已完成任务的 Facts 证据。</p>
        </div>
        <div v-for="run in tasks.other_runs" :key="run.owner">
          <p>
            {{ run.owner === "mr_mesh_switch_history" ? "MR 主链路切换记录" : (names[run.owner as UnattendedOwner] || 'MR Channel Busy') }}：<span v-if="run.run_id !== null">Host 绑定 Run ID {{ run.run_id }}</span><span v-else>当前批准的有限采集会话</span>
            <span v-if="run.session_id !== null"> · Session ID {{ run.session_id }}</span>
            · {{ taskBindingLabels[run.tasks_binding] }}
          </p>
          <p v-if="run.tasks_has_more">当前运行仅展示最近 128 条任务，共 {{ run.tasks_total_count }} 条；完整记录请使用历史查询。</p>
          <ul v-if="run.tasks.length">
            <li v-for="task in run.tasks" :key="task.task_id">
              Task {{ task.task_id }} · Session {{ task.session_id }} · <NcStatusTag :status="task.state" />
              <span v-if="task.outcome !== null"> · <NcStatusTag :status="task.outcome" /></span>
              <span v-if="task.fact_count !== null"> · {{ task.operation==='SYSLOG' && task.outcome==='DRAIN_UNCONFIRMED' ? '已记录 Raw 条目（未封存 / Facts 未确认）' : task.operation==='SYSLOG' && task.outcome==='RAW_ONLY' ? 'Raw 封段记录（Facts 未确认）' : 'Facts' }} {{ task.fact_count }}</span>
            </li>
          </ul>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.integer-unattended { display: grid; gap: 8px; padding: 16px; }
.integer-unattended h2, .integer-unattended p { margin: 0; }
.controls, .confirmation { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.confirmation { padding: 8px; border: 1px solid currentColor; }
table { width: 100%; border-collapse: collapse; margin: 8px 0; }
th, td { text-align: left; padding: 8px; border-bottom: 1px solid var(--el-border-color); }
</style>
