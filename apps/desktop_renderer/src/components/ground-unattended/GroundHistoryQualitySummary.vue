<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../../i18n/runtime'
import { formatBusinessDateTime } from '../../utils/dateTime'
import type { VerifiedPageProbe, VerifiedProbeChartRow } from './nativeHistoryPageProbeEvidence'
import type { SyslogContextSide } from './nativeHistoryNeighbors'
import { qualityProbeKey, summarizeHistoryQuality, type QualityTarget } from './nativeHistoryQuality'

const props = defineProps<{ targets: QualityTarget[]; rows: VerifiedProbeChartRow[]; contextDisabled: boolean }>()
const emit = defineEmits<{ context: [probe: VerifiedPageProbe, side: SyslogContextSide]; locate: [probe: VerifiedPageProbe, openEvidence?: boolean] }>()
const quality = computed(() => summarizeHistoryQuality(props.targets, props.rows.map(row => row.proof)))
const time = (stamp: string) => formatBusinessDateTime(stamp) + '.' + stamp.slice(20, 23)
</script>

<template>
  <div v-if="quality.length" class="quality-summary" data-testid="ground-history-quality">
    <h4>{{ t('ground.quality.title', '本页通信质量') }}</h4>
    <p>{{ t('ground.quality.boundary', '按目录设备、管理地址与历史角色比较本页已核证探测。空白不是离线；在线/离线时长和采样覆盖率无法计算（缺少完整状态边界与应采样总量）。MR/MESH 与 Syslog 观测不计入探测数。时段丢包率不可用（缺少完整发送量）。') }}</p>
    <div class="quality-table">
      <table>
        <thead><tr>
          <th scope="col">{{ t('ground.quality.device', '设备／管理地址') }}</th>
          <th scope="col">{{ t('ground.quality.source', '探测／角色') }}</th>
          <th scope="col">{{ t('ground.quality.probe_counts', '本页已核证未回复数／探测数') }}</th>
          <th scope="col">{{ t('ground.quality.rtt', 'RTT 样本数 · 最小 / P50 / P95 / 最大（ms）') }}</th>
          <th scope="col">{{ t('ground.quality.gaps', '本页序号缺口') }}</th>
          <th scope="col">{{ t('ground.quality.streaks', '连续未回复（≥2）') }}</th>
        </tr></thead>
        <tbody v-for="entry in quality" :key="entry.key"><tr>
          <th scope="row">{{ entry.target.name }} (#{{ entry.target.deviceId }}) · {{ entry.target.address }} (#{{ entry.target.addressId }})</th>
          <td>{{ entry.target.kind === 'HEARTBEAT' ? 'Heartbeat' : t('ground.quality.quick', '快速 Ping') }} · {{ entry.target.role }}<template v-if="entry.returned !== null"> · {{ entry.returned ? t('ground.quality.returned', '其他电脑回传') : t('ground.quality.local', '本机') }}</template></td>
          <td data-testid="quality-loss">{{ entry.total ? `${entry.missingReplies} / ${entry.total}` : t('ground.quality.no_samples', '无本页样本') }}</td>
          <td data-testid="quality-rtt">{{ entry.min === null ? t('ground.quality.no_rtt', '无 RTT 样本') : `${entry.rttCount} · ${entry.min} / ${entry.p50} / ${entry.p95} / ${entry.max}` }}</td>
          <td>{{ entry.missingSequences === null ? '—' : entry.missingSequences.toString() }}</td>
          <td>
            <template v-if="entry.runs.length">
              <div v-for="run in entry.runs" :key="qualityProbeKey(run.first)" class="quality-streak">
                {{ run.count }} · {{ time(run.first.receivedAt) }} → {{ time(run.last.receivedAt) }}
                <div>
                  <el-button link :disabled="contextDisabled" @click="emit('context', run.first, 'before')">{{ t('ground.quality.logs_before', '段前 Syslog') }}</el-button>
                  <el-button link :disabled="contextDisabled" @click="emit('context', run.last, 'after')">{{ t('ground.quality.logs_after', '段尾及之后 Syslog') }}</el-button>
                </div>
              </div>
            </template>
            <template v-else>{{ entry.total ? '0' : '—' }}</template>
          </td>
        </tr>
          <tr v-if="entry.total"><td colspan="6">
            <details v-if="entry.rttBins.length" data-testid="quality-rtt-distribution">
              <summary>{{ t('ground.quality.rtt_distribution', 'RTT 分布（ms，仅已回复样本）') }}</summary>
              <dl class="quality-bins">
                <div v-for="bin in entry.rttBins" :key="bin.lower">
                  <dt>{{ bin.upper === Infinity ? `≥ ${bin.lower}` : `[${bin.lower}, ${bin.upper})` }}</dt>
                  <dd>{{ bin.count }} / {{ entry.rttCount }}</dd>
                </div>
              </dl>
            </details>
            <details v-if="entry.lossEvents.length" data-testid="quality-loss-events">
              <summary>{{ t('ground.quality.loss_events', '已核证未回复事件') }} ({{ entry.lossEvents.length }})</summary>
              <p>{{ t('ground.quality.event_identity', '按接收时间列出；身份依次为来源／代次／运行或会话／序号。') }}</p>
              <ul>
                <li v-for="probe in entry.lossEvents" :key="qualityProbeKey(probe)">
                  <time :datetime="probe.receivedAt">{{ time(probe.receivedAt) }}</time>
                  · {{ probe.source }}/{{ probe.generation }}/{{ probe.collection }}/{{ probe.sequence.toString() }}
                  <template v-if="probe.originRunId && probe.originSlotSequence"> · {{ t('ground.quality.origin', '回传源 {run}/{slot}').replace('{run}', probe.originRunId).replace('{slot}', probe.originSlotSequence) }}</template>
                  <template v-if="probe.task"> · {{ t('ground.quality.task_id', '任务 #{id}').replace('{id}', probe.task) }}</template>
                  · {{ probe.returned ? t('ground.quality.returned', '其他电脑回传') : t('ground.quality.local', '本机') }}
                  · {{ probe.observedAddress ?? t('ground.quality.no_observed_address', '未记录实际探测地址') }}
                  <el-button link :disabled="contextDisabled" @click="emit('locate', probe)">{{ t('ground.quality.locate_event', '定位时间') }}</el-button>
                  <el-button link :disabled="contextDisabled" @click="emit('locate', probe, true)">{{ t('ground.quality.open_probe_evidence', '查看采样证据') }}</el-button>
                </li>
              </ul>
            </details>
          </td></tr>
        </tbody>
      </table>
    </div>
    <p>{{ t('ground.quality.method', 'RTT 百分位采用最近秩。连续未回复仅在本页同一来源、代次、运行和实际探测地址的相邻序号内计算；页边界不续接，序号缺口不计为丢包。') }}</p>
  </div>
</template>

<style scoped>
.quality-summary { margin-block: 12px; }
.quality-summary h4 { margin: 0 0 8px; }
.quality-summary p { color: var(--el-text-color-secondary); font-size: 13px; }
.quality-table { overflow-x: auto; }
.quality-table table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
.quality-table th, .quality-table td { border-bottom: 1px solid var(--el-border-color-light); padding: 8px; text-align: left; vertical-align: top; }
.quality-streak { white-space: nowrap; }
.quality-bins { display: flex; flex-wrap: wrap; gap: 8px 20px; }
.quality-bins dd { margin: 0; }
.quality-table summary { cursor: pointer; }
</style>
