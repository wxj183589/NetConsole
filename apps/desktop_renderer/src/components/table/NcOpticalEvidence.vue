<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../../i18n/runtime'
import type { OpticalSideEvidence } from '../../types/acManagement'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { formatOpticalPower, opticalValuePresentation, parseOpticalPower } from '../../utils/opticalPresentation'

const props = defineProps<{ evidence?: OpticalSideEvidence; statusOnly?: boolean }>()
const useLastKnown = computed(() => parseOpticalPower(props.evidence?.rx_power) === null
  && parseOpticalPower(props.evidence?.last_known_rx_power) !== null)
const rxPower = computed(() => useLastKnown.value ? props.evidence?.last_known_rx_power : props.evidence?.rx_power)
const sample = computed(() => parseOpticalPower(rxPower.value))
const observedAt = computed(() => sample.value === null ? ''
  : (useLastKnown.value ? props.evidence?.last_known_collected_at : props.evidence?.collected_at) || '')
const observedAtLabel = computed(() => observedAt.value ? formatBusinessDateTime(observedAt.value) : '')
const stale = computed(() => useLastKnown.value || props.evidence?.freshness === 'stale')
const presentation = computed(() => {
  const status = useLastKnown.value ? props.evidence?.last_known_status || 'unknown' : props.evidence?.status || 'no_data'
  return opticalValuePresentation(status)
})
const timeLabel = computed(() => t('optical.observed_at', '采集时间'))
const staleLabel = computed(() => t('optical.sample_stale', '已过期'))
const tooltip = computed(() => [
  observedAtLabel.value && `${timeLabel.value} ${observedAtLabel.value}`,
  stale.value && staleLabel.value,
  props.evidence?.error,
].filter(Boolean).join(' · '))
</script>

<template>
  <el-tag v-if="statusOnly" :type="presentation.tagType" :title="tooltip" effect="light">{{ presentation.label }}</el-tag>
  <span v-else class="optical-evidence" :title="tooltip">
    <span :class="presentation.className">{{ sample === null ? t('optical.no_valid_sample', '暂无有效采样') : formatOpticalPower(rxPower) }}</span>
    <small v-if="observedAtLabel || stale"><time v-if="observedAtLabel" :datetime="observedAt">{{ observedAtLabel }}</time><span v-if="stale">{{ staleLabel }}</span></small>
  </span>
</template>

<style scoped>
.optical-evidence { display: inline-flex; flex-direction: column; font-variant-numeric: tabular-nums; line-height: 1.25; }
small { display: inline-flex; flex-wrap: nowrap; gap: 4px; color: var(--el-text-color-secondary); white-space: nowrap; }
time { white-space: nowrap; }
.optical-value-normal { color: var(--el-color-success); }
.optical-value-warning, .optical-value-stale { color: var(--el-color-warning); }
.optical-value-danger { color: var(--el-color-danger); }
.optical-value-muted { color: var(--el-text-color-secondary); }
</style>
