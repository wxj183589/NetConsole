<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getAcFitApHistoryEventPage, type AcFitApHistoryEvent, type AcFitApHistoryEventPage } from '../../api/v2AcFitApHistoryEvents'

const props = defineProps<{
  siteId: string | number
  launchId: string
  acId: string | number
  addressId: string | number
}>()

const visible = ref(false)
const loading = ref(false)
const error = ref('')
const page = ref<AcFitApHistoryEventPage>()
const pages = ref<AcFitApHistoryEventPage[]>([])
const fromNs = ref<number>()
const beforeNs = ref<number>()
let controller: AbortController | undefined
let requestVersion = 0

const stateLabel = (state: string) => state === 'online' ? '运行' : state === 'offline' ? '离线' : '未知'
const eventLabel = (event: AcFitApHistoryEvent) => `${stateLabel(event.previous_state)} → ${stateLabel(event.state)}`
const timeLabel = (value: string) => {
  const milliseconds = Number(BigInt(value) / 1_000_000n)
  return Number.isFinite(milliseconds) ? new Date(milliseconds).toLocaleString() : '时间无效'
}

async function load(next = false) {
  controller?.abort()
  controller = new AbortController()
  const activeController = controller
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try {
    const prior = next ? pages.value.at(-1) : undefined
    if (!next) {
      pages.value = []
      beforeNs.value = Date.now()
      fromNs.value = beforeNs.value - 24 * 60 * 60 * 1000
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
  } catch (cause) {
    if (version === requestVersion && !activeController.signal.aborted) {
      error.value = 'AC FIT-AP 状态历史读取失败。请确认当前 AC 管理地址和采集数据。'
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

watch(() => [props.siteId, props.launchId, props.acId, props.addressId], () => {
  controller?.abort()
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
})
</script>

<template>
  <el-button data-testid="ac-fit-ap-history-events-open" @click="open">查询 AC 快照状态变化</el-button>
  <el-dialog v-model="visible" title="AC/FIT-AP 状态变化" width="min(960px, 92vw)">
    <div v-loading="loading" data-testid="ac-fit-ap-history-events">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <p class="coverage-note">仅使用完整已提交快照和 Raw 回执生成 APID 明确的状态变化。AP 缺席不会生成离线事件；来源或 generation 改变时会列为无法确认。</p>
      <el-table :data="pages.flatMap(item => item.events)" size="small" empty-text="所选时间窗内没有可核验的状态变化">
        <el-table-column label="观测时间" min-width="175"><template #default="scope">{{ timeLabel(scope.row.observed_at_ns) }}</template></el-table-column>
        <el-table-column prop="apid" label="APID" width="110" />
        <el-table-column prop="ap_name" label="AP" min-width="150" />
        <el-table-column label="AC 报告状态" min-width="140"><template #default="scope">{{ eventLabel(scope.row) }}</template></el-table-column>
        <el-table-column label="证据任务" min-width="180"><template #default="scope">{{ scope.row.previous_task_id }} → {{ scope.row.task_id }}</template></el-table-column>
      </el-table>
      <section v-if="pages.some(item => item.events.length)" class="event-evidence">
        <h4>Raw 摘要</h4>
        <p v-for="event in pages.flatMap(item => item.events)" :key="`${event.task_id}:${event.apid}`">
          APID {{ event.apid }} · 前一快照 {{ event.previous_raw_sha256 }} · 当前快照 {{ event.raw_sha256 }}
        </p>
      </section>
      <section v-if="pages.some(item => item.unresolved.length)" class="event-unresolved">
        <h4>无法确认的记录</h4>
        <p v-for="(item, index) in pages.flatMap(item => item.unresolved)" :key="`${item.task_id}:${item.apid ?? index}:${item.reason}`">
          任务 {{ item.task_id }} · {{ item.apid ? `APID ${item.apid} · ` : '' }}{{ item.reason }}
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
.coverage-note { color: var(--el-text-color-secondary); line-height: 1.5; margin: 0 0 12px; }
.event-evidence, .event-unresolved { margin-top: 14px; overflow-wrap: anywhere; }
.event-evidence h4, .event-unresolved h4 { margin: 0 0 6px; }
.event-evidence p, .event-unresolved p { font-family: var(--el-font-family); font-size: 12px; margin: 4px 0; }
.event-actions { align-items: center; display: flex; justify-content: space-between; margin-top: 12px; }
</style>
