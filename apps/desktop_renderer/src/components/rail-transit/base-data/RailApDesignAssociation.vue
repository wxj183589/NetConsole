<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { t } from '../../../i18n/runtime'
import { formatRailActualChainage, formatRailChainage, formatRailDesignChainage } from '../../../utils/railChainage'
import { displayPreviousApDistance } from '../railApDesignFields'
import type { StationApResource } from '../../../api/railInfrastructure'
import {
  changeDesignAssociation, getDesignAssociation, publishedDesignPoints,
  type DesignAssociation, type DesignAssociationAction, type DesignAssociationHistory, type DesignAssociationSnapshot, type PublishedDesignPoint,
} from '../../../api/railApDesignAssociation'
import { recommendActualApAssociations, type OddEvenDirectionRule } from './railApActualAssociationRecommendations'

const props = defineProps<{
  siteId: string; stationUid: string; ap: StationApResource; writable: boolean
  target?: PublishedDesignPoint; physicalIntervalUid?: string; stationAps?: StationApResource[]; oddEvenRule?: OddEvenDirectionRule
}>()
const emit = defineEmits<{ changed: [] }>()
const points = ref<PublishedDesignPoint[]>([])
const association = ref<DesignAssociationHistory>()
const selected = ref('')
const error = ref('')
const busy = ref(false)
const migrationEvidence = ref('')
const recommendationRefresh = ref(0)
const current = computed(() => association.value?.current || null)
const currentDesign = computed(() => points.value.find(item => item.point.id === current.value?.point_id))
const currentPoint = computed(() => currentDesign.value?.point)
const priorDesign = computed(() => association.value?.history.find(event => event.after?.id === current.value?.id)?.design_snapshot)
const intervalChange = computed(() => {
  const prior = priorDesign.value
  const next = currentDesign.value
  if (!prior || !next) return
  const oldUid = prior.formal_interval_uid
  const newUid = next.formal_interval_uid || ''
  const oldName = prior.formal_interval_name
  const newName = next.formal_section_name || ''
  const identityChanged = Boolean(oldUid && oldUid !== newUid)
  if (!current.value?.review_required && (oldName === undefined || (oldName === newName && oldUid === newUid))) return
  const endpointChanged = prior.formal_endpoint_uids?.length === 2 && next.from_station_uid && next.to_station_uid
    && prior.formal_endpoint_uids.join() !== [next.from_station_uid, next.to_station_uid].sort().join()
  return { oldUid, newUid, identityChanged, kind: !newUid ? '正式区间资料缺失'
    : endpointChanged ? '起止车站变化' : oldUid === undefined ? '旧区间身份未留存，待确认'
    : identityChanged ? '区间身份变化' : prior.direction !== next.point.direction ? '方向变化'
    : oldName === undefined ? '旧区间名称未留存，待确认'
    : oldName !== newName ? '同一物理区间名称变化' : '区间未变化' }
})
const directionNames = { up: '上行', down: '下行', not_applicable: '不适用' }
const sideNames = { left: '左线', right: '右线', shared: '共用' }
const comparison = computed(() => {
  const a = priorDesign.value
  const b = currentDesign.value
  if (!a || !b) return []
  return [
    { field: '设计 AP', before: a.code, after: b.point.code },
    { field: '线路', before: a.side && sideNames[a.side], after: sideNames[b.point.side] },
    { field: '方向', before: a.direction && directionNames[a.direction], after: directionNames[b.point.direction] },
    { field: '正式区间', before: a.formal_interval_name, after: b.formal_section_name },
    { field: '起点', before: a.formal_start_station, after: b.formal_start_station },
    { field: '终点', before: a.formal_end_station, after: b.formal_end_station },
    { field: '公里标', before: a.mileage_m, after: b.point.mileage_m },
  ]
})
const pointName = computed(() => currentPoint.value?.code
  || (current.value ? t('railApDesign.association.pointPending', '已关联点位待确认') : ''))
const actualChainage = computed(() => formatRailActualChainage(props.ap.mileage))
const candidates = computed(() => points.value.filter(item => (!props.target || item.point.id === props.target.point.id)
  && item.owner_station_uid === props.stationUid
  && (!item.association || (item.association.ap_uuid === props.ap.ap_uuid && item.association.review_required)
    || (props.target && !current.value && item.association.ap_uuid !== props.ap.ap_uuid))
  && item.point.active && item.point.code?.trim() && (item.point.quantity ?? 1) === 1
  && (!['up', 'down'].includes(props.ap.assignment?.direction || '') || item.point.direction === props.ap.assignment?.direction)
  && (item.point.interval_source !== 'manual' || !props.ap.assignment?.section_uid
    || item.point.interval_id === props.ap.assignment.section_uid
    || item.point.interval_id === props.physicalIntervalUid)))
const selectedCandidate = computed(() => candidates.value.find(item => item.point.id === selected.value))
const recommendations = computed(() => {
  recommendationRefresh.value
  return recommendActualApAssociations(props.ap, points.value, props.stationUid, props.oddEvenRule)
})
const recommendationLabels = { high: '高置信度', medium: '中置信度', low: '低置信度', conflict: '冲突' }
function chooseRecommendation(item: typeof recommendations.value[number]): void {
  if (item.level === 'conflict' || !candidates.value.some(candidate => candidate.point.id === item.point.point.id)) return
  selected.value = item.point.point.id
}
function engineeringLabel(point?: PublishedDesignPoint): string {
  if (!point) return [props.ap.assignment?.section_name, actualChainage.value].filter(Boolean).join(' · ') || '未配置工程归属'
  const direction = { up: '上行', down: '下行', not_applicable: '不适用' }[point.point.direction]
  return [point.point.code, direction, point.formal_section_name || '正式区间待配置',
    formatRailDesignChainage(point.point)].filter(Boolean).join(' · ')
}
const labels: Record<DesignAssociationAction, string> = { link: '建立关联', replace: '更换关联', close: '关闭关联', unlink: '解除关联' }

function historicalPointName(link: DesignAssociation | null, snapshot?: DesignAssociationSnapshot | null): string {
  if (snapshot?.code?.trim() && snapshot.code !== link?.point_id) return snapshot.code
  if (!link) return '原设计点位名称未留存'
  const point = points.value.find(item => item.point.id === link.point_id)
  if (point?.version_id === link.version_id && point.point.code !== link.point_id && point.point.code?.trim()) return point.point.code
  return point ? '原设计点位名称未留存' : '原设计点位已归档或当前不可见'
}

function currentActualAp(link: DesignAssociation | null): StationApResource | undefined {
  if (!link) return
  return link.ap_uuid === props.ap.ap_uuid ? props.ap : props.stationAps?.find(ap => ap.ap_uuid === link.ap_uuid)
}

function actualApLabel(ap?: StationApResource): string {
  return ap?.ap_name?.trim() && ap.ap_name !== ap.ap_uuid ? ap.ap_name : '原设备已归档或当前不可见'
}

const historyRows = computed(() => association.value?.history.map(event => {
  const ending = event.action === 'unlink' || event.action === 'close'
  const ap = currentActualAp(ending ? event.before : event.after)
  const snapshot = ending ? event.before_design_snapshot ?? event.design_snapshot : event.design_snapshot
  const chainage = snapshot && formatRailChainage(snapshot.mileage_m, { prefix: snapshot.chainage_prefix, side: snapshot.side })
  const fields: [string, string][] = [
    ['实际 AP（当前档案）', actualApLabel(ap)],
  ]
  if (event.action === 'replace' && event.before?.ap_uuid !== event.after?.ap_uuid) {
    fields.push(['原实际 AP（当前档案）', actualApLabel(currentActualAp(event.before))])
  }
  if (ap?.physical_station_name) fields.push(['当前所属车站', ap.physical_station_name])
  if (ap?.interface_name) fields.push(['当前接入端口', ap.interface_name])
  if (event.before) fields.push(['原设计点位', historicalPointName(event.before, event.before_design_snapshot ?? (ending ? snapshot : null))])
  if (!ending) fields.push([event.before ? '新设计点位' : '设计点位', historicalPointName(event.after, snapshot)])
  if (snapshot?.direction) fields.push(['线路方向', directionNames[snapshot.direction]])
  if (snapshot?.formal_interval_name) fields.push(['所属区间', snapshot.formal_interval_name])
  if (chainage) fields.push(['工程公里标', chainage])
  fields.push(event.action === 'link' ? ['关联状态', '有效'] : ['操作结果', {
    replace: '已完成', close: '已关闭', unlink: '已解除',
  }[event.action]])
  return { ...event, fields }
}) ?? [])

watch(() => [props.siteId, props.stationUid, props.ap.ap_uuid, props.target?.point.id] as const, async ([siteId, stationUid, uuid, target], _, onCleanup) => {
  points.value = []
  association.value = undefined
  selected.value = ''
  migrationEvidence.value = ''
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
      if (target && candidates.value.some(item => item.point.id === target)) selected.value = target
    }
  } catch (reason) {
    if (!controller.signal.aborted) error.value = reason instanceof Error ? reason.message : String(reason)
  }
}, { immediate: true })

async function submit(action: DesignAssociationAction, sync = false): Promise<void> {
  const point = sync ? currentDesign.value : action === 'link' || action === 'replace' ? selectedCandidate.value : undefined
  const siteId = props.siteId
  const apUuid = props.ap.ap_uuid
  const expected = current.value
  const stationUid = props.stationUid
  const replaced = action === 'link' ? point?.association : undefined
  if (!props.writable || busy.value || !apUuid || ((action === 'link' || action === 'replace') && !point)) return
  let reason: string
  const difference = intervalChange.value
  const migration = difference?.identityChanged && point?.point.id === current.value?.point_id
    ? { fromUid: difference.oldUid || '', toUid: difference.newUid, evidence: migrationEvidence.value.trim() } : undefined
  if (migration && (!migration.evidence || !migration.toUid)) {
    error.value = '请先核对正式新区间并填写迁移依据'
    return
  }
  try {
    const confirmation = await ElMessageBox.prompt(
      `${props.ap.ap_name}：${sync ? priorDesignLabel.value : engineeringLabel(currentDesign.value)} → ${engineeringLabel(point)}`,
      migration ? '确认区间身份迁移' : replaced ? t('railApDesign.association.replaceActual', '更换实际 AP') : t(`railApDesign.association.${action}`, labels[action]),
      { type: 'warning', inputPlaceholder: t('railApDesign.association.reason', '变更原因'),
        inputValidator: value => Boolean(value?.trim() && value.trim().length <= 500) },
    )
    reason = confirmation.value.trim()
  } catch {
    return
  }
  if (siteId !== props.siteId || apUuid !== props.ap.ap_uuid || stationUid !== props.stationUid) return
  busy.value = true
  error.value = ''
  try {
    const updated = await changeDesignAssociation(siteId, apUuid, action, expected, point, reason, replaced?.id, stationUid, migration)
    if (siteId === props.siteId && apUuid === props.ap.ap_uuid) {
      association.value = updated
      if (point && updated.current?.point_id === point.point.id) point.association = updated.current
      const former = points.value.find(item => item.point.id === expected?.point_id)
      if (former && former.point.id !== updated.current?.point_id) former.association = null
      selected.value = ''
      migrationEvidence.value = ''
      emit('changed')
    }
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : String(reason)
  } finally {
    busy.value = false
  }
}
const priorDesignLabel = computed(() => {
  const snapshot = priorDesign.value
  return snapshot ? [snapshot.code, { up: '上行', down: '下行', not_applicable: '不适用' }[snapshot.direction || 'not_applicable'],
    snapshot.formal_interval_name || '原正式区间名称未留存',
    snapshot.mileage_m == null ? '' : `${snapshot.mileage_m} m`].filter(Boolean).join(' · ') : '旧版本工程属性待查询'
})
</script>

<template>
  <section class="design-association">
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="!ap.ap_uuid">{{ t('railApDesign.association.noDevice', '实际 AP 稳定标识待确认') }}</p>
    <template v-else-if="association">
      <p>{{ pointName || t('railApDesign.association.none', '未关联设计点位') }}</p>
      <p v-if="currentPoint && formatRailDesignChainage(currentPoint)">{{ formatRailDesignChainage(currentPoint) }}</p>
      <p>{{ t('railApDesign.track.actualMileage', '实际公里标') }} · {{ actualChainage || '—' }}</p>
      <p v-if="currentDesign?.physical_interval_label">{{ currentDesign.physical_interval_label }}</p>
      <p v-if="currentPoint?.distance_to_prev_m != null">
        {{ t('rail_ap_design.距上个 AP（m）', '距上个 AP（m）') }} {{ displayPreviousApDistance(currentPoint) }}
      </p>
      <p v-if="current?.review_required" role="status">{{ t('railApDesign.association.review', '设计版本变更，关联待复核') }}</p>
      <details v-if="intervalChange">
        <summary>正式区间差异 · {{ intervalChange.kind }}</summary>
        <p>{{ ap.physical_station_name }} · {{ ap.ap_name }} · 本次 1 个设计点位 / 1 台实际 AP</p>
        <table class="association-diff">
          <thead><tr><th>属性</th><th>原值</th><th>当前发布</th></tr></thead>
          <tbody><tr v-for="row in comparison" :key="row.field"><th>{{ row.field }}</th><td>{{ row.before ?? '历史未留存' }}</td><td>{{ row.after ?? '待配置' }}</td></tr></tbody>
        </table>
        <el-input v-if="writable && intervalChange.identityChanged" v-model="migrationEvidence" maxlength="500" placeholder="工程迁移依据" />
      </details>
      <el-button v-if="writable && (current?.review_required || intervalChange) && currentDesign?.owner_station_uid === stationUid"
        :disabled="busy" @click="submit('replace', true)">{{ intervalChange?.identityChanged ? '预览并确认区间迁移' : '预览并同步当前设计' }}</el-button>
      <template v-if="writable">
        <section v-if="recommendations.length" class="association-recommendations" aria-label="智能预关联建议">
          <div class="recommendation-heading"><strong>智能预关联建议</strong><el-button text @click="recommendationRefresh++">重新推荐</el-button></div>
          <ul>
            <li v-for="item in recommendations" :key="item.point.point.id" :class="`recommendation-${item.level}`">
              <div><strong>{{ item.point.point.code }}</strong><span>{{ recommendationLabels[item.level] }} · {{ item.score }} 分</span></div>
              <p v-if="item.evidence.length">依据：{{ item.evidence.join('；') }}</p>
              <p v-if="item.conflicts.length" role="alert">冲突：{{ item.conflicts.join('；') }}</p>
              <el-button v-if="item.level !== 'conflict'" text :disabled="!candidates.some(candidate => candidate.point.id === item.point.point.id)"
                @click="chooseRecommendation(item)">选用候选</el-button>
            </li>
          </ul>
          <small>推荐只用于人工审核；不会自动写入正式关联。MAC/LLDP 未进入当前发布点模型，未作为匹配依据。</small>
        </section>
        <el-select v-model="selected" filterable clearable :placeholder="t('railApDesign.association.choose', '选择未关联的发布点位')">
          <el-option v-for="item in candidates" :key="item.point.id" :value="item.point.id"
            :label="[item.point.code, formatRailDesignChainage(item.point), item.physical_interval_label || item.owner_station_name].filter(Boolean).join(' · ')" />
        </el-select>
        <div class="design-association-actions">
          <el-button :disabled="!selected || busy" type="primary" @click="submit(current ? 'replace' : 'link')">
            {{ selectedCandidate?.association ? t('railApDesign.association.replaceActual', '更换实际 AP') : current ? t('railApDesign.association.replace', labels.replace) : t('railApDesign.association.link', labels.link) }}
          </el-button>
          <el-button v-if="current" :disabled="busy" @click="submit('close')">{{ t('railApDesign.association.close', labels.close) }}</el-button>
          <el-button v-if="current" :disabled="busy" @click="submit('unlink')">{{ t('railApDesign.association.unlink', labels.unlink) }}</el-button>
        </div>
      </template>
      <details v-if="association.history.length">
        <summary>{{ t('railApDesign.association.history', '设计关联历史') }}</summary>
        <ul class="association-history"><li v-for="(event, index) in historyRows" :key="index">
          <strong>{{ t(`railApDesign.association.${event.action}`, labels[event.action]) }} · {{ event.created_at }}</strong>
          <dl>
            <div v-for="[field, value] in event.fields" :key="field"><dt>{{ field }}</dt><dd>{{ value }}</dd></div>
          </dl>
          <div v-if="event.design_snapshot?.interval_migration">
            区间身份迁移 · {{ event.design_snapshot.interval_migration.evidence }}
          </div>
          <div v-if="event.actor || event.reason">{{ [event.actor, event.reason].filter(Boolean).join(' · ') }}</div>
          <el-button v-if="writable && !current && (event.action === 'unlink' || event.action === 'close')
            && candidates.some(item => item.point.id === event.before?.point_id)"
            :disabled="busy" @click="selected = event.before!.point_id">
            选用历史点位
          </el-button>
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
.association-history { padding: 0; list-style: none; }
.association-history li { padding: 10px 0; border-top: 1px solid var(--nc-divider); }
.association-history dl { display: grid; gap: 4px; margin: 8px 0; }
.association-history dl div { display: grid; grid-template-columns: minmax(110px, 42%) 1fr; gap: 8px; }
.association-history dt { color: var(--nc-text-secondary); }
.association-history dd { margin: 0; }
.association-diff { width: 100%; text-align: left; table-layout: fixed; }
.association-diff td, .association-diff th { padding: 4px; vertical-align: top; overflow-wrap: anywhere; }
.association-recommendations { margin: 12px 0; padding: 10px; border: 1px solid var(--nc-divider); border-radius: 6px; }
.recommendation-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.association-recommendations ul { display: grid; gap: 8px; margin: 8px 0; padding: 0; list-style: none; }
.association-recommendations li { padding: 8px; border-left: 3px solid var(--nc-divider); background: var(--nc-surface-subtle); }
.association-recommendations li > div { display: flex; justify-content: space-between; gap: 8px; }
.association-recommendations p { margin: 4px 0; }
.recommendation-high { border-left-color: var(--el-color-success) !important; }
.recommendation-medium { border-left-color: var(--el-color-warning) !important; }
.recommendation-conflict { border-left-color: var(--el-color-danger) !important; }
</style>
