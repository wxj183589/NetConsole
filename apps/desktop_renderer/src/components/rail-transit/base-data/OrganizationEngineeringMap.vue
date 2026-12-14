<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { getRailDesignProject, getSavedRailDesignEngineering, listRailDesignProjects } from '../../../api/railApDesign'
import type { RailDesignEngineeringPreview, RailDesignWorkspace } from '../../../api/railApDesign'
import type { PublishedDesignPoint } from '../../../api/railApDesignAssociation'
import type { RailDesignPoint } from '../../../api/railApDesign'
import type { InfrastructureNode, StationApResource } from '../../../api/railInfrastructure'
import { isFeatureEnabled } from '../../../features'
import { t } from '../../../i18n/runtime'
import { formatRailActualChainage } from '../../../utils/railChainage'
import RailApDesignConstructionPreview from '../RailApDesignConstructionPreview.vue'

const props = defineProps<{
  siteId: string
  nodes: InfrastructureNode[]
  stationUid?: string
  aps?: StationApResource[]
  designs?: PublishedDesignPoint[]
  associationRevision?: number
}>()
const emit = defineEmits<{ station: [uid: string]; actual: [ap: StationApResource]; design: [point: PublishedDesignPoint] }>()
const enabled = computed(() => isFeatureEnabled('module.rail_ap_design'))
const workspace = shallowRef<RailDesignWorkspace>()
const engineering = shallowRef<RailDesignEngineeringPreview>()
const status = ref('')
const loading = ref(false)
const publishedProjects = shallowRef<RailDesignWorkspace[]>([])
const projectId = ref('')
const associationFilter = ref('')
const pendingPanel = ref<'design' | 'actual'>()
const pendingSearch = ref('')
const pendingLimit = ref(30)
const showActual = ref(true)
const showDesign = ref(true)
const stationUids = computed(() => new Set(props.nodes.filter(node => node.kind === 'station').map(node => node.uid)))
const data = computed(() => workspace.value?.version.data)
const linkedStations = computed(() => {
  const stations = data.value?.stations || []
  return new Map(stations.filter(station => station.station_uid
    && stationUids.value.has(station.station_uid)
    && stations.filter(other => other.station_uid === station.station_uid).length === 1)
    .map(station => [station.id, station.station_uid!]))
})
const focused = computed(() => [...linkedStations.value].find(([, uid]) => uid === props.stationUid)?.[0])
const formalIntervals = computed(() => {
  const station = props.nodes.find(node => node.kind === 'station' && node.uid === props.stationUid)
  const uids = new Set([station?.small_mileage_interval_uid, station?.large_mileage_interval_uid].filter(Boolean))
  return props.nodes.filter(node => node.kind === 'section' && uids.has(node.uid))
})
const projectPoints = computed(() => (props.designs || []).filter(item => item.version_id === workspace.value?.version.id))
const links = computed(() => new Map(projectPoints.value.flatMap(item =>
  item.association ? [[item.association.ap_uuid, item] as const] : [])))
const actualAps = computed(() => (props.aps || []).filter(ap => {
  const link = links.value.get(ap.ap_uuid)
  switch (associationFilter.value) {
    case 'linked': return Boolean(link)
    case 'unlinked': return !link
    case 'conflict': return ap.station_affiliation_status === 'conflict' || Boolean(link?.association?.review_required)
    case 'unlocated': return !engineering.value?.actual_positions?.[ap.ap_uuid]
    default: return true
  }
}))
const markers = computed(() => actualAps.value.flatMap(ap => {
  const position = engineering.value?.actual_positions?.[ap.ap_uuid]
  if (!position) return []
  const point = links.value.get(ap.ap_uuid)
  const designPosition = engineering.value?.alignments[position.side]?.points.find(item => item.id === point?.point.id)
  const difference = designPosition && Math.abs(position.position_m - designPosition.position_m)
  const state = point?.association?.review_required ? t('railApDesign.association.review', '关联待复核')
    : point ? t('railApDesign.track.linked', '已关联') : t('railApDesign.association.none', '未关联设计点位')
  return [{
    id: ap.ap_uuid, side: position.side, position: position.position_m, pointId: point?.point.id,
    label: [ap.ap_name, formatRailActualChainage(ap.mileage), state,
      difference === undefined ? '' : `${t('railApDesign.track.delta', '里程差')} ${difference.toFixed(1)} m`].filter(Boolean).join(' · '),
  }]
}))
const unlocated = computed(() => actualAps.value.filter(ap => !engineering.value?.actual_positions?.[ap.ap_uuid]))
const unlinkedDesigns = computed(() => projectPoints.value.filter(item => !item.association && item.point.active
  && item.point.code && (item.point.quantity ?? 1) === 1))
const pendingDesigns = computed(() => unlinkedDesigns.value.filter(item =>
  `${item.point.code} ${item.physical_interval_label || ''}`.toLowerCase().includes(pendingSearch.value.trim().toLowerCase())))
const pendingActual = computed(() => unlocated.value.filter(ap =>
  [ap.ap_name, ap.ap_mac, ap.serial_number, ap.interface_name].some(value => value?.toLowerCase().includes(pendingSearch.value.trim().toLowerCase()))))
watch([pendingPanel, pendingSearch], () => { pendingLimit.value = 30 })

function selectActual(id: string) {
  const ap = props.aps?.find(item => item.ap_uuid === id)
  if (ap) emit('actual', ap)
}

function selectDesign(point: RailDesignPoint) {
  const item = projectPoints.value.find(candidate => candidate.point.id === point.id)
  if (item) {
    emit('design', item)
    return
  }
  if (!props.stationUid) {
    const uid = linkedStations.value.get(point.owner_station_id || point.station_id)
    if (uid) emit('station', uid)
  }
}

watch(() => [props.siteId, props.stationUid, enabled.value] as const, async ([siteId, stationUid, available], _, cleanup) => {
  workspace.value = undefined
  engineering.value = undefined
  status.value = ''
  loading.value = false
  associationFilter.value = ''
  publishedProjects.value = []
  projectId.value = ''
  if (!available) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  loading.value = true
  try {
    const { items } = await listRailDesignProjects(siteId, controller.signal, stationUid)
    const published = await Promise.all(items.flatMap(item => item.published_version_id
      ? [getRailDesignProject(siteId, item.id, item.published_version_id, controller.signal)] : []))
    if (controller.signal.aborted) return
    const matching = published.filter(project => project.version.data.stations.filter(station => stationUid
      ? station.station_uid === stationUid : station.station_uid && stationUids.value.has(station.station_uid)).length > 0)
    const candidates = matching.length || stationUid ? matching : published
    publishedProjects.value = candidates
    if (candidates.length === 1) projectId.value = candidates[0]!.project.id
    else status.value = candidates.length ? t('railApDesign.track.projectConflict', '请选择发布工程')
      : t('railApDesign.track.noPublishedMap', '当前范围尚无已发布工程图')
  } catch (error) {
    if (!controller.signal.aborted) status.value = error instanceof Error ? error.message : String(error)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

watch([projectId, () => props.associationRevision], async ([id], _, cleanup) => {
  const candidate = publishedProjects.value.find(item => item.project.id === id)
  if (!candidate) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  if (workspace.value?.project.id !== id) {
    workspace.value = undefined
    engineering.value = undefined
  }
  status.value = ''
  loading.value = true
  try {
    const projection = await getSavedRailDesignEngineering({
      siteId: props.siteId, projectId: candidate.project.id, versionId: candidate.version.id,
    }, candidate.version.revision, controller.signal, props.stationUid)
    if (controller.signal.aborted) return
    if (!projection.alignments.left && !projection.alignments.right) {
      status.value = t('railApDesign.track.noEngineeringAxis', '发布工程缺少正线坐标')
      return
    }
    workspace.value = candidate
    engineering.value = projection
  } catch (error) {
    if (!controller.signal.aborted) status.value = error instanceof Error ? error.message : String(error)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
})
</script>

<template>
  <div class="organization-engineering-map" v-loading="loading">
    <label v-if="publishedProjects.length > 1">{{ t('railApDesign.track.project', '发布工程') }}
      <select v-model="projectId">
        <option value="" disabled>{{ t('railApDesign.track.projectConflict', '请选择发布工程') }}</option>
        <option v-for="project in publishedProjects" :key="project.project.id" :value="project.project.id">{{ project.project.name }}</option>
      </select>
    </label>
    <div v-if="stationUid && !loading" class="association-filters">
      <details v-if="formalIntervals.length">
        <summary>{{ t('railApDesign.track.formalIntervals', '正式物理区间') }}</summary>
        <ul><li v-for="interval in formalIntervals" :key="interval.uid">
          {{ interval.name }}
          <ul><li v-for="section in interval.sections" :key="section.id">{{ section.name }}</li></ul>
        </li></ul>
      </details>
      <label>{{ t('railApDesign.track.actual', '实际 AP') }}
        <select v-model="associationFilter">
          <option value="">{{ t('rail_ap_design.全部', '全部') }}</option>
          <option value="linked">{{ t('railApDesign.track.linked', '已关联') }}</option>
          <option value="unlinked">{{ t('railApDesign.association.none', '未关联设计点位') }}</option>
          <option value="conflict">{{ t('railApDesign.track.conflict', '冲突或待复核') }}</option>
          <option value="unlocated">{{ t('railApDesign.track.unlocated', '工程位置未确认') }}</option>
        </select>
      </label>
      <label v-if="data"><input v-model="showActual" type="checkbox">实际 AP</label>
      <label v-if="data"><input v-model="showDesign" type="checkbox">设计 AP</label>
      <button type="button" @click="pendingPanel = 'design'">未关联设计点位（{{ unlinkedDesigns.length }}）</button>
      <button type="button" @click="pendingPanel = 'actual'">工程位置未确认（{{ unlocated.length }}）</button>
    </div>
    <RailApDesignConstructionPreview v-if="data && engineering && (!stationUid || focused)" :key="projectId"
      :data="data" :engineering="engineering" :station-id="focused" :actual-markers="showActual ? markers : []" :show-design="showDesign" organization
      @scope="scope => { if (!stationUid && scope.kind === 'station' && scope.id && linkedStations.has(scope.id)) emit('station', linkedStations.get(scope.id)!) }"
      @actual="selectActual"
      @design="selectDesign" />
    <p v-else-if="status || workspace" role="status">{{ status || t('railApDesign.track.stationConflict', '设计车站绑定待确认') }}</p>
    <slot v-if="!data && !loading" />
    <el-drawer :model-value="Boolean(pendingPanel)" :title="pendingPanel === 'design' ? '未关联设计点位' : '工程位置未确认'"
      size="min(460px, 90vw)" append-to-body @close="pendingPanel = undefined; pendingSearch = ''">
      <el-input v-model="pendingSearch" clearable placeholder="搜索点位或设备" />
      <ul v-if="pendingPanel === 'design'"><li v-for="item in pendingDesigns.slice(0, pendingLimit)" :key="item.point.id">
        <button type="button" @click="pendingPanel = undefined; emit('design', item)">{{ item.point.code }} · {{ item.physical_interval_label || item.owner_station_name }}</button>
      </li></ul>
      <ul v-else><li v-for="ap in pendingActual.slice(0, pendingLimit)" :key="ap.row_id">
        <button type="button" @click="pendingPanel = undefined; emit('actual', ap)">
          {{ ap.ap_name || ap.ap_mac }} · {{ ap.switch_name }} / {{ ap.interface_name }}
        </button>
      </li></ul>
      <el-button v-if="pendingLimit < (pendingPanel === 'design' ? pendingDesigns.length : pendingActual.length)" @click="pendingLimit += 30">显示更多</el-button>
    </el-drawer>
  </div>
</template>

<style scoped>
.organization-engineering-map { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; gap: 8px; }
.organization-engineering-map details { flex: none; }
.association-filters { display: flex; flex-wrap: wrap; gap: 12px; align-items: baseline; }
.organization-engineering-map ul { max-height: 220px; overflow: auto; }
</style>
