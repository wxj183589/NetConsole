<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  status?: string
  label?: string
  showDot?: boolean
}>(), {
  label: '',
  showDot: true,
})

const labels: Record<string, string> = {
  ONLINE: '在线', OFFLINE: '离线', UNAUTHORIZED: '认证失败', UNKNOWN: '未检查', DISABLED: '已禁用',
  PENDING: '等待中', STARTING: '启动中', RUNNING: '运行中', STOPPING: '停止中', COMPLETED: '已完成', FAILED: '失败', CANCELLED: '已取消',
  QUEUED: '排队中', WARNING: '有告警',
  CREATED: '已创建', CONNECTING: '连接中', INITIALIZING: '初始化', COLLECTING: '采集中', RECONNECTING: '重连中',
  STOPPED: '已停止', FORCED_STOPPED: '已强停', ABORTED: '已中止',
  STOPPED_WITH_WARNINGS: '已停止，有告警',
  AVAILABLE: '可用', UNAVAILABLE: '不可用', MATCHED: '已核证', AMBIGUOUS: '有冲突',
  UNLOCATED: '未定位', UNASSIGNED: '未归属', OBSERVED: '已观测', RAW_ONLY: '仅原始数据',
  DRAIN_UNCONFIRMED: '排空未确认', UNCONFIRMED: '未确认', PARTIAL: '部分完成',
  READY: '待启动', NO_REPLY: '未回复', REPLY: '已回复', PARSED: '已解析',
  NOT_CONFIGURED: '未配置', NOT_STARTED: '未启动', ATTEMPTED: '已尝试', OWNED: '任务持有中', BUSY: '处理中',
  NOT_COMPLETED: '未完成',
  DRAIN_PENDING: '排空中', DRAINED: '已排空', DRAIN_FAILED: '排空失败', FINALIZATION_FAILED: '收尾失败',
  FAILED_UNCONFIRMED: '失败未确认', PREPARATION_ABANDONED: '准备未执行', PARTIAL_SUCCESS: '部分成功',
  ADMITTED: '已受理', DISPATCH_CLAIMED: '已派发', OPEN: '会话开放', EMPTY: '无活动采集',
  ACTIVE: '运行中', PAUSED: '已暂停', BLOCKED: '待核实', ALL_CONFIGURED: '已全部配置',
  NOT_PROBED: '尚未检查', SUCCESS: '成功',
}
const types: Record<string, 'success' | 'warning' | 'danger' | 'info' | 'primary'> = {
  ONLINE: 'success', COMPLETED: 'success', RUNNING: 'primary', STARTING: 'primary',
  OFFLINE: 'danger', FAILED: 'danger', UNAUTHORIZED: 'warning', STOPPING: 'warning',
  UNKNOWN: 'info', DISABLED: 'info', PENDING: 'info', CANCELLED: 'info', QUEUED: 'primary', WARNING: 'warning',
  CREATED: 'info', CONNECTING: 'primary', INITIALIZING: 'primary', COLLECTING: 'primary', RECONNECTING: 'warning',
  STOPPED: 'success', FORCED_STOPPED: 'warning', ABORTED: 'info',
  STOPPED_WITH_WARNINGS: 'warning',
  AVAILABLE: 'success', UNAVAILABLE: 'danger', MATCHED: 'success', AMBIGUOUS: 'warning',
  UNLOCATED: 'warning', UNASSIGNED: 'warning', OBSERVED: 'success', RAW_ONLY: 'warning',
  DRAIN_UNCONFIRMED: 'warning', UNCONFIRMED: 'warning', PARTIAL: 'warning', READY: 'info',
  NO_REPLY: 'danger', REPLY: 'success', PARSED: 'success', NOT_CONFIGURED: 'info',
  NOT_STARTED: 'info', ATTEMPTED: 'info', OWNED: 'primary', BUSY: 'primary',
  NOT_COMPLETED: 'info',
  DRAIN_PENDING: 'warning', DRAINED: 'success', DRAIN_FAILED: 'danger', FINALIZATION_FAILED: 'danger',
  FAILED_UNCONFIRMED: 'warning', PREPARATION_ABANDONED: 'info', PARTIAL_SUCCESS: 'warning',
  ADMITTED: 'info', DISPATCH_CLAIMED: 'primary', OPEN: 'primary', EMPTY: 'info',
  ACTIVE: 'primary', PAUSED: 'info', BLOCKED: 'warning', ALL_CONFIGURED: 'success',
  NOT_PROBED: 'info', SUCCESS: 'success',
}
const key = computed(() => (props.status || '').trim().toUpperCase())
const displayLabel = computed(() => props.label || labels[key.value] || props.status || '未知')
const type = computed(() => types[key.value] || 'info')
</script>

<template>
  <el-tag class="nc-status-tag" :type="type" effect="light" round :aria-label="`状态：${displayLabel}`">
    <span v-if="showDot" class="nc-status-tag__dot" aria-hidden="true"></span>{{ displayLabel }}
  </el-tag>
</template>

<style scoped>
.nc-status-tag { font-weight: 600; }
.nc-status-tag__dot { display: inline-block; width: 6px; height: 6px; margin-right: 6px; background: currentColor; border-radius: 50%; vertical-align: 1px; }
</style>
