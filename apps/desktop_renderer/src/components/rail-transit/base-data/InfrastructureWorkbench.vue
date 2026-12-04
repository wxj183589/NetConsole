<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ContextPanel from '../../workspace/ContextPanel.vue'
import { useTaskStore } from '../../../stores/tasks'
import { useWorkspaceStore } from '../../../stores/workspace'
import type { InfrastructureNode } from '../../../api/railInfrastructure'

import { storeToRefs } from 'pinia'
import { useRailInfrastructureStore } from '../../../stores/railInfrastructure'
import { t } from '../../../i18n/runtime'
import { useRouter } from 'vue-router'
import { isFeatureEnabled } from '../../../features'
import { ElMessageBox } from 'element-plus'
import DeviceDetailPanel from '../../device-detail/DeviceDetailPanel.vue'
import NcDataTable from '../../table/NcDataTable.vue'
import NcMultiValueFilter from '../../table/NcMultiValueFilter.vue'
import type { NcTableColumn } from '../../table/NcTableColumn'
import { useDeviceConsoleTab } from '../../../composables/useDeviceConsoleTab'
import RelationshipEditor from './RelationshipEditor.vue'
import InfrastructureTreeNode from './InfrastructureTreeNode.vue'
import OrganizationAssetsDialog from './OrganizationAssetsDialog.vue'
import OrganizationNodeDialog from './OrganizationNodeDialog.vue'
import RailTransitBaseDataView from '../../../views/rail-transit/RailTransitBaseDataView.vue'
import { hierarchyGroups, nodeFields, nodeLabel, uniqueDevices } from './infrastructurePresentation'
import { getDeviceOverview } from '../../../api/deviceManagement'
import type { DeviceOverviewResponse } from '../../../types/deviceManagement'
import {
  getInfrastructure,
  getInfrastructureSwitchAps,
  initializeInfrastructure,
  type InfrastructureDevice,
  type InfrastructureSwitchAps,
} from '../../../api/railInfrastructure'

const props = defineProps<{
  siteId: string
  revisionKey?: string
  initialNodeUid?: string
  initialWorkspace?: 'organization' | 'base-data'
}>()
const router = useRouter()
const workspace = useWorkspaceStore()
const taskStore = useTaskStore()
const contextMode = ref<'open' | 'compact' | 'closed'>('closed')
const viewMode = ref<'nodes' | 'devices'>('nodes')
const centerMode = ref<'organization' | 'base-data'>(props.initialWorkspace ?? 'organization')
watch(() => props.initialWorkspace, (value) => {
  centerMode.value = value ?? 'organization'
})
const density = ref<'compact' | 'normal' | 'comfortable'>('normal')
const page = ref(1)
const pageSize = ref(25)
const sort = ref<{ prop: string; order: 'ascending' | 'descending' }>()
const selectedRows = ref<InfrastructureDevice[]>([])
const assetTargets = ref<string[]>([])
const phaseFilters = ref<string[]>([])
const debuggingFilters = ref<string[]>([])
const baseDataWorkspace = ref<InstanceType<typeof RailTransitBaseDataView>>()
const { openDeviceConsoleTab } = useDeviceConsoleTab()
const kindFilter = ref<InfrastructureNode['kind'] | ''>('')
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
const nodeDialog = ref<'add' | 'edit'>()
let restoredSite = ''

const node = computed(() => snapshot.value?.nodes.find((item) => item.uid === selectedUid.value))
const depotCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'depot' || item.kind === 'parking_yard').length ?? 0)
const stationCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'station').length ?? 0)
const trainCount = computed(() => snapshot.value?.nodes.filter((item) => item.kind === 'train').length ?? 0)
const filteredGroups = computed(() => hierarchyGroups(snapshot.value, search.value).map(group => ({
  ...group, items: kindFilter.value ? group.items.filter(item => item.kind === kindFilter.value) : group.items,
})).filter(group => !kindFilter.value || group.items.length))
const relatedTasks = computed(() => {
  const deviceIds = new Set(selectedDevice.value ? [selectedDevice.value.device_uuid] : node.value?.devices.map(device => device.device_uuid))
  return taskStore.tasks.filter(task => deviceIds.has(task.device_id)).slice(0, 8)
})
const fields = computed(() => {
  if (!node.value) return []
  const values = nodeFields(node.value)
  const section = node.value.kind === 'section' ? node.value.sections[0] : undefined
  if (section?.start_station) values.push({ label: '起始车站', value: section.start_station })
  if (section?.end_station) values.push({ label: '终止车站', value: section.end_station })
  if (snapshot.value?.line_name) values.push({ label: '所属线路', value: snapshot.value.line_name })
  return values
})
const devices = computed(() => uniqueDevices((showUnassociated.value ? snapshot.value?.unassociated_devices : node.value?.devices) ?? []))
const lineDevices = computed(() => uniqueDevices(snapshot.value?.nodes.flatMap(item => item.devices) ?? []))
function deviceStages(item: InfrastructureDevice): string[] {
  return item.engineering_properties?.map(property => property.construction_stage) ?? []
}
function deviceDebuggingStatuses(item: InfrastructureDevice): string[] {
  return item.engineering_properties?.map(property => property.debugging_status) ?? []
}
function deviceStageText(item: InfrastructureDevice): string {
  return [...new Set(deviceStages(item))].map(value => phaseLabels[value] || value).join('、') || '未指定'
}
function deviceDebuggingText(item: InfrastructureDevice): string {
  const labels: Record<string, string> = { included: '是', excluded: '否', unspecified: '未指定' }
  return [...new Set(deviceDebuggingStatuses(item))].map(value => labels[value] || value).join('、') || '未指定'
}
const deviceRows = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  const scope = node.value || showUnassociated.value ? devices.value : lineDevices.value
  return scope.filter(item => [item.name, item.device_type, item.role, item.vendor, item.primary_address].some(value => value?.toLocaleLowerCase().includes(query))
    && (!phaseFilters.value.length || deviceStages(item).some(value => phaseFilters.value.includes(value)))
    && (!debuggingFilters.value.length || deviceDebuggingStatuses(item).some(value => debuggingFilters.value.includes(value))))
})
const nodeRows = computed(() => filteredGroups.value.flatMap(group => group.items.map(item => ({
  ...item,
  depth: group.depth.get(item.uid) ?? 0,
  kindLabel: kindOptions.find(([kind]) => kind === item.kind)?.[1] ?? item.kind,
  count: uniqueDevices(item.devices).length,
  projectText: item.projects.map(project => project.name).filter(Boolean).join('、'),
  phaseText: [...new Set(item.projects.map(project => project.stage).filter(Boolean))].join('、'),
}))))
type NodeRow = (typeof nodeRows.value)[number]
const nodeColumns: NcTableColumn<NodeRow>[] = [
  { key: 'name', label: '名称', valueType: 'name', sortable: 'custom', stretch: 'priority' },
  { key: 'kindLabel', label: '类型', sortable: 'custom' },
  { key: 'code', label: '编号', sortable: 'custom' },
  { key: 'count', label: '关联设备', valueType: 'number', sortable: 'custom' },
  { key: 'projectText', label: '建设项目', valueType: 'description' },
  { key: 'phaseText', label: '建设阶段' },
]
const phaseLabels: Record<string, string> = { phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }
const deviceColumns: NcTableColumn<InfrastructureDevice>[] = [
  { key: 'selection', label: '选择', type: 'selection', hideable: false },
  { key: 'name', label: '设备名称', valueType: 'name', sortable: 'custom', stretch: 'priority' },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', sortable: 'custom' },
  { key: 'vendor', label: '厂商', sortable: 'custom' },
  { key: 'device_type', label: '设备类型', sortable: 'custom' },
  { key: 'model', label: '型号', sortable: 'custom' },
  { key: 'project_phase', label: '建设阶段', displayValue: deviceStageText },
  { key: 'work_scope_status', label: '参与调试', displayValue: deviceDebuggingText },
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
const pagedNodes = computed(() => paged(nodeRows.value))
const pagedDevices = computed(() => paged(deviceRows.value))
const listTotal = computed(() => viewMode.value === 'nodes' ? nodeRows.value.length : deviceRows.value.length)
const canWriteOrganization = computed(() => Boolean(snapshot.value?.organization_initialized && snapshot.value.organization_writable
  && isFeatureEnabled('capability.rail_infrastructure.write')))
const canMaintainDevices = computed(() => canWriteOrganization.value)
watch([search, kindFilter, selectedUid, showUnassociated, pageSize, phaseFilters, debuggingFilters], () => { page.value = 1 })
watch([viewMode, page], () => { selectedRows.value = [] })
watch(viewMode, () => { page.value = 1; sort.value = undefined })
watch(listTotal, total => { page.value = Math.min(page.value, Math.max(1, Math.ceil(total / pageSize.value))) })
function updateSort(event: { prop: string; order: 'ascending' | 'descending' | null }): void {
  sort.value = event.order ? { prop: event.prop, order: event.order } : undefined
  page.value = 1
}
function selectNodeRow(row: NodeRow): void {
  void selectNode(row.uid)
}
function openRoute(name: string, row?: InfrastructureDevice): void {
  const destination = router.resolve(row ? { name, params: { deviceId: row.device_uuid } } : { name, query: { station_id: node.value?.station?.id } })
  void workspace.openOrActivateRoute(destination.fullPath)
}
function openBaseData(tab: string): void {
  centerMode.value = 'base-data'
  void router.replace({ query: {
    ...router.currentRoute.value.query,
    workspace: 'base-data',
    tab,
    node_uid: node.value?.uid || undefined,
  } })
}
async function openOrganizationWorkspace(): Promise<void> {
  if (baseDataWorkspace.value && !await baseDataWorkspace.value.confirmNavigation()) return
  centerMode.value = 'organization'
  void router.replace({ query: {
    ...router.currentRoute.value.query,
    workspace: undefined,
    tab: undefined,
  } })
}
function editSelectedNode(): void {
  if (!node.value) return
  if (node.value.kind === 'section' || node.value.station) openBaseData('stations')
  else nodeDialog.value = 'edit'
}
function openMaintenance(rows: InfrastructureDevice[]): void {
  assetTargets.value = rows.map(row => row.device_uuid)
  assetDialog.value = 'edit'
}
function saveWorkbenchState(): void {
  if (snapshot.value?.site_id !== props.siteId) return
  try {
    sessionStorage.setItem(`nc:organization:${props.siteId}`, JSON.stringify({
      selectedUid: selectedUid.value, view: viewMode.value, context: contextMode.value, center: centerMode.value,
      unassociated: showUnassociated.value, search: search.value, kind: kindFilter.value,
      device: selectedDevice.value?.device_uuid, density: density.value,
    }))
  } catch { /* Storage may be unavailable in a restricted host. */ }
}
watch([selectedUid, viewMode, centerMode, contextMode, showUnassociated, search, kindFilter, selectedDevice, density], saveWorkbenchState)
const historyNames = computed(() => node.value?.aliases.filter(alias => alias.name.trim() && alias.name !== node.value?.name && (alias.name_type !== 'engineering' || alias.valid_to)) ?? [])
const relationshipNode = computed(() => snapshot.value?.nodes.find(item => item.uid === relationshipNodeUid.value) || node.value)

async function mayLeaveRelationship(): Promise<boolean> {
  if (baseDataWorkspace.value && !await baseDataWorkspace.value.confirmNavigation()) return false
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
async function selectNode(uid = '', unassociated = false): Promise<void> {
  if (!await mayLeaveRelationship()) return
  contextMode.value = 'open'
  selectedUid.value = uid
  showUnassociated.value = unassociated
  if (unassociated) viewMode.value = 'devices'
  selectedRows.value = []
  selectedDevice.value = undefined
  selectedAp.value = undefined
  relationshipNodeUid.value = ''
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
    kindFilter.value = ''
    viewMode.value = 'nodes'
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
        viewMode.value = state.view === 'devices' ? 'devices' : 'nodes'
        centerMode.value = props.initialWorkspace ?? (state.center === 'base-data' ? 'base-data' : 'organization')
        contextMode.value = state.context === 'open' || state.context === 'compact' ? state.context : 'closed'
        search.value = typeof state.search === 'string' ? state.search : ''
        kindFilter.value = kindOptions.find(([kind]) => kind === state.kind)?.[0] ?? ''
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
    <header class="workbench-header" :aria-busy="loading">
      <div class="site-title">
        <strong>{{ snapshot?.line_name || '线路待配置' }}</strong>
        <span>组织结构</span>
      </div>
      <dl v-if="snapshot" class="site-counts">
        <div><dt>线路设备</dt><dd>{{ lineDevices.length }}</dd></div>
        <div><dt>车站</dt><dd>{{ stationCount }}</dd></div>
        <div><dt>车辆段与停车场</dt><dd>{{ depotCount }}</dd></div>
        <div><dt>列车</dt><dd>{{ trainCount }}</dd></div>
        <div><dt>关联异常</dt><dd><el-tag :type="snapshot.unresolved_binding_count ? 'warning' : 'info'">{{ snapshot.unresolved_binding_count }}</el-tag></dd></div>
      </dl>
      <label class="workbench-search">
        <span class="visually-hidden">搜索组织树</span>
        <input v-model="search" type="search" placeholder="搜索编号、名称、历史名称或设备">
      </label>
      <el-button :loading="loading" @click="retry++">{{ t('common.refresh', '刷新') }}</el-button>
      <el-select v-model="kindFilter" class="kind-filter" :placeholder="t('infrastructure.all_node_types', '全部类型')" :aria-label="t('infrastructure.node_type_filter', '节点类型筛选')">
        <el-option value="" :label="t('infrastructure.all_node_types', '全部类型')" />
        <el-option v-for="[value, label] in kindOptions" :key="value" :value="value" :label="t('infrastructure.type.' + value, label)" />
      </el-select>
      <el-button :aria-expanded="contextMode === 'open'" @click="contextMode = contextMode === 'open' ? 'closed' : 'open'">{{ t('shell.toggle_context', '上下文') }}</el-button>
        <header class="section-heading">
          <h3 class="selected-node">{{ selectedDevice ? t('infrastructure.device_context', '设备工程上下文') : showUnassociated ? '未关联设备' : node?.name ?? t('infrastructure.line_overview', '线路概览') }}</h3>
          <el-radio-group :model-value="centerMode" aria-label="组织结构工作区">
            <el-radio-button value="organization" @click="openOrganizationWorkspace">组织与设备</el-radio-button>
            <el-radio-button value="base-data" @click="openBaseData(String(router.currentRoute.value.query.tab || 'overview'))">基础资料</el-radio-button>
          </el-radio-group>
          <el-button v-if="node?.station && isFeatureEnabled('capability.rail_transit.wireless_dashboard')" link type="primary" @click="openRoute('rail-transit-wireless-dashboard')">{{ t('engineering.wireless', '无线看板') }}</el-button>
          <template v-if="canWriteOrganization">
            <div>
              <el-button size="small" @click="nodeDialog = 'add'">新增控制中心</el-button>
              <el-button size="small" @click="openBaseData('stations')">新增站点/场段</el-button>
              <el-button v-if="node" size="small" @click="editSelectedNode">编辑组织</el-button>
              <el-button size="small" @click="assetDialog = 'add'">添加现有设备</el-button>
              <el-button size="small" @click="assetDialog = 'edit'">编辑设备</el-button>
            </div>
          </template>
        </header>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div v-loading="loading" class="workbench-columns" :class="'context-' + contextMode">
      <nav class="workbench-column organization" aria-label="组织结构树">
        <header class="navigation-heading">
          <strong>组织结构导航</strong>
          <el-button v-if="canWriteOrganization" size="small" aria-label="新增站点或场段" @click="openBaseData('stations')">+</el-button>
        </header>
        <button class="tree-root" type="button" :aria-pressed="!node && !showUnassociated" @click="selectNode()">{{ snapshot?.line_name || t('infrastructure.line_overview', '线路概览') }}</button>
        <details v-for="group in filteredGroups" :key="group.name" open>
          <summary>{{ group.name }} <span>{{ group.items.length }}</span></summary>
          <InfrastructureTreeNode v-for="item in group.items" :key="item.uid" :node="item" :label="nodeLabel(item)" :selected-uid="selectedUid" :selected-device-id="selectedDevice?.device_uuid" :aps="aps"
            :style="{ marginInlineStart: `${Math.min(group.depth.get(item.uid) ?? 0, 8) * 12}px` }" @node="selectNode" @device="selectDevice" @ap="selectAp" />
          <div v-if="!group.items.length" class="tree-empty">{{ search ? '无匹配节点' : '待配置' }}</div>
        </details>
        <button v-if="snapshot" class="tree-node unassociated" type="button" :aria-pressed="showUnassociated"
          @click="selectNode('', true)">未关联设备 <span v-if="snapshot.unassociated_device_count">{{ snapshot.unassociated_device_count }}</span></button>
      </nav>

      <main class="organization-main" :class="['density-' + density, { 'base-data-main': centerMode === 'base-data' }]">
        <template v-if="centerMode === 'organization'">
        <div v-if="snapshot" class="overview-cards">
          <button type="button" @click="selectNode(); viewMode = 'devices'; kindFilter = ''"><span>线路设备</span><strong>{{ lineDevices.length }}</strong></button>
          <button type="button" @click="kindFilter = 'station'; viewMode = 'nodes'"><span>车站</span><strong>{{ stationCount }}</strong></button>
          <button type="button" @click="kindFilter = 'depot'; viewMode = 'nodes'"><span>车辆段与停车场</span><strong>{{ depotCount }}</strong></button>
          <button type="button" @click="kindFilter = 'train'; viewMode = 'nodes'"><span>列车</span><strong>{{ trainCount }}</strong></button>
          <button type="button" @click="selectNode('', true)"><span>未关联设备</span><strong>{{ snapshot.unassociated_device_count }}</strong></button>
        </div>
        <div class="list-toolbar">
          <el-radio-group v-model="viewMode" aria-label="工作区视图">
            <el-radio-button value="nodes">节点列表</el-radio-button>
            <el-radio-button value="devices">设备列表</el-radio-button>
          </el-radio-group>
          <el-select v-model="density" class="kind-filter" aria-label="表格密度">
            <el-option value="compact" label="紧凑" />
            <el-option value="normal" label="标准" />
            <el-option value="comfortable" label="舒展" />
          </el-select>
          <NcMultiValueFilter v-if="viewMode === 'devices'" v-model="phaseFilters"
            :options="['phase_1','phase_2','phase_3','other','unspecified']"
            :labels="{ phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }"
            placeholder="全部建设阶段" />
          <NcMultiValueFilter v-if="viewMode === 'devices'" v-model="debuggingFilters"
            :options="['included','excluded','unspecified']"
            :labels="{ included: '参与调试', excluded: '不参与调试', unspecified: '未指定' }"
            placeholder="全部调试状态" />
          <el-button v-if="viewMode === 'devices' && canMaintainDevices && selectedRows.length" @click="openMaintenance(selectedRows)">
            批量设置（{{ selectedRows.length }}）
          </el-button>
        </div>
        <div class="organization-table">
          <NcDataTable v-if="viewMode === 'nodes'" table-id="organization-nodes" route-key="/rail-transit/infrastructure"
            :data="pagedNodes" :columns="nodeColumns" :compact="density === 'compact'" row-key="uid"
            height="100%" @row-click="selectNodeRow" @row-dblclick="selectNodeRow" @sort-change="updateSort">
            <template #cell-name="{ row }">
              <button class="tree-node" type="button" :style="{ paddingInlineStart: (row.depth * 12 + 8) + 'px' }"
                :aria-pressed="selectedUid === row.uid" @click.stop="selectNode(row.uid)">{{ nodeLabel(row) }}</button>
            </template>
          </NcDataTable>
          <NcDataTable v-else table-id="organization-devices" route-key="/rail-transit/infrastructure"
            :data="pagedDevices" :columns="deviceColumns" :compact="density === 'compact'" row-key="device_uuid"
            height="100%" @row-dblclick="selectDevice" @selection-change="selectedRows = $event" @sort-change="updateSort">
            <template #cell-name="{ row }"><button class="tree-node" type="button" @click="selectDevice(row)">{{ row.name }}</button></template>
            <template #cell-actions="{ row }">
              <el-button link type="primary" @click="selectDevice(row)">详情</el-button>
              <el-button v-if="isFeatureEnabled('module.devices')" link type="primary" @click="openRoute('device-detail', row)">档案</el-button>
              <el-button v-if="isFeatureEnabled('module.console')" link type="primary"
                @click="openDeviceConsoleTab({ deviceUuid: row.device_uuid, deviceName: row.name, primaryAddress: row.primary_address })">控制台</el-button>
            </template>
          </NcDataTable>
        </div>
        <el-pagination v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="[25, 50, 100]"
          :total="listTotal" layout="total, sizes, prev, pager, next" />
        </template>
        <RailTransitBaseDataView v-else ref="baseDataWorkspace" embedded :context-node-uid="node?.uid || ''"
          :context-node-name="node?.name || ''" :context-node-code="node?.code || ''"
          :context-node-kind="node?.kind || ''" />
      </main>

      <ContextPanel v-model:mode="contextMode" class="organization-context"
        :title="selectedAp ? t('infrastructure.ap_details', 'AP 详情') : selectedDevice ? t('infrastructure.device_details', '设备详情') : t('infrastructure.node_details', '工程资料')"
        :kind="selectedAp ? 'ap' : selectedDevice ? 'device' : 'node'">
      <div class="workbench-column node-content">
        <h3 class="selected-node">{{ selectedDevice?.name || node?.name || (showUnassociated ? '未关联设备' : snapshot?.line_name) }}</h3>
        <template v-if="node && !selectedDevice">
          <dl class="node-facts">
            <div v-for="field in fields" :key="field.label"><dt>{{ t(`infrastructure.field.${field.label}`, field.label) }}</dt><dd><template v-if="node.kind === 'train' && field.label.startsWith('MR-') && devices.some(device => device.role === field.label)"><button v-for="device in devices.filter(device => device.role === field.label)" :key="device.device_uuid" class="device-link" type="button" @click="selectDevice(device)">{{ device.name }}</button></template><template v-else>{{ t(`infrastructure.value.${field.value}`, field.value) }}</template></dd></div>
          </dl>
          <div class="business-links">
            <el-button v-if="node.kind === 'station' || node.kind === 'depot' || node.kind === 'parking_yard' || node.kind === 'section'" size="small" @click="openBaseData('stations')">站点与区间</el-button>
            <el-button v-if="node.kind === 'station' || node.kind === 'depot' || node.kind === 'parking_yard' || node.kind === 'section'" size="small" @click="openBaseData('trackside-ap')">轨旁 AP</el-button>
            <el-button v-if="node.kind === 'station' || node.kind === 'depot' || node.kind === 'parking_yard'" size="small" @click="openBaseData('trackside-ap-planning')">AP 规划</el-button>
            <el-button size="small" @click="openBaseData('quality')">质量检查</el-button>
          </div>
          <p v-if="['station','depot','parking_yard'].includes(node.kind)" class="empty-state">{{ t('infrastructure.switch_ap', '交换机关联 AP') }} · {{ nodeApLoading ? t('infrastructure.querying', '查询中') : nodeApFailed ? t('infrastructure.query_failed', '查询失败') : nodeApCount ?? t('infrastructure.count_unconfirmed', '数量未确认') }}</p>
          <details v-if="historyNames.length" class="node-section name-history">
            <summary>{{ t('infrastructure.name_history', '名称历史') }}</summary>
            <ul><li v-for="(alias, index) in historyNames" :key="index">{{ alias.name }}<span v-if="alias.valid_from || alias.valid_to"> · {{ alias.valid_from || '起始未知' }} 至 {{ alias.valid_to || '当前' }}</span></li></ul>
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
          <el-button v-for="task in relatedTasks" :key="task.id" link type="primary" @click="workspace.openOrActivateRoute('/tasks?task_id=' + encodeURIComponent(task.id))">{{ task.name || task.id }}</el-button>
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
    <OrganizationAssetsDialog v-if="assetDialog && snapshot" :key="siteId" :site-id="siteId" :nodes="snapshot.nodes"
      :current-uid="node?.uid ?? ''" :add="assetDialog === 'add'" :initial-device-uuids="assetTargets"
      @close="assetDialog = undefined; assetTargets = []" @saved="assetDialog = undefined; assetTargets = []; retry++" />
    <OrganizationNodeDialog v-if="nodeDialog && snapshot" :key="siteId" :site-id="siteId" :nodes="snapshot.nodes"
      :current="node" :editing="nodeDialog === 'edit'" @close="nodeDialog = undefined"
      @saved="uid => { nodeDialog = undefined; void selectNode(uid); retry++ }" />
  </section>
</template>

<style scoped>
.infrastructure-workbench { container-type: inline-size; display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; gap: 8px; }
.workbench-header { display: flex; flex: none; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.site-title { display: flex; align-items: center; gap: 12px; min-width: 0; flex: 1 1 180px; }
.site-title strong { flex: none; }
.selected-node { overflow-wrap: anywhere; }

.site-title span, .site-counts dt, .empty-state, .tree-empty { color: var(--nc-text-secondary); font-size: 12px; }
.site-title strong { font-size: 16px; }
.site-counts { display: flex; flex-wrap: wrap; gap: 8px 14px; margin: 0; }
.site-counts > div { display: flex; align-items: baseline; gap: 5px; white-space: nowrap; }
.site-counts dd { margin: 0; font-weight: 650; }
.workbench-search { flex: 0 1 240px; min-width: 160px; }
.workbench-search input { width: 100%; min-height: 32px; padding: 0 10px; color: var(--nc-text-primary); background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 6px; }
.compact-switch { display: none; }
.compact-switch button { padding: 5px 10px; color: inherit; background: transparent; border: 1px solid var(--nc-border); border-radius: 5px; cursor: pointer; }
.compact-switch button:disabled { color: var(--nc-text-secondary); cursor: default; }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.workbench-columns { position: relative; display: grid; flex: 1; grid-template-columns: clamp(280px, 16cqw, 356px) minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); min-width: 0; min-height: 0; gap: var(--nc-space-2); overflow: hidden; }
.organization, .organization-main { background: var(--nc-bg-panel); border: 1px solid var(--nc-border); border-radius: 8px; }
.navigation-heading, .list-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.organization-main { display: flex; flex-direction: column; min-width: 0; min-height: 0; gap: var(--nc-space-2); padding: var(--nc-space-3); }
.organization-main.base-data-main { padding-bottom: 0; }
.organization-main.base-data-main > .rail-base-data { flex: 1; }
.organization-table { flex: 1; min-height: 0; }
.organization-context { position: absolute; top: 0; right: 0; bottom: 0; z-index: 3; width: min(420px, 100%); box-shadow: var(--nc-shadow-sidebar); }
.organization-context.compact { width: 48px; }
.overview-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: var(--nc-space-2); }
.overview-cards button { display: grid; gap: 3px; padding: var(--nc-space-2); text-align: start; background: var(--nc-bg-page); border: 1px solid var(--nc-border); border-radius: 6px; color: var(--nc-text-primary); cursor: pointer; }
.overview-cards button:hover { border-color: var(--nc-primary); }
.overview-cards span { color: var(--nc-text-secondary); }
.overview-cards strong { font-size: var(--nc-font-size-title); }
.density-comfortable :deep(.el-table__cell) { padding-block: 10px; }
.workbench-column { min-width: 0; min-height: 0; padding: 12px; overflow: auto; overscroll-behavior: contain; }
.workbench-column + .workbench-column { border-left: 1px solid var(--nc-border); }
.organization details { margin: 6px 0 10px; }
.node-section > summary { cursor: pointer; font-weight: 600; margin-bottom: 8px; }
.organization summary { padding: 6px; cursor: pointer; font-weight: 600; }
.organization summary span, .unassociated span { color: var(--nc-text-secondary); font-weight: 400; }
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
  .workbench-columns { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(100px, .33fr) minmax(0, 1fr); }
  .site-counts { order: 1; flex-basis: 100%; }
}
</style>
