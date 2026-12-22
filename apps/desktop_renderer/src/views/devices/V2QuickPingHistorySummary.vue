<script setup lang="ts">
import { computed } from 'vue'
import type { IntegerQuickPingFact } from '../../api/v2IntegerCatalog'
import { quickPingHistoryChart } from './v2QuickPingHistoryChart'

const props = defineProps<{
  facts: IntegerQuickPingFact[]
  hasMore?: boolean
  filtered?: boolean
  targetLabel?: string
}>()
const model = computed(() => quickPingHistoryChart(props.facts))
const percent = computed(() => model.value.lossPercent === null ? '—' : `${Number(model.value.lossPercent.toFixed(2))}%`)
const rttRange = computed(() => model.value.minimumRtt === null ? '无 RTT 样本'
  : model.value.minimumRtt === model.value.maximumRtt ? `${model.value.minimumRtt} ms`
    : `${model.value.minimumRtt}–${model.value.maximumRtt} ms`)
const scope = computed(() => props.hasMore ? '当前已读取页（仍有后续样本）'
  : props.filtered ? '当前时间筛选范围' : model.value.count === 3 ? '完整已批准任务' : '已返回样本（不代表完整任务）')
</script>

<template>
  <div class="quick-ping-summary">
    <p class="target-label">{{ targetLabel || '此已批准任务的独立地址；Host 未返回地址角色，不能判断主备。' }}</p>
    <p class="scope-label">{{ scope }} · {{ model.count }} 条样本</p>
    <div class="summary-metrics" aria-label="已读取样本统计">
      <div>应答 <strong>{{ model.replyCount }}</strong></div>
      <div>丢包 <strong>{{ model.lossCount }}</strong></div>
      <div>样本丢包率 <strong data-testid="quick-ping-loss-rate">{{ percent }}</strong></div>
      <div>RTT <strong data-testid="quick-ping-rtt-range">{{ rttRange }}</strong></div>
    </div>
    <svg v-if="model.count" class="history-chart" viewBox="0 0 630 178" role="img"
      aria-label="实际接收时间 RTT 散点及 NO_REPLY 丢包事件；不连接或估算缺失值">
      <line x1="42" y1="118" x2="588" y2="118" class="axis" />
      <line x1="42" y1="26" x2="42" y2="118" class="axis" />
      <text x="36" y="30" text-anchor="end" class="axis-label">{{ model.maximumRtt === null ? '—' : model.scale }}</text>
      <text x="36" y="121" text-anchor="end" class="axis-label">0</text>
      <text x="42" y="15" class="axis-label">RTT (ms)</text>
      <line x1="42" y1="147" x2="588" y2="147" class="loss-axis" />
      <text x="36" y="151" text-anchor="end" class="axis-label">丢包</text>
      <g v-for="point in model.points" :key="point.sequence">
        <circle v-if="point.y !== null" :cx="point.x" :cy="point.y" r="5" class="reply-point"
          :data-probe-sequence="point.sequence" tabindex="0">
          <title>{{ point.receivedAt }} · REPLY · {{ point.rtt }} ms · 序号 {{ point.sequence }}</title>
        </circle>
        <path v-else :d="`M ${point.x - 5} 142 L ${point.x + 5} 152 M ${point.x + 5} 142 L ${point.x - 5} 152`"
          class="loss-point" :data-probe-sequence="point.sequence" tabindex="0">
          <title>{{ point.receivedAt }} · NO_REPLY · 序号 {{ point.sequence }}</title>
        </path>
      </g>
      <text x="315" y="172" text-anchor="middle" class="axis-label">实际接收时间（绝对时间位置）</text>
    </svg>
    <div v-if="model.start" class="time-domain">
      <span>起点：{{ model.start }}</span><span>终点：{{ model.end }}</span>
    </div>
    <div v-if="model.replyCount" class="point-labels">
      <strong>RTT 实测点（{{ model.replyCount }}）</strong>
      <ul>
        <template v-for="point in model.points" :key="point.sequence">
          <li v-if="point.rtt !== null">{{ point.receivedAt }} · {{ point.rtt }} ms（序号 {{ point.sequence }}）</li>
        </template>
      </ul>
    </div>
    <p v-if="model.count && !model.replyCount">全部已显示样本均未应答，RTT 不可用，不显示为 0 ms。</p>
    <div v-if="model.lost.length" class="loss-events">
      <strong>丢包事件（{{ model.lossCount }}）</strong>
      <ul>
        <li v-for="event in model.lost" :key="event.sequence">{{ event.receivedAt }} · NO_REPLY（序号 {{ event.sequence }}）</li>
      </ul>
    </div>
    <p v-else-if="model.count">已读取样本无丢包事件。</p>
  </div>
</template>

<style scoped>
.quick-ping-summary { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.target-label { font-weight: 600; overflow-wrap: anywhere; }
.scope-label, .time-domain { font-size: 12px; color: var(--nc-text-muted); }
.summary-metrics { display: flex; flex-wrap: wrap; gap: 8px; }
.summary-metrics div { flex: 1 1 110px; border: 1px solid var(--el-border-color); border-radius: 4px; padding: 8px; font-size: 12px; }
.summary-metrics strong { display: block; margin-top: 3px; font-size: 17px; }
.history-chart { width: 100%; max-height: 250px; min-height: 120px; }
.axis { stroke: var(--el-border-color); }
.axis-label { font-size: 10px; fill: var(--nc-text-muted); }
.reply-point { fill: var(--el-color-success); stroke: var(--el-color-success); stroke-width: 1; }
.loss-axis { stroke: var(--el-border-color); stroke-dasharray: 4 4; }
.loss-point { stroke: var(--el-color-danger); stroke-width: 2.5; }
.time-domain { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px; overflow-wrap: anywhere; }
.loss-events ul, .point-labels ul { margin: 4px 0 0; padding-left: 18px; overflow-wrap: anywhere; }
</style>
