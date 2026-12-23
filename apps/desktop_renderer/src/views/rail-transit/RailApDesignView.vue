<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import RailApNativePlacement from './RailApNativePlacement.vue'
import { getRuntimeConfig } from '../../platform/runtime'
import { siteContextMode } from '../../stores/siteContext'
import NcFloatingWindow from '../../components/workspace/NcFloatingWindow.vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  cloneRailDesignVersion, confirmRailDesignBaseline, createRailDesignProject, getRailDesignPlanningSummary, getRailDesignProject, getSavedRailDesignEngineering, listRailDesignProjects,
  previewRailDesignEngineering, previewRailDesignGeneration, previewRailDesignPublication, previewRailDesignWorkbook,
  publishRailDesignVersion, saveRailDesignVersion, startRailDesignExport,
  type RailDesignAlignment, type RailDesignChainage, type RailDesignChainageSegment, type RailDesignData,
  type RailDesignGeneratePreview, type RailDesignIssue, type RailDesignRegion,
  type RailDesignPoint, type RailDesignPreset, type RailDesignProject, type RailDesignPublishPreview, type RailDesignSide,
  type RailDesignEngineeringPreview, type RailDesignStatisticRow, type RailDesignWorkbookPreview, type RailDesignWorkspace,
  type RailDesignPlanningSummary,
  type RailDesignAxisFeature, type RailDesignProjectEngineering, type RailDesignDrawing, type RailDesignFacilityCount, type RailDesignStation,
} from '../../api/railApDesign'
import { getInfrastructure, type Infrastructure } from '../../api/railInfrastructure'
import RailApDesignRecordTable from '../../components/rail-transit/RailApDesignRecordTable.vue'
import RailApDesignAxis from '../../components/rail-transit/RailApDesignAxis.vue'
import RailApDesignConstructionPreview from '../../components/rail-transit/RailApDesignConstructionPreview.vue'
import { compareRailDesignVersions } from '../../components/rail-transit/railApDesignVersionComparison'
import RailApDesignEngineeringSummary from '../../components/rail-transit/RailApDesignEngineeringSummary.vue'
import RailApDesignStationPaste from '../../components/rail-transit/RailApDesignStationPaste.vue'
import { applyAutoAssociation, previewAutoAssociation, type AssociationPreview } from '../../components/rail-transit/railApDesignAutoAssociation'
import {
  auxiliaryFields, boundaryFields, chainageFields, chainageSegmentFields, curveFields, designLabel as label, directionOptions,
  displayPreviousApDistance, drawingFields, engineeringPointFields, environmentFields, facilityFields, pointFields, regionFields, spacingFields, stationFields, variantFields,
} from '../../components/rail-transit/railApDesignFields'
import { accessLineTypes, engineeringStages, prepareCurvePaste, type EngineeringStage, type EngineeringView } from '../../components/rail-transit/railApDesignWorkflow'
import { activeSiteContext, refreshSiteContext } from '../../stores/siteContext'
import { BEFORE_SITE_SWITCH_EVENT, type BeforeSiteSwitchDetail } from '../../workspace/site-switch'
import { isFeatureEnabled, isFeatureVisible } from '../../features'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { formatRailChainage, formatRailDesignChainage } from '../../utils/railChainage'

const nativeProduct = computed(() => Boolean(getRuntimeConfig().integerPersistentReadOnly) || siteContextMode.value === 'v2-product')
const statusNames = { draft: '草稿', published: '已发布', archived: '已归档' } as const
const auxiliaryCategories: Record<string, string> = {
  stabling: '存车线及折返线', turnback: '存车线及折返线',
  depot_entry: '车辆段入段线', depot_access: '车辆段出入线', yard_access: '停车场出入线',
  throat: '咽喉区', operations: '运用库', inspection: '列检库', maintenance: '检修库',
  scheduled: '定修库', wheel_lathe: '镟轮库', test: '试车线', wash: '洗车线',
}
const presets = { custom: '自定义', hangzhou_9_15: '杭州 9 号线 / 15 号线', taizhou_s2: '台州 S2' } as const
const publishGroups = [['added', '新增'], ['changed', '修改'], ['removed', '移除']] as const
const writeFeature = 'capability.rail_ap_design.write'
const exportAction = 'rail.ap_design_workbook'
const { submitExportAfterDestinationSelected, hasActiveExportAction } = useUserSelectedExport()

const siteId = computed(() => activeSiteContext.value?.siteId || '')
const projects = shallowRef<RailDesignProject[]>([])
const workspace = shallowRef<RailDesignWorkspace>()
const draft = shallowRef<RailDesignData>()
const tab = ref<EngineeringView>('project')
const stationPasteOpen = ref(false)
const curvePasteOpen = ref(false)
const curvePasteText = ref('')
const checkedCurvePaste = ref('')
const curvePaste = computed(() => prepareCurvePaste(checkedCurvePaste.value))
const facilitySelection = ref('')
const chainageSide = ref<RailDesignSide>('left')
const auxiliaryId = ref('')
const inspectorVisible = ref(false)
const selectedPointId = ref('')
const selectedFeature = shallowRef<RailDesignAxisFeature>()
const drilldown = shallowRef<RailDesignStatisticRow>()
const engineering = shallowRef<RailDesignEngineeringPreview>()
const planningSummary = shallowRef<RailDesignPlanningSummary>()
const planningSummaryLoading = ref(false)
const showEngineeringWarning = computed(() => Boolean(engineering.value?.code && engineering.value.code !== 'OK'
  && engineering.value.message && !engineering.value.issues.some(issue =>
    issue.code === 'SOURCE_CHAINAGE_REVIEW' && issue.message === engineering.value?.message)))
const associationPreview = shallowRef<AssociationPreview>()
const projectionError = ref('')
const projectionMessage = ref('')
const projectionFailed = ref(false)
const projectionLoading = ref(false)
const projectionAttempt = ref(0)
const createOpen = ref(false)
const projectName = ref('')
const projectPreset = ref<RailDesignPreset>('custom')
const fileInput = ref<HTMLInputElement>()
const importFileName = ref('')
const generation = shallowRef<RailDesignGeneratePreview>()
const validation = shallowRef<RailDesignIssue[]>([])
const publication = shallowRef<RailDesignPublishPreview>()
const workbook = shallowRef<RailDesignWorkbookPreview>()
type WorkbookOwner = { siteId: string; projectId: string; versionId: string; revision: number; generation: number }
let workbookOwner: WorkbookOwner | undefined
let workbookGeneration = 0
const error = ref('')
const stationError = ref('')
const notice = ref('')
const loading = ref(false)
const busy = ref(false)
const mode = ref<'preview' | 'edit'>('preview')
const modeChangeOpen = ref(false)
const compareOpen = ref(false)
const compareVersionId = ref('')
const selectedBaselineVersionId = ref('')
const compareResult = shallowRef<ReturnType<typeof compareRailDesignVersions>>()
const compareLoading = ref(false)
const compareError = ref(false)
const baselineCandidates = computed(() => (workspace.value?.versions || [])
  .filter(version => version.status === 'published' || version.status === 'archived'))
let compareController: AbortController | undefined
const infrastructure = shallowRef<Infrastructure>()
let loadController: AbortController | undefined
let planningController: AbortController | undefined

const sourceData = shallowRef<RailDesignData>()
const address = computed(() => workspace.value && ({
  siteId: siteId.value, projectId: workspace.value.project.id, versionId: workspace.value.version.id,
}))
const editable = computed(() => mode.value === 'edit' && isFeatureEnabled(writeFeature)
  && workspace.value?.version.status === 'draft' && !loading.value && !busy.value)
const versionLabel = computed(() => workspace.value
  ? `V${workspace.value.version.number} · ${label(statusNames[workspace.value.version.status])}` : '')
const dirty = computed(() => Boolean(draft.value && sourceData.value && draft.value !== sourceData.value))
const side = computed<RailDesignSide | undefined>(() => {
  if (tab.value === 'left' || tab.value === 'left_conditions') return 'left'
  if (tab.value === 'right' || tab.value === 'right_conditions') return 'right'
  return undefined
})
const conditions = computed(() => tab.value === 'left_conditions' || tab.value === 'right_conditions')
const conditionCurveFields = computed(() => curveFields(side.value, alignment.value?.chainage_prefix))
const batchCurveFields = computed(() => conditionCurveFields.value.filter(field => (
  ['radius_m', 'length_m', 'curve_direction', 'remark'].includes(field.key)
)))
const projectEngineering = computed(() => draft.value?.project_engineering || {})
const currentStage = computed(() => engineeringStages.find(stage => stage.views.some(([key]) => key === tab.value)))
const alignment = computed(() => side.value && draft.value?.[side.value])
const scopedAuxiliary = computed(() => (draft.value?.auxiliary || []).filter(line => accessLineTypes.has(line.type) === (tab.value === 'access')))
const selectedAuxiliary = computed(() => tab.value === 'access' || tab.value === 'auxiliary'
  ? scopedAuxiliary.value.find(item => item.id === auxiliaryId.value) : undefined)
const facilityRegions = computed(() => (draft.value?.regions || [])
  .filter(region => region.type === 'depot' || region.type === 'parking_yard')
  .map(region => ({ value: region.id, label: region.name })))
const facilityRows = computed(() => (draft.value?.facility_counts || []).filter(row => !facilitySelection.value || facilitySelection.value === row.region_id))
const stageByReview: Partial<Record<string, EngineeringStage>> = {
  project_engineering: 'foundation', stations: 'coordinates', left: 'conditions', right: 'conditions',
  chainages: 'conditions', chainage_segments: 'conditions', auxiliary: 'access', regions: 'facilities', facility_counts: 'facilities',
}
const reviewedStages = computed(() => new Set(engineering.value?.review?.changed_sections.map(key => stageByReview[key])))
const organizationNames = computed(() => new Map((infrastructure.value?.nodes || [])
  .filter(node => node.kind === 'station' && node.engineering_name).map(node => [node.uid, node])))
function currentStation(station: RailDesignStation): RailDesignStation {
  const node = organizationNames.value.get(station.station_uid || '')
  if (!node) return station
  const history = new Set([...(station.name_history || []), station.name, station.engineering_name,
    ...node.aliases.map(alias => alias.name)].filter((value): value is string => Boolean(value)))
  return { ...station, name: node.name, official_name: node.formal_name || '',
    engineering_name: node.engineering_name, name_history: [...history],
    operating_name_status: node.formal_name ? 'verified' : 'pending' }
}
const stationRows = computed(() => (draft.value?.stations || []).map(currentStation).sort((a, b) => (
  (a.sequence ?? Infinity) - (b.sequence ?? Infinity)
    || (a.shared_center_m ?? a.left_m ?? a.right_m ?? Infinity) - (b.shared_center_m ?? b.left_m ?? b.right_m ?? Infinity)
)))
const pendingOperatingNames = computed(() => (projectionData.value?.stations || [])
  .filter(station => station.station_uid && station.operating_name_status === 'pending')
  .map(station => [station.code, station.name].filter(Boolean).join(' ')))
const reviewPoints = computed(() => {
  const affected = new Set(engineering.value?.review?.affected_point_ids)
  return draft.value?.points.filter(point => affected.has(point.id)) || []
})
const selectedPoint = computed(() => draft.value?.points.find(item => item.id === selectedPointId.value))
const selectedSpacing = computed(() => selectedPoint.value && engineering.value?.point_spacing?.[selectedPoint.value.id])
const drilledPoints = computed(() => {
  const ids = new Set(drilldown.value?.point_ids)
  return draft.value?.points.filter(point => ids.has(point.id)) || []
})
const projectedGroups = [
  ['by_line', '线路统计'], ['by_owner', '归属站点统计'], ['by_interval', '区间点位统计'], ['by_direction', '方向统计'],
  ['by_region', '区域统计'], ['by_auxiliary', '辅助线路统计'],
] as const
const regions = computed(() => (draft.value?.regions || []).map(region => ({ value: region.id, label: region.name })))
const sourceReviewPoints = computed(() => draft.value?.points.filter(point => point.uncertain || point.source_sheet) || [])
const batchPointFields = computed(() => engineeringPointFields(stations.value, false, organizationIntervals.value, intervalLabel)
  .filter(field => ['owner_station_id', 'interval_id', 'locked', 'active', 'remark'].includes(field.key)))

const stations = computed(() => stationRows.value.map(station => ({
  value: station.id, label: [station.code, station.name].filter(Boolean).join(' '),
})))
const organizationStations = computed(() => (infrastructure.value?.nodes || [])
  .filter(node => node.kind === 'station' && node.station?.enabled)
  .map(node => ({ value: node.uid, label: [node.code, node.name].filter(Boolean).join(' ') })))
const organizationConnections = computed(() => (infrastructure.value?.nodes || [])
  .filter(node => ['station', 'depot', 'parking_yard'].includes(node.kind) && node.station?.enabled !== false)
  .map(node => ({ value: node.uid, label: [node.code, node.name].filter(Boolean).join(' ') })))
const organizationIntervals = computed(() => {
  const sectionSets = new Map<string, Map<string, Infrastructure['nodes'][number]['sections'][number]>>()
  for (const node of infrastructure.value?.nodes || []) {
    for (const section of node.sections) {
      if (!section.interval_uid || !section.enabled || section.source_kind === 'legacy_ap_derived'
        || section.section_kind !== 'between_stations'
        || (section.engineering_area_type && section.engineering_area_type !== 'mainline')) continue
      const byId = sectionSets.get(section.interval_uid) || new Map()
      byId.set(section.id, section)
      sectionSets.set(section.interval_uid, byId)
    }
  }
  return [...sectionSets].flatMap(([value, sections]) => {
    const records = [...sections.values()]
    const up = records.find(section => section.direction_role === 'increasing')
    const down = records.find(section => section.direction_role === 'decreasing')
    if (records.length !== 2 || !up || !down
      || up.start_node_uid !== down.end_node_uid || up.end_node_uid !== down.start_node_uid) return []
    const name = up.name.endsWith(`-${up.line_direction}`)
      ? up.name.slice(0, -up.line_direction.length - 1) : up.name
    return [{ value, label: name || [up.start_station, up.end_station].filter(Boolean).join('—') || label('待确定') }]
  })
})
const mainlinePoints = computed<RailDesignPoint[]>((previous) => {
  const projection = side.value ? engineering.value?.alignments[side.value] : undefined
  const positions = new Map(projection?.points.map(point => [point.id, point.position_m]))
  const position = (point: RailDesignPoint) => positions.get(point.id) ?? point.continuous_m ?? point.mileage_m ?? Infinity
  const rows = (draft.value?.points || []).filter(point => !point.auxiliary_id && point.side === side.value)
    .sort((a, b) => position(a) - position(b))
  return previous?.length === rows.length && previous.every((row, index) => row === rows[index]) ? previous : rows
})
const auxiliaryPoints = computed(() => {
  const selected = selectedAuxiliary.value
  return selected ? (draft.value?.points || []).filter(point => point.auxiliary_id === selected.id) : []
})
const points = computed(() => (draft.value?.points || []).filter(point => point.active !== false))
const workbookIdentity = computed(() => draft.value?.rules.source_workbook_identity)
const sourceFields = computed(() => {
  const identity = workbookIdentity.value
  if (!identity) return []
  return [
    ['来源工作簿', identity.filename], ['文件 SHA-256', identity.sha256],
    ['导入时间', identity.imported_at], ['导入人员', identity.imported_by],
  ].filter((field): field is [string, string] => Boolean(field[1]))
})
const auxiliaryById = computed(() => new Map(draft.value?.auxiliary.map(line => [line.id, line])))
const counts = computed(() => {
  const result = { left: 0, right: 0, total: 0, uncertain: 0, auxiliary: new Map<string, number>() }
  for (const point of points.value) {
    const quantity = point.quantity ?? 1
    result.total += quantity
    if (point.uncertain) result.uncertain += quantity
    if (point.auxiliary_id || point.side === 'shared') {
      const line = auxiliaryById.value.get(point.auxiliary_id || '')
      const category = auxiliaryCategories[line?.type || ''] || '其他辅助线路'
      result.auxiliary.set(category, (result.auxiliary.get(category) ?? 0) + quantity)
    } else result[point.side] += quantity
  }
  return result
})
const metrics = computed(() => [
  { title: '设计点位', value: counts.value.total },
  { title: '左线', value: counts.value.left },
  { title: '右线', value: counts.value.right },
  ...[...counts.value.auxiliary].map(([title, value]) => ({ title, value })),
  { title: '车站', value: draft.value?.stations.length ?? 0 },
  ...(counts.value.uncertain ? [{ title: '待现场确认', value: counts.value.uncertain }] : []),
])
const stationNames = computed(() => new Map(stations.value.map(station => [station.value, station.label])))
const summaryByOwner = computed(() => countsBy(point => stationNames.value.get(point.owner_station_id)))
const summaryByInterval = computed(() => countsBy(point => intervalLabel(point)))
const sourcePoints = computed(() => new Map(sourceData.value?.points.map(point => [point.id, point])))

function intervalLabel(point: RailDesignPoint): string {
  if (!point.interval_id) return label('未关联')
  const source = sourcePoints.value.get(point.id)
  const named = workspace.value?.point_interval_labels?.[point.id]
  if (named && source && source.interval_id === point.interval_id && source.direction === point.direction
    && source.owner_station_id === point.owner_station_id
    && source.from_station_id === point.from_station_id && source.to_station_id === point.to_station_id) return label(named)
  const interval = organizationIntervals.value.find(option => option.value === point.interval_id)
  if (!interval) return label('待确定')
  const direction = directionOptions().find(option => option.value === point.direction)?.label
  return [stationNames.value.get(point.owner_station_id), direction, interval.label].filter(Boolean).join(' · ')
}

function countsBy(key: (point: RailDesignPoint) => string | undefined) {
  const values = new Map<string, number>()
  for (const point of points.value) {
    const value = key(point) || label('未配置')
    values.set(value, (values.get(value) || 0) + (point.quantity ?? 1))
  }
  return values
}

function normalizeData(data: RailDesignData): RailDesignData {
  function normalizeAlignment(input: RailDesignAlignment, side: RailDesignSide): RailDesignAlignment {
    return {
      ...input, direction: input.direction || (side === 'left' ? 'down' : 'up'),
      prefix: input.prefix || (side === 'left' ? 'Z' : 'Y'),
      curves: input.curves || [], environments: input.environments || [],
      ownership_boundaries: input.ownership_boundaries || [],
    }
  }
  return {
    ...data,
    regions: data.regions || [],
    chainage_segments: data.chainage_segments || [],
    project_engineering: data.project_engineering || {},
    facility_counts: data.facility_counts || [],
    left: normalizeAlignment(data.left, 'left'),
    right: normalizeAlignment(data.right, 'right'),
  }
}

function setWorkspace(value: RailDesignWorkspace): void {
  const changedVersion = workspace.value?.version.id !== value.version.id
    || workspace.value?.version.status !== value.version.status
  if (changedVersion) {
    mode.value = 'preview'
    compareOpen.value = false
    compareController?.abort()
  }
  workspace.value = value
  selectedBaselineVersionId.value = value.project.baseline_version_id || ''
  const normalized = normalizeData(value.version.data)
  sourceData.value = normalized
  draft.value = normalized
  generation.value = undefined
  validation.value = []
  publication.value = undefined
  workbook.value = undefined
  selectedPointId.value = ''
  selectedFeature.value = undefined
  drilldown.value = undefined
  auxiliaryId.value = ''
  facilitySelection.value = ''
  if (projects.value.some(item => item.id === value.project.id)) {
    projects.value = projects.value.map(item => item.id === value.project.id ? value.project : item)
  } else projects.value = [...projects.value, value.project]
}

async function changeMode(next: 'preview' | 'edit'): Promise<void> {
  if (mode.value === next || busy.value || !workspace.value) return
  if (next === 'preview') {
    if (dirty.value) modeChangeOpen.value = true
    else mode.value = 'preview'
    return
  }
  if (!isFeatureEnabled(writeFeature)) return
  if (workspace.value.version.status === 'draft') {
    mode.value = 'edit'
    return
  }
  try {
    await ElMessageBox.confirm(label('将当前版本复制成新草稿后进入设计编辑。'), label('进入设计编辑'), { type: 'info' })
  } catch {
    return
  }
  await createVersion()
}

async function resolveModeChange(save: boolean): Promise<void> {
  if (busy.value || !sourceData.value) return
  if (save) {
    await saveDraft()
    if (dirty.value) return
  } else {
    draft.value = sourceData.value
    validation.value = []
    generation.value = undefined
    workbook.value = undefined
    publication.value = undefined
  }
  modeChangeOpen.value = false
  mode.value = 'preview'
}

function openComparison(): void {
  compareResult.value = undefined
  compareError.value = false
  compareVersionId.value = workspace.value?.versions.find(version => version.id !== address.value?.versionId)?.id || ''
  compareOpen.value = true
  void loadComparison()
}

async function loadComparison(): Promise<void> {
  compareController?.abort()
  compareResult.value = undefined
  compareError.value = false
  const target = address.value
  const current = sourceData.value
  if (!target || !current || !compareVersionId.value) return
  const controller = new AbortController()
  compareController = controller
  compareLoading.value = true
  try {
    const other = await getRailDesignProject(target.siteId, target.projectId, compareVersionId.value, controller.signal)
    if (!controller.signal.aborted) compareResult.value = compareRailDesignVersions(normalizeData(other.version.data), current)
  } catch {
    if (!controller.signal.aborted) compareError.value = true
  } finally {
    if (!controller.signal.aborted) compareLoading.value = false
  }
}

function updateData<Key extends keyof RailDesignData>(key: Key, value: RailDesignData[Key]): void {
  if (!draft.value || !editable.value) return
  draft.value = { ...draft.value, [key]: value }
  associationPreview.value = undefined
  validation.value = []
  notice.value = ''
}

function inspectAutoAssociation(): void {
  if (!editable.value || !draft.value || !engineering.value || projectionLoading.value || projectionFailed.value) return
  associationPreview.value = previewAutoAssociation(draft.value, engineering.value)
}

function confirmAutoAssociation(): void {
  if (!editable.value || !draft.value || !associationPreview.value) return
  const updated = applyAutoAssociation(draft.value, associationPreview.value)
  if (updated.some((point, index) => point !== draft.value?.points[index])) updateData('points', updated)
  else associationPreview.value = undefined
}

function updateProject<Key extends keyof RailDesignProjectEngineering>(key: Key, value: RailDesignProjectEngineering[Key]): void {
  updateData('project_engineering', { ...projectEngineering.value, [key]: value })
}

function updateCad(key: 'x' | 'y' | 'unit' | 'crs', value: number | string | undefined): void {
  updateProject('cad_origin', { ...projectEngineering.value.cad_origin, [key]: value })
}

function stationSequence(rows: RailDesignStation[]): void {
  updateData('stations', rows.map(currentStation).map((row, index) => {
    const official = row.official_name?.trim()
    const names = row.name && official && row.name !== official
      ? [...new Set([...(row.name_history || []), row.name])] : row.name_history
    return {
      ...row, name: official || row.engineering_name || row.name,
      operating_name_status: official ? row.operating_name_status || 'pending' : row.engineering_name ? 'pending' : row.operating_name_status,
      name_history: names, sequence: index + 1,
    }
  }))
}

function stageStatus(stage: EngineeringStage): string {
  const data = draft.value
  if (!data) return '待录入'
  if (reviewedStages.value.has(stage) || (stage === 'mainline' && reviewPoints.value.length)) return '待复核'
  if (stage === 'foundation') return data.stations.length && projectEngineering.value.line_name ? '资料齐全' : '待录入'
  if (stage === 'coordinates') {
    const cad = projectEngineering.value.cad_origin
    const stationsReady = data.stations.length > 0 && data.stations.every(station => station.shared_center_m != null
      || (station.left_m != null && station.right_m != null))
    return cad?.x != null && cad.y != null && cad.unit && cad.crs && stationsReady ? '资料齐全' : '待录入'
  }
  if (stage === 'conditions') return engineering.value?.alignments.left && engineering.value?.alignments.right ? '资料齐全' : '待录入'
  if (stage === 'mainline') return counts.value.left > 0 && counts.value.right > 0 ? '已布点' : '待录入'
  if (stage === 'access') {
    const access = data.auxiliary.filter(line => accessLineTypes.has(line.type))
    return access.length && access.every(line => data.points.some(point => point.active && point.auxiliary_id === line.id)) ? '已布点' : '待录入'
  }
  if (stage === 'facilities') return facilityRegions.value.length && facilityRegions.value.every(region => (
    data.facility_counts?.some(row => row.region_id === region.value)
  )) ? '已录入' : '待录入'
  return engineering.value ? (engineering.value.issues.length ? '待复核' : '已校验') : '待校验'
}

function editNumber(event: Event): number | undefined {
  const input = event.target as HTMLInputElement
  return input.value === '' ? undefined : input.valueAsNumber
}

function updateAlignment<Key extends keyof RailDesignAlignment>(key: Key, value: RailDesignAlignment[Key]): void {
  if (side.value && alignment.value) updateData(side.value, { ...alignment.value, [key]: value })
}

function issueLabel(issue: RailDesignIssue): string {
  return [issue.sheet, issue.row, issue.field, issue.code, issue.message].filter(value => value != null && value !== '').join(' · ')
}

function reportError(reason: unknown, fallback: string): void {
  error.value = reason instanceof Error ? reason.message || label(fallback) : label(fallback)
}

async function mayLeave(): Promise<boolean> {
  if (busy.value) return false
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm(label('放弃未保存的设计修改？'), label('放弃修改'), { type: 'warning' })
    return true
  } catch {
    return false
  }
}

function beforeSiteSwitch(event: Event): void {
  const detail = (event as CustomEvent<BeforeSiteSwitchDetail>).detail
  if (detail.targetSiteId !== siteId.value) detail.waitUntil(mayLeave())
}

async function loadSite(): Promise<void> {
  try { await refreshSiteContext() } catch (reason) { reportError(reason, '刷新局点失败') }
}

async function loadProjects(site: string): Promise<void> {
  loadController?.abort()
  workspace.value = undefined
  sourceData.value = undefined
  draft.value = undefined
  projects.value = []
  loading.value = false
  infrastructure.value = undefined
  stationError.value = ''
  error.value = ''
  notice.value = ''
  if (!site) return
  const controller = new AbortController()
  loadController = controller
  loading.value = true
  void getInfrastructure(site, controller.signal).then(result => {
    if (!controller.signal.aborted && site === siteId.value) infrastructure.value = result
  }).catch(() => {
    if (!controller.signal.aborted && site === siteId.value) stationError.value = label('加载正式车站失败')
  })
  try {
    const result = await listRailDesignProjects(site, controller.signal)
    if (controller.signal.aborted) return
    projects.value = result.items
    const first = result.items[0]
    if (!first) return
    const value = await getRailDesignProject(site, first.id, undefined, controller.signal)
    if (!controller.signal.aborted) setWorkspace(value)
  } catch (reason) {
    if (!controller.signal.aborted) reportError(reason, '设计工作区加载失败')
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

async function run(operation: () => Promise<void>): Promise<void> {
  if (busy.value || loading.value || !siteId.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try { await operation() } catch (reason) { reportError(reason, '操作失败') } finally { busy.value = false }
}

async function switchWorkspace(event: Event, byVersion = false): Promise<void> {
  const select = event.target as HTMLSelectElement
  const id = select.value
  select.value = (byVersion ? workspace.value?.version.id : workspace.value?.project.id) || ''
  if (!id || (byVersion && id === workspace.value?.version.id)) return
  await openWorkspace(id, byVersion)
}

async function openVersion(id: string): Promise<void> {
  if (id !== workspace.value?.version.id) await openWorkspace(id, true)
}

async function openWorkspace(id: string, byVersion: boolean): Promise<void> {
  if (!await mayLeave()) return
  const site = siteId.value
  const projectId = byVersion ? workspace.value?.project.id : id
  if (!projectId) return
  await run(async () => {
    const value = await getRailDesignProject(site, projectId, byVersion ? id : undefined)
    if (site === siteId.value) setWorkspace(value)
  })
}

async function refreshDesign(): Promise<void> {
  if (!await mayLeave()) return
  const target = address.value
  if (!target) {
    await loadProjects(siteId.value)
    return
  }
  await run(async () => {
    const value = await getRailDesignProject(target.siteId, target.projectId, target.versionId)
    if (target.siteId === siteId.value) setWorkspace(value)
  })
}

async function confirmBaseline(): Promise<void> {
  const target = address.value
  const versionId = selectedBaselineVersionId.value
  if (!target || !versionId || !isFeatureEnabled(writeFeature) || !await mayLeave()) return
  await run(async () => {
    const value = await confirmRailDesignBaseline(target.siteId, target.projectId, versionId)
    if (target.siteId !== siteId.value) return
    setWorkspace(value)
    planningSummary.value = await getRailDesignPlanningSummary(target.siteId, target.projectId)
  })
}

async function createProject(): Promise<void> {
  const name = projectName.value.trim()
  const site = siteId.value
  if (!name || !isFeatureEnabled(writeFeature) || !await mayLeave()) return
  await run(async () => {
    const value = await createRailDesignProject(site, name, projectPreset.value)
    if (site !== siteId.value) return
    setWorkspace(value)
    projectName.value = ''
    projectPreset.value = 'custom'
    createOpen.value = false
    tab.value = 'project'
  })
}

async function createVersion(): Promise<void> {
  const target = address.value
  if (!target || !isFeatureEnabled(writeFeature) || !await mayLeave()) return
  await run(async () => {
    const value = await cloneRailDesignVersion(target)
    if (target.siteId === siteId.value) {
      setWorkspace(value)
      mode.value = 'edit'
    }
  })
}

async function restoreArchivedVersion(): Promise<void> {
  if (workspace.value?.version.status !== 'archived') return
  try {
    await ElMessageBox.confirm(label('将该历史版本复制成新草稿，确认发布后生效。'), label('恢复为新草稿'))
  } catch {
    return
  }
  await createVersion()
  if (workspace.value?.version.status !== 'archived') tab.value = 'review'
}

async function saveDraft(): Promise<void> {
  const target = address.value
  const current = workspace.value?.version
  const data = draft.value
  if (!target || !current || !data || !editable.value || !dirty.value) return
  await run(async () => {
    const value = await saveRailDesignVersion(target, current.revision, data)
    if (target.siteId !== siteId.value) return
    const selectedAuxiliaryId = auxiliaryId.value
    setWorkspace(value)
    auxiliaryId.value = selectedAuxiliaryId
    notice.value = label('草稿已保存')
  })
}

async function generatePreview(auxiliaryId?: string): Promise<void> {
  const target = address.value
  const current = workspace.value?.version
  const data = draft.value
  if (!target || !current || !data || !editable.value) return
  await run(async () => {
    const preview = auxiliaryId ? await previewRailDesignGeneration(target, current.revision, data, auxiliaryId)
      : await previewRailDesignGeneration(target, current.revision, data)
    if (target.siteId !== siteId.value) return
    generation.value = preview
    validation.value = preview.issues
  })
}

function applyGeneration(): void {
  if (!generation.value || !editable.value) return
  updateData('points', generation.value.points)
  generation.value = undefined
  notice.value = label('应用后保存草稿以保留生成结果')
}

async function publishPreview(): Promise<void> {
  const target = address.value
  const current = workspace.value?.version
  if (!target || !current || !editable.value || dirty.value) return
  await run(async () => {
    const preview = await previewRailDesignPublication(target, current.revision)
    if (target.siteId === siteId.value) publication.value = preview
  })
}

async function publish(): Promise<void> {
  const target = address.value
  const current = workspace.value?.version
  const preview = publication.value
  if (!target || !current || !preview || !editable.value || dirty.value) return
  await run(async () => {
    const value = await publishRailDesignVersion(target, current.revision, preview.expected_published_version_id)
    if (target.siteId === siteId.value) setWorkspace(value)
  })
}

function invalidateWorkbookPreview(): void {
  workbookGeneration++
  workbookOwner = undefined
  workbook.value = undefined
}

function ownsWorkbookPreview(owner: WorkbookOwner): boolean {
  const current = address.value
  return owner.generation === workbookGeneration
    && owner.siteId === current?.siteId && owner.projectId === current.projectId && owner.versionId === current.versionId
    && owner.revision === workspace.value?.version.revision
}

async function previewWorkbook(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  const file = files[0]
  input.value = ''
  const target = address.value
  const revision = workspace.value?.version.revision
  if (!target || revision == null || !file || !editable.value) return
  const numbering = files.length === 2 ? files.find(item => item.name.includes('区间AP编号表')) : file
  if (!numbering || files.length > 2) {
    ElMessage.warning(label('一期双表导入请选择编号表和工程方案'))
    return
  }
  await run(async () => {
    invalidateWorkbookPreview()
    const owner = { ...target, revision, generation: workbookGeneration }
    let preview: RailDesignWorkbookPreview
    try {
      preview = await previewRailDesignWorkbook(target, numbering,
        files.length === 2 ? files.find(item => item !== numbering) : undefined)
    } catch (cause) {
      if (ownsWorkbookPreview(owner)) throw cause
      return
    }
    if (!ownsWorkbookPreview(owner)) return
    const response = preview.target
    if (response?.site_id !== owner.siteId || response.project_id !== owner.projectId
      || response.version_id !== owner.versionId || response.revision !== owner.revision) {
      throw new Error(label('工作簿预览对应的设计草稿已变化，请刷新后重试。'))
    }
    importFileName.value = files.map(item => item.name).join(' + ')
    workbookOwner = owner
    workbook.value = preview
  })
}

async function applyWorkbook(): Promise<void> {
  const preview = workbook.value
  const owner = workbookOwner
  if (!preview || !owner || !editable.value || !ownsWorkbookPreview(owner)) return
  try {
    await ElMessageBox.confirm(label('用导入内容替换当前草稿？'), label('应用到草稿'), { type: 'warning' })
  } catch {
    return
  }
  if (workbook.value !== preview || !editable.value || !ownsWorkbookPreview(owner)) return
  const existingRules = draft.value?.rules
  const imported = preview.data
  draft.value = normalizeData({
    ...imported,
    rules: {
      end_clearance_m: existingRules?.end_clearance_m,
      min_spacing_m: existingRules?.min_spacing_m,
      target_spacing_m: existingRules?.target_spacing_m,
      max_spacing_m: existingRules?.max_spacing_m,
      ...imported.rules,
      variants: imported.rules.variants || existingRules?.variants || [],
      trackside_ap_business_allocations:
        imported.rules.trackside_ap_business_allocations || existingRules?.trackside_ap_business_allocations,
    },
  })
  validation.value = preview.issues
  invalidateWorkbookPreview()
  notice.value = label('应用后保存草稿以保留导入结果')
}

async function exportWorkbook(): Promise<void> {
  const target = address.value
  const value = workspace.value
  if (!target || !value || dirty.value || hasActiveExportAction(exportAction)) return
  await run(async () => {
    await submitExportAfterDestinationSelected({
      action: exportAction,
      suggestedName: `${value.project.name.replace(/[<>:"/\\|?*]/g, '_')}-V${value.version.number}.xlsx`,
      context: { project_id: target.projectId, version_id: target.versionId },
      submit: () => startRailDesignExport(target),
      taskId: task => task.task_id,
    })
  })
}

function stationRow() {
  return { id: crypto.randomUUID(), code: '', name: '', platform_length_m: 140, sequence: stationRows.value.length + 1 }
}

function drawingRow(): RailDesignDrawing {
  return { id: crypto.randomUUID(), name: '' }
}

function facilityRow(): RailDesignFacilityCount {
  return { id: crypto.randomUUID(), region_id: facilitySelection.value, indoor_count: 0, yard_count: 0, other_count: 0 }
}

function updateFacilities(rows: RailDesignFacilityCount[]): void {
  const untouched = (draft.value?.facility_counts || []).filter(row => facilitySelection.value && row.region_id !== facilitySelection.value)
  const result = [...untouched, ...rows]
  if (new Set(result.map(row => row.region_id)).size !== result.length) {
    error.value = label('同一区域只允许一条人工数量记录')
    return
  }
  updateData('facility_counts', result)
}

function chainageRow(): RailDesignChainage {
  return { side: chainageSide.value, before_m: 0, after_m: 0 }
}

function chainageSegmentRow(): RailDesignChainageSegment {
  const rows = draft.value?.chainage_segments?.filter(item => item.side === chainageSide.value) || []
  return { id: crypto.randomUUID(), side: chainageSide.value, number: Math.max(0, ...rows.map(item => item.number)) + 1, start_m: 0, end_m: 0 }
}

function regionRow(): RailDesignRegion {
  return { id: crypto.randomUUID(), name: '', type: 'other' }
}

function auxiliaryRow() {
  return { id: crypto.randomUUID(), name: '', type: tab.value === 'access' ? 'depot_entry' : 'stabling' }
}

function pointRow(): RailDesignPoint {
  const auxiliary = selectedAuxiliary.value
  return {
    id: crypto.randomUUID(), code: '', side: auxiliary ? 'shared' : side.value || 'left',
    direction: auxiliary ? 'not_applicable' : alignment.value?.direction || 'down', mileage_m: null,
    continuous_m: null, station_id: '', owner_station_id: '', interval_id: '', source: 'manual',
    locked: false, active: true, remark: '',
    ...(auxiliary ? { auxiliary_id: auxiliary.id, quantity: 1 } : {}),
  }
}

const pointDesignFields = [
  'code', 'mileage_m', 'station_id', 'owner_station_id', 'interval_id', 'chainage_segment',
  'side', 'quantity', 'location', 'locked', 'active',
] as const satisfies readonly (keyof RailDesignPoint)[]

function preparePoint(row: RailDesignPoint, original: RailDesignPoint | undefined): RailDesignPoint {
  const changedInterval = (row.interval_id || '') !== (original?.interval_id || '')
  const changedDesignFields = !original || pointDesignFields.some(key => row[key] !== original[key])
  return {
    ...row,
    source: changedDesignFields ? 'manual' : original.source,
    mileage_m: row.mileage_m ?? null,
    continuous_m: row.mileage_m === original?.mileage_m && row.chainage_segment === original?.chainage_segment
      ? row.continuous_m : null,
    ...(changedInterval ? {
      interval_source: row.interval_id ? 'manual' : 'unassigned_manual', from_station_id: '', to_station_id: '',
    } : {}),
  }
}

function updatePoints(replaced: readonly RailDesignPoint[], inserted: RailDesignPoint[]): void {
  const targets = new Set(replaced.map(point => point.id))
  const updated = new Map(inserted.map(point => [point.id, point]))
  const result = (draft.value?.points || []).flatMap(point => {
    if (!targets.has(point.id)) return [point]
    const revision = updated.get(point.id)
    updated.delete(point.id)
    return revision ? [revision] : []
  })
  updateData('points', [...result, ...updated.values()])
}

function updateAuxiliary(lines: RailDesignData['auxiliary']): void {
  const all = [...(draft.value?.auxiliary || []).filter(line => !scopedAuxiliary.value.includes(line)), ...lines]
  if (lines.some(line => accessLineTypes.has(line.type) !== (tab.value === 'access'))) {
    error.value = label('请在对应工程阶段选择线路类型')
    return
  }
  const ids = new Set(lines.map(line => line.id))
  const allIds = new Set(all.map(line => line.id))
  if (draft.value?.points.some(point => point.auxiliary_id && !allIds.has(point.auxiliary_id))) {
    error.value = label('辅助线路下仍有 AP 点位，无法移除')
    return
  }
  updateData('auxiliary', all)
  if (!ids.has(auxiliaryId.value)) auxiliaryId.value = lines[0]?.id || ''
}

function updateRegions(items: RailDesignRegion[]): void {
  const ids = new Set(items.map(item => item.id))
  if (draft.value?.auxiliary.some(line => line.region_id && !ids.has(line.region_id))
    || draft.value?.facility_counts?.some(row => !ids.has(row.region_id))) {
    error.value = label('区域下仍有辅助线路，无法移除')
    return
  }
  updateData('regions', items)
}

function inspectPoint(point: RailDesignPoint): void {
  selectedFeature.value = undefined
  selectedPointId.value = point.id
  inspectorVisible.value = true
}

function inspectFeature(feature: NonNullable<typeof selectedFeature.value>): void {
  selectedPointId.value = ''
  selectedFeature.value = feature
  inspectorVisible.value = true
}

function navigate(next: EngineeringView): void {
  tab.value = next
  selectedPointId.value = ''
  selectedFeature.value = undefined
  curvePasteOpen.value = false
  auxiliaryId.value = next === 'access' || next === 'auxiliary' ? scopedAuxiliary.value[0]?.id || '' : ''
  if (next !== 'facilities') facilitySelection.value = ''
}

function startCurvePaste(): void {
  curvePasteText.value = ''
  checkedCurvePaste.value = ''
  curvePasteOpen.value = true
}

function applyCurvePaste(): void {
  if (!editable.value || !conditions.value || !alignment.value || curvePasteText.value !== checkedCurvePaste.value
    || curvePaste.value.issues.length || !curvePaste.value.rows.length) return
  updateAlignment('curves', [...alignment.value.curves, ...curvePaste.value.rows])
  curvePasteOpen.value = false
}

function spacingLabel(point: RailDesignPoint): string {
  const raw = displayPreviousApDistance(point)
  const measured = engineering.value?.point_spacing?.[point.id]?.distance_m
  return raw || (measured == null ? '' : String(measured))
}

const mainlineFields = computed(() => engineeringPointFields(stations.value, false, organizationIntervals.value, intervalLabel)
  .map(field => field.key === 'distance_to_prev_m' ? {
    ...field, display: spacingLabel, danger: (point: RailDesignPoint) => engineering.value?.point_spacing?.[point.id]?.status === 'exceeded',
  } : field))

function openFacility(id: string): void {
  navigate('facilities')
  facilitySelection.value = id
}

function openAuxiliaryLine(id: string, type: string): void {
  navigate(accessLineTypes.has(type) ? 'access' : 'auxiliary')
  auxiliaryId.value = id
}

function updateAuxiliaryRule(key: 'min_spacing_m' | 'target_spacing_m' | 'max_spacing_m', value: number | undefined): void {
  updateData('auxiliary', (draft.value?.auxiliary || []).map(line => line.id === auxiliaryId.value
    ? { ...line, rules: { ...line.rules, [key]: value } } : line))
}

const projectionData = computed(() => {
  const snapshot = mode.value === 'preview' ? sourceData.value : draft.value
  if (!snapshot || organizationNames.value.size === 0) return snapshot
  return { ...snapshot, stations: snapshot.stations.map(currentStation) }
})
watch([address, projectionData, projectionAttempt, mode], ([target, data, attempt, currentMode], previous, onCleanup) => {
  if (previous?.[0]?.versionId !== target?.versionId || previous?.[3] !== currentMode) engineering.value = undefined
  projectionError.value = ''
  projectionMessage.value = ''
  projectionFailed.value = false
  projectionLoading.value = Boolean(target && data)
  if (!target || !data) return
  const controller = new AbortController()
  const timer = window.setTimeout(async () => {
    try {
      const result = currentMode === 'preview'
        ? await getSavedRailDesignEngineering(target, workspace.value?.version.revision ?? 0, controller.signal)
        : await previewRailDesignEngineering(target, data, controller.signal)
      if (!controller.signal.aborted) engineering.value = result
    } catch (reason) {
      if (!controller.signal.aborted) {
        projectionFailed.value = true
        const failure = reason as { status?: number; code?: string; message?: string }
        projectionError.value = failure?.status && failure.status >= 400 ? String(failure.status) : ''
        if (failure?.status === 200 || failure?.code === 'INVALID_ENGINEERING_RESPONSE') {
          projectionMessage.value = label('后端未返回工程数据，请重新启动 NetConsole 后重试')
        } else if (failure?.code?.startsWith('AP_DESIGN_')) {
          projectionMessage.value = failure.message || ''
        }
      }
    } finally {
      if (!controller.signal.aborted) projectionLoading.value = false
    }
  }, previous?.[2] !== attempt ? 0 : 250)
  onCleanup(() => { window.clearTimeout(timer); controller.abort() })
})

// Invalidate synchronously on transitions, including A → B → A in one tick.
watch([siteId, () => activeSiteContext.value?.revision, workspace, () => workspace.value?.version.revision, mode],
  invalidateWorkbookPreview, { flush: 'sync' })
watch(siteId, (site) => { if (!nativeProduct.value) void loadProjects(site) }, { immediate: true })
watch(address, target => {
  planningController?.abort()
  planningSummary.value = undefined
  planningSummaryLoading.value = Boolean(target?.projectId && workspace.value?.project.published_version_id)
  if (!target?.projectId || !workspace.value?.project.published_version_id) return
  const controller = new AbortController()
  planningController = controller
  void getRailDesignPlanningSummary(target.siteId, target.projectId, controller.signal).then(result => {
    if (!controller.signal.aborted && target.projectId === workspace.value?.project.id) planningSummary.value = result
  }).catch(() => undefined).finally(() => {
    if (!controller.signal.aborted) planningSummaryLoading.value = false
  })
})
onMounted(() => {
  if (nativeProduct.value) return
  if (!siteId.value) void loadSite()
  window.addEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
})
onBeforeUnmount(() => {
  invalidateWorkbookPreview()
  loadController?.abort()
  planningController?.abort()
  compareController?.abort()
  window.removeEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
})
onBeforeRouteLeave(mayLeave)
</script>

<template>
  <RailApNativePlacement v-if="nativeProduct" />
  <section v-else class="rail-ap-design" data-testid="rail-ap-design-page">
    <header class="design-header">
      <h2>{{ label('AP 布点设计') }}</h2>
      <div v-if="siteId" class="design-projects">
        <label v-if="projects.length">
          {{ label('设计项目') }}
          <select :value="workspace?.project.id" :disabled="loading || busy" @change="switchWorkspace($event)">
            <option v-for="project in projects" :key="project.id" :value="project.id">{{ project.name }}</option>
          </select>
        </label>
        <el-button v-if="isFeatureVisible(writeFeature) && (!workspace || mode === 'edit')" :disabled="loading || busy || !isFeatureEnabled(writeFeature)" @click="createOpen = true">{{ label('新建项目') }}</el-button>
        <el-button :disabled="loading || busy" @click="refreshDesign">{{ label('刷新') }}</el-button>
      </div>
      <el-button v-else @click="loadSite">{{ label('刷新') }}</el-button>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-if="notice" class="design-notice" role="status">{{ notice }}</p>
    <el-empty v-if="!siteId" :description="label('请先选择局点')" />
    <div v-else v-loading="loading" class="design-content">
      <el-empty v-if="!workspace || !draft" :description="label('当前局点暂无设计项目')" />
      <template v-else>
        <details v-if="workbookIdentity && mode === 'edit'" class="design-source" :aria-label="label('来源设计资料')">
          <summary class="design-source-title">
            <strong>{{ workspace.project.name }}</strong>
            <span v-if="workbookIdentity.source_version">{{ workbookIdentity.source_version }}</span>
          </summary>
          <p v-if="workbookIdentity.full_name">{{ workbookIdentity.full_name }}</p>
          <dl class="design-source-summary">
            <div v-if="workbookIdentity.source_version"><dt>{{ label('来源设计版本') }}</dt><dd>{{ workbookIdentity.source_version }}</dd></div>
            <div v-if="workbookIdentity.source_date"><dt>{{ label('原始文件日期') }}</dt><dd>{{ workbookIdentity.source_date }}</dd></div>
            <div v-if="workbookIdentity.source_status"><dt>{{ label('原始文件状态') }}</dt><dd>{{ label(workbookIdentity.source_status) }}</dd></div>
          </dl>
          <dl v-if="sourceFields.length" class="design-source-details">
            <template v-for="[key, value] in sourceFields" :key="key"><dt>{{ label(key) }}</dt><dd>{{ value }}</dd></template>
          </dl>
        </details>
        <div class="design-toolbar">
          <div class="design-modes" role="group" :aria-label="label('工作模式')">
            <button type="button" :aria-pressed="mode === 'preview'" :disabled="busy" @click="changeMode('preview')">{{ label('预览模式') }}</button>
            <button type="button" :aria-pressed="mode === 'edit'" :disabled="busy || !isFeatureEnabled(writeFeature)" @click="changeMode('edit')">{{ label('设计编辑模式') }}</button>
          </div>
          <label>
            {{ label('设计版本') }}
            <select :value="workspace.version.id" :disabled="busy" @change="switchWorkspace($event, true)">
              <option v-for="version in workspace.versions" :key="version.id" :value="version.id">V{{ version.number }} · {{ label(statusNames[version.status]) }}</option>
            </select>
          </label>
          <el-button v-if="mode === 'edit' && isFeatureVisible(writeFeature)" :disabled="busy || !isFeatureEnabled(writeFeature)" @click="createVersion">{{ label('新建草稿') }}</el-button>
          <el-button v-if="mode === 'preview' && isFeatureVisible(writeFeature) && workspace.version.status === 'archived'" :disabled="busy || !isFeatureEnabled(writeFeature)" @click="restoreArchivedVersion">{{ label('恢复为新草稿') }}</el-button>
          <template v-if="mode === 'edit' && workspace.version.status === 'draft' && isFeatureVisible(writeFeature)">
            <input ref="fileInput" type="file" accept=".xlsx" multiple hidden @change="previewWorkbook">
            <el-button :disabled="!editable" @click="fileInput?.click()">{{ label('导入 Excel') }}</el-button>
            <el-button :disabled="!editable || projectionLoading || projectionFailed || !engineering" @click="inspectAutoAssociation">自动关联</el-button>
            <el-button :disabled="!editable || dirty" @click="publishPreview">{{ label('发布预览') }}</el-button>
            <el-button type="primary" :disabled="!editable || !dirty" @click="saveDraft">{{ label('保存草稿') }}</el-button>
            <span v-if="dirty" class="design-dirty">{{ label('草稿有未保存的修改') }}</span>
          </template>
          <template v-if="mode === 'preview'">
            <el-button :disabled="workspace.versions.length < 2 || busy" @click="openComparison">{{ label('版本对比') }}</el-button>
          </template>
          <el-button :disabled="busy || dirty || hasActiveExportAction(exportAction)" :title="dirty ? label('请先保存草稿再导出') : undefined" @click="exportWorkbook">{{ label('导出 Excel') }}</el-button>
        </div>
        <section v-if="mode === 'edit' && associationPreview" class="design-association-review" aria-label="自动关联预览">
          <strong>自动关联预览</strong>
          <span>可匹配 {{ associationPreview.counts.matched }}</span>
          <span>已有关联 {{ associationPreview.existing }}</span>
          <span>已确认关联 {{ associationPreview.confirmed }}</span>
          <span>待确认 {{ associationPreview.counts.pending }}</span>
          <span>归属冲突 {{ associationPreview.counts.conflict }}</span>
          <span>无工程里程 {{ associationPreview.counts.missing_mileage }}</span>
          <span>未关联 AP {{ associationPreview.unlinked }}</span>
          <span>人工保护 {{ associationPreview.counts.protected }}</span>
          <el-button :disabled="!editable || !associationPreview.counts.matched" @click="confirmAutoAssociation">批量确认到草稿</el-button>
          <el-button @click="associationPreview = undefined">关闭</el-button>
          <details v-if="associationPreview.counts.conflict || associationPreview.counts.pending || associationPreview.counts.missing_mileage">
            <summary>查看待处理点位</summary>
            <ul><li v-for="row in associationPreview.rows.filter(item => ['conflict', 'pending', 'missing_mileage'].includes(item.reason))" :key="row.point.id">
              {{ row.point.code }} · {{ row.reason === 'conflict' ? '归属与里程冲突' : row.reason === 'missing_mileage' ? '缺少工程里程' : '区间待确认' }}
            </li></ul>
          </details>
        </section>
        <section v-if="sourceData && projectionData" class="design-preview-shell" :class="{ 'is-editing': mode === 'edit' }">
          <header class="design-preview-meta">
            <div><h3>{{ workspace.project.name }}</h3><span>{{ projectionData.project_engineering?.line_name || projectionData.rules.line_name }}</span></div>
            <span>{{ versionLabel }}</span>
            <span v-if="workspace.version.created_at">{{ label('版本创建时间') }} {{ new Date(workspace.version.created_at).toLocaleString() }}</span>
            <span>{{ mode === 'edit' ? label('设计草稿') : label('已保存版本') }} · {{ dirty ? label('存在未保存修改') : label('无未保存修改') }}</span>
            <span>{{ label('设计点位') }} {{ engineering?.engineering_summary?.point_total ?? counts.total }}</span>
            <span>{{ label('左线') }} {{ engineering?.statistics.left ?? counts.left }}</span>
            <span>{{ label('右线') }} {{ engineering?.statistics.right ?? counts.right }}</span>
            <span>{{ label('车站') }} {{ projectionData.stations.length }}</span>
          </header>
          <div v-if="projectionFailed" class="projection-warning" role="status">
            <span>{{ projectionMessage || label(projectionError === '405' ? '工程接口版本不匹配，请重新启动 NetConsole 后重试' : projectionError === '409' ? '设计版本已更新，请刷新' : '工程计算暂不可用') }} <small v-if="projectionError">HTTP {{ projectionError }}</small></span>
            <el-button @click="projectionError === '409' ? refreshDesign() : projectionAttempt++">{{ label('重试') }}</el-button>
          </div>
          <div v-if="showEngineeringWarning" class="projection-warning" role="status">{{ engineering?.message }}</div>
          <div v-if="pendingOperatingNames.length" class="projection-warning" role="status">
            {{ label('运营站名待核实') }} · {{ pendingOperatingNames.join('、') }}
          </div>
          <RailApDesignConstructionPreview :key="workspace.project.id" :data="projectionData!" :engineering="engineering"
            :interval-labels="workspace.point_interval_labels" :project-name="workspace.project.name" :version-label="versionLabel" />
        </section>
        <div v-if="mode === 'edit'" class="engineering-workbench">
          <nav class="engineering-navigation" :aria-label="label('工程工作区')">
            <section v-for="(stage, index) in engineeringStages" :key="stage.key">
              <button type="button" class="workflow-stage" :aria-expanded="currentStage?.key === stage.key"
                @click="navigate(stage.views[0][0])">
                <span class="workflow-step">{{ index + 1 }}</span>
                <span><strong>{{ label(stage.title) }}</strong><small>{{ label(stageStatus(stage.key)) }}</small></span>
              </button>
              <div v-if="currentStage?.key === stage.key" class="workflow-pages">
                <button v-for="[key, title] in stage.views" :key="key" type="button"
                  :aria-current="tab === key ? 'page' : undefined" @click="navigate(key)">{{ label(title) }}</button>
              </div>
            </section>
          </nav>
        <main class="design-body">
          <div v-if="projectionFailed && ['left', 'right', 'access', 'statistics', 'review'].includes(tab)" class="projection-warning" role="status">
            <span>{{ projectionMessage || label('工程计算暂不可用') }} <small v-if="projectionError">HTTP {{ projectionError }}</small></span>
            <el-button size="small" @click="projectionAttempt++">{{ label('重试') }}</el-button>
          </div>
          <div v-if="showEngineeringWarning && ['left', 'right', 'access', 'auxiliary', 'statistics'].includes(tab)" class="projection-warning" role="status">{{ engineering?.message }}</div>
          <template v-if="tab === 'project'">
            <div class="design-form">
              <label>{{ label('项目名称') }} <output>{{ workspace.project.name }}</output></label>
              <label>{{ label('线路名称') }} <input :value="projectEngineering.line_name || draft.rules.line_name" :readonly="!editable"
                @input="updateProject('line_name', ($event.target as HTMLInputElement).value)"></label>
              <label>{{ label('工程设计版本') }} <input :value="projectEngineering.design_version || workbookIdentity?.source_version" :readonly="!editable"
                @input="updateProject('design_version', ($event.target as HTMLInputElement).value)"></label>
              <label class="design-span">{{ label('设计说明') }} <textarea :value="projectEngineering.description" :readonly="!editable" rows="3"
                @input="updateProject('description', ($event.target as HTMLTextAreaElement).value)"></textarea></label>
            </div>
            <div class="design-form">
              <label v-for="lineSide in (['left', 'right'] as const)" :key="lineSide">
                {{ label(lineSide === 'left' ? '左线 · 设计范围' : '右线 · 设计范围') }}
                <output>{{ draft[lineSide].low_endpoint_name || '—' }} → {{ draft[lineSide].high_endpoint_name || '—' }}</output>
              </label>
              <el-button @click="navigate('cad')">{{ label('录入工程里程基准') }}</el-button>
            </div>
            <RailApDesignRecordTable table-id="ap-design-cad-drawings" :title="label('CAD 图纸资料')"
              :rows="projectEngineering.drawings || []" :fields="drawingFields()" :editable="editable"
              :new-row="drawingRow" @change="updateProject('drawings', $event)" />
          </template>
          <template v-else-if="tab === 'cad'">
            <section v-for="lineSide in (['left', 'right'] as const)" :key="lineSide" class="design-cad-origin">
              <h3>{{ label(lineSide === 'left' ? '左线工程里程基准' : '右线工程里程基准') }}</h3>
              <div class="design-form">
                <label>{{ label('线路方向') }}
                  <select :value="draft[lineSide].direction" :disabled="!editable"
                    @change="updateData(lineSide, { ...draft[lineSide], direction: ($event.target as HTMLSelectElement).value === 'up' ? 'up' : 'down' })">
                    <option v-for="option in directionOptions()" :key="option.value" :value="option.value">{{ option.label }}</option>
                  </select>
                </label>
                <label>{{ label('公里标前缀') }} <input :value="draft[lineSide].chainage_prefix" :readonly="!editable"
                  @input="updateData(lineSide, { ...draft[lineSide], chainage_prefix: ($event.target as HTMLInputElement).value })"></label>
                <label>{{ label('小里程端点名称') }} <input :value="draft[lineSide].low_endpoint_name" :readonly="!editable"
                  @input="updateData(lineSide, { ...draft[lineSide], low_endpoint_name: ($event.target as HTMLInputElement).value })"></label>
                <label>{{ label('大里程端点名称') }} <input :value="draft[lineSide].high_endpoint_name" :readonly="!editable"
                  @input="updateData(lineSide, { ...draft[lineSide], high_endpoint_name: ($event.target as HTMLInputElement).value })"></label>
                <label>{{ label('起点里程（m）') }}
                  <input v-if="editable" type="number" step="any" :value="draft[lineSide].start_m" @input="updateData(lineSide, { ...draft[lineSide], start_m: editNumber($event) })">
                  <output v-else>{{ formatRailChainage(draft[lineSide].start_m, { side: lineSide, prefix: draft[lineSide].chainage_prefix }) || '—' }}</output>
                </label>
                <label>{{ label('终点里程（m）') }}
                  <input v-if="editable" type="number" step="any" :value="draft[lineSide].end_m" @input="updateData(lineSide, { ...draft[lineSide], end_m: editNumber($event) })">
                  <output v-else>{{ formatRailChainage(draft[lineSide].end_m, { side: lineSide, prefix: draft[lineSide].chainage_prefix }) || '—' }}</output>
                </label>
              </div>
            </section>
          </template>
          <template v-else-if="tab === 'rules'">
            <div class="design-metrics">
              <span v-for="metric in metrics" :key="metric.title">{{ label(metric.title) }} <strong>{{ metric.value }}</strong></span>
            </div>
            <section v-if="draft.rules.source_spacing_rules?.length" class="design-source-spacing">
              <h3>{{ label('原表间距规则') }}</h3>
              <dl v-for="rule in draft.rules.source_spacing_rules" :key="rule.source_label">
                <dt>{{ rule.source_label }}</dt>
                <dd>{{ label('最佳距离（m）') }} {{ rule.min_spacing_m }}–{{ rule.best_max_m }}</dd>
                <dd>{{ label('容忍距离（m）') }} {{ rule.max_spacing_m }}</dd>
              </dl>
            </section>
            <div class="design-form">
              <label>
                {{ label('工程分期') }}
                <input :value="draft.rules.phase" :readonly="!editable" @input="updateData('rules', { ...draft.rules, phase: ($event.target as HTMLInputElement).value })">
              </label>
              <label>
                {{ label('站台端部安全距离（m）') }}
                <input type="number" min="0" step="any" :value="draft.rules.end_clearance_m" :readonly="!editable" @input="updateData('rules', { ...draft.rules, end_clearance_m: editNumber($event) })">
              </label>
              <label v-for="field in spacingFields()" :key="field.key">
                {{ field.label }}
                <input type="number" min="1" step="any" :value="draft.rules[field.key]" :readonly="!editable" @input="updateData('rules', { ...draft.rules, [field.key]: editNumber($event) })">
              </label>
            </div>
            <RailApDesignRecordTable table-id="ap-design-rule-variants" :title="label('环境与曲线间距规则')"
              :rows="draft.rules.variants || []" :fields="variantFields()" :editable="editable"
              :new-row="() => ({ min_spacing_m: 0, target_spacing_m: 0, max_spacing_m: 0 })"
              @change="updateData('rules', { ...draft.rules, variants: $event })" />
          </template>
          <template v-else-if="tab === 'stations' || tab === 'mileage'">
            <div v-if="editable" class="workflow-toolbar">
              <el-button @click="stationPasteOpen = true">{{ label('批量粘贴车站资料') }}</el-button>
            </div>
            <el-alert v-if="stationError" :title="stationError" type="warning" :closable="false" />
            <RailApDesignRecordTable :key="tab" :table-id="tab === 'stations' ? 'ap-design-stations' : 'ap-design-station-mileage'"
              :title="label(tab === 'stations' ? '车站信息' : '车站中心里程')"
              :rows="stationRows" :fields="stationFields(organizationStations)" :editable="editable"
              :new-row="stationRow" ordered @change="stationSequence" />
          </template>
          <template v-else-if="side && alignment">
            <RailApDesignAxis v-if="!conditions" :side="side" :prefix="alignment.chainage_prefix" :projection="engineering?.alignments[side]"
              :points="mainlinePoints" :selected-id="selectedPointId" @point="inspectPoint" @feature="inspectFeature" />
            <div v-if="conditions" class="design-form">
              <label>
                {{ label('线路方向') }}
                <select :value="alignment.direction" :disabled="!editable" @change="updateAlignment('direction', ($event.target as HTMLSelectElement).value === 'up' ? 'up' : 'down')">
                  <option v-for="option in directionOptions()" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
              </label>
              <label>
                {{ label('AP 设计编号前缀') }}
                <input :value="alignment.prefix" :readonly="!editable" @input="updateAlignment('prefix', ($event.target as HTMLInputElement).value)">
              </label>
              <label>
                {{ label('小里程端点名称') }}
                <input :value="alignment.low_endpoint_name" :readonly="!editable" @input="updateAlignment('low_endpoint_name', ($event.target as HTMLInputElement).value)">
              </label>
              <label>
                {{ label('大里程端点名称') }}
                <input :value="alignment.high_endpoint_name" :readonly="!editable" @input="updateAlignment('high_endpoint_name', ($event.target as HTMLInputElement).value)">
              </label>
              <label>
                {{ label('起点里程（m）') }}
                <input v-if="editable" type="number" step="any" :value="alignment.start_m" @input="updateAlignment('start_m', editNumber($event))">
                <output v-else>{{ formatRailChainage(alignment.start_m, { side, prefix: alignment.chainage_prefix }) || '—' }}</output>
              </label>
              <label>
                {{ label('终点里程（m）') }}
                <input v-if="editable" type="number" step="any" :value="alignment.end_m" @input="updateAlignment('end_m', editNumber($event))">
                <output v-else>{{ formatRailChainage(alignment.end_m, { side, prefix: alignment.chainage_prefix }) || '—' }}</output>
              </label>
            </div>
            <div v-if="!conditions && (reviewPoints.length || editable)" class="workflow-toolbar">
              <span v-if="reviewPoints.length" class="review-count">{{ label('工程条件变更待复核') }} · {{ reviewPoints.length }}</span>
              <el-button v-if="reviewPoints.length" @click="navigate('review')">{{ label('查看受影响点位') }}</el-button>
              <el-button v-if="editable" @click="generatePreview()">{{ label('预览自动布点') }}</el-button>
            </div>
            <RailApDesignRecordTable v-if="!conditions" :key="`${side}-points`" :table-id="`ap-design-${side}-points`" :title="label('AP 点位')"
              :rows="mainlinePoints" :fields="mainlineFields" :editable="editable"
              :row-key="point => point.id"
              :batch-fields="batchPointFields"
              :new-row="pointRow" :prepare-row="preparePoint" @select="inspectPoint" @change="updatePoints(mainlinePoints, $event)" />
            <div v-if="conditions && editable" class="workflow-toolbar">
              <el-button @click="startCurvePaste">{{ label('批量粘贴曲线资料') }}</el-button>
            </div>
            <RailApDesignRecordTable v-if="conditions" :key="`${side}-curves`" :table-id="`ap-design-${side}-curves`" :title="label('曲线')"
              :rows="alignment.curves" :fields="conditionCurveFields" :batch-fields="batchCurveFields" :editable="editable"
              :new-row="() => ({ start_m: 0, end_m: 0, radius_m: 0 })" @change="updateAlignment('curves', $event)" />
          </template>
          <template v-else-if="tab === 'chainages'">
            <label class="design-auxiliary-select">{{ label('所属线路') }}
              <select v-model="chainageSide"><option value="left">{{ label('左线') }}</option><option value="right">{{ label('右线') }}</option></select>
            </label>
            <RailApDesignRecordTable :key="`${chainageSide}-segments`" table-id="ap-design-chainage-segments" :title="label('连续里程分段')"
              :rows="(draft.chainage_segments || []).filter(row => row.side === chainageSide)"
              :fields="chainageSegmentFields().filter(field => field.key !== 'side')" :editable="editable"
              :new-row="chainageSegmentRow" ordered
              @change="updateData('chainage_segments', [...(draft.chainage_segments || []).filter(row => row.side !== chainageSide), ...$event])" />
            <RailApDesignRecordTable :key="`${chainageSide}-equations`" table-id="ap-design-chainages" :title="label('长短链')"
              :rows="draft.chainages.filter(row => row.side === chainageSide)" :fields="chainageFields().filter(field => field.key !== 'side')" :editable="editable"
              :new-row="chainageRow" ordered
              @change="updateData('chainages', [...draft.chainages.filter(row => row.side !== chainageSide), ...$event])" />
          </template>
          <RailApDesignRecordTable v-else-if="tab === 'regions'" table-id="ap-design-regions" :title="label('区域')"
            :rows="draft.regions || []" :fields="regionFields(organizationStations)" :editable="editable"
            :new-row="regionRow" @change="updateRegions" />
          <template v-else-if="tab === 'auxiliary' || tab === 'access'">
            <RailApDesignRecordTable :key="tab" :table-id="tab === 'access' ? 'ap-design-access' : 'ap-design-auxiliary'"
              :title="label(tab === 'access' ? '出入线设计' : '辅助线路')"
              :rows="scopedAuxiliary" :fields="auxiliaryFields(regions, organizationConnections, tab === 'access', stations)" :editable="editable"
              :new-row="auxiliaryRow"
              @select="auxiliaryId = $event.id" @change="updateAuxiliary" />
            <label v-if="scopedAuxiliary.length" class="design-auxiliary-select">
              {{ label(tab === 'access' ? '出入线设计' : '辅助线路') }}
              <select v-model="auxiliaryId">
                <option value="">—</option>
                <option v-for="line in scopedAuxiliary" :key="line.id" :value="line.id">{{ line.name }}</option>
              </select>
            </label>
            <section v-for="track in engineering?.source_auxiliary_tracks?.filter(item => item.parent_id === selectedAuxiliary?.id)" :key="track.id" class="design-source-track">
              <h3>{{ track.name }}</h3>
              <p v-if="track.bounds_source === 'observed_points'">{{ label('源表点位范围') }}</p>
              <RailApDesignAxis :side="track.side === 'shared' ? undefined : track.side" :prefix="track.chainage_prefix"
                :projection="engineering?.aux_alignments?.[track.id]" :points="auxiliaryPoints" :selected-id="selectedPointId"
                show-point-chainage @point="inspectPoint" @feature="inspectFeature" />
            </section>
            <RailApDesignAxis v-if="selectedAuxiliary && !engineering?.source_auxiliary_tracks?.some(item => item.parent_id === selectedAuxiliary?.id)" :key="`axis-${selectedAuxiliary.id}`" :prefix="selectedAuxiliary.chainage_prefix"
              :local="selectedAuxiliary.positioning === 'local'" :projection="engineering?.aux_alignments?.[selectedAuxiliary.id]"
              :points="auxiliaryPoints" :selected-id="selectedPointId" @point="inspectPoint" @feature="inspectFeature" />
            <div v-if="selectedAuxiliary" class="design-form" :aria-label="label('辅助线路间距规则')">
              <label v-for="field in spacingFields()" :key="field.key">
                {{ field.label }}
                <input type="number" min="0" step="any" :readonly="!editable" :value="selectedAuxiliary.rules?.[field.key]"
                  @input="updateAuxiliaryRule(field.key, editNumber($event))">
              </label>
              <el-button v-if="editable" @click="generatePreview(selectedAuxiliary.id)">{{ label('预览辅助线路布点') }}</el-button>
            </div>
            <RailApDesignRecordTable v-if="selectedAuxiliary" :key="selectedAuxiliary.id"
              table-id="ap-design-auxiliary-points" :title="label('AP 点位')"
              :rows="auxiliaryPoints" :fields="engineeringPointFields(stations, true)" :editable="editable" :new-row="pointRow"
              :row-key="point => point.id"
              :batch-fields="batchPointFields.filter(field => field.key !== 'interval_id')"
              :prepare-row="preparePoint" @select="inspectPoint" @change="updatePoints(auxiliaryPoints, $event)" />
          </template>
          <template v-else-if="tab === 'facilities'">
            <label class="design-auxiliary-select">{{ label('区域') }}
              <select v-model="facilitySelection">
                <option value="">{{ label('全部区域') }}</option>
                <option v-for="region in facilityRegions" :key="region.value" :value="region.value">{{ region.label }}</option>
              </select>
            </label>
            <RailApDesignRecordTable :key="facilitySelection" table-id="ap-design-facility-counts" :title="label('人工数量')"
              :rows="facilityRows" :fields="facilityFields(facilitySelection ? facilityRegions.filter(region => region.value === facilitySelection) : facilityRegions)"
              :editable="editable && Boolean(facilityRegions.length)" :new-row="facilityRow" @change="updateFacilities" />
          </template>
          <template v-else-if="tab === 'statistics'">
            <RailApDesignEngineeringSummary v-if="engineering?.engineering_summary" :summary="engineering.engineering_summary"
              @drill="drilldown = $event" @manual="openFacility" />
            <div class="design-metrics">
              <template v-if="!engineering?.engineering_summary">
                <span v-for="metric in metrics" :key="metric.title">{{ label(metric.title) }} <strong>{{ metric.value }}</strong></span>
              </template>
              <span v-if="engineering">{{ label('正式车站') }} <strong>{{ engineering.statistics.station_count }}</strong></span>
              <span v-if="engineering">{{ label('区域') }} <strong>{{ engineering.statistics.region_count }}</strong></span>
              <span v-if="engineering">{{ label('辅助线路') }} <strong>{{ engineering.statistics.auxiliary_count }}</strong></span>
              <span v-if="engineering">{{ label('待确定') }} <strong>{{ engineering.statistics.pending }}</strong></span>
            </div>
            <section class="design-planning-summary" aria-label="正式规划汇总">
              <h3>{{ label('正式规划汇总') }}</h3>
              <p v-if="workspace.project.baseline_status === 'PENDING_CONFIRMATION'" class="design-notice" role="status">
                {{ label('尚未确认正式规划基线，暂不显示基线对比统计。') }}
                <select v-if="baselineCandidates.length" v-model="selectedBaselineVersionId" aria-label="选择正式规划基线">
                  <option value="">{{ label('请选择已发布版本') }}</option>
                  <option v-for="version in baselineCandidates" :key="version.id" :value="version.id">
                    V{{ version.number }} · {{ statusNames[version.status] }}
                  </option>
                </select>
                <el-button v-if="baselineCandidates.length" :disabled="busy || !selectedBaselineVersionId || !isFeatureEnabled(writeFeature)" @click="confirmBaseline">
                  {{ label('确认基线') }}
                </el-button>
              </p>
              <p v-else-if="planningSummaryLoading" class="design-notice" role="status">{{ label('正在加载正式规划汇总') }}</p>
              <template v-else-if="planningSummary">
                <div class="design-metrics">
                  <span>{{ label('基线') }} <strong>{{ planningSummary.baseline_total }}</strong></span>
                  <span>{{ label('当前发布') }} <strong>{{ planningSummary.current_total }}</strong></span>
                  <span>{{ label('已关联') }} <strong>{{ planningSummary.associated_total }}</strong></span>
                  <span>{{ label('待关联') }} <strong>{{ planningSummary.pending_total }}</strong></span>
                </div>
                <table class="design-planning-table">
                  <thead><tr><th>{{ label('归属') }}</th><th>{{ label('基线') }}</th><th>{{ label('当前') }}</th><th>{{ label('新增/移除') }}</th><th>{{ label('移入/移出') }}</th><th>{{ label('关联/待关联') }}</th><th>{{ label('管理 VLAN') }}</th></tr></thead>
                  <tbody><tr v-for="item in planningSummary.items" :key="`${item.location_class}-${item.station_id}`">
                    <td>{{ item.station_name }}</td>
                    <td>{{ item.baseline_count }}</td><td>{{ item.current_count }}</td>
                    <td>{{ item.added_count }} / {{ item.removed_count }}</td>
                    <td>{{ item.moved_in_count }} / {{ item.moved_out_count }}</td>
                    <td>{{ item.associated_count }} / {{ item.pending_count }}<span v-if="item.review_required_count"> · {{ label('待复核') }} {{ item.review_required_count }}</span></td>
                    <td>{{ item.management_vlans.join('、') || '—' }}</td>
                  </tr></tbody>
                </table>
              </template>
            </section>
            <p v-if="projectionLoading && !engineering" class="design-notice" role="status">{{ label('正在计算工程统计') }}</p>
            <div v-if="engineering" class="design-summary">
              <section v-for="[key, name] in projectedGroups" :key="key">
                <h3>{{ label(name) }}</h3>
                <button v-for="row in engineering.statistics[key]" :key="row.id" type="button" class="engineering-statistic"
                  @click="drilldown = row"><span>{{ label(row.name) }}</span><strong>{{ row.count }}</strong></button>
              </section>
            </div>
            <div v-else class="design-summary">
              <section>
                <h3>{{ label('归属站点统计') }}</h3>
                <dl><template v-for="[name, count] in summaryByOwner" :key="name"><dt>{{ name }}</dt><dd>{{ count }}</dd></template></dl>
              </section>
              <section>
                <h3>{{ label('区间点位统计') }}</h3>
                <dl><template v-for="[name, count] in summaryByInterval" :key="name"><dt>{{ name }}</dt><dd>{{ count }}</dd></template></dl>
              </section>
            </div>
          </template>
          <template v-else>
            <ul v-if="validation.length || engineering?.issues.length" class="design-issues">
              <li v-for="(issue, index) in [...(engineering?.issues || []), ...validation]" :key="index">
                <button v-if="issue.point_id" type="button" class="engineering-issue" @click="selectedFeature = undefined; selectedPointId = issue.point_id; inspectorVisible = true">{{ issueLabel(issue) }}</button>
                <template v-else>{{ issueLabel(issue) }}</template>
              </li>
            </ul>
            <RailApDesignRecordTable v-if="reviewPoints.length" table-id="ap-design-impact-review" :title="label('受影响点位')"
              :rows="reviewPoints" :fields="engineeringPointFields(stations, false, organizationIntervals, intervalLabel)"
              :editable="false" @select="inspectPoint" />
            <el-button v-if="reviewPoints.length && editable" class="review-action" @click="generatePreview()">{{ label('重新计算预览') }}</el-button>
            <RailApDesignRecordTable table-id="ap-design-source-review" :title="label('来源与待确认点位')"
              :rows="sourceReviewPoints" :fields="pointFields(stations, false, organizationIntervals, intervalLabel)"
              :editable="false" @select="inspectPoint" />
            <section class="design-versions" :aria-label="label('设计版本')">
              <h3>{{ label('设计版本') }}</h3>
              <button v-for="version in workspace.versions" :key="version.id" type="button"
                :aria-current="version.id === workspace.version.id ? 'true' : undefined" @click="openVersion(version.id)">
                V{{ version.number }} · {{ label(statusNames[version.status]) }}
              </button>
            </section>
          </template>
        </main>
        <NcFloatingWindow v-if="selectedPoint || selectedFeature" v-model="inspectorVisible" :title="label('工程属性')" initial-position="right" window-id="ap-design-inspector" route-key="/rail-transit/ap-design" :preferred-width="380" :min-width="320" :preferred-height="640" :min-height="300">
          <div style="width: 100%; min-width: 0; overflow: auto">
            <div class="engineering-inspector">
            <template v-if="selectedPoint">
              <strong>{{ selectedPoint.code }}</strong>
              <dl>
                <dt>{{ label('工程公里标（m）') }}</dt><dd>{{ formatRailDesignChainage(selectedPoint) || '—' }}</dd>
                <dt>{{ label('距上个 AP（m）') }}</dt><dd>{{ spacingLabel(selectedPoint) || '—' }}</dd>
                <template v-if="selectedSpacing">
                  <dt>{{ label('间距校验') }}</dt>
                  <dd :class="{ 'review-count': selectedSpacing.status === 'exceeded' }">
                    {{ label(selectedSpacing.status === 'exceeded' ? '超限' : selectedSpacing.status === 'compliant' ? '合规' : '待确定') }}
                    · {{ label(selectedSpacing.source === 'source' ? '来源距离' : '连续里程计算') }}
                  </dd>
                </template>
                <dt>{{ label('归属车站') }}</dt><dd>{{ stationNames.get(selectedPoint.owner_station_id) || label('待确定') }}</dd>
                <dt>{{ label('物理区间') }}</dt><dd>{{ intervalLabel(selectedPoint) }}</dd>
                <template v-if="selectedPoint.uncertain">
                  <dt>{{ label('来源确认状态') }}</dt><dd>{{ label('待现场确认') }}</dd>
                </template>
                <template v-if="selectedPoint.source_sheet">
                  <dt>{{ label('来源工作表') }}</dt><dd>{{ selectedPoint.source_sheet }} · {{ selectedPoint.source_row ?? '—' }}</dd>
                </template>
                <template v-if="selectedPoint.remark"><dt>{{ label('备注') }}</dt><dd>{{ selectedPoint.remark }}</dd></template>
              </dl>
            </template>
            <template v-else-if="selectedFeature">
              <strong>{{ selectedFeature.title }}</strong>
              <p>{{ selectedFeature.kind }} {{ selectedFeature.from }} {{ selectedFeature.to }}</p>
              <button v-for="line in selectedFeature.lines" :key="line.id" class="engineering-statistic" type="button"
                @click="openAuxiliaryLine(line.id, line.type)">{{ line.name }}</button>
            </template>
            </div>
          </div>
        </NcFloatingWindow>
        </div>
      </template>
    </div>

    <el-dialog v-model="modeChangeOpen" :title="label('存在未保存修改')" width="min(480px, 94vw)">
      <p>{{ label('预览使用已保存版本。请保存或放弃当前修改。') }}</p>
      <template #footer>
        <el-button :disabled="busy" @click="modeChangeOpen = false">{{ label('取消') }}</el-button>
        <el-button :disabled="busy" @click="resolveModeChange(false)">{{ label('放弃修改') }}</el-button>
        <el-button type="primary" :disabled="busy" @click="resolveModeChange(true)">{{ label('保存并预览') }}</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="compareOpen" :title="label('版本对比')" width="min(780px, 94vw)" @closed="compareController?.abort()">
      <label class="version-comparison-select">{{ label('基准版本') }}
        <select v-model="compareVersionId" @change="loadComparison">
          <option v-for="version in workspace?.versions.filter(item => item.id !== workspace?.version.id)" :key="version.id" :value="version.id">V{{ version.number }} · {{ label(statusNames[version.status]) }}</option>
        </select>
      </label>
      <p v-if="compareLoading" role="status">{{ label('正在加载版本') }}</p>
      <p v-else-if="compareError" role="alert">{{ label('版本对比暂不可用') }} <el-button @click="loadComparison">{{ label('重试') }}</el-button></p>
      <div v-else-if="compareResult" class="version-comparison">
        <p>{{ label('当前版本') }} {{ versionLabel }} · {{ label('新增') }} {{ compareResult.added.length }} · {{ label('修改') }} {{ compareResult.changed.length }} · {{ label('移除') }} {{ compareResult.removed.length }}</p>
        <p v-if="compareResult.sections.length">{{ label('工程资料变更') }} · {{ compareResult.sections.map(label).join('、') }}</p>
        <ul>
          <li v-for="point in compareResult.added" :key="point.id">{{ label('新增') }} · {{ point.code }} {{ formatRailDesignChainage(point) }}</li>
          <li v-for="point in compareResult.removed" :key="point.id">{{ label('移除') }} · {{ point.code }} {{ formatRailDesignChainage(point) }}</li>
          <li v-for="{ before, after, fields } in compareResult.changed" :key="after.id">{{ label('修改') }} · {{ before.code }} {{ formatRailDesignChainage(before) }} → {{ after.code }} {{ formatRailDesignChainage(after) }} <span v-if="fields.length"> · {{ fields.map(label).join('、') }}</span><span v-if="before.remark !== after.remark"> · {{ before.remark || '—' }} → {{ after.remark || '—' }}</span></li>
        </ul>
      </div>
    </el-dialog>
    <RailApDesignStationPaste v-if="editable" v-model="stationPasteOpen" :stations="stationRows"
      @apply="updateData('stations', $event)" />
    <el-dialog v-model="curvePasteOpen" :title="label('批量粘贴曲线资料')" width="min(900px, 94vw)">
      <label class="design-curve-paste">
        <span>{{ label('按列粘贴：起点米数、终点米数、半径、方向、长度、缓和曲线长度、备注。旧版含编号的资料仍可导入。') }}</span>
        <textarea v-model="curvePasteText" rows="8"></textarea>
      </label>
      <p v-if="checkedCurvePaste && !curvePaste.issues.length" role="status">{{ label('可应用的曲线') }} {{ curvePaste.rows.length }}</p>
      <p v-if="curvePaste.issues.length" role="alert">{{ label('曲线数据无效，来源行') }} {{ curvePaste.issues.join('、') }}</p>
      <template #footer>
        <el-button :disabled="!curvePasteText.trim()" @click="checkedCurvePaste = curvePasteText">{{ label('预览曲线资料') }}</el-button>
        <el-button type="primary" :disabled="curvePasteText !== checkedCurvePaste || !curvePaste.rows.length || Boolean(curvePaste.issues.length)"
          @click="applyCurvePaste">{{ label('应用到草稿') }}</el-button>
      </template>
    </el-dialog>
    <NcFloatingWindow :model-value="Boolean(drilldown)" :title="drilldown?.name || label('AP 点位')" initial-position="right" window-id="ap-design-statistic-drilldown" route-key="/rail-transit/ap-design" :preferred-width="1400"
      @close="drilldown = undefined">
      <div style="width: 100%; min-width: 0; overflow: auto">
        <template v-if="drilldown">
          <div v-if="drilldown.length_m != null || drilldown.pending != null" class="design-metrics">
            <span>{{ label('线路长度（m）') }} <strong>{{ drilldown.length_m ?? '—' }}</strong></span>
            <span>{{ label('平均间距（m）') }} <strong>{{ drilldown.average_spacing_m ?? '—' }}</strong></span>
            <span>{{ label('最小间距（m）') }} <strong>{{ drilldown.min_spacing_m ?? '—' }}</strong></span>
            <span>{{ label('最大间距（m）') }} <strong>{{ drilldown.max_spacing_m ?? '—' }}</strong></span>
            <span>{{ label('超限') }} <strong>{{ drilldown.exceeded ?? 0 }}</strong></span>
            <span>{{ label('待确定') }} <strong>{{ drilldown.pending ?? 0 }}</strong></span>
          </div>
          <RailApDesignRecordTable table-id="ap-design-statistic-drilldown" :title="label('AP 点位')"
            :rows="drilledPoints" :fields="engineeringPointFields(stations, false, organizationIntervals, intervalLabel)"
            :editable="false" max-height="min(62vh, 760px)" @select="inspectPoint($event); drilldown = undefined" />
        </template>
      </div>
    </NcFloatingWindow>
    <el-dialog v-model="createOpen" :title="label('新建项目')" width="min(440px, 90vw)">
      <form class="design-dialog" @submit.prevent="createProject">
        <label>{{ label('项目名称') }} <input v-model="projectName" maxlength="120" required></label>
        <label>{{ label('布点规则预设') }}
          <select v-model="projectPreset"><option v-for="(name, key) in presets" :key="key" :value="key">{{ label(name) }}</option></select>
        </label>
        <footer><el-button @click="createOpen = false">{{ label('取消') }}</el-button><el-button type="primary" native-type="submit" :disabled="busy">{{ label('新建项目') }}</el-button></footer>
      </form>
    </el-dialog>
    <el-dialog :model-value="Boolean(generation)" :title="label('自动布点预览')" width="min(1100px, 94vw)" @update:model-value="generation = undefined">
      <template v-if="generation">
        <ul v-if="generation.issues.length" class="design-issues"><li v-for="(issue, index) in generation.issues" :key="index">{{ issueLabel(issue) }}</li></ul>
        <RailApDesignRecordTable table-id="ap-design-generation-preview" :title="label('AP 点位')" :rows="generation.points" :fields="pointFields(stations, false, organizationIntervals, intervalLabel)" :editable="false" />
      </template>
      <template #footer><el-button @click="generation = undefined">{{ label('取消') }}</el-button><el-button type="primary" :disabled="!editable || Boolean(generation?.issues.length)" @click="applyGeneration">{{ label('应用到草稿') }}</el-button></template>
    </el-dialog>
    <el-dialog :model-value="Boolean(publication)" :title="label('发布预览')" width="min(800px, 94vw)" @update:model-value="publication = undefined">
      <template v-if="publication">
        <div class="design-summary">
          <section v-for="[key, name] in publishGroups" :key="key">
            <h3>{{ label(name) }} {{ publication[key].length }}</h3>
            <ul><li v-for="point in publication[key]" :key="point.id">{{ point.code }}</li></ul>
          </section>
        </div>
        <section v-if="publication.engineering_changes?.length">
          <h3>{{ label('工程资料变更') }}</h3>
          <ul><li v-for="change in publication.engineering_changes" :key="change">{{ label(change) }}</li></ul>
        </section>
        <section v-if="publication.review_point_ids?.length">
          <h3>{{ label('受影响点位') }} {{ publication.review_point_ids.length }}</h3>
          <ul><li v-for="point in draft?.points.filter(item => publication?.review_point_ids?.includes(item.id))" :key="point.id">{{ point.code }}</li></ul>
        </section>
      </template>
      <template #footer><el-button @click="publication = undefined">{{ label('取消') }}</el-button><el-button type="primary" :disabled="!editable || dirty" @click="publish">{{ label('确认发布') }}</el-button></template>
    </el-dialog>
    <el-dialog :model-value="Boolean(workbook)" :title="label('Excel 导入预览')" width="min(1100px, 94vw)" @update:model-value="workbook = undefined">
      <template v-if="workbook">
        <p>{{ importFileName }} · {{ workbook.layout.schema }} · {{ label('车站') }} {{ workbook.data.stations.length }} · {{ label('AP 点位') }} {{ workbook.data.points.length }}</p>
        <ul v-if="workbook.issues.length" class="design-issues"><li v-for="(issue, index) in workbook.issues" :key="index">{{ issueLabel(issue) }}</li></ul>
        <RailApDesignRecordTable table-id="ap-design-workbook-preview" :title="label('AP 点位')" :rows="workbook.data.points"
          :fields="pointFields(workbook.data.stations.map(station => ({ value: station.id, label: station.name })), false, organizationIntervals)" :editable="false" />
      </template>
      <template #footer><el-button @click="workbook = undefined">{{ label('取消') }}</el-button><el-button type="primary" :disabled="!editable" @click="applyWorkbook">{{ label('应用到草稿') }}</el-button></template>
    </el-dialog>
  </section>
</template>

<style scoped>
.design-source-spacing { border: 1px solid var(--nc-border); padding: 8px 12px; border-radius: 6px; }
.design-source-spacing h3 { margin: 0 0 6px; font-size: 13px; }
.design-source-spacing dl { margin: 3px 0; display: flex; flex-wrap: wrap; gap: 6px 16px; }
.design-source-spacing dt { min-width: 9em; }
.design-source-spacing dd { margin: 0; color: var(--nc-text-secondary); }
.rail-ap-design { display: flex; flex-direction: column; min-width: 0; min-height: 0; height: 100%; gap: 8px; overflow: hidden; color: var(--nc-text-primary); }
.design-header, .design-projects, .design-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.design-header { justify-content: space-between; }
.design-header h2 { margin: 0; font-size: 22px; }
.design-content { min-height: 0; flex: 1; display: flex; flex-direction: column; overflow: hidden; }
.design-source { padding: 7px 12px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-source-title { cursor: pointer; }
.design-source-title strong { font-size: 15px; }
.design-source-title span, .design-source > p { color: var(--nc-text-secondary); font-size: 12px; }
.design-source-title span { margin-inline-start: 9px; }
.design-source > p { margin: 7px 0; overflow-wrap: anywhere; }
.design-source-summary { display: flex; flex-wrap: wrap; gap: 6px 16px; }
.design-source-summary div { display: grid; gap: 2px; }
.design-source dl { margin: 0; font-size: 12px; }
.design-source dt { color: var(--nc-text-secondary); }
.design-source dd { margin: 0; overflow-wrap: anywhere; }
.design-source-details { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 5px 12px; padding-top: 6px; max-height: 85px; overflow: auto; }
.design-toolbar { padding: 8px 0; }
.design-association-review { display: flex; flex-wrap: wrap; align-items: center; gap: 7px 14px; padding: 9px 12px; border: 1px solid var(--nc-border); border-radius: 6px; background: var(--nc-bg-panel); font-size: 12px; }
.design-association-review details { flex-basis: 100%; }
.design-association-review ul { max-height: 160px; overflow: auto; margin: 6px 0 0; padding-left: 22px; }
.design-modes { display: flex; padding: 2px; gap: 2px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-modes button { border: 0; border-radius: 4px; padding: 5px 10px; background: transparent; color: var(--nc-text-primary); cursor: pointer; }
.design-modes button[aria-pressed='true'] { background: var(--el-color-primary-light-9); color: var(--el-color-primary); font-weight: 600; }
.design-modes button:disabled { opacity: .5; cursor: default; }
.design-preview-shell { display: flex; flex-direction: column; min-height: 0; flex: 1; overflow: auto; gap: 9px; }
.design-preview-shell.is-editing { flex: 2 1 0; }
.design-preview-shell.is-editing + .engineering-workbench { flex: 1 1 0; }
:global(.ap-design-point-dialog.el-dialog) { display: flex; flex-direction: column; max-width: calc(100vw - 24px); max-height: min(82vh, 1000px); }
:global(.ap-design-point-dialog .el-dialog__header) { flex: none; }
:global(.ap-design-point-dialog .el-dialog__body) { min-height: 0; overflow: auto; }
.design-preview-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 16px; padding: 9px 12px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-preview-meta h3 { margin: 0; font-size: 15px; }
.design-preview-meta span { font-size: 12px; color: var(--nc-text-secondary); }
.version-comparison-select { display: flex; gap: 8px; align-items: center; }
.version-comparison ul { max-height: 44vh; overflow: auto; padding-inline-start: 20px; }
.design-toolbar label, .design-projects label, .design-auxiliary-select { display: flex; align-items: center; gap: 7px; color: var(--nc-text-secondary); font-size: 12px; }
.design-body { display: flex; flex-direction: column; gap: 12px; min-height: 0; overflow: auto; padding: 0 2px 6px; }
.design-body > * { flex: 0 0 auto; }
.engineering-workbench { display: grid; grid-template-columns: 166px minmax(0, 1fr); gap: 12px; min-height: 0; flex: 1; }
.engineering-navigation { min-height: 0; overflow: auto; border: 1px solid var(--nc-border); border-radius: 6px; background: var(--nc-bg-panel); }
.engineering-navigation { display: grid; align-content: start; padding: 5px; gap: 2px; }
.workflow-stage { display: grid; align-items: center; grid-template-columns: 20px 1fr; gap: 6px; width: 100%; }
.workflow-stage strong, .workflow-stage small { display: block; }
.workflow-stage small { margin-top: 2px; color: var(--nc-text-secondary); font-size: 11px; }
.workflow-stage[aria-expanded='true'] { background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
.workflow-step { width: 18px; height: 18px; display: grid; place-items: center; border: 1px solid var(--nc-divider); border-radius: 50%; font-size: 11px; }
.workflow-pages { display: grid; padding: 3px 0 5px 16px; }
.workflow-pages button { font-size: 12px; }
.workflow-toolbar, .projection-warning { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.projection-warning { justify-content: space-between; padding: 6px 9px; border: 1px solid var(--el-color-warning-light-5); border-radius: 5px; }
.projection-warning small, .review-count { color: var(--el-color-warning); }
.design-cad-origin h3 { margin: 0 0 6px; font-size: 13px; }
.design-form .design-span { grid-column: 1 / -1; }
.design-curve-paste { display: grid; gap: 7px; }
.design-form textarea, .design-curve-paste textarea { width: 100%; min-width: 0; box-sizing: border-box; padding: 6px 8px; color: var(--nc-text-primary); background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 4px; resize: vertical; }
.engineering-navigation button, .engineering-statistic, .design-versions button {
  border: 0; padding: 8px; text-align: left; color: var(--nc-text-primary); background: transparent; cursor: pointer; border-radius: 4px;
}
.engineering-navigation button:hover, .engineering-navigation button[aria-current], .engineering-statistic:hover, .design-versions button[aria-current] {
  color: var(--el-color-primary); background: var(--el-color-primary-light-9);
}
.engineering-inspector { padding: 8px 12px; }
.design-versions h3 { margin: 0 0 6px; font-size: 13px; }
.engineering-inspector dl { display: grid; gap: 5px; margin: 10px 0; }
.engineering-inspector dt { color: var(--nc-text-secondary); font-size: 12px; }
.engineering-inspector dd { margin: 0 0 5px; overflow-wrap: anywhere; }
.engineering-statistic { display: flex; justify-content: space-between; width: 100%; gap: 10px; }
.engineering-issue { display: inline; border: 0; padding: 2px; color: inherit; background: transparent; text-align: left; text-decoration: underline; cursor: pointer; }
.design-versions { padding: 8px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-planning-summary { display: grid; gap: 7px; padding: 8px 10px; border: 1px solid var(--nc-border); border-radius: 6px; overflow: auto; }
.design-planning-summary h3 { margin: 0; font-size: 13px; }
.design-planning-table { width: 100%; border-collapse: collapse; font-size: 12px; white-space: nowrap; }
.design-planning-table th, .design-planning-table td { padding: 5px 7px; border-bottom: 1px solid var(--nc-divider); text-align: right; }
.design-planning-table th:first-child, .design-planning-table td:first-child { text-align: left; }
@media (max-width: 1050px) {
  .engineering-workbench { grid-template-columns: 115px minmax(0, 1fr); position: relative; }
}
.design-notice, .design-dirty { margin: 0; color: var(--nc-text-secondary); font-size: 12px; }
.design-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 10px 14px; padding: 12px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-form label, .design-dialog label { display: grid; gap: 5px; font-size: 12px; }
select, input:not([type='file']) { box-sizing: border-box; min-height: 30px; padding: 4px 8px; border: 1px solid var(--nc-border); border-radius: 4px; background: var(--nc-bg-panel); color: var(--nc-text-primary); }
input[readonly] { background: var(--nc-bg-page); }
.design-metrics { display: flex; flex-wrap: wrap; gap: 10px 24px; padding: 9px 12px; border: 1px solid var(--nc-border); border-radius: 6px; color: var(--nc-text-secondary); font-size: 12px; }
.design-metrics strong { margin-inline-start: 5px; color: var(--nc-text-primary); font-size: 15px; }
.design-summary { display: flex; flex-wrap: wrap; gap: 10px; }
.design-summary > section { flex: 1 1 160px; max-height: 350px; overflow: auto; padding: 8px 12px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-summary h3 { margin: 0; font-size: 13px; }
.design-summary dl { display: grid; grid-template-columns: 1fr auto; gap: 6px 12px; overflow-wrap: anywhere; }
.design-summary dd { margin: 0; }
.design-issues { max-height: 190px; overflow: auto; color: var(--el-color-warning); }
.design-dialog { display: grid; gap: 12px; }
.design-dialog footer { display: flex; justify-content: flex-end; gap: 8px; }
</style>
