<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

import { t } from '../../i18n/runtime'
import type { TaskLogLine } from '../../types/task'
import { formatTaskDateTime, taskDateTimeTitle } from '../../utils/dateTime'

const props = defineProps<{
  lines: readonly TaskLogLine[]
  total: number
  finishedTime?: string | null
  error?: string
  message?: string
  expanded: boolean
  following: boolean
  query: string
  level: string
  device: string
  devices?: readonly string[]
  hasOlder?: boolean
  loadingOlder?: boolean
  browsingHistory?: boolean
  lineTone: (line: TaskLogLine) => string
  lineLabel: (line: TaskLogLine) => string
  lineDevice: (line: TaskLogLine) => string
  reasonLabel: (reason: unknown) => string
}>()

const emit = defineEmits<{
  'update:expanded': [value: boolean]
  'update:following': [value: boolean]
  'update:query': [value: string]
  'update:level': [value: string]
  'update:device': [value: string]
  'copy-filtered': []
  'copy-all': []
  'load-older': []
}>()

const viewport = ref<HTMLElement>()
const wrapLines = ref(true)
const taller = ref(false)

function highlight(message: string): [string, string, string] {
  const query = props.query.trim()
  const index = query ? message.toLocaleLowerCase().indexOf(query.toLocaleLowerCase()) : -1
  if (index < 0) return [message, '', '']
  return [message.slice(0, index), message.slice(index, index + query.length), message.slice(index + query.length)]
}

function updateFollowFromScroll(): void {
  const element = viewport.value
  if (props.browsingHistory || props.loadingOlder || !element || element.scrollHeight <= element.clientHeight) return
  const nearBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 24
  if (nearBottom !== props.following) emit('update:following', nearBottom)
}

watch(
  () => [props.lines[0]?.sequence, props.lines.at(-1)?.sequence, props.expanded, props.following, wrapLines.value, taller.value] as const,
  async ([, last], previous) => {
    await nextTick()
    const target = viewport.value
    if (!target) return
    if (props.following) target.scrollTop = target.scrollHeight
    else if (last !== undefined && previous?.[0] !== undefined && last < previous[0]) target.scrollTop = 0
  },
  { immediate: true },
)
</script>

<template>
  <section class="log-section">
    <header class="log-heading">
      <div>
        <h3>{{ finishedTime ? t('job_center.logs.history', '历史日志') : t('job_center.logs.live', '实时日志') }}</h3>
        <p>{{ t('job_center.logs.loaded', '已加载') }} {{ total }} {{ t('job_center.logs.lines', '条') }}<template v-if="lines.length !== total"> · {{ t('job_center.logs.matched', '匹配') }} {{ lines.length }} {{ t('job_center.logs.lines', '条') }}</template></p>
      </div>
      <div class="log-actions">
        <el-switch :model-value="following" :aria-label="t('job_center.logs.follow', '跟随最新')"
          :active-text="t('job_center.logs.follow', '跟随最新')" :inactive-text="t('job_center.logs.pause_follow', '暂停跟随')"
          @update:model-value="emit('update:following', Boolean($event))" />
        <el-button v-if="expanded && !following" size="small" @click="emit('update:following', true)">
          {{ t('job_center.logs.latest', '跳到最新') }}
        </el-button>
        <el-button size="small" @click="emit('update:expanded', !expanded)">
          {{ expanded ? t('job_center.logs.hide', '隐藏日志') : t('job_center.logs.show', '显示日志') }}
        </el-button>
      </div>
    </header>
    <template v-if="expanded">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <div class="log-actions log-filters">
        <el-input :model-value="query" size="small" :placeholder="t('job_center.logs.search_placeholder', '搜索消息、阶段或设备')"
          :aria-label="t('job_center.logs.search', '搜索任务日志')" clearable @update:model-value="emit('update:query', $event)" />
        <select :value="level" :aria-label="t('job_center.logs.level', '日志级别')" @change="emit('update:level', ($event.target as HTMLSelectElement).value)">
          <option value="">{{ t('job_center.logs.all_levels', '全部级别') }}</option>
          <option value="error">{{ t('job_center.logs.error', '错误') }}</option>
          <option value="warning">{{ t('job_center.logs.warning', '警告') }}</option>
          <option value="success">{{ t('job_center.logs.success', '成功') }}</option>
          <option value="info">{{ t('job_center.logs.info', '信息') }}</option>
        </select>
        <select v-if="devices?.length" :value="device" :aria-label="t('job_center.logs.device', '筛选日志设备')"
          @change="emit('update:device', ($event.target as HTMLSelectElement).value)">
          <option value="">{{ t('job_center.logs.all_devices', '全部设备') }}</option>
          <option v-for="name in devices" :key="name" :value="name">{{ name }}</option>
        </select>
      </div>
      <div class="log-actions log-toolbar">
        <el-button size="small" :disabled="!lines.length" @click="emit('copy-filtered')">{{ t('job_center.logs.copy_filtered', '复制筛选结果') }}</el-button>
        <el-button size="small" :disabled="!total" @click="emit('copy-all')">{{ t('job_center.logs.copy_all', '复制全部日志') }}</el-button>
        <el-button size="small" :aria-pressed="wrapLines" @click="wrapLines = !wrapLines">{{ t('job_center.logs.wrap', '自动换行') }}</el-button>
        <el-button size="small" :aria-pressed="taller" @click="taller = !taller">
          {{ taller ? t('job_center.logs.normal_height', '还原日志高度') : t('job_center.logs.expand_height', '扩大日志区') }}
        </el-button>
        <el-button v-if="hasOlder || loadingOlder" size="small" :loading="loadingOlder" @click="emit('load-older')">
          {{ t('job_center.logs.load_older', '加载更早日志') }}
        </el-button>
      </div>
      <div ref="viewport" class="task-log" :class="{ 'task-log--nowrap': !wrapLines, 'task-log--taller': taller }"
        tabindex="0" :aria-label="t('job_center.logs.output', '任务日志内容')" @scroll="updateFollowFromScroll">
        <div v-for="line in lines" :key="line.sequence" :class="['log-line', lineTone(line)]">
          <time :title="taskDateTimeTitle(line.time)">{{ formatTaskDateTime(line.time) }}</time>
          <span :title="line.type">{{ lineLabel(line) }}</span>
          <p>
            <strong v-if="lineDevice(line)">{{ lineDevice(line) }} · </strong>
            <template v-for="(part, index) in highlight(line.message)" :key="index">
              <mark v-if="index === 1 && part">{{ part }}</mark><template v-else>{{ part }}</template>
            </template>
            <small v-if="line.details?.reason_code"> · {{ reasonLabel(line.details.reason_code) }}</small>
          </p>
        </div>
        <el-empty v-if="total && !lines.length" :description="t('job_center.logs.no_match', '暂无匹配日志')" :image-size="68" />
        <el-empty v-if="!total && !error" :description="message || t('job_center.logs.empty', '暂无日志')" :image-size="68" />
      </div>
    </template>
  </section>
</template>

<style scoped>
.log-section { display: flex; flex: 1 1 auto; flex-direction: column; gap: 8px; min-height: 0; margin-top: 22px; }
.log-heading, .log-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.log-heading { justify-content: space-between; }
.log-heading h3 { margin: 0; }
.log-heading p { margin: 4px 0 0; color: var(--nc-text-secondary); font-size: 12px; }
.log-actions .el-button { margin-left: 0; }
.log-filters .el-input { flex: 1; min-width: 135px; }
.log-filters select {
  height: 26px;
  max-width: min(160px, 100%);
  padding: 2px 6px;
  border: 1px solid var(--nc-border);
  border-radius: var(--nc-radius-sm);
  background: var(--nc-bg-muted);
  color: var(--nc-text-primary);
}
.task-log {
  flex: none;
  height: 290px;
  min-height: 160px;
  max-height: 65vh;
  padding: 10px;
  resize: vertical;
  overflow: auto;
  color: var(--nc-text-code);
  background: var(--nc-bg-code);
  border-radius: var(--nc-radius-sm);
  font: 12px/1.55 Consolas, "Microsoft YaHei", monospace;
}
.task-log--taller { height: min(550px, 65vh); }
.log-line { display: grid; grid-template-columns: max-content minmax(64px, 90px) minmax(0, 1fr); gap: 8px; padding: 4px 2px; border-bottom: 1px solid var(--nc-border-code); }
.log-line p { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
.task-log--nowrap .log-line { width: max-content; min-width: 100%; grid-template-columns: max-content 90px max-content; }
.task-log--nowrap .log-line p { white-space: pre; }
.log-line time, .log-line span, .log-line small { color: var(--nc-text-code-muted); }
.log-line.error p { color: var(--nc-text-code-danger); }
.log-line.warning p { color: var(--nc-text-code-warning); }
.log-line.success p { color: var(--nc-success); }
.log-line mark { color: var(--nc-text-primary); background: var(--nc-bg-active); }
</style>
