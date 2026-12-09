<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { Expand, Fold } from '@element-plus/icons-vue'
import ContextPanel from '../../workspace/ContextPanel.vue'
import NcContextMenu from '../../NcContextMenu.vue'
import { useTaskStore } from '../../../stores/tasks'
import { useWorkspaceStore } from '../../../stores/workspace'
import type { InfrastructureNode } from '../../../api/railInfrastructure'

import { storeToRefs } from 'pinia'
import { useRailInfrastructureStore } from '../../../stores/railInfrastructure'
import { t } from '../../../i18n/runtime'
import { useRouter } from 'vue-router'
import { isFeatureEnabled } from '../../../features'
import { ElMessage, ElMessageBox } from 'element-plus'
import DeviceDetailPanel from '../../device-detail/DeviceDetailPanel.vue'
import NcDataTable from '../../table/NcDataTable.vue'
import NcMultiValueFilter from '../../table/NcMultiValueFilter.vue'
import type { NcTableColumn } from '../../table/NcTableColumn'
import { useDeviceConsoleTab } from '../../../composables/useDeviceConsoleTab'
import RelationshipEditor from './RelationshipEditor.vue'
import InfrastructureTreeNode from './InfrastructureTreeNode.vue'
import OrganizationAssetsDialog from './OrganizationAssetsDialog.vue'
import DeviceArchiveMaintenanceDialog from '../../../views/devices/DeviceArchiveMaintenanceDialog.vue'
import OrganizationNodeDialog from './OrganizationNodeDialog.vue'
import InfrastructureStationWorkbench from './InfrastructureStationWorkbench.vue'
import InfrastructureControlCenterWorkbench from './InfrastructureControlCenterWorkbench.vue'
import InfrastructureLineOverview from './InfrastructureLineOverview.vue'
import { hierarchyGroups, nodeFields, nodeLabel, uniqueDevices } from './infrastructurePresentation'
import { getDeviceOverview } from '../../../api/deviceManagement'
import type { DeviceOverviewResponse } from '../../../types/deviceManagement'
import {
  getInfrastructure,
  deleteOrganizationNode,
  getInfrastructureSwitchAps,
  consolidateOrganizationNode,
  preflightOrganizationNode,
  reassignOrganizationDevices,
  initializeInfrastructure,
  type InfrastructureDevice,
  type InfrastructureSwitchAps,
  type OrganizationNodePreflight,
  type OrganizationNodeDependencyItem,
  type StationWorkspace,
} from '../../../api/railInfrastructure'
import { relationshipHistory } from '../../../api/railRelationships'
import type { RailRelationshipHistoryRecord } from '../../../types/railTransitBaseData'

const props = defineProps<{
  siteId: string
  revisionKey?: string
  initialNodeUid?: string
}>()
const router = useRouter()
const workspace = useWorkspaceStore()
const taskStore = useTaskStore()
const navigationCollapsed = ref(false)
const navigationTreeId = useId()
const navigationToggleLabel = computed(() => navigationCollapsed.value ? '展开组织结构导航' : '收起组织结构导航')
const contextMode = ref<'open' | 'compact' | 'closed'>('closed')
type NodeTab = 'devices' | 'node-info' | 'engineering' | 'relations' | 'history'
const activeNodeTab = ref<NodeTab>('devices')
const density = ref<'compact' | 'normal' | 'comfortable'>('normal')
const page = ref(1)
const pageSize = ref(25)
const sort = ref<{ prop: string; order: 'ascending' | 'descending' }>()
const selectedRows = ref<InfrastructureDevice[]>([])
const assetTargets = ref<string[]>([])
const phaseFilters = ref<string[]>([])
const debuggingFilters = ref<string[]>([])
const collectionFilters = ref<string[]>([])
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const kindOptions = [
  ['cocc','中心控制室'], ['bocc','备用控制室'], ['station','正线车站'],
  ['section','站间区间'], ['depot','车辆段'], ['parking_yard','停车场'], ['train','列车'],
] as const
const { snapshot, loading, error, search, selectedUid, showUnassociated, selectedDevice, retry } = storeToRefs(useRailInfrastructureStore())
const relationshipDirty = ref(false)
const relationshipSaving = ref(false)
const pendingInventoryRefresh = ref(false)
const aps = ref<InfrastructureSwitchAps>()
const apPage = ref(1)
const apLoading = ref(false)
const apUnavailable = ref(false)
const selectedAp = ref<InfrastructureSwitchAps['items'][number]>()
const deviceOverview = ref<DeviceOverviewResponse>()
const deviceQueryFailed = ref(false)
const nodeApCount = ref<number>()
const nodeApFailed = ref(false)
const nodeApLoading = ref(false)
const relationshipNodeUid = ref('')
const assetDialog = ref<'add' | 'edit'>()
const engineeringMaintenanceVisible = ref(false)
const engineeringMaintenanceTargets = ref<InfrastructureDevice[]>([])
const nodeDialog = ref<'add' | 'edit'>()
const contextMenu = ref<{ x: number; y: number; node: InfrastructureNode }>()
const mergeDialog = ref(false)
const mergeSource = ref<InfrastructureNode>()
const mergeTarget = ref('')
const mergePreflight = ref<OrganizationNodePreflight>()
const deletePreflightDialog = ref(false)
const deletePreflight = ref<OrganizationNodePreflight>()
const deleteSource = ref<InfrastructureNode>()
const reassignDependency = ref<OrganizationNodeDependencyItem>()
const reassignTarget = ref('')
const operationBusy = ref(false)
const nodeHistory = ref<RailRelationshipHistoryRecord[]>([])
const nodeHistoryLoading = ref(false)
const stationWorkspace = ref<StationWorkspace>()
const stationFocusApId = ref('')
let restoredSite = ''

const node = computed(() => snapshot.value?.nodes.find((item) => item.uid === selectedUid.value))
const selectedNodeKindLabel = computed(() => node.value ? kindOptions.find(([kind]) => kind === node.value?.kind)?.[1] || node.value.kind : '')
const depotCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'depot').length ?? 0)
const parkingYardCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'parking_yard').length ?? 0)
const intervalCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'section').length ?? 0)
const stationCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'station').length ?? 0)
const trainCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'train').length ?? 0)
const intervalsExpanded = ref(false)
function toggleIntervals(event: MouseEvent): void {
  event.preventDefault()
  intervalsExpanded.value = !intervalsExpanded.value
}
const filteredGroups = computed(() => hierarchyGroups(snapshot.value, search.value))
const relatedTasks = computed(() => {
  const deviceIds = new Set(selectedDevice.value ? [selectedDevice.value.device_uuid] : node.value?.devices.map(device => device.device_uuid))
  return taskStore.tasks.filter(task => deviceIds.has(task.device_id)).slice(0, 8)
})
const fields = computed(() => {
  if (!node.value) return []
  const values = nodeFields(node.value)
  if (snapshot.value?.line_name) values.push({ label: '所属线路', value: snapshot.value.line_name })
  return values
})
const devices = computed(() => uniqueDevices((showUnassociated.value ? snapshot.value?.unassociated_devices : node.value?.devices) ?? []))
const lineDevices = computed(() => uniqueDevices(snapshot.value?.nodes.flatMap(item => item.devices) ?? []))
function deviceStages(item: InfrastructureDevice): string[] {
  if (item.project_phase && item.project_phase !== 'unspecified') return [item.project_phase]
  return item.engineering_properties?.map(property => property.construction_stage) ?? []
}
function deviceDebuggingStatuses(item: InfrastructureDevice): string[] {
  if (item.debugging_status) return [item.debugging_status]
  return item.engineering_properties?.map(property => property.debugging_status) ?? []
}
function deviceStageText(item: InfrastructureDevice): string {
  return [...new Set(deviceStages(item))].map(value => phaseLabels[value] || value).join('、') || '未指定'
}
function deviceDebuggingText(item: InfrastructureDevice): string {
  const labels: Record<string, string> = { included: '是', excluded: '否', unspecified: '未指定' }
  return [...new Set(deviceDebuggingStatuses(item))].map(value => labels[value] || value).join('、') || '未指定'
}
function deviceCollectionText(item: InfrastructureDevice): string {
  return item.work_scope_status === 'excluded' ? '不参与收集' : item.work_scope_status === 'included' ? '参与收集' : '未指定'
}
const deviceRows = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  const scope = node.value || showUnassociated.value ? devices.value : lineDevices.value
  return scope.filter(item => [item.name, item.device_type, item.role, item.vendor, item.primary_address].some(value => value?.toLocaleLowerCase().includes(query))
    && (!phaseFilters.value.length || deviceStages(item).some(value => phaseFilters.value.includes(value)))
    && (!debuggingFilters.value.length || deviceDebuggingStatuses(item).some(value => debuggingFilters.value.includes(value)))
    && (!collectionFilters.value.length || collectionFilters.value.includes(item.work_scope_status || 'included')))
})
const phaseLabels: Record<string, string> = { phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }
const deviceColumns: NcTableColumn<InfrastructureDevice>[] = [
  { key: 'selection', label: '选择', type: 'selection', hideable: false },
  { key: 'name', label: '设备名称', valueType: 'name', sortable: 'custom', stretch: 'priority' },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', sortable: 'custom' },
  { key: 'vendor', label: '厂商', sortable: 'custom' },
  { key: 'device_type', label: '设备类型', sortable: 'custom' },
  { key: 'model', label: '型号', sortable: 'custom' },
  { key: 'project_phase', label: '建设阶段', displayValue: deviceStageText },
  { key: 'debugging_status', label: '参与调试', displayValue: deviceDebuggingText },
  { key: 'work_scope_status', label: '参与收集', displayValue: deviceCollectionText },
  { key: 'role', label: '关联关系', sortable: 'custom' },
  { key: 'actions', label: '操作', valueType: 'actions', actionLabels: ['详情', '档案', '控制台'] },
]
function paged<T extends object>(rows: T[]): T[] {
  const current = sort.value
  const ordered = current ? [...rows].sort((a, b) => {
    const key = current.prop as keyof T
    return String(a[key] ?? '').localeCompare(String(b[key] ?? ''), 'zh-CN', { numeric: true }) * (current.order === 'ascending' ? 1 : -1)
  }) : rows
  return ordered.slice((page.value - 1) * pageSize.value, page.value * pageSize.value)
}
const pagedDevices = computed(() => paged(deviceRows.value))
const listTotal = computed(() => deviceRows.value.length)
const scopedDevices = computed(() => node.value || showUnassociated.value ? devices.value : lineDevices.value)
const switchCount = computed(() => scopedDevices.value.filter(item => item.device_role === 'switch').length)
const apCount = computed(() => scopedDevices.value.filter(item => item.device_role === 'access_point' || /(^|[-_ ])ap($|[-_ ])/i.test(`${item.device_type} ${item.role}`)).length)
const otherDeviceCount = computed(() => Math.max(0, scopedDevices.value.length - switchCount.value - apCount.value))
const canWriteOrganization = computed(() => Boolean(snapshot.value?.organization_initialized && snapshot.value.organization_writable
  && isFeatureEnabled('capability.rail_infrastructure.write')))
const canMaintainDevices = computed(() => canWriteOrganization.value)
watch([search, selectedUid, showUnassociated, pageSize, phaseFilters, debuggingFilters, collectionFilters], () => { page.value = 1 })
watch(page, () => { selectedRows.value = [] })
watch(activeNodeTab, () => { page.value = 1; sort.value = undefined; selectedRows.value = [] })
watch(listTotal, total => { page.value = Math.min(page.value, Math.max(1, Math.ceil(total / pageSize.value))) })
function updateSort(event: { prop: string; order: 'ascending' | 'descending' | null }): void {
  sort.value = event.order ? { prop: event.prop, order: event.order } : undefined
  page.value = 1
}
function openRoute(name: string, row?: InfrastructureDevice): void {
  const destination = router.resolve(row ? { name, params: { deviceId: row.device_uuid } } : { name, query: { station_id: node.value?.station?.id } })
  void workspace.openOrActivateRoute(destination.fullPath)
}
function openBaseData(tab: string): void {
  const destination = router.resolve({ name: 'rail-transit-base-data', query: {
    workspace: 'base-data',
    tab,
    node_uid: node.value?.uid || undefined,
    node_name: node.value?.name || undefined,
    node_code: node.value?.code || undefined,
  } })
  void workspace.openOrActivateRoute(destination.fullPath)
}
function editSelectedNode(): void {
  if (!node.value) return
  if (node.value.kind === 'section' || (node.value.station && node.value.source !== 'engineering')) openBaseData('stations')
  else if (node.value.kind !== 'train') nodeDialog.value = 'edit'
}
function openMaintenance(rows: InfrastructureDevice[]): void {
  engineeringMaintenanceTargets.value = [...rows]
  engineeringMaintenanceVisible.value = true
}
function saveWorkbenchState(): void {
  if (snapshot.value?.site_id !== props.siteId) return
  try {
    sessionStorage.setItem(`nc:organization:${props.siteId}`, JSON.stringify({
      selectedUid: selectedUid.value, tab: activeNodeTab.value, context: contextMode.value,
      unassociated: showUnassociated.value, search: search.value,
      device: selectedDevice.value?.device_uuid, density: density.value,
    }))
  } catch { /* Storage may be unavailable in a restricted host. */ }
}
watch([selectedUid, activeNodeTab, contextMode, showUnassociated, search, selectedDevice, density], saveWorkbenchState)
const historyNames = computed(() => node.value?.aliases.filter(alias => alias.name.trim() && alias.name !== node.value?.name && (alias.name_type !== 'engineering' || alias.valid_to)) ?? [])
const relationshipNode = computed(() => snapshot.value?.nodes.find(item => item.uid === relationshipNodeUid.value) || node.value)

async function mayLeaveRelationship(): Promise<boolean> {
  if (relationshipSaving.value) return false
  if (!relationshipDirty.value) return true
  try { await ElMessageBox.confirm('放弃未保存的关系草稿？', '确认', { confirmButtonText: '确认', cancelButtonText: '取消' }); relationshipDirty.value = false; return true } catch { return false }
}

function refreshDeviceInventory(): void {
  if (relationshipDirty.value || relationshipSaving.value) {
    pendingInventoryRefresh.value = true
    return
  }
  retry.value++
}

watch([relationshipDirty, relationshipSaving], ([dirty, saving]) => {
  if (!pendingInventoryRefresh.value || dirty || saving) return
  pendingInventoryRefresh.value = false
  retry.value++
})
async function selectNode(uid = '', unassociated = false): Promise<boolean> {
  if (!await mayLeaveRelationship()) return false
  contextMode.value = ['station', 'cocc', 'bocc'].includes(snapshot.value?.nodes.find(item => item.uid === uid)?.kind || '') ? 'closed' : 'open'
  selectedUid.value = uid
  showUnassociated.value = unassociated
  activeNodeTab.value = 'devices'
  selectedRows.value = []
  selectedDevice.value = undefined
  selectedAp.value = undefined
  stationWorkspace.value = undefined
  stationFocusApId.value = ''
  relationshipNodeUid.value = ''
  return true
}

function openNodeContext(event: MouseEvent, item: InfrastructureNode): void {
  contextMenu.value = { x: event.clientX, y: event.clientY, node: item }
}

async function runNodeAction(action: string): Promise<void> {
  const item = contextMenu.value?.node
  contextMenu.value = undefined
  if (!item) return
  if (!await selectNode(item.uid)) return
  if (action === 'details') { activeNodeTab.value = 'node-info'; contextMode.value = 'open' }
  else if (action === 'history') { activeNodeTab.value = 'history'; contextMode.value = 'open' }
  else if (action === 'edit' || action === 'rename') nodeDialog.value = 'edit'
  else if (action === 'add-child') nodeDialog.value = 'add'
  else if (action === 'devices' || action === 'move') assetDialog.value = 'edit'
  else if (action === 'engineering') activeNodeTab.value = 'engineering'
  else if (action === 'merge') await openConsolidation(item)
  else if (action === 'delete') await removeNode(item)
}

function dependencyMessage(preflight: OrganizationNodePreflight): string {
  return preflight.dependencies.map(item => `${item.label}（${item.count}）：${item.items.join('、') || '未提供明细'}`).join('\n')
}

function governableNode(item: InfrastructureNode): boolean {
  return canWriteOrganization.value && !['section', 'train'].includes(item.kind)
}

function openDependencyArchive(item: OrganizationNodeDependencyItem): void {
  if (!item.device_uuid) return
  const destination = router.resolve({ name: 'device-detail', params: { deviceId: item.device_uuid } })
  void workspace.openOrActivateRoute(destination.fullPath)
}

async function openConsolidation(item: InfrastructureNode): Promise<void> {
  operationBusy.value = true
  try {
    mergePreflight.value = await preflightOrganizationNode(props.siteId, item.uid)
    mergeSource.value = item
    mergeTarget.value = ''
    mergeDialog.value = true
  } catch (issue) {
    ElMessage.error(issue instanceof Error ? issue.message : '合并预检失败')
  } finally {
    operationBusy.value = false
  }
}

async function confirmConsolidation(): Promise<void> {
  if (!mergeSource.value || !mergeTarget.value || !mergePreflight.value || operationBusy.value) return
  operationBusy.value = true
  try {
    await consolidateOrganizationNode(props.siteId, mergeSource.value.uid, mergeTarget.value, mergePreflight.value.revision)
    mergeDialog.value = false
    ElMessage.success('节点合并完成，源节点已物理删除，历史审计记录已保留')
    await selectNode(mergeTarget.value)
    retry.value++
  } catch (issue) {
    ElMessage.error(issue instanceof Error ? issue.message : '节点合并失败')
  } finally {
    operationBusy.value = false
  }
}

async function removeNode(item: InfrastructureNode): Promise<void> {
  operationBusy.value = true
  try {
    deletePreflight.value = await preflightOrganizationNode(props.siteId, item.uid)
    deleteSource.value = item
    reassignDependency.value = undefined
    reassignTarget.value = ''
    deletePreflightDialog.value = true
  } catch (issue) {
    ElMessage.error(issue instanceof Error ? issue.message : '删除预检失败')
  } finally {
    operationBusy.value = false
  }
}

async function refreshDeletionPreflight(): Promise<void> {
  if (!deleteSource.value || operationBusy.value) return
  operationBusy.value = true
  try {
    deletePreflight.value = await preflightOrganizationNode(props.siteId, deleteSource.value.uid)
  } catch (issue) {
    ElMessage.error(issue instanceof Error ? issue.message : '重新预检失败')
  } finally {
    operationBusy.value = false
  }
}

async function confirmPhysicalDelete(): Promise<void> {
  if (!deleteSource.value || !deletePreflight.value?.can_delete || operationBusy.value) return
  try {
    await ElMessageBox.confirm(
      `确认物理删除空节点“${deletePreflight.value.node_name}”？当前引用会再次校验，历史审计记录继续保留。`,
      '删除节点',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' },
    )
  } catch { return }
  operationBusy.value = true
  try {
    await deleteOrganizationNode(props.siteId, deleteSource.value.uid, deletePreflight.value.revision)
    deletePreflightDialog.value = false
    ElMessage.success('节点已物理删除，历史审计记录已保留')
    await selectNode()
    retry.value++
  } catch (issue) {
    ElMessage.error(issue instanceof Error ? issue.message : '节点删除失败')
  } finally {
    operationBusy.value = false
  }
}

function beginDeviceReassignment(item: OrganizationNodeDependencyItem): void {
  reassignDependency.value = item
  reassignTarget.value = ''
}

async function confirmDeviceReassignment(): Promise<void> {
  if (!deleteSource.value || !deletePreflight.value || !reassignDependency.value?.device_uuid || !reassignTarget.value || operationBusy.value) return
  operationBusy.value = true
  try {
    const result = await reassignOrganizationDevices(
      props.siteId,
      deleteSource.value.uid,
      [reassignDependency.value.device_uuid],
      reassignTarget.value,
      deletePreflight.value.revision,
    )
    deletePreflight.value = result.preflight
    reassignDependency.value = undefined
    reassignTarget.value = ''
    ElMessage.success('设备工程归属已调整，删除依赖已重新预检')
    retry.value++
  } catch (issue) {
    ElMessage.error(issue instanceof Error ? issue.message : '设备工程归属调整失败')
  } finally {
    operationBusy.value = false
  }
}

async function consolidateFromPreflight(): Promise<void> {
  if (!deleteSource.value) return
  deletePreflightDialog.value = false
  await openConsolidation(deleteSource.value)
}

async function selectDevice(device: InfrastructureDevice): Promise<void> {
  if (!await mayLeaveRelationship()) return
  contextMode.value = 'open'
  apPage.value = 1
  selectedDevice.value = device
  selectedAp.value = undefined
  relationshipNodeUid.value = ''
}

watch(() => [props.siteId, props.revisionKey, props.initialNodeUid, retry.value], async (_, __, cleanup) => {
  if (!props.siteId) return
  const restoring = restoredSite !== props.siteId
  const controller = new AbortController()
  cleanup(() => controller.abort())
  if (snapshot.value?.site_id !== props.siteId) {
    snapshot.value = undefined
    selectedUid.value = ''
    showUnassociated.value = false
    selectedDevice.value = undefined
    contextMode.value = 'closed'
    selectedAp.value = undefined
    relationshipNodeUid.value = ''
    selectedRows.value = []
    search.value = ''
    activeNodeTab.value = 'devices'
  }
  error.value = ''
  loading.value = true
  try {
    const siteId = props.siteId
    let result = await getInfrastructure(siteId, controller.signal)
    if (!controller.signal.aborted && result.organization_writable && result.organization_initialized === false && isFeatureEnabled('capability.rail_infrastructure.write')) {
      result = await initializeInfrastructure(siteId, controller.signal)
    }
    if (controller.signal.aborted) return
    snapshot.value = result
    restoredSite = siteId
    if (restoring && !props.initialNodeUid) {
      try {
        const state = JSON.parse(sessionStorage.getItem(`nc:organization:${siteId}`) || '{}')
        const restoredNode = result.nodes.find(item => item.uid === state.selectedUid)
        selectedUid.value = restoredNode?.uid ?? ''
        showUnassociated.value = state.unassociated === true && !restoredNode
        activeNodeTab.value = ['devices', 'node-info', 'engineering', 'relations', 'history'].includes(state.tab) ? state.tab : 'devices'
        contextMode.value = state.context === 'open' || state.context === 'compact' ? state.context : 'closed'
        search.value = typeof state.search === 'string' ? state.search : ''
        density.value = state.density === 'compact' || state.density === 'comfortable' ? state.density : 'normal'
        const scope = showUnassociated.value ? result.unassociated_devices : restoredNode?.devices ?? lineDevices.value
        selectedDevice.value = scope.find(item => item.device_uuid === state.device)
      } catch { /* Ignore preferences that cannot be read. */ }
    }
    if (props.initialNodeUid && props.initialNodeUid !== selectedUid.value) {
      if (result.nodes.some(item => item.uid === props.initialNodeUid)) await selectNode(props.initialNodeUid)
      else {
        await selectNode()
        error.value = t('engineering.missing_node', '工程节点不可用或已不存在')
      }
    }
    if (selectedUid.value && !node.value) selectNode()
    const candidates = showUnassociated.value ? result.unassociated_devices : node.value?.devices ?? lineDevices.value
    if (selectedDevice.value) selectedDevice.value = candidates.find(item => item.device_uuid === selectedDevice.value?.device_uuid)
  } catch {
    if (!controller.signal.aborted) error.value = '组织结构查询失败'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

watch(() => [props.siteId, selectedDevice.value?.device_uuid, apPage.value], async (_, __, cleanup) => {
  aps.value = undefined
  apUnavailable.value = false
  apLoading.value = false
  const device = selectedDevice.value
  if (!device || device.device_role !== 'switch' || !isFeatureEnabled('module.trackside_ap')) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  apLoading.value = true
  try {
    const result = await getInfrastructureSwitchAps(props.siteId, device.device_uuid, apPage.value, controller.signal)
    if (!controller.signal.aborted) aps.value = result
  } catch {
    if (!controller.signal.aborted) apUnavailable.value = true
  } finally {
    if (!controller.signal.aborted) apLoading.value = false
  }
})
watch(() => [props.siteId, node.value?.uid, snapshot.value], async (_, __, cleanup) => {
  nodeApCount.value = undefined
  nodeApFailed.value = false
  nodeApLoading.value = false
  const selected = node.value
  if (!selected || !['station','depot','parking_yard'].includes(selected.kind) || !isFeatureEnabled('module.trackside_ap')) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  nodeApLoading.value = true
  try {
    const identities = new Set<string>()
    let complete = true
    for (const device of uniqueDevices(selected.devices).filter(device => device.device_role === 'switch')) {
      let currentPage = 1
      let page: InfrastructureSwitchAps
      do {
        page = await getInfrastructureSwitchAps(props.siteId, device.device_uuid, currentPage, controller.signal)
        if (controller.signal.aborted) return
        complete &&= !page.partial_data && !page.unavailable_sources?.length
        for (const ap of page.items) {
          if (!ap.ap_uuid || ap.identity_match_status === 'conflict') complete = false
          else identities.add(ap.ap_uuid)
        }
        currentPage++
      } while ((currentPage - 1) * page.page_size < page.total && page.items.length)
    }
    if (complete) nodeApCount.value = identities.size
  } catch {
    if (!controller.signal.aborted) nodeApFailed.value = true
  } finally {
    if (!controller.signal.aborted) nodeApLoading.value = false
  }
})
watch(() => [props.siteId, selectedDevice.value?.device_uuid], async (_, __, cleanup) => {
  deviceOverview.value = undefined
  deviceQueryFailed.value = false
  const device = selectedDevice.value
  if (!device || !isFeatureEnabled('module.devices')) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const result = await getDeviceOverview(device.device_uuid, controller.signal)
    if (!controller.signal.aborted) deviceOverview.value = result
  } catch {
    if (!controller.signal.aborted) deviceQueryFailed.value = true
  }
})
watch(() => [props.siteId, node.value?.uid, retry.value], async (_, __, cleanup) => {
  nodeHistory.value = []
  if (!node.value) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  nodeHistoryLoading.value = true
  try {
    const response = await relationshipHistory(props.siteId, node.value.uid)
    if (!controller.signal.aborted) nodeHistory.value = response.items.filter(item => ['organization_node', 'device_node'].includes(item.relationship_type)).slice(0, 20)
  } catch { /* History remains optional for legacy sites. */ }
  finally { if (!controller.signal.aborted) nodeHistoryLoading.value = false }
})
async function selectAp(ap: InfrastructureSwitchAps['items'][number]) {
  if (!await mayLeaveRelationship()) return
  selectedAp.value = ap
}
async function selectRelationshipNode(uid: string) {
  if (await mayLeaveRelationship()) relationshipNodeUid.value = uid
}
defineExpose({ confirmRelationshipNavigation: mayLeaveRelationship, refreshDeviceInventory })
</script>

<template>
  <section class="infrastructure-workbench" aria-label="组织结构工作台">
    <header v-if="node?.kind !== 'station'" class="workbench-header" :aria-busy="loading">
      <div class="site-title">
        <strong>{{ snapshot?.line_name || '线路待配置' }}</strong>
        <span>组织结构</span>
      </div>
      <dl v-if="snapshot" class="site-counts">
        <div><dt>线路设备</dt><dd>{{ lineDevices.length }}</dd></div>
        <div><dt>车站</dt><dd>{{ stationCount }}</dd></div>
        <div><dt>站间区间</dt><dd>{{ intervalCount }}</dd></div>
        <div><dt>车辆段</dt><dd>{{ depotCount }}</dd></div>
        <div><dt>停车场</dt><dd>{{ parkingYardCount }}</dd></div>
        <div><dt>列车</dt><dd>{{ trainCount }}</dd></div>
        <div><dt>关联异常</dt><dd><el-tag :type="snapshot.unresolved_binding_count ? 'warning' : 'info'">{{ snapshot.unresolved_binding_count }}</el-tag></dd></div>
      </dl>
      <el-button :loading="loading" @click="retry++">{{ t('common.refresh', '刷新') }}</el-button>
      <el-button v-if="canWriteOrganization" type="primary" @click="nodeDialog = 'add'">＋ 新增节点</el-button>
      <el-button v-if="canWriteOrganization" @click="assetDialog = 'edit'">批量操作</el-button>
      <el-button @click="openBaseData('overview')">组织设置</el-button>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div v-loading="loading" class="workbench-columns" :class="[navigationCollapsed && 'navigation-collapsed', 'context-' + ((!node && !showUnassociated) || ['station','cocc','bocc'].includes(node?.kind || '') ? 'closed' : contextMode)]">
      <nav class="workbench-column organization" aria-label="组织结构树">
        <header class="navigation-heading">
          <strong v-show="!navigationCollapsed">组织结构导航</strong>
          <div class="navigation-actions">
            <el-button v-if="canWriteOrganization && !navigationCollapsed" size="small" aria-label="新增组织节点" @click="nodeDialog = 'add'">+</el-button>
            <button type="button" class="navigation-toggle" :aria-label="navigationToggleLabel" :title="navigationToggleLabel"
              :aria-expanded="!navigationCollapsed" :aria-controls="navigationTreeId" @click="navigationCollapsed = !navigationCollapsed">
              <el-icon aria-hidden="true"><Expand v-if="navigationCollapsed" /><Fold v-else /></el-icon>
            </button>
          </div>
        </header>
        <div v-show="!navigationCollapsed" :id="navigationTreeId" class="navigation-tree">
          <label class="workbench-search tree-search">
            <span class="visually-hidden">搜索组织树</span>
            <input v-model="search" type="search" placeholder="搜索编号、名称、历史名称或设备">
          </label>
          <button class="tree-root" type="button" :aria-pressed="!node && !showUnassociated" @click="selectNode()">{{ snapshot?.line_name || t('infrastructure.line_overview', '线路概览') }}</button>
          <details v-for="group in filteredGroups" :key="group.name" :open="group.name !== '站间区间' || intervalsExpanded">
            <summary @click="group.name === '站间区间' && toggleIntervals($event)">{{ group.name }} <span>{{ group.items.length }}</span></summary>
            <InfrastructureTreeNode v-for="item in group.items" :key="item.uid" :node="item" :label="nodeLabel(item)" :selected-uid="selectedUid" :selected-device-id="selectedDevice?.device_uuid" :aps="aps"
              :station-workspace="item.uid === node?.uid ? stationWorkspace : undefined" :station-focus-ap-id="stationFocusApId"
              :style="{ marginInlineStart: `${Math.min(group.depth.get(item.uid) ?? 0, 8) * 12}px` }" @node="selectNode" @device="selectDevice" @ap="selectAp" @station-ap="stationFocusApId = $event" @context="openNodeContext" />
            <div v-if="!group.items.length" class="tree-empty">{{ search ? '无匹配节点' : '暂无已配置工程对象' }}</div>
          </details>
          <button v-if="snapshot" class="tree-node unassociated" type="button" :aria-pressed="showUnassociated"
            @click="selectNode('', true)">未关联设备 <span v-if="snapshot.unassociated_device_count">{{ snapshot.unassociated_device_count }}</span></button>
        </div>
      </nav>

      <main class="organization-main" :class="'density-' + density">
        <InfrastructureLineOverview v-if="snapshot && !node && !showUnassociated" :site-id="siteId" :snapshot="snapshot" @station="selectNode" />
        <InfrastructureStationWorkbench v-else-if="node?.kind === 'station'" :site-id="siteId" :node="node" :topology-nodes="snapshot?.nodes || []" :focus-ap-id="stationFocusApId"
          @workspace="stationWorkspace = $event" @refresh="retry++" @station="selectNode($event)" />
        <InfrastructureControlCenterWorkbench v-else-if="node && ['cocc','bocc'].includes(node.kind)" :node="node" :line-name="snapshot?.line_name || ''" @archive="openRoute('device-detail', $event)" />
        <template v-else>
          <div class="node-breadcrumb">
            <span>{{ snapshot?.line_name }}</span><b>/</b>
            <span>{{ node ? selectedNodeKindLabel : showUnassociated ? '待归属设备' : '全线' }}</span><b>/</b>
            <strong>{{ node ? nodeLabel(node) : showUnassociated ? '未关联设备' : '线路概览' }}</strong>
          </div>
          <nav class="node-tabs" aria-label="节点工作区页签">
            <button type="button" :aria-pressed="activeNodeTab === 'devices'" @click="activeNodeTab = 'devices'">设备列表</button>
            <button type="button" :aria-pressed="activeNodeTab === 'node-info'" @click="activeNodeTab = 'node-info'">节点信息</button>
            <button type="button" :aria-pressed="activeNodeTab === 'engineering'" @click="activeNodeTab = 'engineering'">工程属性</button>
            <button type="button" :aria-pressed="activeNodeTab === 'relations'" @click="activeNodeTab = 'relations'">关联关系</button>
            <button type="button" :aria-pressed="activeNodeTab === 'history'" @click="activeNodeTab = 'history'">变更历史</button>
          </nav>

          <section v-show="activeNodeTab === 'devices'" class="tab-workspace devices-workspace" aria-label="设备列表">
            <div v-if="snapshot" class="overview-cards">
              <button type="button"><span>设备总数</span><strong>{{ scopedDevices.length }}</strong></button>
              <button type="button"><span>交换机</span><strong>{{ switchCount }}</strong></button>
              <button type="button"><span>静态 AP 拓扑</span><strong>{{ apCount }}</strong></button>
              <button type="button"><span>其他设备</span><strong>{{ otherDeviceCount }}</strong></button>
            </div>
            <div class="list-toolbar">
              <label class="device-search"><span class="visually-hidden">搜索当前节点设备</span><input v-model="search" type="search" placeholder="搜索设备名称、IP、MAC"></label>
              <el-select v-model="density" class="kind-filter" aria-label="表格密度">
                <el-option value="compact" label="紧凑" /><el-option value="normal" label="标准" /><el-option value="comfortable" label="舒展" />
              </el-select>
              <NcMultiValueFilter v-model="phaseFilters" :options="['phase_1','phase_2','phase_3','other','unspecified']"
                :labels="{ phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }" placeholder="全部建设阶段" />
              <NcMultiValueFilter v-model="debuggingFilters" :options="['included','excluded','unspecified']"
                :labels="{ included: '参与调试', excluded: '不参与调试', unspecified: '未指定' }" placeholder="全部调试状态" />
              <NcMultiValueFilter v-model="collectionFilters" :options="['included','excluded']"
                :labels="{ included: '参与收集', excluded: '不参与收集' }" placeholder="全部收集范围" />
              <el-button v-if="canMaintainDevices && selectedRows.length" @click="openMaintenance(selectedRows)">批量设置（{{ selectedRows.length }}）</el-button>
            </div>
            <div class="organization-table">
              <NcDataTable table-id="organization-devices" route-key="/rail-transit/infrastructure"
                :data="pagedDevices" :columns="deviceColumns" :compact="density === 'compact'" row-key="device_uuid"
                height="100%" @row-dblclick="selectDevice" @selection-change="selectedRows = $event" @sort-change="updateSort">
                <template #cell-name="{ row }"><button class="tree-node" type="button" @click="selectDevice(row)">{{ row.name }}</button></template>
                <template #cell-actions="{ row }">
                  <el-button link type="primary" @click="selectDevice(row)">详情</el-button>
                  <el-button v-if="isFeatureEnabled('module.devices')" link type="primary" @click="openRoute('device-detail', row)">档案</el-button>
                  <el-button v-if="isFeatureEnabled('module.console')" link type="primary" @click="openDeviceConsoleTab({ deviceUuid: row.device_uuid, deviceName: row.name, primaryAddress: row.primary_address })">控制台</el-button>
                </template>
              </NcDataTable>
            </div>
            <el-pagination v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="[25, 50, 100]" :total="listTotal" layout="total, sizes, prev, pager, next" />
          </section>

          <section v-show="activeNodeTab === 'node-info'" class="tab-workspace detail-workspace" aria-label="节点信息">
            <header class="tab-heading"><div><h3>{{ node?.name || snapshot?.line_name || '线路概览' }}</h3><p>静态工程节点资料</p></div><el-button v-if="node && canWriteOrganization" @click="editSelectedNode">编辑节点</el-button></header>
            <dl v-if="node" class="node-info-grid"><div v-for="field in fields" :key="field.label"><dt>{{ field.label }}</dt><dd>{{ field.value || '—' }}</dd></div></dl>
            <el-empty v-else description="请选择一个组织节点查看静态资料" />
            <div v-if="node" class="business-links">
              <el-button v-if="['station','depot','parking_yard','section'].includes(node.kind)" @click="openBaseData('stations')">在基础资料中查看站点与区间</el-button>
              <el-button v-if="['station','depot','parking_yard','section'].includes(node.kind)" @click="openBaseData('trackside-ap')">查看静态 AP 拓扑关系</el-button>
            </div>
          </section>

          <section v-show="activeNodeTab === 'engineering'" class="tab-workspace detail-workspace" aria-label="工程属性">
            <header class="tab-heading"><div><h3>设备工程属性</h3><p>建设阶段、参与调试和参与收集直接归属设备，组织关系单独维护</p></div><el-button v-if="canMaintainDevices && scopedDevices.length" type="primary" @click="openMaintenance(selectedRows.length ? selectedRows : scopedDevices)">批量编辑</el-button></header>
            <div class="engineering-summary">
              <article><span>建设阶段</span><strong>{{ node?.construction_stage ? phaseLabels[node.construction_stage] : [...new Set(scopedDevices.flatMap(deviceStages))].map(value => phaseLabels[value] || value).join('、') || '未指定' }}</strong></article>
              <article><span>参与调试</span><strong>{{ node?.debugging_status === 'included' ? '是' : node?.debugging_status === 'excluded' ? '否' : [...new Set(scopedDevices.flatMap(deviceDebuggingStatuses))].map(value => value === 'included' ? '是' : value === 'excluded' ? '否' : '未指定').join('、') || '未指定' }}</strong></article>
              <article><span>参与收集</span><strong>{{ [...new Set(scopedDevices.map(device => device.work_scope_status || 'included'))].map(value => value === 'included' ? '是' : '否').join('、') }}</strong></article>
              <article><span>关联设备</span><strong>{{ scopedDevices.length }}</strong></article>
            </div>
            <div class="engineering-device-list"><article v-for="device in scopedDevices" :key="device.device_uuid"><button type="button" @click="selectDevice(device)">{{ device.name }}</button><span>{{ deviceStageText(device) }}</span><span>{{ deviceDebuggingText(device) }}</span><span>{{ deviceCollectionText(device) }}</span><el-button v-if="canMaintainDevices" link type="primary" @click="openMaintenance([device])">编辑</el-button></article><el-empty v-if="!scopedDevices.length" description="当前节点没有关联设备" /></div>
          </section>

          <section v-show="activeNodeTab === 'relations'" class="tab-workspace detail-workspace" aria-label="关联关系">
            <header class="tab-heading"><div><h3>关联关系</h3><p>维护设备、工程项目和组织节点之间的稳定关系</p></div><el-button v-if="node && canWriteOrganization" @click="assetDialog = 'edit'">管理关联设备</el-button></header>
            <RelationshipEditor v-if="node && node.kind !== 'section'" :key="node.uid" :site-id="siteId" :entity-uid="node.uid" :entity-kind="node.kind" :entity-name="node.name" @busy-change="relationshipSaving=$event" @dirty-change="relationshipDirty=$event" @saved="retry++" />
            <el-empty v-else :description="node?.kind === 'section' ? '区间关系由站点与区间基础资料维护' : '请选择一个组织节点'" />
          </section>

          <section v-show="activeNodeTab === 'history'" class="tab-workspace detail-workspace" aria-label="变更历史">
            <header class="tab-heading"><div><h3>变更历史</h3><p>保留节点、归属和工程属性的审计轨迹</p></div></header>
            <el-skeleton v-if="nodeHistoryLoading" :rows="5" animated />
            <ul v-else-if="nodeHistory.length" class="history-timeline"><li v-for="item in nodeHistory" :key="item.event_id"><i /><div><strong>{{ item.action }}</strong><p>{{ item.reason || item.relationship_type }}</p><time>{{ item.changed_at }}</time></div></li></ul>
            <el-empty v-else description="暂无变更记录" />
            <section v-if="historyNames.length" class="name-history-block"><h4>名称历史</h4><ul><li v-for="(alias, index) in historyNames" :key="index">{{ alias.name }}<span v-if="alias.valid_from || alias.valid_to"> · {{ alias.valid_from || '起始未知' }} 至 {{ alias.valid_to || '当前' }}</span></li></ul></section>
          </section>
        </template>
      </main>

      <ContextPanel v-if="(!node && showUnassociated) || (node && !['station','cocc','bocc'].includes(node.kind))" v-model:mode="contextMode" class="organization-context"
        :title="selectedAp ? t('infrastructure.ap_details', 'AP 详情') : selectedDevice ? t('infrastructure.device_details', '设备详情') : '节点属性'"
        :kind="selectedAp ? 'ap' : selectedDevice ? 'device' : 'node'">
      <div class="workbench-column node-content">
        <h3 class="selected-node">{{ selectedDevice?.name || (node ? nodeLabel(node) : '') || (showUnassociated ? '未关联设备' : snapshot?.line_name) }}</h3>
        <template v-if="node && !selectedDevice">
          <dl class="node-facts">
            <div v-for="field in fields" :key="field.label"><dt>{{ t(`infrastructure.field.${field.label}`, field.label) }}</dt><dd><template v-if="node.kind === 'train' && field.label.startsWith('MR-') && devices.some(device => device.role === field.label)"><button v-for="device in devices.filter(device => device.role === field.label)" :key="device.device_uuid" class="device-link" type="button" @click="selectDevice(device)">{{ device.name }}</button></template><template v-else>{{ t(`infrastructure.value.${field.value}`, field.value) }}</template></dd></div>
          </dl>
          <div class="business-links">
            <el-button v-if="node.kind === 'depot' || node.kind === 'parking_yard' || node.kind === 'section'" size="small" @click="openBaseData('stations')">站点与区间</el-button>
            <el-button v-if="node.kind === 'depot' || node.kind === 'parking_yard' || node.kind === 'section'" size="small" @click="openBaseData('trackside-ap')">静态 AP 拓扑</el-button>
            <el-button v-if="node.kind === 'depot' || node.kind === 'parking_yard'" size="small" @click="openBaseData('trackside-ap-planning')">AP 规划</el-button>
          </div>
          <p v-if="['station','depot','parking_yard'].includes(node.kind)" class="empty-state">{{ t('infrastructure.switch_ap', '交换机关联 AP') }} · {{ nodeApLoading ? t('infrastructure.querying', '查询中') : nodeApFailed ? t('infrastructure.query_failed', '查询失败') : nodeApCount ?? t('infrastructure.count_unconfirmed', '数量未确认') }}</p>
          <details v-if="historyNames.length" class="node-section name-history">
            <summary>{{ t('infrastructure.name_history', '名称历史') }}</summary>
            <ul><li v-for="(alias, index) in historyNames" :key="index">{{ alias.name }}<span v-if="alias.valid_from || alias.valid_to"> · {{ alias.valid_from || '起始未知' }} 至 {{ alias.valid_to || '当前' }}</span></li></ul>
          </details>
          <details v-if="nodeHistoryLoading || nodeHistory.length" class="node-section change-history">
            <summary>变更历史</summary>
            <p v-if="nodeHistoryLoading" class="empty-state">正在读取历史记录</p>
            <ul v-else class="history-list"><li v-for="item in nodeHistory" :key="item.event_id"><strong>{{ item.action }}</strong><span>{{ item.reason || item.relationship_type }}</span><time>{{ item.changed_at }}</time></li></ul>
          </details>
          <details v-if="node.kind !== 'section'" class="node-section engineering-relations">
            <summary>{{ t('infrastructure.relationships', '工程关系') }}</summary>
            <RelationshipEditor :key="node.uid" :site-id="siteId" :entity-uid="node.uid" :entity-kind="node.kind" :entity-name="node.name" @busy-change="relationshipSaving=$event" @dirty-change="relationshipDirty=$event" @saved="retry++" />
          </details>
        </template>
        <template v-if="selectedDevice">
          <p v-if="deviceQueryFailed" class="empty-state">{{ t('infrastructure.device_query_failed', '设备工程信息查询失败') }}</p>
          <dl class="node-facts">
            <div v-if="selectedDevice.primary_address"><dt>管理 IP</dt><dd>{{ selectedDevice.primary_address }}</dd></div>
            <div><dt>建设阶段</dt><dd>{{ deviceStageText(selectedDevice) }}</dd></div>
            <div><dt>参与调试</dt><dd>{{ deviceDebuggingText(selectedDevice) }}</dd></div>
            <div><dt>参与收集</dt><dd>{{ deviceCollectionText(selectedDevice) }}</dd></div>
            <div v-if="deviceOverview?.model"><dt>{{ t('infrastructure.model', '设备型号') }}</dt><dd>{{ deviceOverview.model }}</dd></div>
            <div v-if="node"><dt>{{ t('infrastructure.owner', '工程节点') }}</dt><dd>{{ node.name }}</dd></div>
            <div v-if="deviceOverview?.engineering_context?.physical_location"><dt>{{ t('infrastructure.location', '安装位置') }}</dt><dd>{{ deviceOverview.engineering_context.physical_location }}</dd></div>
          </dl>
          <el-button v-if="canMaintainDevices" size="small" @click="openMaintenance([selectedDevice])">编辑工程属性</el-button>
          <details class="node-section engineering-relations">
            <summary>{{ t('infrastructure.relationships', '工程关系') }}</summary>
            <el-select v-if="showUnassociated && selectedDevice.device_role !== 'wireless_controller'" :model-value="relationshipNodeUid" :placeholder="t('infrastructure.select_engineering_node', '选择工程节点')" @update:model-value="selectRelationshipNode">
              <el-option v-for="item in snapshot?.nodes.filter(candidate => candidate.kind !== 'section')" :key="item.uid" :value="item.uid" :label="nodeLabel(item)" />
            </el-select>
            <RelationshipEditor v-if="relationshipNode || selectedDevice.device_role === 'wireless_controller'" :key="`${selectedDevice.device_uuid}:${relationshipNode?.uid || ''}`" :site-id="siteId" :entity-uid="selectedDevice.device_role === 'wireless_controller' ? selectedDevice.device_uuid : relationshipNode!.uid" :entity-kind="selectedDevice.device_role === 'wireless_controller' ? 'ac' : relationshipNode!.kind" :entity-name="selectedDevice.device_role === 'wireless_controller' ? selectedDevice.name : relationshipNode!.name" @busy-change="relationshipSaving=$event" @dirty-change="relationshipDirty=$event" @saved="retry++" />
          </details>
        </template>
        <section v-if="(node || showUnassociated) && !selectedDevice && node?.kind !== 'train'" class="node-section">
          <h4>{{ showUnassociated ? '设备' : '关联设备' }}</h4>
          <ul v-if="devices.length" class="device-links">
            <li v-for="device in devices" :key="device.device_uuid">
              <button type="button" class="device-link" @click="selectDevice(device)">
                <strong>{{ device.name }}</strong><span v-if="device.role !== device.name">{{ device.role || device.device_type }}</span>
              </button>
            </li>
          </ul>
          <p v-else class="empty-state">{{ showUnassociated ? '没有未关联设备' : '工程关联待配置' }}</p>
        </section>
        <dl v-if="!node && !showUnassociated && !selectedDevice && snapshot" class="node-facts">
          <div><dt>线路设备</dt><dd>{{ lineDevices.length }}</dd></div>
          <div><dt>车站</dt><dd>{{ stationCount }}</dd></div>
          <div><dt>列车</dt><dd>{{ trainCount }}</dd></div>
        </dl>
        <section v-if="selectedDevice?.device_role === 'switch' && isFeatureEnabled('module.trackside_ap')" class="node-section" aria-label="交换机下挂 AP">
          <h4>{{ t('infrastructure.switch_ap', '交换机关联 AP') }} <span v-if="aps && !aps.partial_data && !aps.unavailable_sources?.length">{{ aps.total }}</span>
            <el-button link type="primary" @click="openBaseData('trackside-ap')">基础资料</el-button>
          </h4>
          <p v-if="apLoading" class="empty-state">正在读取 LLDP 与 AP Identity</p>
          <p v-else-if="apUnavailable" class="empty-state">当前关联数据不可用</p>
          <p v-else-if="aps?.partial_data || aps?.unavailable_sources?.length" class="empty-state">{{ t('infrastructure.ap_partial', '关联查询不完整，数量未确认') }}</p>
          <p v-if="!apLoading && !apUnavailable && !aps?.partial_data && !aps?.unavailable_sources?.length && !aps?.items.length" class="empty-state">暂无经 LLDP 与 AP Identity 确认的接入</p>
          <ul v-if="aps?.items.length" class="ap-links">
            <li v-for="ap in aps?.items" :key="ap.row_id">
              <button type="button" class="device-link" @click="selectAp(ap)">{{ ap.ap_name || t('infrastructure.identity_unconfirmed', '身份未确认') }}</button><span>{{ ap.interface_name || '端口未知' }}</span>
              <span>{{ ap.link_status || '状态未知' }}</span>
            </li>
          </ul>
          <el-pagination v-if="aps && aps.total > aps.page_size" v-model:current-page="apPage" small
            layout="prev, pager, next" :page-size="aps.page_size" :total="aps.total" />
        </section>
        <section v-if="relatedTasks.length && isFeatureEnabled('module.task_center')" class="node-section">
          <h4>{{ t('infrastructure.related_tasks', '相关任务') }}</h4>
          <el-button v-for="task in relatedTasks" :key="task.id" link type="primary" @click="workspace.openOrActivateRoute('/tasks?task_id=' + encodeURIComponent(task.id))">{{ task.name || '未命名任务' }}</el-button>
        </section>
      </div>
      <div v-if="selectedDevice" class="workbench-column device-content" aria-label="设备详情">
        <DeviceDetailPanel v-if="selectedDevice" v-show="!selectedAp" :key="selectedDevice.device_uuid" :device-uuid="selectedDevice.device_uuid" mode="page" />
        <section v-if="selectedAp" class="ap-engineering-detail">
          <h3>{{ selectedAp.ap_name || t('infrastructure.identity_unconfirmed', '身份未确认') }}</h3>
          <dl class="node-facts">
            <div v-if="selectedAp.interface_name"><dt>{{ t('infrastructure.port', '交换机端口') }}</dt><dd>{{ selectedAp.interface_name }}</dd></div>
            <div><dt>{{ t('infrastructure.identity', 'AP 身份') }}</dt><dd>{{ selectedAp.identity_match_status || t('infrastructure.identity_unconfirmed', '身份未确认') }}</dd></div>
            <div v-if="selectedAp.primary_reason_label"><dt>{{ t('infrastructure.reason', '原因') }}</dt><dd>{{ selectedAp.primary_reason_label }}</dd></div>
            <div v-if="selectedAp.link_status"><dt>{{ t('infrastructure.link', '链路状态') }}</dt><dd>{{ selectedAp.link_status }}</dd></div>
          </dl>
          <el-button @click="selectedAp = undefined">{{ t('infrastructure.back_device', '返回设备详情') }}</el-button>
        </section>
      </div>
      </ContextPanel>
    </div>
    <DeviceArchiveMaintenanceDialog
      v-if="engineeringMaintenanceVisible"
      v-model="engineeringMaintenanceVisible"
      mode="batch"
      group="engineering"
      engineering-only
      :device-uuids="engineeringMaintenanceTargets.map(device => device.device_uuid)"
      :selected-devices="engineeringMaintenanceTargets"
      :categories="[]"
      :vendors="[]"
      @saved="engineeringMaintenanceVisible = false; engineeringMaintenanceTargets = []; retry++"
    />
    <OrganizationAssetsDialog v-if="assetDialog && snapshot" :key="siteId" :site-id="siteId" :nodes="snapshot.nodes"
      :current-uid="node?.uid ?? ''" :add="assetDialog === 'add'" :initial-device-uuids="assetTargets"
      @close="assetDialog = undefined; assetTargets = []" @saved="assetDialog = undefined; assetTargets = []; retry++" />
    <OrganizationNodeDialog v-if="nodeDialog && snapshot" :key="siteId" :site-id="siteId" :nodes="snapshot.nodes"
      :current="node" :editing="nodeDialog === 'edit'" @close="nodeDialog = undefined"
      @saved="uid => { nodeDialog = undefined; void selectNode(uid); retry++ }" />
    <NcContextMenu v-if="contextMenu" :x="contextMenu.x" :y="contextMenu.y" :label="`${contextMenu.node.name} 节点操作`" focus-on-open @dismiss="contextMenu = undefined">
      <button type="button" @click="runNodeAction('details')">查看详情</button>
      <button v-if="!['section','train'].includes(contextMenu.node.kind) && contextMenu.node.source === 'engineering' && canWriteOrganization" type="button" @click="runNodeAction('edit')">编辑节点属性</button>
      <button v-if="!['section','train'].includes(contextMenu.node.kind) && contextMenu.node.source === 'engineering' && canWriteOrganization" type="button" @click="runNodeAction('rename')">重命名</button>
      <button v-if="!['section','train'].includes(contextMenu.node.kind) && canWriteOrganization" type="button" @click="runNodeAction('add-child')">添加下级节点</button>
      <button v-if="contextMenu.node.kind !== 'section' && canWriteOrganization" type="button" @click="runNodeAction('devices')">管理关联设备</button>
      <button v-if="contextMenu.node.kind !== 'section' && canWriteOrganization" type="button" @click="runNodeAction('engineering')">批量设置工程属性</button>
      <button v-if="contextMenu.node.kind !== 'section' && canWriteOrganization" type="button" @click="runNodeAction('move')">调整组织归属</button>
      <button type="button" @click="runNodeAction('history')">查看变更历史</button>
      <div v-if="governableNode(contextMenu.node)" role="separator" />
      <button v-if="governableNode(contextMenu.node)" type="button" @click="runNodeAction('merge')">合并节点</button>
      <button v-if="governableNode(contextMenu.node)" class="danger" type="button" @click="runNodeAction('delete')">删除节点</button>
    </NcContextMenu>
    <el-dialog v-model="deletePreflightDialog" title="节点删除依赖预检" width="min(760px, 96vw)" :close-on-click-modal="false">
      <template v-if="deletePreflight">
        <dl class="preflight-summary">
          <div><dt>节点</dt><dd>{{ deletePreflight.node_name }}</dd></div>
          <div><dt>编号</dt><dd>{{ deletePreflight.node_code || '未设置' }}</dd></div>
          <div><dt>类型</dt><dd>{{ kindOptions.find(([kind]) => kind === deletePreflight?.node_type)?.[1] || deletePreflight.node_type }}</dd></div>
          <div><dt>预检状态</dt><dd><el-tag :type="deletePreflight.status === 'CAN_DELETE' ? 'success' : deletePreflight.status === 'REQUIRES_MERGE' ? 'warning' : 'danger'">{{ deletePreflight.status }}</el-tag></dd></div>
        </dl>
        <el-alert v-if="deletePreflight.status === 'BLOCKED'" type="error" title="存在未知依赖、身份冲突或线路端点保护，当前禁止删除。" :closable="false" />
        <el-alert v-else-if="deletePreflight.status === 'REQUIRES_MERGE'" type="warning" title="请先调整设备工程归属或将节点合并到其他合法工程节点。" :closable="false" />
        <el-alert v-else type="success" title="当前没有剩余引用，可以物理删除节点。" :closable="false" />
        <section v-for="dependency in deletePreflight.dependencies" :key="dependency.kind" class="dependency-group">
          <h4>{{ dependency.label }} <el-tag size="small">{{ dependency.count }}</el-tag></h4>
          <ul v-if="dependency.details.length" class="dependency-list">
            <li v-for="item in dependency.details" :key="`${dependency.kind}:${item.item_id || item.label}`">
              <span><strong>{{ item.device_name || item.label }}</strong><small>{{ item.source }}</small></span>
              <span v-if="item.device_uuid" class="dependency-actions">
                <el-button link type="primary" @click="openDependencyArchive(item)">设备档案</el-button>
                <el-button v-if="dependency.kind === 'device_station_field'" link type="primary" @click="beginDeviceReassignment(item)">调整归属</el-button>
              </span>
            </li>
          </ul>
          <p v-else class="empty-state">{{ dependency.items.join('、') || '依赖明细不可用' }}</p>
        </section>
        <el-form v-if="reassignDependency" class="reassign-form" label-width="96px">
          <el-form-item label="待调整设备"><strong>{{ reassignDependency.device_name || reassignDependency.label }}</strong></el-form-item>
          <el-form-item label="目标节点">
            <el-select v-model="reassignTarget" filterable placeholder="选择同类型正式工程节点">
              <el-option v-for="item in snapshot?.nodes.filter(item => item.uid !== deleteSource?.uid && item.kind === deleteSource?.kind && item.station)" :key="item.uid" :label="nodeLabel(item)" :value="item.uid" />
            </el-select>
          </el-form-item>
          <el-form-item><el-button :disabled="!reassignTarget" :loading="operationBusy" type="primary" @click="confirmDeviceReassignment">保存归属并重新预检</el-button><el-button @click="reassignDependency = undefined">取消</el-button></el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button :loading="operationBusy" @click="refreshDeletionPreflight">重新预检</el-button>
        <el-button @click="deletePreflightDialog = false">关闭</el-button>
        <el-button v-if="deletePreflight?.status === 'REQUIRES_MERGE'" type="primary" :disabled="operationBusy" @click="consolidateFromPreflight">合并到其他节点</el-button>
        <el-button v-if="deletePreflight?.can_delete" type="danger" :loading="operationBusy" @click="confirmPhysicalDelete">物理删除节点</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="mergeDialog" title="合并组织节点" width="min(620px, 95vw)" :close-on-click-modal="false">
      <p v-if="mergeSource">将“{{ nodeLabel(mergeSource) }}”的当前关系迁移到目标节点；源节点会物理删除，历史记录保留为审计信息。</p>
      <el-alert v-if="mergePreflight?.dependencies.length" type="warning" :title="dependencyMessage(mergePreflight)" :closable="false" />
      <el-form label-width="90px">
        <el-form-item label="目标节点">
          <el-select v-model="mergeTarget" filterable placeholder="选择相同类型节点">
            <el-option v-for="item in snapshot?.nodes.filter(item => item.uid !== mergeSource?.uid && item.kind === mergeSource?.kind && (!mergeSource?.station || item.station))" :key="item.uid" :label="nodeLabel(item)" :value="item.uid" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer><el-button :disabled="operationBusy" @click="mergeDialog = false">取消</el-button><el-button type="primary" :disabled="!mergeTarget" :loading="operationBusy" @click="confirmConsolidation">预检通过并合并</el-button></template>
    </el-dialog>
  </section>
</template>

<style scoped>
.infrastructure-workbench { container-type: inline-size; display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; gap: 8px; }
.workbench-header { display: flex; flex: none; flex-wrap: wrap; align-items: center; gap: 8px 10px; min-height: 42px; }
.site-title { display: flex; align-items: center; gap: 12px; min-width: 0; flex: 1 1 180px; }
.site-title strong { flex: none; }
.selected-node { overflow-wrap: anywhere; }
.preflight-summary { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 18px; margin: 0 0 12px; }
.preflight-summary div { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: 8px; }
.preflight-summary dt { color: var(--nc-text-secondary); }
.preflight-summary dd { margin: 0; overflow-wrap: anywhere; }
.dependency-group { margin-top: 12px; }
.dependency-group h4 { display: flex; align-items: center; gap: 8px; margin: 0 0 6px; }
.dependency-list { display: grid; gap: 5px; padding: 0; margin: 0; list-style: none; }
.dependency-list li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 9px; background: var(--nc-bg-page); border-radius: 5px; }
.dependency-list li > span:first-child { display: grid; gap: 2px; }
.dependency-list small { color: var(--nc-text-secondary); }
.dependency-actions { display: flex; gap: 4px; }
.reassign-form { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--nc-border); }

.site-title span, .site-counts dt, .empty-state, .tree-empty { color: var(--nc-text-secondary); font-size: 12px; }
.site-title strong { font-size: 16px; }
.site-counts { display: flex; flex-wrap: wrap; gap: 8px 14px; margin: 0; }
.site-counts > div { display: flex; align-items: baseline; gap: 5px; white-space: nowrap; }
.site-counts dd { margin: 0; font-weight: 650; }
.workbench-search { flex: 0 1 268px; min-width: 180px; }
.workbench-search input { width: 100%; min-height: 32px; padding: 0 10px; color: var(--nc-text-primary); background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 6px; }
.compact-switch { display: none; }
.compact-switch button { padding: 5px 10px; color: inherit; background: transparent; border: 1px solid var(--nc-border); border-radius: 5px; cursor: pointer; }
.compact-switch button:disabled { color: var(--nc-text-secondary); cursor: default; }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.workbench-columns { --organization-width: clamp(280px, 16cqw, 356px); position: relative; display: grid; flex: 1; grid-template-columns: var(--organization-width) minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); min-width: 0; min-height: 0; gap: var(--nc-space-2); overflow: hidden; }
.workbench-columns.navigation-collapsed { --organization-width: 44px; }
.organization, .organization-main { background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 8px; }
.navigation-heading, .list-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.workbench-column.organization { display: flex; flex-direction: column; overflow: hidden; }
.navigation-heading { flex: none; margin: 8px 0 2px; }
.navigation-actions { display: flex; align-items: center; gap: 6px; }
.navigation-toggle { display: grid; width: 28px; height: 24px; place-items: center; padding: 0; color: inherit; background: transparent; border: 1px solid var(--nc-border); border-radius: 4px; cursor: pointer; }
.navigation-toggle:hover { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.navigation-toggle:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 1px; }
.navigation-tree { flex: 1; min-height: 0; overflow: auto; overscroll-behavior: contain; }
.navigation-collapsed .organization { align-items: center; padding: 6px; }
.navigation-collapsed .navigation-heading { margin: 0; }
.navigation-tabs { display: grid; grid-template-columns: 1fr 1fr; margin: -12px -12px 10px; border-bottom: 1px solid var(--nc-border); }
.navigation-tabs button { padding: 11px 8px; color: var(--nc-text-secondary); background: transparent; border: 0; border-bottom: 2px solid transparent; cursor: pointer; }
.navigation-tabs button.active { color: var(--el-color-primary); border-bottom-color: var(--el-color-primary); }
.organization-main { display: flex; flex-direction: column; min-width: 0; min-height: 0; gap: var(--nc-space-2); padding: var(--nc-space-3); }
.organization-table { flex: 1; min-height: 0; }
.organization-context { min-width: 0; border: 1px solid var(--nc-border); border-radius: 8px; box-shadow: var(--nc-shadow-sidebar); }
.node-breadcrumb { display: flex; flex: none; align-items: center; gap: 8px; min-height: 24px; color: var(--nc-text-secondary); font-size: 12px; }
.node-breadcrumb b { color: var(--nc-border-strong); font-weight: 400; }
.node-breadcrumb strong { color: var(--nc-text-primary); }
.node-tabs { display: flex; flex: none; gap: 24px; min-height: 38px; padding: 0 4px; border-bottom: 1px solid var(--nc-border); }
.node-tabs button { position: relative; padding: 0 2px 10px; color: var(--nc-text-secondary); background: transparent; border: 0; cursor: pointer; }
.node-tabs button[aria-pressed="true"] { color: var(--el-color-primary); background: transparent; }
.node-tabs button[aria-pressed="true"]::after { position: absolute; right: 0; bottom: -1px; left: 0; height: 2px; background: var(--el-color-primary); content: ''; }
.tab-workspace { min-width: 0; min-height: 0; flex: 1; }
.devices-workspace { display: flex; flex-direction: column; gap: var(--nc-space-2); }
.detail-workspace { padding: 8px 4px 4px; overflow: auto; }
.overview-cards { display: grid; grid-template-columns: repeat(4, minmax(110px, 1fr)); gap: var(--nc-space-2); }
.overview-cards button { display: grid; min-height: 72px; gap: 3px; padding: 12px 16px; text-align: start; background: var(--nc-bg-page); border: 1px solid var(--nc-border); border-radius: 7px; color: var(--nc-text-primary); cursor: default; }
.overview-cards button:hover { border-color: var(--nc-primary); }
.overview-cards span { color: var(--nc-text-secondary); }
.overview-cards strong { font-size: var(--nc-font-size-title); }
.list-toolbar { justify-content: flex-start; }
.device-search { min-width: 230px; flex: 1 1 260px; }
.device-search input { width: 100%; min-height: 32px; padding: 0 10px; color: var(--nc-text-primary); background: var(--nc-bg-page); border: 1px solid var(--nc-border); border-radius: 6px; }
.tab-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.tab-heading h3, .tab-heading p { margin: 0; }
.tab-heading p { margin-top: 5px; color: var(--nc-text-secondary); font-size: 12px; }
.node-info-grid { display: grid; grid-template-columns: repeat(2, minmax(220px, 1fr)); gap: 1px; overflow: hidden; margin: 0 0 18px; background: var(--nc-border); border: 1px solid var(--nc-border); border-radius: 8px; }
.node-info-grid div { display: grid; grid-template-columns: 110px minmax(0, 1fr); gap: 12px; min-height: 46px; padding: 12px 14px; background: var(--nc-bg-panel); }
.node-info-grid dt { color: var(--nc-text-secondary); }
.node-info-grid dd { margin: 0; overflow-wrap: anywhere; }
.engineering-summary { display: grid; grid-template-columns: repeat(3, minmax(150px, 1fr)); gap: 10px; margin-bottom: 14px; }
.engineering-summary article { display: grid; gap: 7px; padding: 14px 16px; background: var(--nc-bg-page); border: 1px solid var(--nc-border); border-radius: 7px; }
.engineering-summary span, .engineering-device-list span { color: var(--nc-text-secondary); font-size: 12px; }
.engineering-device-list { display: grid; border: 1px solid var(--nc-border); border-radius: 7px; }
.engineering-device-list article { display: grid; grid-template-columns: minmax(180px, 1fr) 120px 120px 120px auto; align-items: center; gap: 12px; min-height: 46px; padding: 8px 12px; border-bottom: 1px solid var(--nc-divider); }
.engineering-device-list article:last-of-type { border-bottom: 0; }
.engineering-device-list article > button { overflow: hidden; color: var(--el-color-primary); text-align: left; text-overflow: ellipsis; white-space: nowrap; background: transparent; border: 0; cursor: pointer; }
.history-timeline { display: grid; gap: 0; padding: 0; margin: 0; list-style: none; }
.history-timeline li { display: grid; grid-template-columns: 18px minmax(0, 1fr); gap: 12px; min-height: 72px; }
.history-timeline i { position: relative; width: 9px; height: 9px; margin-top: 5px; background: var(--el-color-primary); border-radius: 50%; }
.history-timeline i::after { position: absolute; top: 12px; bottom: -58px; left: 4px; width: 1px; background: var(--nc-border); content: ''; }
.history-timeline li:last-child i::after { display: none; }
.history-timeline p { margin: 5px 0; color: var(--nc-text-secondary); }
.history-timeline time { color: var(--nc-text-secondary); font-size: 12px; }
.name-history-block { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--nc-border); }
.density-comfortable :deep(.el-table__cell) { padding-block: 10px; }
.workbench-column { min-width: 0; min-height: 0; padding: 12px; overflow: auto; overscroll-behavior: contain; }
.workbench-column + .workbench-column { border-left: 1px solid var(--nc-border); }
.organization details { margin: 6px 0 10px; }
.node-section > summary { cursor: pointer; font-weight: 600; margin-bottom: 8px; }
.organization summary { padding: 6px; cursor: pointer; font-weight: 600; }
.organization summary span, .unassociated span { color: var(--nc-text-secondary); font-weight: 400; }
.resource-entry span { float: right; color: var(--nc-text-secondary); font-size: 12px; }
.tree-root, .tree-node, .device-link { display: block; width: 100%; padding: 7px 9px; color: inherit; text-align: left; background: transparent; border: 0; border-radius: 5px; cursor: pointer; }
.tree-root { font-weight: 650; }
.tree-node { padding-left: 16px; }
.tree-label { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.tree-devices, .tree-aps { list-style: none; padding-left: 17px; margin: 0; }
.tree-aps { font-size: 12px; color: var(--nc-text-secondary); }
.tree-empty { padding: 3px 16px; }
.tree-root:hover, .tree-node:hover, .device-link:hover, button[aria-pressed="true"] { background: var(--el-color-primary-light-9); }
button[aria-pressed="true"] { color: var(--el-color-primary); }
.section-heading, .device-link, .ap-links li { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.section-heading h3, .device-content h3 { margin: 0 0 8px; font-size: 16px; overflow-wrap: anywhere; }
.node-facts { display: grid; gap: 6px; margin: 8px 0 12px; }
.node-facts div { display: grid; grid-template-columns: 80px minmax(0, 1fr); gap: 8px; }
.node-facts dt, .device-link span, .ap-links span { color: var(--nc-text-secondary); }
.node-facts dd { margin: 0; overflow-wrap: anywhere; }
.node-section { border-top: 1px solid var(--nc-border); padding-top: 10px; margin-top: 12px; }
.node-section h4 { font-size: 14px; margin: 0 0 8px; }
.business-links { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.device-links, .ap-links { list-style: none; padding: 0; margin: 0; }
.history-list { display: grid; gap: 8px; padding: 0; margin: 0; list-style: none; }
.history-list li { display: grid; grid-template-columns: 70px minmax(0, 1fr); gap: 2px 8px; }
.history-list time { grid-column: 2; color: var(--nc-text-secondary); font-size: 12px; }
.ap-links li { padding: 6px 0; }
.device-content { display: flex; flex-direction: column; overflow: hidden; }
.device-content :deep(.device-detail-panel) { min-height: 0; flex: 1; height: auto; }
.device-content :deep(.detail-heading > div > p) { display: none; }
.device-content > .relationship-editor { flex: 0 1 auto; overflow: auto; }
.kind-filter { width: 132px; }
.section-heading { flex: 1 1 100%; }
.node-content { flex: none; }
.device-content { min-height: 420px; }
@container (max-width: 740px) {
  .preflight-summary { grid-template-columns: 1fr; }
  .workbench-columns { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(100px, .33fr) minmax(0, 1fr); }
  .workbench-columns.navigation-collapsed { grid-template-rows: auto minmax(0, 1fr); }
  .navigation-collapsed .organization { align-items: flex-start; }
  .site-counts { order: 1; flex-basis: 100%; }
  .overview-cards, .engineering-summary, .node-info-grid { grid-template-columns: 1fr; }
  .node-tabs { gap: 12px; overflow-x: auto; }
}
</style>
