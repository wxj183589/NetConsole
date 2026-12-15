<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  ArrowDown, ArrowUp, Close, Connection, Edit, Link, Monitor,
  OfficeBuilding, Refresh, Search, Switch,
} from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { InfrastructureNode, StationApResource, StationWorkspace, ApAreaType, ApDirection } from '../../../api/railInfrastructure'
import { changeApAssignments, getStationWorkspace } from '../../../api/railInfrastructure'
import { changeDesignAssociationBatch, getDesignAssociation, publishedDesignPoints, type DesignAssociationHistory, type PublishedDesignPoint } from '../../../api/railApDesignAssociation'
import { isFeatureEnabled } from '../../../features'
import { t } from '../../../i18n/runtime'
import { formatRailActualChainage, formatRailDesignChainage } from '../../../utils/railChainage'
import { displayPreviousApDistance } from '../railApDesignFields'
import { relationshipHistory } from '../../../api/railRelationships'
import type { RailRelationshipHistoryRecord } from '../../../types/railTransitBaseData'
import { compareInterfaces } from './interfaceSort'
import NcFloatingWindow from '../../workspace/NcFloatingWindow.vue'
import RailEngineeringIcon from './RailEngineeringIcon.vue'
import RailApDesignAssociation from './RailApDesignAssociation.vue'
import StationDualTrackApLayout from './StationDualTrackApLayout.vue'
import OrganizationEngineeringMap from './OrganizationEngineeringMap.vue'
import { apLinkOnline as online, buildStationDualTrackLayout, resolveStationTrackSides } from './stationDualTrackApPresentation'
import { readOddEvenDirectionRule, recommendActualApAssociations } from './railApActualAssociationRecommendations'

const props = defineProps<{
  siteId: string
  node: InfrastructureNode
  topologyNodes?: InfrastructureNode[]
  focusApId?: string
}>()
const emit = defineEmits<{ workspace: [value: StationWorkspace]; refresh: []; station: [uid: string] }>()

type ViewKey = 'overview' | 'device' | 'section'
const view = ref<ViewKey>('section')
const workspace = ref<StationWorkspace>()
const loading = ref(false)
const loadError = ref('')
let workspaceRequest: AbortController | undefined
const query = ref('')
const switchFilter = ref('')
const onlineFilter = ref('')
const assignmentFilter = ref('')
const associationFilter = ref('')
const formalSectionFilter = ref('')
const expandedSwitches = ref<string[]>([])
const selectedIds = ref<string[]>([])
const activeAp = ref<StationApResource>()
const detailOpen = ref(false)
const workbenchElement = ref<HTMLElement>()
let detailTrigger: HTMLElement | undefined
const detailTab = ref<'base' | 'assignment' | 'history' | 'design'>('base')
const designs = ref<PublishedDesignPoint[]>([])
const designDetails = ref<PublishedDesignPoint>()
const actualChainage = computed(() => formatRailActualChainage(activeAp.value?.mileage))
const designDialog = ref(false)
const designApUuid = ref('')
const designRefresh = ref(0)
const designLoadFailed = ref(false)
const designEnabled = computed(() => isFeatureEnabled('module.rail_ap_design'))
const designWritable = computed(() => isFeatureEnabled('capability.rail_ap_design.write'))
const oddEvenRule = computed(() => readOddEvenDirectionRule(workspace.value?.direction_rule))
const history = ref<RailRelationshipHistoryRecord[]>([])
const historyLoading = ref(false)
const editorOpen = ref(false)
const editorBusy = ref(false)
const editorWorkspace = ref<StationWorkspace>()
const editorIntent = ref<'keep' | 'set' | 'clear'>('keep')
const editor = ref<{ station_uid: string; direction: ApDirection; section_uid: string; area_type: ApAreaType }>({
  station_uid: '', direction: 'unspecified', section_uid: '', area_type: 'unspecified',
})

const stageLabels: Record<string, string> = { phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }
const platformLabels: Record<string, string> = { island: '岛式', side: '侧式', mixed: '混合式', unknown: '未配置' }
const directionLabels: Record<string, string> = { up: '上行', down: '下行', not_applicable: '不适用', unspecified: '未指定' }
const areaLabels: Record<string, string> = {
  section: '区间', stabling: '存车线', access_line: '出入线', turnback_track: '折返线',
  crossover: '渡线', tail_track: '站后折返线', loop: '环线', siding: '侧线', other: '其他工程区域',
  unspecified: '区间未配置',
}

function hasAreaAssignment(ap: StationApResource): boolean {
  const assignment = projectedAssignment(ap)
  return Boolean(assignment?.section_uid && assignment.area_type !== 'unspecified')
}
function physicalStationLabel(ap: StationApResource): string {
  if (ap.station_affiliation_status === 'conflict') return '待确认冲突'
  return ap.physical_station_name || '物理站点未确认'
}
function searchAps(aps: StationApResource[]): StationApResource[] {
  const needle = query.value.trim().toLocaleLowerCase()
  return aps.filter(ap => !needle || [ap.ap_name, ap.ap_mac, ap.serial_number, ap.interface_name]
    .some(value => value?.toLocaleLowerCase().includes(needle)))
}
const linkedDesigns = computed(() => new Map(designs.value.flatMap(item =>
  item.association ? [[item.association.ap_uuid, item] as const] : [])))
const designAreaTypes: Record<string, ApAreaType> = {
  stabling: 'stabling', turnback: 'turnback_track', depot_entry: 'access_line', depot_exit: 'access_line',
  depot_access: 'access_line', yard_entry: 'access_line', yard_exit: 'access_line', yard_access: 'access_line',
}
function projectedAssignment(ap: StationApResource): StationApResource['assignment'] {
  const design = linkedDesigns.value.get(ap.ap_uuid)
  if (ap.assignment?.section_uid || !design || design.association?.review_required) return ap.assignment
  const direction = design.point.direction
  const area = design.point.auxiliary_id ? designAreaTypes[design.point.auxiliary_type || ''] : 'section'
  return {
    ap_identity_entity_id: ap.ap_identity_entity_id, station_uid: design.owner_station_uid,
    station_name: design.owner_station_name, area_type: area || 'unspecified',
    direction: direction === 'up' || direction === 'down' || direction === 'not_applicable' ? direction : 'unspecified',
    section_uid: design.formal_section_uid || '', section_name: design.formal_section_name || '',
    updated_at: '',
  }
}
const effectiveActiveAssignment = computed(() => activeAp.value && projectedAssignment(activeAp.value))
const activeDesign = computed(() => activeAp.value && linkedDesigns.value.get(activeAp.value.ap_uuid))
function associationState(ap: StationApResource): 'linked' | 'unlinked' | 'review' {
  const design = linkedDesigns.value.get(ap.ap_uuid)
  if (!design) return 'unlinked'
  return design.association?.review_required ? 'review' : 'linked'
}
function affiliationReason(ap: StationApResource): string {
  const labels: Record<string, string> = {
    AP_PHYSICAL_STATION_AMBIGUOUS: '精确 LLDP 指向多个物理站点',
    STABLE_STATION_ID_MISSING: '接入交换机缺少稳定站点标识',
    AP_ENGINEERING_STATION_CONFLICT: '物理站点与已配置的工程站点冲突',
    LLDP_SNAPSHOT_STALE: '组织交换机 + 历史精确 LLDP（快照过期）',
  }
  if (ap.station_affiliation_reason) return labels[ap.station_affiliation_reason] || ap.station_affiliation_reason
  return ['switch_lldp_exact', 'switch_lldp_exact_stale'].includes(ap.physical_station_source)
    ? '组织交换机 + 精确 LLDP'
    : '待确认'
}
function designStatus(ap: StationApResource): string {
  const design = linkedDesigns.value.get(ap.ap_uuid)
  if (!design) return '待关联'
  if (associationState(ap) === 'review') return '待复核'
  return design.formal_section_uid ? '已关联' : '已关联 · 正式区间待配置'
}
const formalIntervals = computed(() => {
  const byUid = new Map<string, string>()
  for (const section of workspace.value?.sections || []) {
    if (!section.interval_uid || !section.enabled || section.source_kind === 'legacy_ap_derived') continue
    if (!byUid.has(section.interval_uid)) {
      byUid.set(section.interval_uid, section.name || section.interval_uid)
    }
  }
  return byUid
})
function formalIntervalUid(ap: StationApResource): string {
  const sectionUid = projectedAssignment(ap)?.section_uid
  if (!sectionUid) return ''
  const section = workspace.value?.sections.find(item => item.id === sectionUid)
  return section?.interval_uid || (ap.assignment?.section_uid ? '' : linkedDesigns.value.get(ap.ap_uuid)?.formal_interval_uid) || ''
}
function needsIntervalReview(ap: StationApResource): boolean {
  const design = linkedDesigns.value.get(ap.ap_uuid)
  return Boolean(design?.association?.review_required
    || ['AMBIGUOUS', 'MISSING_SOURCE', 'REVIEW_REQUIRED'].includes(design?.formal_interval_status || '')
    || ap.station_affiliation_status === 'conflict')
}
function formalSectionStatus(ap: StationApResource): string {
  const section = projectedAssignment(ap)
  if (section?.section_uid) return section.section_name || section.section_uid
  const design = linkedDesigns.value.get(ap.ap_uuid)
  if (design?.formal_interval_status === 'AMBIGUOUS') return '区间歧义'
  if (design?.formal_interval_status === 'MISSING_SOURCE') return '工程资料缺失'
  if (design?.formal_interval_status === 'REVIEW_REQUIRED') return '区间待核验'
  if (design?.association?.review_required) return '区间待核验'
  return design ? '正式区间待配置' : '未关联正式区间'
}
function matchesFormalSection(ap: StationApResource): boolean {
  const filter = formalSectionFilter.value
  if (!filter) return true
  const intervalUid = formalIntervalUid(ap)
  if (filter === 'status:review') return !intervalUid && needsIntervalReview(ap)
  if (filter === 'status:unlinked') return !intervalUid && !needsIntervalReview(ap)
  return intervalUid === filter
}
const visibleAps = computed(() => searchAps(workspace.value?.aps || [])
    .filter(ap => !switchFilter.value || ap.switch_device_uuid === switchFilter.value)
    .filter(ap => !onlineFilter.value || online(ap) === (onlineFilter.value === 'online'))
    .filter(ap => !assignmentFilter.value || Boolean(projectedAssignment(ap)?.section_uid) === (assignmentFilter.value === 'assigned'))
    .filter(matchesFormalSection)
    .filter(ap => !associationFilter.value || associationState(ap) === associationFilter.value)
    .sort((left, right) => left.switch_name.localeCompare(right.switch_name) || compareInterfaces(left.interface_name, right.interface_name))
)
const engineeringAps = computed(() => [...new Map(
  [...(workspace.value?.aps || []), ...(workspace.value?.interval_aps || [])]
    .map(ap => [ap.ap_uuid || ap.row_id, ap]),
).values()])
const designAp = computed(() => engineeringAps.value.find(ap => ap.ap_uuid && ap.ap_uuid === designApUuid.value))
function physicalIntervalUid(ap: StationApResource): string | undefined {
  return topology.value.flatMap(node => node.sections).find(section => section.id === ap.assignment?.section_uid)?.interval_uid
}

function showDesign(point: PublishedDesignPoint) {
  designDetails.value = point
  designApUuid.value = point.association?.ap_uuid || ''
  designDialog.value = true
}
const switchGroups = computed(() => (workspace.value?.switches || []).map(item => ({
  ...item,
  aps: visibleAps.value.filter(ap => ap.switch_device_uuid === item.device_uuid),
})).filter(item => !switchFilter.value || item.device_uuid === switchFilter.value))
const areaGroups = computed(() => workspace.value?.area_groups || [])
const stationAps = computed(() => searchAps(workspace.value?.aps || []))
const stationStats = computed(() => {
  const aps = stationAps.value
  return [
    { label: '交换机', count: workspace.value?.switches.length || 0 },
    { label: '实际 FIT-AP', count: aps.length },
    { label: '物理归属已确认', count: aps.filter(ap => ap.station_affiliation_status === 'confirmed').length },
    { label: '工程归属已配置', count: aps.filter(hasAreaAssignment).length },
    { label: '已关联设计点位', count: aps.filter(ap => linkedDesigns.value.has(ap.ap_uuid)).length },
    { label: '待确认', count: aps.filter(ap => !hasAreaAssignment(ap) || ap.station_affiliation_status === 'unresolved').length },
    { label: '工程资料缺失', count: aps.filter(ap => !ap.mileage?.valid).length },
    { label: '关联冲突', count: aps.filter(ap => ap.station_affiliation_status === 'conflict'
      || linkedDesigns.value.get(ap.ap_uuid)?.association?.review_required).length },
  ]
})
const pendingAps = computed(() => stationAps.value.filter(ap => !hasAreaAssignment(ap)
  || !linkedDesigns.value.has(ap.ap_uuid) || ap.station_affiliation_status !== 'confirmed'))
const topology = computed(() => [
  ...(props.topologyNodes || []).filter(item => item.uid !== props.node.uid),
  { ...props.node, sections: workspace.value?.sections.length ? workspace.value.sections : props.node.sections },
])
const trackSides = computed(() => resolveStationTrackSides(topology.value, props.node))
const trackLayout = computed(() => buildStationDualTrackLayout(
  topology.value, props.node, trackSides.value,
  workspace.value?.aps || [],
  workspace.value?.interval_aps || [],
  designs.value,
))
const selectedAps = computed(() => (workspace.value?.aps || []).filter(ap => selectedIds.value.includes(ap.ap_identity_entity_id)))
const designBatch = ref<'link' | 'unlink' | 'sync'>()
const batchHistory = ref<Record<string, DesignAssociationHistory>>({})
const batchEvidence = ref('')
let previewRequest: AbortController | undefined
watch(() => [props.siteId, props.node.uid, designBatch.value], () => {
  if (!designBatch.value) previewRequest?.abort()
})
onBeforeUnmount(() => previewRequest?.abort())
const designBatchPicks = ref<Record<string, string>>({})
const designBatchBusy = ref(false)
const designBatchError = ref('')
const batchPoints = computed(() => designs.value.filter(item => !item.association && item.owner_station_uid === props.node.uid
  && item.point.active && item.point.code && (item.point.quantity ?? 1) === 1))
const batchRecommendations = computed(() => new Map(selectedAps.value.map(ap => [ap.ap_uuid,
  recommendActualApAssociations(ap, designs.value, props.node.uid, oddEvenRule.value)])))
const recommendationLevelLabels = { high: '高', medium: '中', low: '低', conflict: '冲突' }
function chooseBatchRecommendation(ap: StationApResource): void {
  const recommendation = batchRecommendations.value.get(ap.ap_uuid)?.find(item => item.level !== 'conflict'
    && batchPoints.value.some(candidate => candidate.point.id === item.point.point.id))
  if (recommendation) designBatchPicks.value[ap.ap_uuid] = recommendation.point.point.id
}
function batchTopRecommendation(ap: StationApResource) {
  return batchRecommendations.value.get(ap.ap_uuid)?.[0]
}
async function openDesignBatch(action: 'link' | 'unlink' | 'sync') {
  previewRequest?.abort()
  batchHistory.value = {}
  batchEvidence.value = ''
  designBatchPicks.value = {}
  designBatchError.value = ''
  designBatch.value = action
  if (action !== 'sync') return
  const controller = new AbortController()
  previewRequest = controller
  try {
    const histories = await Promise.all(selectedAps.value.map(async ap => [
      ap.ap_uuid, await getDesignAssociation(props.siteId, ap.ap_uuid, controller.signal),
    ] as const))
    if (!controller.signal.aborted) batchHistory.value = Object.fromEntries(histories)
  } catch (issue) {
    if (!controller.signal.aborted) designBatchError.value = issue instanceof Error ? issue.message : '无法读取关联历史'
  }
}
function confirmedSnapshot(uuid: string) {
  const history = batchHistory.value[uuid]
  return history?.history.find(event => event.after?.id === history.current?.id)?.design_snapshot
}
async function submitDesignBatch() {
  const action = designBatch.value
  if (!action || designBatchBusy.value || !designWritable.value) return
  const rows = selectedAps.value.map(ap => ({ apUuid: ap.ap_uuid, name: ap.ap_name,
    current: linkedDesigns.value.get(ap.ap_uuid)?.association,
    point: action === 'sync' ? linkedDesigns.value.get(ap.ap_uuid) : batchPoints.value.find(item => item.point.id === designBatchPicks.value[ap.ap_uuid]),
    sync: action === 'sync',
    migration: undefined as { fromUid: string; toUid: string; evidence: string } | undefined }))
  if (action === 'sync') {
    for (const row of rows) {
      const prior = confirmedSnapshot(row.apUuid)
      const uid = row.point?.formal_interval_uid
      if (!prior || !row.point || !row.current || batchHistory.value[row.apUuid]?.current?.id !== row.current.id || !uid || row.point.owner_station_uid !== props.node.uid) {
        designBatchError.value = row.name + ' 的关联、车站或正式区间无法确认，请刷新预览'
        return
      }
      if (prior.formal_interval_uid && prior.formal_interval_uid !== uid) {
        if (!batchEvidence.value.trim()) { designBatchError.value = row.name + ' 的区间身份变化需要迁移依据'; return }
        row.migration = { fromUid: prior.formal_interval_uid, toUid: uid, evidence: batchEvidence.value.trim() }
      }
    }
  }
  const pointIds = rows.map(row => row.point?.point.id)
  if (!rows.length || rows.some(row => !row.apUuid || (action === 'link' ? !row.point || row.current : !row.current))
      || (action === 'link' && new Set(pointIds).size !== rows.length)) {
    ElMessage.warning('每台 AP 须对应一个不同的可用点位，解除时须有现有关系')
    return
  }
  const site = props.siteId
  const station = props.node.uid
  designBatchBusy.value = true
  designBatchError.value = ''
  try {
    const confirmation = await ElMessageBox.prompt(rows.map(row =>
      `${row.name} · ${row.point?.point.code || linkedDesigns.value.get(row.apUuid)?.point.code || ''}`).join('\n'),
    action === 'sync' ? '确认批量工程迁移' : action === 'link' ? '确认批量关联设计 AP' : '确认批量解除设计关联',
    { inputPlaceholder: '变更原因', inputValidator: value => Boolean(value?.trim() && value.trim().length <= 500) })
    if (site !== props.siteId || station !== props.node.uid) return
    await changeDesignAssociationBatch(site, station, rows, confirmation.value.trim())
    designRefresh.value++
    designBatch.value = undefined
    ElMessage.success('批量设计关联已更新')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') designBatchError.value = error instanceof Error ? error.message : '批量关联失败'
  } finally {
    designBatchBusy.value = false
  }
}
const editorAreaOptions = computed(() => {
  const options = new Map<ApAreaType, string>()
  for (const group of editorWorkspace.value?.area_groups || []) {
    if (group.section_uids.length) options.set(group.area_type, areaLabels[group.area_type] || group.label)
  }
  return [...options].map(([value, label]) => ({ value, label }))
})
const editorDirectionOptions = computed(() => (editorWorkspace.value?.area_groups || [])
  .filter(group => group.area_type === 'section' && group.section_uids.length))
const editorSections = computed(() => (editorWorkspace.value?.sections || []).filter(section => {
  const groups = (editorWorkspace.value?.area_groups || []).filter(group => (
    group.area_type === editor.value.area_type
    && (editor.value.area_type !== 'section' || group.direction === editor.value.direction)
  ))
  return groups.some(group => group.section_uids.includes(section.id))
}))

async function load(): Promise<void> {
  workspaceRequest?.abort()
  const controller = new AbortController()
  workspaceRequest = controller
  loading.value = true
  loadError.value = ''
  try {
    const response = await getStationWorkspace(props.siteId, props.node.uid, controller.signal, true)
    if (controller.signal.aborted) return
    if (!workspace.value) expandedSwitches.value = response.switches.map(item => item.device_uuid)
    workspace.value = response
    emit('workspace', response)
  } catch (error) {
    if (!controller.signal.aborted) loadError.value = error instanceof Error ? error.message : '正线车站工作区加载失败'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}
function closeApDetail(): void {
  detailOpen.value = false
  if (detailTrigger?.isConnected) detailTrigger.focus({ preventScroll: true })
}

function selectAp(ap: StationApResource, event?: MouseEvent): void {
  const trigger = event?.currentTarget || document.activeElement
  detailTrigger = trigger instanceof HTMLElement && workbenchElement.value?.contains(trigger) ? trigger : undefined
  activeAp.value = ap
  detailOpen.value = true
  detailTab.value = 'base'
  history.value = []
}
async function loadHistory(): Promise<void> {
  if (!activeAp.value?.ap_identity_entity_id || historyLoading.value) return
  historyLoading.value = true
  try {
    const response = await relationshipHistory(props.siteId, activeAp.value.ap_identity_entity_id)
    history.value = response.items.filter(item => item.relationship_type === 'ap_engineering_assignment')
  } finally {
    historyLoading.value = false
  }
}
async function openEditor(items: StationApResource[]): Promise<void> {
  if (!workspace.value?.writable) return
  const editable = items.filter(item => (
    item.ap_identity_entity_id
    && item.recognition_status === 'identified'
    && item.station_affiliation_status === 'confirmed'
    && item.physical_station_uid === props.node.uid
  ))
  if (!editable.length) return void ElMessage.warning('请选择物理站点和身份均已确认的 AP')
  selectedIds.value = editable.map(item => item.ap_identity_entity_id)
  const assignment = editable.length === 1 ? editable[0].assignment : undefined
  const candidate = editable[0].assignment_candidate
  const commonCandidate = candidate && editable.every(ap => ap.assignment_candidate?.section_uid === candidate.section_uid)
    ? candidate : undefined
  const initial = assignment || commonCandidate
  editorIntent.value = initial ? 'set' : 'keep'
  editor.value = {
    station_uid: editable[0].physical_station_uid,
    direction: initial?.direction || 'unspecified',
    section_uid: initial?.section_uid || '',
    area_type: initial?.area_type || 'unspecified',
  }
  editorWorkspace.value = workspace.value
  editorOpen.value = true
}
function setAreaType(value: ApAreaType): void {
  if (editor.value.area_type === value) return
  editor.value.area_type = value
  editor.value.section_uid = ''
  editor.value.direction = value === 'section' ? 'unspecified' : value === 'unspecified' ? 'unspecified' : 'not_applicable'
}
function setEditorIntent(value: 'keep' | 'set' | 'clear'): void {
  editorIntent.value = value
  if (value === 'clear') setAreaType('unspecified')
}
function assignmentLabel(assignment: StationApResource['assignment']): string {
  if (!assignment) return '未归属'
  const section = workspace.value?.sections.find(item => item.id === assignment.section_uid)
  return [areaLabels[assignment.area_type], directionLabels[assignment.direction],
    assignment.section_name || section?.name || '区间待复核'].join(' / ')
}
async function saveAssignment(): Promise<void> {
  if (!editorWorkspace.value || editorIntent.value === 'keep' || editorBusy.value) return
  if (editorIntent.value === 'set' && !editorSections.value.some(section => section.id === editor.value.section_uid)) {
    return void ElMessage.warning('请选择当前方向和区域下的正式工程区间')
  }
  editorBusy.value = true
  const site = props.siteId
  const station = props.node.uid
  const payload = {
    revision: editorWorkspace.value.revision,
    ap_identity_entity_ids: selectedIds.value,
    ...editor.value,
    explicit_confirmation: true,
  }
  try {
    const preview = await changeApAssignments(props.siteId, payload, 'preview')
    if (preview.failures.length) throw new Error(preview.failures.map(item => item.message).join('；'))
    if (!preview.changes.length) return void ElMessage.info('所选 AP 的工程归属没有变化')
    const names = new Map(workspace.value?.aps.map(ap => [ap.ap_identity_entity_id, ap.ap_name]))
    const changes = preview.changes.map(({ before, after }) =>
      `${names.get((after || before)?.ap_identity_entity_id || '') || 'FIT-AP'}：${assignmentLabel(before)} → ${assignmentLabel(after)}`)
    await ElMessageBox.confirm(
      changes.join('\n'),
      selectedIds.value.length > 1 ? '批量变更预览' : '归属变更预览',
      { confirmButtonText: '确认保存', cancelButtonText: '取消', type: 'warning', customClass: 'ap-assignment-preview' },
    )
    if (site !== props.siteId || station !== props.node.uid) return
    const applied = await changeApAssignments(site, payload, 'apply')
    if (site !== props.siteId || station !== props.node.uid) return
    if (applied.failures.length) throw new Error(applied.failures.map(item => item.message).join('；'))
    ElMessage.success('AP 工程归属已保存')
    editorOpen.value = false
    selectedIds.value = []
    await load()
    if (activeAp.value) activeAp.value = workspace.value?.aps.find(item => item.ap_identity_entity_id === activeAp.value?.ap_identity_entity_id)
    emit('refresh')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    editorBusy.value = false
  }
}
function toggleSwitch(uid: string): void {
  expandedSwitches.value = expandedSwitches.value.includes(uid)
    ? expandedSwitches.value.filter(value => value !== uid)
    : [...expandedSwitches.value, uid]
}
function toggleSelection(value: boolean, entityId: string): void {
  selectedIds.value = value ? [...new Set([...selectedIds.value, entityId])] : selectedIds.value.filter(id => id !== entityId)
}
function updateAreaType(value: string | number | boolean | undefined): void {
  setAreaType(String(value || 'unspecified') as ApAreaType)
}
function inspectPending(ap: StationApResource): void {
  view.value = 'device'
  void selectAp(ap)
  detailTab.value = hasAreaAssignment(ap) && designEnabled.value ? 'design' : 'assignment'
}

watch([() => props.siteId, () => props.node.uid], () => {
  view.value = 'section'
  workspace.value = undefined
  switchFilter.value = ''
  onlineFilter.value = ''
  assignmentFilter.value = ''
  associationFilter.value = ''
  formalSectionFilter.value = ''
  designs.value = []
  editorOpen.value = false
  designBatch.value = undefined
  selectedIds.value = []
  activeAp.value = undefined
  detailOpen.value = false
  designDialog.value = false
  designDetails.value = undefined
  void load()
}, { immediate: true })

watch([() => props.siteId, () => props.node.uid, designEnabled, designRefresh], async ([site, uid, enabled], _, onCleanup) => {
  designLoadFailed.value = false
  if (!enabled) { designs.value = []; designDialog.value = false; return }
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const points = await publishedDesignPoints(site, uid, controller.signal)
    if (!controller.signal.aborted) {
      designs.value = points
      if (designDetails.value) designDetails.value = points.find(item => item.point.id === designDetails.value?.point.id)
    }
  } catch {
    if (!controller.signal.aborted) designLoadFailed.value = true
  }
}, { immediate: true })

onBeforeUnmount(() => workspaceRequest?.abort())
watch(() => props.focusApId, id => {
  const ap = workspace.value?.aps.find(item => item.ap_identity_entity_id === id || item.row_id === id)
  if (ap) void selectAp(ap)
})
watch(detailTab, value => { if (value === 'history') void loadHistory() })
</script>

<template>
  <section ref="workbenchElement" v-loading="loading" class="station-workbench" aria-label="正线车站工作区">
    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" />
    <template v-if="workspace">
      <header class="station-header">
        <div class="station-identity">
          <span class="station-icon"><el-icon><OfficeBuilding /></el-icon></span>
          <div><h2>{{ workspace.station_name }}</h2><p>所属线路：{{ workspace.line_name || '未配置' }}　站点编号：{{ workspace.station_code || '未设置' }}</p></div>
          <el-tag>正线车站</el-tag>
          <el-tag type="info">{{ stageLabels[workspace.construction_stage] }}</el-tag>
          <el-tag :type="workspace.work_scope_status === 'included' ? 'success' : 'info'">{{ workspace.work_scope_status === 'included' ? '参与收集' : workspace.work_scope_status === 'excluded' ? '不参与收集' : '收集状态未指定' }}</el-tag>
        </div>
        <div class="station-header-actions">
          <aside class="switch-map">
            <h3><el-icon><Switch /></el-icon>交换机映射</h3>
            <button v-for="item in workspace.switches" :key="item.device_uuid" type="button" @click="view='device';switchFilter=item.device_uuid">
              <span><el-icon><Connection /></el-icon>{{ item.name }}</span><b>下挂 AP：{{ item.ap_count }} 台</b>
            </button>
            <p v-if="!workspace.switches.length">当前车站没有关联交换机</p>
          </aside>
          <el-button :icon="Refresh" @click="load">刷新</el-button>
        </div>
      </header>

      <nav class="view-tabs" aria-label="车站资源视图">
        <button :class="{active:view==='overview'}" type="button" @click="view='overview'">综合视图</button>
        <button :class="{active:view==='device'}" type="button" @click="view='device'">设备视图</button>
        <button :class="{active:view==='section'}" type="button" @click="view='section'">区间视图</button>
      </nav>

      <div v-if="view !== 'section'" class="resource-toolbar">
        <el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索 AP 名称 / MAC / 序列号 / 端口" />
        <template v-if="view === 'device'">
        <el-select v-model="switchFilter" clearable placeholder="全部交换机"><el-option v-for="item in workspace.switches" :key="item.device_uuid" :label="item.name" :value="item.device_uuid" /></el-select>
        <el-select v-model="onlineFilter" clearable placeholder="全部在线状态"><el-option value="online" label="在线" /><el-option value="other" label="离线或未知" /></el-select>
        <el-select v-model="assignmentFilter" clearable placeholder="全部工程归属"><el-option value="assigned" label="已归属" /><el-option value="unassigned" label="待归属" /></el-select>
        <el-select v-if="designEnabled" v-model="associationFilter" clearable placeholder="全部设计关联"><el-option value="linked" label="已关联" /><el-option value="unlinked" label="待关联" /><el-option value="review" label="待复核" /></el-select>
        <el-select v-model="formalSectionFilter" clearable filterable placeholder="全部正式区间">
          <el-option value="status:unlinked" label="未关联正式区间" />
          <el-option value="status:review" label="区间待核验" />
          <el-option v-for="[uid, name] in formalIntervals" :key="uid" :label="name" :value="uid" />
        </el-select>
        <el-button v-if="workspace.writable && selectedAps.length" type="primary" :icon="Edit" @click="openEditor(selectedAps)">批量编辑（{{ selectedAps.length }}）</el-button>
        <el-button v-if="designWritable && selectedAps.length" @click="openDesignBatch('link')">批量关联设计 AP</el-button>
        <el-button v-if="designWritable && selectedAps.length" @click="openDesignBatch('sync')">批量工程迁移</el-button>
        <el-button v-if="designWritable && selectedAps.length" @click="openDesignBatch('unlink')">批量解除设计关联</el-button>
        </template>
      </div>

      <section v-if="view==='overview'" class="overview-view">
        <div class="area-cards"><article v-for="group in areaGroups" :key="group.key"><el-icon><ArrowUp v-if="group.key==='up'" /><ArrowDown v-else-if="group.key==='down'" /><Link v-else /></el-icon><div><span>{{ group.label }}</span><strong>{{ group.ap_count }}</strong></div></article></div>
        <div class="overview-facts"><article v-for="stat in stationStats" :key="stat.label"><span>{{ stat.label }}</span><strong>{{ stat.count }}</strong></article></div>
        <section class="station-pending">
          <h3>待处理事项（{{ pendingAps.length }}）</h3>
          <button v-for="ap in pendingAps" :key="ap.row_id" type="button" @click="inspectPending(ap)">
            {{ ap.ap_name || ap.ap_mac }} · {{ ap.interface_name }} · {{ ap.station_affiliation_status === 'conflict' ? '物理归属冲突' : ap.assignment_candidate?.section_name || (hasAreaAssignment(ap) ? '待关联设计点位' : '待配置工程归属') }}
          </button>
        </section>
      </section>

      <section v-else-if="view==='device'" class="device-view">
        <div class="resource-table table-head"><span></span><span>端口</span><span>AP 名称 / MAC / 序列号</span><span>设计关联</span><span>方向</span><span>区间</span><span>区域类型</span><span>状态</span></div>
        <div v-for="group in switchGroups" :key="group.device_uuid" class="switch-group">
          <button class="switch-row" type="button" @click="toggleSwitch(group.device_uuid)"><el-icon><ArrowDown v-if="expandedSwitches.includes(group.device_uuid)" /><ArrowUp v-else /></el-icon><el-icon><Connection /></el-icon><strong>{{ group.name }}</strong><span>({{ group.aps.length }})</span></button>
          <button v-for="ap in expandedSwitches.includes(group.device_uuid) ? group.aps : []" :key="ap.row_id" class="resource-table ap-row" :class="{selected:activeAp?.row_id===ap.row_id}" type="button" @click="selectAp(ap, $event)">
            <el-checkbox :model-value="selectedIds.includes(ap.ap_identity_entity_id)" :disabled="!ap.ap_identity_entity_id || ap.station_affiliation_status !== 'confirmed'" @click.stop @change="toggleSelection(Boolean($event), ap.ap_identity_entity_id)" />
            <span><el-icon><Monitor /></el-icon>{{ ap.interface_name || '未知端口' }}</span><span class="asset-identity"><strong>{{ ap.ap_name || '身份未确认' }}</strong><small>{{ [ap.ap_mac, ap.serial_number].filter(Boolean).join(' · ') }}</small></span><span class="asset-identity"><strong v-if="linkedDesigns.has(ap.ap_uuid)">{{ linkedDesigns.get(ap.ap_uuid)?.point.code }}</strong><small :title="affiliationReason(ap)">{{ designStatus(ap) }}</small></span><span>{{ directionLabels[projectedAssignment(ap)?.direction || 'unspecified'] }}</span><span>{{ formalSectionStatus(ap) }}</span><span>{{ areaLabels[projectedAssignment(ap)?.area_type || 'unspecified'] }}</span><span :class="online(ap) ? 'online' : 'offline'"><i />{{ online(ap) ? '在线' : (ap.link_status || '未知') }}</span>
          </button>
          <p v-if="!group.aps.length" class="empty-row">当前筛选条件下没有 AP</p>
        </div>
        <el-empty v-if="!switchGroups.length" description="当前车站没有交换机资源" />
      </section>

      <section v-else class="section-view">
        <p v-if="designLoadFailed" role="status">{{ t('railApDesign.track.loadFailed', '已发布设计点位暂不可用') }}</p>
        <OrganizationEngineeringMap :site-id="siteId" :nodes="topology" :station-uid="node.uid"
          :aps="engineeringAps" :designs="designs" :association-revision="designRefresh" @actual="selectAp" @design="showDesign">
          <StationDualTrackApLayout :key="node.uid" :model="trackLayout" :selected-ap-id="activeAp?.row_id"
            @ap="selectAp" @station="emit('station', $event)" @design="showDesign" />
        </OrganizationEngineeringMap>
      </section>
      <el-dialog :model-value="Boolean(designBatch)" :title="designBatch === 'sync' ? '工程迁移影响预览' : designBatch === 'link' ? '批量关联设计 AP' : '批量解除设计关联'"
        width="min(680px, 94vw)" append-to-body @close="designBatch = undefined">
        <el-alert v-if="designBatchError" :title="designBatchError" type="error" :closable="false" />
        <el-form label-width="160px">
          <el-form-item v-for="ap in selectedAps" :key="ap.row_id" :label="ap.ap_name">
            <template v-if="designBatch === 'link'">
              <el-select v-model="designBatchPicks[ap.ap_uuid]" filterable placeholder="选择本站设计点位">
                <el-option v-for="item in batchPoints" :key="item.point.id" :value="item.point.id"
                  :label="[item.point.code, formatRailDesignChainage(item.point), item.formal_section_name].filter(Boolean).join(' · ')" />
              </el-select>
              <div v-if="batchTopRecommendation(ap)" class="batch-recommendation">
                <span>建议：{{ batchTopRecommendation(ap)?.point.point.code }} · {{ recommendationLevelLabels[batchTopRecommendation(ap)?.level || 'low'] }} · {{ batchTopRecommendation(ap)?.score }} 分</span>
                <small v-if="batchTopRecommendation(ap)?.evidence.length">{{ batchTopRecommendation(ap)?.evidence.join('；') }}</small>
                <small v-if="batchTopRecommendation(ap)?.conflicts.length" role="alert">{{ batchTopRecommendation(ap)?.conflicts.join('；') }}</small>
                <el-button text @click="chooseBatchRecommendation(ap)">填入建议</el-button>
              </div>
            </template>
            <div v-else-if="designBatch === 'sync'">
              <strong>{{ node.name }} · {{ ap.interface_name }} · {{ linkedDesigns.get(ap.ap_uuid)?.point.code || '待关联' }}</strong>
              <p>{{ confirmedSnapshot(ap.ap_uuid)?.formal_interval_name || '原区间待核实' }} → {{ linkedDesigns.get(ap.ap_uuid)?.formal_section_name || '目标区间缺失' }}</p>
              <p>{{ confirmedSnapshot(ap.ap_uuid)?.direction || '—' }} → {{ linkedDesigns.get(ap.ap_uuid)?.point.direction || '—' }} · 历史 {{ batchHistory[ap.ap_uuid]?.history.length ?? '…' }} 条</p>
            </div>
            <span v-else>{{ linkedDesigns.get(ap.ap_uuid)?.point.code || '待关联' }}</span>
          </el-form-item>
        </el-form>
        <template v-if="designBatch === 'sync'">
          <p>实际设备 {{ selectedAps.length }} 台 · 设计点位 {{ selectedAps.filter(ap => linkedDesigns.has(ap.ap_uuid)).length }} 个</p>
          <el-input v-model="batchEvidence" placeholder="区间身份变化时填写工程迁移依据" maxlength="500" />
        </template>
        <template #footer><el-button type="primary" :loading="designBatchBusy" @click="submitDesignBatch">预览并确认</el-button></template>
      </el-dialog>
      <el-dialog v-if="designDetails" v-model="designDialog" :title="designDetails.point.code" width="420px" append-to-body>
        <dl class="detail-list">
          <div><dt>{{ t('rail_ap_design.物理区间', '物理区间') }}</dt><dd>{{ designDetails.physical_interval_label || t('rail_ap_design.未关联', '未关联') }}</dd></div>
          <div><dt>{{ t('railApDesign.track.version', '设计版本') }}</dt><dd>V{{ designDetails.version_number }}</dd></div>
          <div><dt>{{ t('station_dual_track.owner', '归属车站') }}</dt><dd>{{ designDetails.owner_station_name || '—' }}</dd></div>
          <div><dt>{{ t('station_dual_track.mileage', '公里标') }}</dt><dd>{{ formatRailDesignChainage(designDetails.point) || designDetails.point.location || '—' }}</dd></div>
          <div><dt>{{ t('rail_ap_design.距上个 AP（m）', '距上个 AP（m）') }}</dt><dd>{{ displayPreviousApDistance(designDetails.point) || '—' }}</dd></div>
          <div><dt>{{ t('railApDesign.track.design', '设计点位') }}</dt><dd>{{ designDetails.association_device_missing ? '实际 AP 待匹配' : designDetails.association?.review_required ? t('railApDesign.association.review', '关联待复核') : designDetails.association ? t('railApDesign.track.linked', '已关联') : t('railApDesign.association.none', '未关联设计点位') }}</dd></div>
        </dl>
        <el-select v-if="designWritable" v-model="designApUuid" filterable clearable :placeholder="t('railApDesign.track.chooseActual', '选择实际 FIT-AP')">
          <el-option v-for="ap in engineeringAps.filter(item => item.ap_uuid && item.station_affiliation_status === 'confirmed')"
            :key="ap.ap_uuid" :value="ap.ap_uuid" :label="`${ap.ap_name} · ${ap.switch_name} / ${ap.interface_name}`" />
        </el-select>
        <RailApDesignAssociation v-if="designAp" :site-id="siteId" :station-uid="node.uid" :ap="designAp" :station-aps="workspace.aps"
          :writable="designWritable" :target="designDetails" :physical-interval-uid="physicalIntervalUid(designAp)" :odd-even-rule="oddEvenRule" @changed="designRefresh++" />
      </el-dialog>

      <footer v-if="activeAp" class="path-bar">
        <span class="path-ap"><RailEngineeringIcon /><strong>{{ activeAp.ap_name || '身份未确认' }}</strong><el-tag :type="online(activeAp)?'success':'info'">{{ online(activeAp)?'在线':'未知' }}</el-tag></span>
        <span><b>物理接入路径：</b>{{ workspace.station_name }} / {{ activeAp.switch_name }} / {{ activeAp.interface_name || '未知端口' }} / {{ activeAp.ap_name }}</span>
        <span><b>工程区域：</b>{{ effectiveActiveAssignment ? `${directionLabels[effectiveActiveAssignment.direction]} / ${effectiveActiveAssignment.section_name || '正式区间待配置'} / ${areaLabels[effectiveActiveAssignment.area_type]}` : '物理站点已确定，方向与区间尚未配置' }}</span>
      </footer>

      <NcFloatingWindow v-model="detailOpen" title="AP 详情" window-id="station-ap-detail"
        :route-key="siteId + ':' + node.uid" initial-position="right" :min-width="360" :min-height="340"
        :preferred-width="480" :preferred-height="580" @close="closeApDetail">
        <div class="ap-detail">
        <nav class="detail-tabs"><button :class="{active:detailTab==='base'}" @click="detailTab='base'">基本信息</button><button :class="{active:detailTab==='assignment'}" @click="detailTab='assignment'">工程归属</button><button :class="{active:detailTab==='history'}" @click="detailTab='history'">变更历史</button>
          <button v-if="designEnabled" :class="{active:detailTab==='design'}" @click="detailTab='design'">{{ t('railApDesign.association.title', '设计关联') }}</button>
        </nav>
        <div class="ap-detail-body">
          <dl v-if="detailTab === 'base' && actualChainage" class="detail-list">
            <div><dt>{{ t('station_dual_track.mileage', '公里标') }}</dt><dd>{{ actualChainage }}</dd></div>
          </dl>
          <dl v-if="activeDesign && (detailTab === 'base' || detailTab === 'assignment')" class="detail-list">
            <div v-if="activeAp"><dt>设计关联</dt><dd>{{ designStatus(activeAp) }}</dd></div>
            <div><dt>设计版本</dt><dd>第 {{ activeDesign.version_number }} 版</dd></div>
            <div v-if="activeDesign.point.interval_source"><dt>区间来源</dt><dd>{{ activeDesign.point.interval_source === 'manual' ? '人工配置' : activeDesign.point.interval_source }}</dd></div>
            <div><dt>设计 AP</dt><dd>{{ activeDesign.point.code }} · {{ formatRailDesignChainage(activeDesign.point) }}</dd></div>
            <div v-if="!activeDesign.formal_section_uid"><dt>正式区间</dt><dd>发布设计点位尚无唯一对应的正式方向区段。{{ activeDesign.physical_interval_label }}</dd></div>
          </dl>
          <dl v-if="activeAp && detailTab==='base'" class="detail-list"><div><dt>AP 名称</dt><dd>{{ activeAp.ap_name || '身份未确认' }}</dd></div><div><dt>MAC 地址</dt><dd>{{ activeAp.ap_mac || '—' }}</dd></div><div><dt>序列号</dt><dd>{{ activeAp.serial_number || '—' }}</dd></div><div><dt>设备型号</dt><dd>{{ activeAp.model || '—' }}</dd></div><div><dt>在线状态</dt><dd :class="online(activeAp)?'online':'offline'">{{ online(activeAp)?'在线':activeAp.link_status||'未知' }}</dd></div><div><dt>接入交换机</dt><dd>{{ activeAp.switch_name }}</dd></div><div><dt>物理端口</dt><dd>{{ activeAp.interface_name || '未知端口' }}</dd></div></dl>
          <dl v-else-if="activeAp && detailTab==='assignment'" class="detail-list"><div><dt>物理站点</dt><dd :class="{ conflict: activeAp.station_affiliation_status === 'conflict' }">{{ physicalStationLabel(activeAp) }}</dd></div><div><dt>归属依据</dt><dd>{{ affiliationReason(activeAp) }}</dd></div><div><dt>方向</dt><dd>{{ directionLabels[effectiveActiveAssignment?.direction || 'unspecified'] }}</dd></div><div><dt>区间</dt><dd>{{ formalSectionStatus(activeAp) }}</dd></div><div><dt>区域类型</dt><dd>{{ areaLabels[effectiveActiveAssignment?.area_type || 'unspecified'] }}</dd></div><div><dt>更新时间</dt><dd>{{ effectiveActiveAssignment?.updated_at || '—' }}</dd></div></dl>
          <RailApDesignAssociation v-else-if="activeAp && detailTab==='design'" :site-id="siteId" :station-uid="node.uid"
            :ap="activeAp" :station-aps="workspace.aps" :physical-interval-uid="physicalIntervalUid(activeAp)"
            :writable="designWritable && activeAp.station_affiliation_status === 'confirmed'" :odd-even-rule="oddEvenRule" @changed="designRefresh++" />
          <div v-else class="history-panel"><el-skeleton v-if="historyLoading" :rows="5" animated /><ul v-else-if="history.length"><li v-for="item in history" :key="item.event_id"><strong>{{ item.action }}</strong><p>{{ item.reason }}</p><time>{{ item.changed_at }}</time></li></ul><el-empty v-else description="暂无归属变更记录" /></div>
        </div>
        <footer class="ap-detail-actions"><el-button v-if="activeAp && workspace.writable && activeAp.station_affiliation_status === 'confirmed'" type="primary" :icon="Edit" @click="openEditor([activeAp])">编辑工程区域</el-button><el-button :icon="Close" @click="closeApDetail">关闭</el-button></footer>
        </div>
      </NcFloatingWindow>

      <el-dialog v-model="editorOpen" :title="selectedIds.length > 1 ? '批量编辑 AP 工程归属' : '编辑 AP 工程归属'" width="620px" :close-on-click-modal="false">
        <el-alert title="物理站点由组织交换机和精确 LLDP 自动确定；这里只维护方向、区间和工程区域。" type="info" :closable="false" />
        <el-form class="assignment-form" label-width="90px">
          <el-form-item label="物理站点"><el-input :model-value="workspace.station_name" disabled /></el-form-item>
          <el-form-item label="操作"><el-radio-group :model-value="editorIntent" @update:model-value="setEditorIntent($event as typeof editorIntent)">
            <el-radio-button value="keep">保留现状</el-radio-button><el-radio-button value="set">设置工程归属</el-radio-button><el-radio-button value="clear">解除工程归属</el-radio-button>
          </el-radio-group></el-form-item>
          <template v-if="editorIntent === 'set'">
            <el-alert v-if="!editorAreaOptions.length" title="本站没有可用于归属的正式工程区间。请先在基础资料配置区间及方向。" type="warning" :closable="false" />
            <el-form-item label="区域类型"><el-select :model-value="editor.area_type === 'unspecified' ? '' : editor.area_type" placeholder="请选择工程区域" @update:model-value="updateAreaType"><el-option v-for="item in editorAreaOptions" :key="item.value" :value="item.value" :label="item.label" /></el-select></el-form-item>
            <el-form-item v-if="editor.area_type === 'section'" label="方向"><el-select v-model="editor.direction" @change="editor.section_uid=''" placeholder="请选择方向"><el-option v-for="group in editorDirectionOptions" :key="group.key" :label="directionLabels[group.direction]" :value="group.direction" /></el-select></el-form-item>
            <el-form-item v-else-if="editor.area_type !== 'unspecified'" label="方向"><span>不适用</span></el-form-item>
            <el-form-item label="区间"><el-select v-model="editor.section_uid" filterable clearable :disabled="!editorSections.length" :placeholder="editorSections.length ? '选择正式工程区间' : '正式工程区间未配置'"><el-option v-for="section in editorSections" :key="section.id" :label="section.name" :value="section.id" /></el-select></el-form-item>
          </template>
        </el-form>
        <template #footer><el-button @click="editorOpen=false">取消</el-button><el-button type="primary" :disabled="editorIntent === 'keep' || (editorIntent === 'set' && !editor.section_uid)" :loading="editorBusy" @click="saveAssignment">预览并保存</el-button></template>
      </el-dialog>
    </template>
  </section>
</template>

<style scoped>
.station-workbench .resource-toolbar { display: flex; flex-wrap: wrap; }
.resource-toolbar > :deep(.el-input) { flex: 1 1 240px; }
.resource-toolbar > :deep(.el-select) { width: 140px; }
.station-pending { padding: 0 12px 12px; display: grid; gap: 6px; }
.station-pending button { color: inherit; background: var(--nc-bg-page); border: 1px solid var(--nc-border); text-align: left; padding: 8px; cursor: pointer; }
.asset-identity { display: grid; }
.asset-identity small { color: var(--nc-text-secondary); }
.station-workbench .section-view { display: flex; flex-direction: column; overflow: hidden; }
:global(.ap-assignment-preview .el-message-box__message) { white-space: pre-line; max-height: 45vh; overflow: auto; }
.station-workbench{position:relative;display:flex;flex:1;flex-direction:column;min-width:0;min-height:0;gap:10px;overflow:hidden;color:var(--nc-text-primary)}
.station-header,.resource-toolbar,.path-bar{flex:none}.station-header{display:flex;align-items:center;justify-content:space-between;gap:12px}.station-identity{display:flex;align-items:center;min-width:0;gap:10px}.station-identity h2,.station-identity p{margin:0}.station-identity h2{font-size:25px}.station-identity p{margin-top:4px;color:var(--nc-text-secondary);font-size:12px}.station-icon{display:grid;width:54px;height:54px;place-items:center;color:var(--el-color-primary-light-9);background:var(--el-color-primary);border-radius:9px;font-size:30px}.station-header-actions{display:flex;align-items:flex-start;gap:12px}.switch-map{width:280px;max-height:108px;overflow:auto;box-sizing:border-box;padding:8px 12px;border:1px solid var(--nc-border);border-radius:8px;background:color-mix(in srgb,var(--nc-bg-panel) 92%,var(--el-color-primary) 8%)}.switch-map h3{display:flex;align-items:center;gap:7px;margin:0 0 9px;font-size:14px}.switch-map button{display:flex;width:100%;align-items:center;justify-content:space-between;padding:9px 8px;color:inherit;background:transparent;border:0;border-top:1px solid var(--nc-divider);cursor:pointer}.switch-map button span{display:flex;align-items:center;gap:8px}.switch-map button b{font-weight:500}.switch-map p{color:var(--nc-text-secondary);font-size:12px}.view-tabs{display:flex;flex:none;border-bottom:1px solid var(--nc-border)}.view-tabs button,.detail-tabs button{padding:10px 18px;color:var(--nc-text-secondary);background:transparent;border:0;border-bottom:2px solid transparent;cursor:pointer}.view-tabs button.active,.detail-tabs button.active{color:var(--el-color-primary);border-bottom-color:var(--el-color-primary);background:var(--el-color-primary-light-9)}.resource-toolbar{display:grid;grid-template-columns:150px 150px 150px minmax(220px,1fr) auto;gap:8px}.device-view,.section-view,.overview-view{flex:1;min-height:0;overflow:auto;border:1px solid var(--nc-border);border-radius:8px;background:var(--nc-bg-panel)}.resource-table{display:grid;grid-template-columns:32px minmax(170px,1.3fr) minmax(130px,1fr) minmax(100px,.9fr) 70px minmax(140px,1.2fr) 84px 74px;align-items:center;gap:8px}.table-head{position:sticky;z-index:1;top:0;min-height:42px;padding:0 14px;color:var(--nc-text-secondary);background:var(--nc-bg-panel);border-bottom:1px solid var(--nc-border);font-size:12px}.switch-row{display:flex;width:100%;align-items:center;gap:8px;padding:11px 17px;color:inherit;background:var(--el-color-primary-light-9);border:0;border-bottom:1px solid var(--nc-divider);cursor:pointer}.ap-row{width:100%;min-height:42px;padding:0 14px;color:inherit;text-align:left;background:transparent;border:0;border-bottom:1px solid var(--nc-divider);cursor:pointer}.ap-row:hover,.ap-row.selected{background:var(--el-color-primary-light-9)}.ap-row>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ap-row>span:nth-child(2){display:flex;align-items:center;gap:7px}.online{color:var(--el-color-success)}.offline{color:var(--nc-text-secondary)}.online i,.offline i{display:inline-block;width:7px;height:7px;margin-right:6px;background:currentColor;border-radius:50%}.empty-row{padding:16px;color:var(--nc-text-secondary);text-align:center}.section-view{padding:10px}.area-cards,.overview-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;padding:12px}.area-cards article,.overview-facts article{display:flex;align-items:center;gap:12px;min-height:86px;padding:15px;background:var(--nc-bg-page);border:1px solid var(--nc-border);border-radius:7px}.area-cards .el-icon{color:var(--el-color-primary);font-size:25px}.area-cards article div,.overview-facts article{display:grid}.area-cards strong,.overview-facts strong{font-size:25px}.area-cards span,.overview-facts span{color:var(--nc-text-secondary)}.path-bar{display:grid;grid-template-columns:210px minmax(0,1fr);gap:5px 16px;padding:11px 14px;border:1px solid var(--nc-border);border-radius:8px;background:var(--nc-bg-panel);font-size:12px}.path-ap{grid-row:span 2;display:flex;align-items:center;gap:9px;font-size:15px}.path-ap .el-icon{color:var(--el-color-primary);font-size:28px}.detail-tabs{display:flex;border-bottom:1px solid var(--nc-border)}.detail-list{display:grid;margin:16px 0}.detail-list div{display:grid;grid-template-columns:96px minmax(0,1fr);gap:8px;padding:10px 0;border-bottom:1px solid var(--nc-divider)}.detail-list dt{color:var(--nc-text-secondary)}.detail-list dd{margin:0;overflow-wrap:anywhere}.history-panel ul{display:grid;gap:10px;padding:0;list-style:none}.history-panel li{padding:10px;border-left:2px solid var(--el-color-primary);background:var(--nc-bg-page)}.history-panel p{margin:4px 0;color:var(--nc-text-secondary)}.history-panel time{color:var(--nc-text-secondary);font-size:12px}.assignment-form{margin-top:18px}.assignment-form .el-select{width:100%}
.batch-recommendation{display:grid;gap:3px;margin-top:6px;color:var(--nc-text-secondary);font-size:12px}.batch-recommendation small{overflow-wrap:anywhere}.batch-recommendation [role=alert]{color:var(--el-color-danger)}
.conflict{color:var(--el-color-warning)}
@media(max-width:1350px){.switch-map{display:none}.resource-table{grid-template-columns:28px minmax(150px,1.3fr) minmax(120px,1fr) minmax(90px,.8fr) 65px minmax(120px,1fr) 76px 65px}.station-identity p{display:none}.resource-toolbar{grid-template-columns:repeat(3,130px) minmax(180px,1fr) auto}}
@media(max-width:1050px){.resource-table{grid-template-columns:28px minmax(140px,1fr) minmax(110px,1fr) 70px 72px}.resource-table>:nth-child(4),.resource-table>:nth-child(6),.resource-table>:nth-child(7){display:none}.path-bar{grid-template-columns:1fr}.path-ap{grid-row:auto}.station-identity .el-tag{display:none}}
.ap-detail { display: flex; flex-direction: column; min-height: 0; height: 100%; }
.ap-detail .detail-tabs { flex: none; flex-wrap: wrap; }
.ap-detail .detail-tabs button { padding-inline: 12px; }
.ap-detail-body { min-height: 0; overflow: auto; overscroll-behavior: contain; padding: 0 16px; }
.ap-detail-actions { display: flex; flex: none; justify-content: flex-end; flex-wrap: wrap; gap: 8px; padding: 12px 16px; border-top: 1px solid var(--nc-border); }
.ap-detail-actions :deep(.el-button) { margin: 0; }
</style>
