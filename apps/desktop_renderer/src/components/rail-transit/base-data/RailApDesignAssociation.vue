<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { t } from '../../../i18n/runtime'
import { formatRailDesignChainage } from '../../../utils/railChainage'
import { displayPreviousApDistance } from '../railApDesignFields'
import type { StationApResource } from '../../../api/railInfrastructure'
import {
  changeDesignAssociation, getDesignAssociation, publishedDesignPoints,
  type DesignAssociationAction, type DesignAssociationHistory, type PublishedDesignPoint,
} from '../../../api/railApDesignAssociation'

const props = defineProps<{ siteId: string; stationUid: string; ap: StationApResource; writable: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const points = ref<PublishedDesignPoint[]>([])
const association = ref<DesignAssociationHistory>()
const selected = ref('')
const error = ref('')
const busy = ref(false)
const current = computed(() => association.value?.current || null)
const currentDesign = computed(() => points.value.find(item => item.point.id === current.value?.point_id))
const currentPoint = computed(() => currentDesign.value?.point)
const pointName = computed(() => currentPoint.value?.code
  || (current.value ? t('railApDesign.association.pointPending', '已关联点位待确认') : ''))
const candidates = computed(() => points.value.filter(item => !item.association && item.point.active
  && item.point.code?.trim() && (item.point.quantity ?? 1) === 1))
const labels: Record<DesignAssociationAction, string> = { link: '建立关联', replace: '更换关联', close: '关闭关联', unlink: '解除关联' }

watch(() => [props.siteId, props.stationUid, props.ap.ap_uuid] as const, async ([siteId, stationUid, uuid], _, onCleanup) => {
  points.value = []
  association.value = undefined
  selected.value = ''
  error.value = ''
  if (!uuid) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const [history, published] = await Promise.all([
      getDesignAssociation(siteId, uuid, controller.signal), publishedDesignPoints(siteId, stationUid, controller.signal),
    ])
    if (!controller.signal.aborted) {
      association.value = history
      points.value = published
    }
  } catch (reason) {
    if (!controller.signal.aborted) error.value = reason instanceof Error ? reason.message : String(reason)
  }
}, { immediate: true })

async function submit(action: DesignAssociationAction): Promise<void> {
  const point = candidates.value.find(item => item.point.id === selected.value)
  const siteId = props.siteId
  const apUuid = props.ap.ap_uuid
  const expected = current.value
  if (!props.writable || busy.value || !apUuid || ((action === 'link' || action === 'replace') && !point)) return
  try {
    await ElMessageBox.confirm(
      [props.ap.ap_name, point?.point.code || pointName.value].filter(Boolean).join(' → '),
      t(`railApDesign.association.${action}`, labels[action]), { type: 'warning' },
    )
  } catch {
    return
  }
  if (siteId !== props.siteId || apUuid !== props.ap.ap_uuid) return
  busy.value = true
  error.value = ''
  try {
    const updated = await changeDesignAssociation(siteId, apUuid, action, expected, point)
    if (siteId === props.siteId && apUuid === props.ap.ap_uuid) {
      association.value = updated
      selected.value = ''
      emit('changed')
    }
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : String(reason)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="design-association">
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="!ap.ap_uuid">{{ t('railApDesign.association.noDevice', '实际 AP 稳定标识待确认') }}</p>
    <template v-else-if="association">
      <p>{{ pointName || t('railApDesign.association.none', '未关联设计点位') }}</p>
      <p v-if="currentPoint && formatRailDesignChainage(currentPoint)">{{ formatRailDesignChainage(currentPoint) }}</p>
      <p v-if="currentDesign?.physical_interval_label">{{ currentDesign.physical_interval_label }}</p>
      <p v-if="currentPoint?.distance_to_prev_m != null">
        {{ t('rail_ap_design.距上个 AP（m）', '距上个 AP（m）') }} {{ displayPreviousApDistance(currentPoint) }}
      </p>
      <p v-if="current?.review_required" role="status">{{ t('railApDesign.association.review', '设计版本变更，关联待复核') }}</p>
      <template v-if="writable">
        <el-select v-model="selected" filterable clearable :placeholder="t('railApDesign.association.choose', '选择未关联的发布点位')">
          <el-option v-for="item in candidates" :key="item.point.id" :value="item.point.id"
            :label="[item.point.code, formatRailDesignChainage(item.point), item.physical_interval_label || item.owner_station_name].filter(Boolean).join(' · ')" />
        </el-select>
        <div class="design-association-actions">
          <el-button :disabled="!selected || busy" type="primary" @click="submit(current ? 'replace' : 'link')">
            {{ current ? t('railApDesign.association.replace', labels.replace) : t('railApDesign.association.link', labels.link) }}
          </el-button>
          <el-button v-if="current" :disabled="busy" @click="submit('close')">{{ t('railApDesign.association.close', labels.close) }}</el-button>
          <el-button v-if="current" :disabled="busy" @click="submit('unlink')">{{ t('railApDesign.association.unlink', labels.unlink) }}</el-button>
        </div>
      </template>
      <details v-if="association.history.length">
        <summary>{{ t('railApDesign.association.history', '设计关联历史') }}</summary>
        <ul><li v-for="(event, index) in association.history" :key="index">
          {{ t(`railApDesign.association.${event.action}`, labels[event.action]) }} · {{ event.created_at }}
        </li></ul>
      </details>
    </template>
  </section>
</template>

<style scoped>
.design-association { padding: 12px 0; overflow-wrap: anywhere; }
.design-association :deep(.el-select) { width: 100%; }
.design-association-actions { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }
.design-association-actions :deep(.el-button) { margin: 0; }
.design-association li { margin: 8px 0; }
</style>
