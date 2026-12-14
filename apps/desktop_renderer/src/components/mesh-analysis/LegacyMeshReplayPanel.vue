<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getLegacyMeshV1Replay,
  getLegacyMeshV1Summary,
  listLegacyMeshV1Sessions,
  type LegacyMeshV1Record,
  type LegacyMeshV1Session,
  type LegacyMeshV1Summary,
} from '../../api/meshLegacy'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'

const summary = ref<LegacyMeshV1Summary | null>(null)
const sessions = ref<LegacyMeshV1Session[]>([])
const selected = ref<LegacyMeshV1Session | null>(null)
const links = ref<LegacyMeshV1Record[]>([])
const events = ref<LegacyMeshV1Record[]>([])
const sessionTotal = ref(0)
const sessionPage = ref(1)
const sessionPageSize = 25
const replayPage = ref(1)
const linkTotal = ref(0)
const eventTotal = ref(0)
const hasMoreLinks = ref(false)
const sessionFilter = ref('')
const startTime = ref('')
const endTime = ref('')
const loading = ref(false)
const replayLoading = ref(false)
const playbackRunning = ref(false)
const error = ref('')
const replayError = ref('')
let generation = 0
let summaryController: AbortController | null = null
let replayController: AbortController | null = null

const siteId = computed(() => activeSiteContext.value?.siteId || '')
const pageCount = computed(() => Math.max(1, Math.ceil(sessionTotal.value / sessionPageSize)))

function isAbort(reason: unknown): boolean {
  return reason instanceof DOMException && reason.name === 'AbortError'
}

function recordValue(record: LegacyMeshV1Record, key: string): string {
  const value = record[key]
  if (value === null || value === undefined || value === '') return '无数据'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function metricValue(record: LegacyMeshV1Record, key: string): string {
  const metrics = record.metrics
  if (!metrics || typeof metrics !== 'object') return '无数据'
  return recordValue(metrics as LegacyMeshV1Record, key)
}

function resetReplay(): void {
  replayController?.abort()
  replayController = null
  playbackRunning.value = false
  replayPage.value = 1
  links.value = []
  events.value = []
  linkTotal.value = 0
  eventTotal.value = 0
  hasMoreLinks.value = false
  replayError.value = ''
}

async function loadReplayPage(page: number, append: boolean, controller: AbortController): Promise<boolean> {
  if (!selected.value || controller.signal.aborted) return false
  replayLoading.value = true
  replayError.value = ''
  try {
    const result = await getLegacyMeshV1Replay(
      selected.value.session_ref,
      {
        page,
        page_size: 100,
        start_time: startTime.value.trim(),
        end_time: endTime.value.trim(),
      },
      controller.signal,
    )
    if (controller.signal.aborted) return false
    links.value = append ? [...links.value, ...result.links] : result.links
    events.value = append ? [...events.value, ...result.events] : result.events
    replayPage.value = result.page
    linkTotal.value = result.link_total
    eventTotal.value = result.event_total
    hasMoreLinks.value = result.has_more_links
    return true
  } catch (reason) {
    if (!isAbort(reason)) replayError.value = reason instanceof Error ? reason.message : '旧 MESH 回放失败'
    return false
  } finally {
    if (!controller.signal.aborted) replayLoading.value = false
  }
}

async function loadReplay(page = 1, append = false): Promise<void> {
  resetReplay()
  const controller = new AbortController()
  replayController = controller
  await loadReplayPage(page, append, controller)
  if (replayController === controller) replayLoading.value = false
}

async function continueReplay(): Promise<void> {
  if (!selected.value || replayLoading.value || !hasMoreLinks.value) return
  replayController?.abort()
  const controller = new AbortController()
  replayController = controller
  playbackRunning.value = true
  try {
    while (playbackRunning.value && hasMoreLinks.value && !controller.signal.aborted) {
      const loaded = await loadReplayPage(replayPage.value + 1, true, controller)
      if (!loaded) break
    }
  } finally {
    if (replayController === controller) {
      playbackRunning.value = false
      replayLoading.value = false
    }
  }
}

function pauseReplay(): void {
  playbackRunning.value = false
  replayController?.abort()
  replayController = null
  replayLoading.value = false
}

function selectSession(session: LegacyMeshV1Session): void {
  selected.value = session
  void loadReplay()
}

async function loadSessions(nextPage = 1, controller?: AbortController): Promise<void> {
  const activeController = controller || summaryController || new AbortController()
  try {
    const result = await listLegacyMeshV1Sessions(
      {
        page: nextPage,
        page_size: sessionPageSize,
        query: sessionFilter.value.trim(),
      },
      activeController.signal,
    )
    if (activeController.signal.aborted) return
    sessions.value = result.items
    sessionTotal.value = result.total
    sessionPage.value = result.page
    const current = selected.value && result.items.find((item) => item.session_ref === selected.value?.session_ref)
    selected.value = current || result.items[0] || null
    if (selected.value) await loadReplay()
    else resetReplay()
  } catch (reason) {
    if (!isAbort(reason)) error.value = reason instanceof Error ? reason.message : '旧 MESH 会话读取失败'
  }
}

async function reload(): Promise<void> {
  const currentGeneration = ++generation
  summaryController?.abort()
  resetReplay()
  summary.value = null
  sessions.value = []
  selected.value = null
  sessionTotal.value = 0
  error.value = ''
  if (!siteId.value || siteContextState.value === 'switching') return
  const controller = new AbortController()
  summaryController = controller
  loading.value = true
  try {
    const result = await getLegacyMeshV1Summary(controller.signal)
    if (controller.signal.aborted || currentGeneration !== generation) return
    summary.value = result
    if (result.available) await loadSessions(1, controller)
  } catch (reason) {
    if (!isAbort(reason) && currentGeneration === generation) {
      error.value = reason instanceof Error ? reason.message : '旧 MESH v1 状态读取失败'
    }
  } finally {
    if (currentGeneration === generation) loading.value = false
  }
}

function moveSession(delta: number): void {
  const next = Math.min(pageCount.value, Math.max(1, sessionPage.value + delta))
  if (next !== sessionPage.value) {
    summaryController?.abort()
    const controller = new AbortController()
    summaryController = controller
    void loadSessions(next, controller)
  }
}

watch(
  () => `${siteId.value}:${siteContextState.value}`,
  () => void reload(),
  { immediate: true },
)

onBeforeUnmount(() => {
  summaryController?.abort()
  replayController?.abort()
})
</script>

<template>
  <section class="legacy-mesh-panel" aria-labelledby="legacy-mesh-title">
    <div class="legacy-mesh-panel__heading">
      <div>
        <h2 id="legacy-mesh-title">旧 MESH v1 只读工作区</h2>
        <p>独立适配 numeric schema_version=1；不会写入或改写当前 MESH 分析数据。</p>
      </div>
      <el-button size="small" :loading="loading" @click="reload">刷新旧数据</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-alert v-else-if="summary && !summary.available" :title="summary.message" type="info" :closable="false" show-icon />
    <template v-if="summary?.available">
      <div class="legacy-mesh-panel__summary">
        <el-tag effect="plain">局点 {{ summary.site_id }}</el-tag>
        <el-tag type="success" effect="plain">会话 {{ summary.session_count }}</el-tag>
        <el-tag effect="plain">链路 {{ summary.link_count }}</el-tag>
        <el-tag effect="plain">事件 {{ summary.event_count }}</el-tag>
        <el-tag type="warning" effect="plain">只读</el-tag>
        <span>{{ summary.readable_database_count }}/{{ summary.database_count }} 个数据库可读</span>
      </div>
      <div class="legacy-mesh-panel__toolbar">
        <el-input v-model="sessionFilter" clearable placeholder="筛选来源或会话 ID" @keyup.enter="void loadSessions(1)" />
        <el-button :loading="loading" @click="void loadSessions(1)">查询会话</el-button>
        <span>第 {{ sessionPage }} / {{ pageCount }} 页，共 {{ sessionTotal }} 个会话</span>
        <el-button size="small" :disabled="sessionPage <= 1" @click="moveSession(-1)">上一页</el-button>
        <el-button size="small" :disabled="sessionPage >= pageCount" @click="moveSession(1)">下一页</el-button>
      </div>
      <div class="legacy-mesh-panel__grid">
        <div class="legacy-mesh-panel__sessions">
          <table class="legacy-mesh-table">
            <thead><tr><th>来源</th><th>射频 / 对端</th><th>时间范围</th><th>样本</th></tr></thead>
            <tbody>
              <tr v-for="session in sessions" :key="session.session_ref" :class="{ 'is-selected': selected?.session_ref === session.session_ref }" @click="selectSession(session)">
                <td><strong>{{ session.source_name }}</strong><small>{{ session.raw_session_id }}</small></td>
                <td>{{ session.radio ?? '无数据' }}<small>{{ session.peer_mac || '无对端字段' }}</small></td>
                <td><small>{{ session.first_sample_time || '无起始时间' }}</small><small>{{ session.last_sample_time || '无结束时间' }}</small></td>
                <td>{{ session.sample_count }}<small>活跃 {{ session.active_sample_count }} · 待机 {{ session.standby_sample_count }}</small></td>
              </tr>
              <tr v-if="!sessions.length"><td colspan="4">当前筛选没有会话</td></tr>
            </tbody>
          </table>
        </div>
        <div class="legacy-mesh-panel__replay">
          <div class="legacy-mesh-panel__replay-heading">
            <div><strong>{{ selected ? `${selected.source_name} · ${selected.raw_session_id}` : '请选择会话' }}</strong><small v-if="selected">{{ selected.first_sample_time }} — {{ selected.last_sample_time }}</small></div>
            <div class="legacy-mesh-panel__actions">
              <el-button size="small" :disabled="!selected || replayLoading" @click="void loadReplay()">定位到起点</el-button>
              <el-button size="small" :disabled="!selected || !hasMoreLinks || playbackRunning" @click="void continueReplay">继续回放</el-button>
              <el-button size="small" :disabled="!playbackRunning" @click="pauseReplay">暂停</el-button>
            </div>
          </div>
          <div v-if="selected" class="legacy-mesh-panel__time-filter">
            <label>起始时间 <input v-model="startTime" placeholder="可选，ISO 时间" @keyup.enter="void loadReplay()"></label>
            <label>结束时间 <input v-model="endTime" placeholder="可选，ISO 时间" @keyup.enter="void loadReplay()"></label>
            <span>链路 {{ links.length }} / {{ linkTotal }} · 事件 {{ events.length }} / {{ eventTotal }} · 第 {{ replayPage }} 页</span>
          </div>
          <el-alert v-if="replayError" :title="replayError" type="error" :closable="false" show-icon />
          <div v-if="selected" class="legacy-mesh-panel__data">
            <h3>链路回放（缺少字段显示为“无数据”）</h3>
            <div class="legacy-mesh-table-wrap"><table class="legacy-mesh-table"><thead><tr><th>时间</th><th>状态</th><th>对端</th><th>RSSI</th><th>指标</th></tr></thead><tbody>
              <tr v-for="(link, index) in links" :key="`${recordValue(link, 'id')}-${index}`"><td>{{ recordValue(link, 'sample_time') }}</td><td>{{ recordValue(link, 'link_state') }}</td><td>{{ recordValue(link, 'peer_mac_normalized') }}</td><td>{{ metricValue(link, 'rssi') }}</td><td>{{ Object.keys((link.metrics as object) || {}).length }} 项</td></tr>
              <tr v-if="!links.length"><td colspan="5">当前时间范围没有链路数据</td></tr>
            </tbody></table></div>
            <h3>事件</h3>
            <div class="legacy-mesh-table-wrap"><table class="legacy-mesh-table"><thead><tr><th>时间</th><th>事件</th><th>前对端</th><th>后对端</th><th>详情</th></tr></thead><tbody>
              <tr v-for="(event, index) in events" :key="`${recordValue(event, 'id')}-${index}`"><td>{{ recordValue(event, 'event_time') }}</td><td>{{ recordValue(event, 'event_type') }}</td><td>{{ recordValue(event, 'from_peer_mac') }}</td><td>{{ recordValue(event, 'to_peer_mac') }}</td><td>{{ recordValue(event, 'details') }}</td></tr>
              <tr v-if="!events.length"><td colspan="5">当前时间范围没有事件数据</td></tr>
            </tbody></table></div>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.legacy-mesh-panel { margin: 16px 0; padding: 16px; border: 1px solid var(--el-border-color-light); border-radius: 12px; background: var(--el-bg-color-overlay); }
.legacy-mesh-panel__heading, .legacy-mesh-panel__toolbar, .legacy-mesh-panel__summary, .legacy-mesh-panel__replay-heading, .legacy-mesh-panel__time-filter, .legacy-mesh-panel__actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.legacy-mesh-panel__heading { justify-content: space-between; margin-bottom: 12px; }
.legacy-mesh-panel h2, .legacy-mesh-panel h3 { margin: 0; }
.legacy-mesh-panel h2 { font-size: 16px; }
.legacy-mesh-panel h3 { margin: 14px 0 8px; font-size: 13px; }
.legacy-mesh-panel p, .legacy-mesh-panel small { display: block; color: var(--el-text-color-secondary); }
.legacy-mesh-panel p { margin: 4px 0 0; font-size: 12px; }
.legacy-mesh-panel__toolbar { margin: 12px 0; }
.legacy-mesh-panel__toolbar .el-input { width: min(280px, 100%); }
.legacy-mesh-panel__grid { display: grid; grid-template-columns: minmax(280px, 0.8fr) minmax(460px, 1.8fr); gap: 14px; }
.legacy-mesh-panel__sessions, .legacy-mesh-panel__replay { min-width: 0; }
.legacy-mesh-panel__replay { border-left: 1px solid var(--el-border-color-lighter); padding-left: 14px; }
.legacy-mesh-panel__replay-heading { justify-content: space-between; }
.legacy-mesh-panel__time-filter { margin: 10px 0; font-size: 12px; color: var(--el-text-color-secondary); }
.legacy-mesh-panel__time-filter input { width: 170px; margin-left: 4px; padding: 4px 6px; border: 1px solid var(--el-border-color); border-radius: 4px; }
.legacy-mesh-table-wrap { max-height: 260px; overflow: auto; }
.legacy-mesh-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.legacy-mesh-table th, .legacy-mesh-table td { padding: 7px 8px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; vertical-align: top; }
.legacy-mesh-table th { position: sticky; top: 0; z-index: 1; background: var(--el-bg-color-overlay); color: var(--el-text-color-secondary); }
.legacy-mesh-table tbody tr { cursor: pointer; }
.legacy-mesh-table tbody tr:hover, .legacy-mesh-table tbody tr.is-selected { background: var(--el-fill-color-light); }
.legacy-mesh-panel__data { min-width: 0; }
@media (max-width: 1000px) { .legacy-mesh-panel__grid { grid-template-columns: 1fr; } .legacy-mesh-panel__replay { border-left: 0; border-top: 1px solid var(--el-border-color-lighter); padding: 14px 0 0; } }
</style>
