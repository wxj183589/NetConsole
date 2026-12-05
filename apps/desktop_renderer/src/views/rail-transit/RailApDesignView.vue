<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import {
  cloneRailDesignVersion, createRailDesignProject, getRailDesignProject, listRailDesignProjects,
  previewRailDesignGeneration, previewRailDesignPublication, previewRailDesignWorkbook,
  publishRailDesignVersion, saveRailDesignVersion, startRailDesignExport,
  type RailDesignAlignment, type RailDesignChainage, type RailDesignData, type RailDesignGeneratePreview, type RailDesignIssue,
  type RailDesignPoint, type RailDesignPreset, type RailDesignProject, type RailDesignPublishPreview, type RailDesignSide,
  type RailDesignWorkbookPreview, type RailDesignWorkspace,
} from '../../api/railApDesign'
import { getInfrastructure, type Infrastructure } from '../../api/railInfrastructure'
import RailApDesignRecordTable from '../../components/rail-transit/RailApDesignRecordTable.vue'
import {
  auxiliaryFields, boundaryFields, chainageFields, curveFields, designLabel as label, directionOptions,
  environmentFields, pointFields, spacingFields, stationFields, variantFields,
} from '../../components/rail-transit/railApDesignFields'
import { activeSiteContext, refreshSiteContext } from '../../stores/siteContext'
import { BEFORE_SITE_SWITCH_EVENT, type BeforeSiteSwitchDetail } from '../../workspace/site-switch'
import { isFeatureEnabled, isFeatureVisible } from '../../features'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import { formatRailChainage } from '../../utils/railChainage'

const tabs = [
  ['rules', '设计原则'], ['stations', '车站信息'], ['left', '左线正线'], ['right', '右线正线'],
  ['chainages', '长短链'], ['auxiliary', '辅助线路'], ['versions', '统计与版本'],
] as const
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
const tab = ref<typeof tabs[number][0]>('rules')
const auxiliaryId = ref('')
const createOpen = ref(false)
const projectName = ref('')
const projectPreset = ref<RailDesignPreset>('custom')
const fileInput = ref<HTMLInputElement>()
const importFileName = ref('')
const generation = shallowRef<RailDesignGeneratePreview>()
const validation = shallowRef<RailDesignIssue[]>([])
const publication = shallowRef<RailDesignPublishPreview>()
const workbook = shallowRef<RailDesignWorkbookPreview>()
const error = ref('')
const stationError = ref('')
const notice = ref('')
const loading = ref(false)
const busy = ref(false)
const infrastructure = shallowRef<Infrastructure>()
let loadController: AbortController | undefined

const sourceData = shallowRef<RailDesignData>()
const address = computed(() => workspace.value && ({
  siteId: siteId.value, projectId: workspace.value.project.id, versionId: workspace.value.version.id,
}))
const editable = computed(() => isFeatureEnabled(writeFeature) && workspace.value?.version.status === 'draft' && !loading.value && !busy.value)
const dirty = computed(() => Boolean(draft.value && sourceData.value && draft.value !== sourceData.value))
const side = computed<RailDesignSide | undefined>(() => tab.value === 'left' || tab.value === 'right' ? tab.value : undefined)
const alignment = computed(() => side.value && draft.value?.[side.value])
const selectedAuxiliary = computed(() => draft.value?.auxiliary.find(item => item.id === auxiliaryId.value))

const stations = computed(() => (draft.value?.stations || []).map(station => ({
  value: station.id, label: [station.code, station.name].filter(Boolean).join(' '),
})))
const organizationStations = computed(() => (infrastructure.value?.nodes || [])
  .filter(node => node.kind === 'station' && node.station?.enabled)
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
const mainlinePoints = computed(() => (draft.value?.points || [])
  .filter(point => !point.auxiliary_id && point.side === side.value)
  .sort((a, b) => (a.continuous_m ?? a.mileage_m ?? Infinity) - (b.continuous_m ?? b.mileage_m ?? Infinity)))
const auxiliaryPoints = computed(() => (draft.value?.points || []).filter(point => point.auxiliary_id === auxiliaryId.value))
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
    rules: { ...data.rules, variants: data.rules.variants || [] },
    left: normalizeAlignment(data.left, 'left'),
    right: normalizeAlignment(data.right, 'right'),
  }
}

function setWorkspace(value: RailDesignWorkspace): void {
  workspace.value = value
  const normalized = normalizeData(value.version.data)
  sourceData.value = normalized
  draft.value = normalized
  generation.value = undefined
  validation.value = []
  publication.value = undefined
  workbook.value = undefined
  auxiliaryId.value = ''
  if (projects.value.some(item => item.id === value.project.id)) {
    projects.value = projects.value.map(item => item.id === value.project.id ? value.project : item)
  } else projects.value = [...projects.value, value.project]
}

function updateData<Key extends keyof RailDesignData>(key: Key, value: RailDesignData[Key]): void {
  if (!draft.value || !editable.value) return
  draft.value = { ...draft.value, [key]: value }
  validation.value = []
  notice.value = ''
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
  if (!id || !await mayLeave()) return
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
    tab.value = 'rules'
  })
}

async function createVersion(): Promise<void> {
  const target = address.value
  if (!target || !isFeatureEnabled(writeFeature) || !await mayLeave()) return
  await run(async () => {
    const value = await cloneRailDesignVersion(target)
    if (target.siteId === siteId.value) setWorkspace(value)
  })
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

async function generatePreview(): Promise<void> {
  const target = address.value
  const current = workspace.value?.version
  const data = draft.value
  if (!target || !current || !data || !editable.value) return
  await run(async () => {
    const preview = await previewRailDesignGeneration(target, current.revision, data)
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

async function previewWorkbook(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  const target = address.value
  if (!target || !file || !editable.value) return
  await run(async () => {
    const preview = await previewRailDesignWorkbook(target.siteId, target.projectId, file)
    if (target.siteId !== siteId.value) return
    importFileName.value = file.name
    workbook.value = preview
  })
}

async function applyWorkbook(): Promise<void> {
  if (!workbook.value || !editable.value) return
  try {
    await ElMessageBox.confirm(label('用导入内容替换当前草稿？'), label('应用到草稿'), { type: 'warning' })
  } catch {
    return
  }
  if (!workbook.value || !editable.value) return
  const existingRules = draft.value?.rules
  const imported = workbook.value.data
  draft.value = normalizeData({
    ...imported,
    rules: {
      end_clearance_m: existingRules?.end_clearance_m,
      min_spacing_m: existingRules?.min_spacing_m,
      target_spacing_m: existingRules?.target_spacing_m,
      max_spacing_m: existingRules?.max_spacing_m,
      ...imported.rules,
      variants: imported.rules.variants || existingRules?.variants || [],
    },
  })
  validation.value = workbook.value.issues
  workbook.value = undefined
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
  return { id: crypto.randomUUID(), code: '', name: '', left_m: 0, right_m: 0, platform_length_m: 140 }
}

function chainageRow(): RailDesignChainage {
  return { side: 'left', before_m: 0, after_m: 0 }
}

function auxiliaryRow() {
  return { id: crypto.randomUUID(), name: '', type: '' }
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

function preparePoint(row: RailDesignPoint, original: RailDesignPoint | undefined): RailDesignPoint {
  return {
    ...row,
    source: 'manual',
    mileage_m: row.mileage_m ?? null,
    continuous_m: row.mileage_m === original?.mileage_m && row.chainage_segment === original?.chainage_segment
      ? row.continuous_m : null,
  }
}

function updatePoints(replaced: readonly RailDesignPoint[], inserted: RailDesignPoint[]): void {
  updateData('points', [...(draft.value?.points || []).filter(point => !replaced.includes(point)), ...inserted])
}

function updateAuxiliary(lines: RailDesignData['auxiliary']): void {
  const ids = new Set(lines.map(line => line.id))
  updateData('auxiliary', lines)
  updateData('points', (draft.value?.points || []).filter(point => !point.auxiliary_id || ids.has(point.auxiliary_id)))
  if (!ids.has(auxiliaryId.value)) auxiliaryId.value = lines[0]?.id || ''
}

watch(siteId, loadProjects, { immediate: true })
onMounted(() => {
  if (!siteId.value) void loadSite()
  window.addEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
})
onBeforeUnmount(() => {
  loadController?.abort()
  window.removeEventListener(BEFORE_SITE_SWITCH_EVENT, beforeSiteSwitch)
})
onBeforeRouteLeave(mayLeave)
</script>

<template>
  <section class="rail-ap-design" data-testid="rail-ap-design-page">
    <header class="design-header">
      <h2>{{ label('AP 布点设计') }}</h2>
      <div v-if="siteId" class="design-projects">
        <label v-if="projects.length">
          {{ label('设计项目') }}
          <select :value="workspace?.project.id" :disabled="loading || busy" @change="switchWorkspace($event)">
            <option v-for="project in projects" :key="project.id" :value="project.id">{{ project.name }}</option>
          </select>
        </label>
        <el-button v-if="isFeatureVisible(writeFeature)" :disabled="loading || busy || !isFeatureEnabled(writeFeature)" @click="createOpen = true">{{ label('新建项目') }}</el-button>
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
        <section v-if="workbookIdentity" class="design-source" :aria-label="label('来源设计资料')">
          <div class="design-source-title">
            <h3>{{ workspace.project.name }}</h3>
            <p v-if="workbookIdentity.full_name">{{ workbookIdentity.full_name }}</p>
          </div>
          <dl class="design-source-summary">
            <div v-if="workbookIdentity.source_version"><dt>{{ label('来源设计版本') }}</dt><dd>{{ workbookIdentity.source_version }}</dd></div>
            <div v-if="workbookIdentity.source_date"><dt>{{ label('原始文件日期') }}</dt><dd>{{ workbookIdentity.source_date }}</dd></div>
            <div v-if="workbookIdentity.source_status"><dt>{{ label('原始文件状态') }}</dt><dd>{{ label(workbookIdentity.source_status) }}</dd></div>
          </dl>
          <details v-if="sourceFields.length" class="design-source-details">
            <summary>{{ label('来源文件明细') }}</summary>
            <dl><template v-for="[key, value] in sourceFields" :key="key"><dt>{{ label(key) }}</dt><dd>{{ value }}</dd></template></dl>
          </details>
        </section>
        <div class="design-toolbar">
          <label>
            {{ label('设计版本') }}
            <select :value="workspace.version.id" :disabled="busy" @change="switchWorkspace($event, true)">
              <option v-for="version in workspace.versions" :key="version.id" :value="version.id">V{{ version.number }} · {{ label(statusNames[version.status]) }}</option>
            </select>
          </label>
          <el-button v-if="isFeatureVisible(writeFeature)" :disabled="busy || !isFeatureEnabled(writeFeature)" @click="createVersion">{{ label('新建草稿') }}</el-button>
          <template v-if="workspace.version.status === 'draft' && isFeatureVisible(writeFeature)">
            <el-button :disabled="!editable" @click="generatePreview">{{ label('预览自动布点') }}</el-button>
            <input ref="fileInput" type="file" accept=".xlsx" hidden @change="previewWorkbook">
            <el-button :disabled="!editable" @click="fileInput?.click()">{{ label('导入 Excel') }}</el-button>
            <el-button :disabled="!editable || dirty" @click="publishPreview">{{ label('发布预览') }}</el-button>
            <el-button type="primary" :disabled="!editable || !dirty" @click="saveDraft">{{ label('保存草稿') }}</el-button>
            <span v-if="dirty" class="design-dirty">{{ label('草稿有未保存的修改') }}</span>
          </template>
          <el-button :disabled="busy || dirty || hasActiveExportAction(exportAction)" :title="dirty ? label('请先保存草稿再导出') : undefined" @click="exportWorkbook">{{ label('导出 Excel') }}</el-button>
        </div>
        <el-tabs v-model="tab" class="design-tabs">
          <el-tab-pane v-for="[key, name] in tabs" :key="key" :label="label(name)" :name="key" />
        </el-tabs>
        <main class="design-body">
          <template v-if="tab === 'rules'">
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
                {{ label('所属线路') }}
                <input :value="draft.rules.line_name" :readonly="!editable" @input="updateData('rules', { ...draft.rules, line_name: ($event.target as HTMLInputElement).value })">
              </label>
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
              :rows="draft.rules.variants" :fields="variantFields()" :editable="editable"
              :new-row="() => ({ min_spacing_m: 0, target_spacing_m: 0, max_spacing_m: 0 })"
              @change="updateData('rules', { ...draft.rules, variants: $event })" />
          </template>
          <template v-else-if="tab === 'stations'">
            <el-alert v-if="stationError" :title="stationError" type="warning" :closable="false" />
            <RailApDesignRecordTable table-id="ap-design-stations" :title="label('车站信息')"
              :rows="draft.stations" :fields="stationFields(organizationStations)" :editable="editable"
              :new-row="stationRow" ordered @change="updateData('stations', $event)" />
          </template>
          <template v-else-if="side && alignment">
            <div class="design-form">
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
                {{ label('起点里程（m）') }}
                <input v-if="editable" type="number" step="any" :value="alignment.start_m" @input="updateAlignment('start_m', editNumber($event))">
                <output v-else>{{ formatRailChainage(alignment.start_m, { side, prefix: alignment.chainage_prefix }) || '—' }}</output>
              </label>
              <label>
                {{ label('终点里程（m）') }}
                <input v-if="editable" type="number" step="any" :value="alignment.end_m" @input="updateAlignment('end_m', editNumber($event))">
                <output v-else>{{ formatRailChainage(alignment.end_m, { side, prefix: alignment.chainage_prefix }) || '—' }}</output>
              </label>
              <label>
                {{ label('起点长短链分段') }}
                <input type="number" min="0" :value="alignment.start_segment" :readonly="!editable" @input="updateAlignment('start_segment', editNumber($event))">
              </label>
              <label>
                {{ label('终点长短链分段') }}
                <input type="number" min="0" :value="alignment.end_segment" :readonly="!editable" @input="updateAlignment('end_segment', editNumber($event))">
              </label>
            </div>
            <RailApDesignRecordTable :key="`${side}-points`" :table-id="`ap-design-${side}-points`" :title="label('AP 点位')"
              :rows="mainlinePoints" :fields="pointFields(stations, false, organizationIntervals, intervalLabel)" :editable="editable"
              :new-row="pointRow" :prepare-row="preparePoint" @change="updatePoints(mainlinePoints, $event)" />
            <RailApDesignRecordTable :key="`${side}-curves`" :table-id="`ap-design-${side}-curves`" :title="label('曲线')"
              :rows="alignment.curves" :fields="curveFields(side, alignment.chainage_prefix)" :editable="editable"
              :new-row="() => ({ start_m: 0, end_m: 0, radius_m: 0 })" @change="updateAlignment('curves', $event)" />
            <RailApDesignRecordTable :key="`${side}-environments`" :table-id="`ap-design-${side}-environments`" :title="label('环境区段')"
              :rows="alignment.environments" :fields="environmentFields(side, alignment.chainage_prefix)" :editable="editable"
              :new-row="() => ({ start_m: 0, end_m: 0, environment: '' })" @change="updateAlignment('environments', $event)" />
            <RailApDesignRecordTable :key="`${side}-boundaries`" :table-id="`ap-design-${side}-boundaries`" :title="label('归属车站分界')"
              :rows="alignment.ownership_boundaries" :fields="boundaryFields(stations, side, alignment.chainage_prefix)" :editable="editable"
              :new-row="() => ({ from_station_id: '', to_station_id: '', mileage_m: 0 })" @change="updateAlignment('ownership_boundaries', $event)" />
          </template>
          <RailApDesignRecordTable v-else-if="tab === 'chainages'" table-id="ap-design-chainages" :title="label('长短链')"
            :rows="draft.chainages" :fields="chainageFields()" :editable="editable"
            :new-row="chainageRow" ordered @change="updateData('chainages', $event)" />
          <template v-else-if="tab === 'auxiliary'">
            <RailApDesignRecordTable table-id="ap-design-auxiliary" :title="label('辅助线路')"
              :rows="draft.auxiliary" :fields="auxiliaryFields()" :editable="editable"
              :new-row="auxiliaryRow"
              @select="auxiliaryId = $event.id" @change="updateAuxiliary" />
            <label v-if="draft.auxiliary.length" class="design-auxiliary-select">
              {{ label('辅助线路') }}
              <select v-model="auxiliaryId">
                <option value="">—</option>
                <option v-for="line in draft.auxiliary" :key="line.id" :value="line.id">{{ line.name }}</option>
              </select>
            </label>
            <RailApDesignRecordTable v-if="selectedAuxiliary" :key="selectedAuxiliary.id"
              table-id="ap-design-auxiliary-points" :title="label('AP 点位')"
              :rows="auxiliaryPoints" :fields="pointFields(stations, true)" :editable="editable" :new-row="pointRow"
              :prepare-row="preparePoint" @change="updatePoints(auxiliaryPoints, $event)" />
          </template>
          <template v-else>
            <div class="design-metrics">
              <span v-for="metric in metrics" :key="metric.title">{{ label(metric.title) }} <strong>{{ metric.value }}</strong></span>
            </div>
            <div class="design-summary">
              <section>
                <h3>{{ label('归属站点统计') }}</h3>
                <dl><template v-for="[name, count] in summaryByOwner" :key="name"><dt>{{ name }}</dt><dd>{{ count }}</dd></template></dl>
              </section>
              <section>
                <h3>{{ label('区间点位统计') }}</h3>
                <dl><template v-for="[name, count] in summaryByInterval" :key="name"><dt>{{ name }}</dt><dd>{{ count }}</dd></template></dl>
              </section>
            </div>
            <ul v-if="validation.length" class="design-issues"><li v-for="(issue, index) in validation" :key="index">{{ issueLabel(issue) }}</li></ul>
          </template>
        </main>
      </template>
    </div>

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
.design-source { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: start; gap: 7px 18px; padding: 9px 12px; border: 1px solid var(--nc-border); border-radius: 6px; }
.design-source-title h3, .design-source-title p { margin: 0; overflow-wrap: anywhere; }
.design-source-title h3 { font-size: 17px; }
.design-source-title p { color: var(--nc-text-secondary); font-size: 12px; }
.design-source-summary { display: flex; flex-wrap: wrap; gap: 6px 16px; }
.design-source-summary div { display: grid; gap: 2px; }
.design-source dl { margin: 0; font-size: 12px; }
.design-source dt { color: var(--nc-text-secondary); }
.design-source dd { margin: 0; overflow-wrap: anywhere; }
.design-source-details { grid-column: 1 / -1; color: var(--nc-text-secondary); font-size: 12px; }
.design-source-details summary { width: fit-content; cursor: pointer; }
.design-source-details dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 5px 12px; padding-top: 6px; max-height: 85px; overflow: auto; }
.design-toolbar { padding: 8px 0; }
.design-toolbar label, .design-projects label, .design-auxiliary-select { display: flex; align-items: center; gap: 7px; color: var(--nc-text-secondary); font-size: 12px; }
.design-body { display: flex; flex-direction: column; gap: 12px; min-height: 0; overflow: auto; padding: 0 2px 6px; }
.design-body > * { flex: 0 0 auto; }
.design-tabs :deep(.el-tabs__header) { margin: 0 0 8px; }
.design-tabs :deep(.el-tabs__content) { display: none; }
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
