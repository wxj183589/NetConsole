<script setup lang="ts">
import { computed, onBeforeUnmount, watch, ref } from 'vue'
import ContextPanel from '../../workspace/ContextPanel.vue'
import NcDataTable from '../../table/NcDataTable.vue'
import type { NcTableColumn } from '../../table/NcTableColumn'
import DeviceGroupPanel from '../../../views/devices/DeviceGroupPanel.vue'
import { useDeviceInventory } from '../../../views/devices/useDeviceInventory'
import { useDeviceInventoryWrite } from '../../../views/devices/useDeviceInventoryWrite'
import { getRuntimeConfig } from '../../../platform/runtime'
import { identity } from '../../../views/devices/deviceInventoryIdentity'
import { getIntegerInventoryDetail, type InventoryDevice } from '../../../api/v2DeviceInventory'
import { organizationCreateKinds, useOrganizationInventoryCreate } from './useOrganizationInventoryCreate'

const props = defineProps<{ expectedSiteId: string; expectedLaunchId: string; siteName: string; requestedOrgId?: string; requestedSiteId?: string; requestedLaunchId?: string }>()
const inventory = useDeviceInventory(props)
const {
  rows, organizations, organizationsLoaded, tree, names, group, searchInput, size, page, next, loading, loaded,
  error, organizationError, selected, detail, detailLoading, detailError,
  load, loadOrganizations, searchDevices, selectGroup, previousPage, nextPage, showDetail, closeDetail,
} = inventory
const tabs = [
  { id: 'devices', label: '设备列表' }, { id: 'node-info', label: '节点信息' },
  { id: 'engineering', label: '工程属性' }, { id: 'relations', label: '关联关系' }, { id: 'history', label: '变更历史' },
] as const
const activeTab = ref<(typeof tabs)[number]['id']>('devices')
const collapsed = ref(false)
const density = ref<'compact' | 'normal' | 'comfortable'>('normal')
const node = computed(() => organizations.value.find(item => identity(item.org_id) === group.value))
const children = computed(() => node.value ? organizations.value.filter(item => identity(item.parent_org_id) === identity(node.value!.org_id)) : [])
const kinds: Record<string, string> = {
  line: '线路', cocc: '中心控制室', bocc: '备用控制室', station: '车站', section: '站间区间', depot: '车辆段',
  parking_yard: '停车场', train: '列车', group: '分组',
  switch: '交换机', ac: '无线控制器 AC', fit_ap: 'FIT-AP', mr: 'MR', other: '其他',
}
function label(kind: string) { return kinds[kind] ?? kind }
const organizationName = (row: InventoryDevice) => row.org_id === null ? '未分组' : names.value.get(identity(row.org_id)) ?? '组织待核实'
const locationName = computed(() => node.value?.name ?? (group.value === '__ungrouped__' ? '未关联设备' : '全线设备'))
const columns: NcTableColumn<InventoryDevice>[] = [
  { key: 'name', label: '设备名称', valueType: 'name', stretch: 'priority' },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', displayValue: row => row.primary_address ?? '—' },
  { key: 'backup_address', label: '备用管理 IP', valueType: 'ip', displayValue: row => row.backup_address ?? '—' },
  { key: 'kind', label: '设备类型', valueType: 'text', displayValue: row => label(row.kind) },
  { key: 'organization', label: '组织归属', valueType: 'text', displayValue: organizationName },
  { key: 'retired', label: '资源状态', valueType: 'status', cellKind: 'tag' },
  { key: 'actions', label: '操作', valueType: 'actions', actionLabels: ['详情', '调整归属'] },
]
const currentRow = computed(() => rows.value.find(row => identity(row.device_id) === selected.value))
const gapText = computed(() => ({
  engineering: '建设阶段、工程属性与完整区间资料尚未接入 V2。',
  relations: '工程关系的编辑与变更暂未接入 V2。',
  history: '组织变更历史暂未接入 V2。',
}[activeTab.value as 'engineering' | 'relations' | 'history'] ?? ''))
const locationError = ref('')
let appliedLink = ''
function choose(selection: string[]) { locationError.value = ''; activeTab.value = 'devices'; selectGroup(selection) }
watch(() => [props.requestedOrgId, props.requestedSiteId, props.requestedLaunchId,
  props.expectedSiteId, props.expectedLaunchId, organizationsLoaded.value], () => {
  if (props.requestedOrgId === undefined) {
    if (appliedLink) choose([])
    appliedLink = ''
    return
  }
  const key = JSON.stringify([props.requestedOrgId, props.requestedSiteId, props.requestedLaunchId, props.expectedSiteId, props.expectedLaunchId])
  if (key === appliedLink) return
  if (props.requestedSiteId !== props.expectedSiteId || props.requestedLaunchId !== props.expectedLaunchId) {
    appliedLink = key
    choose([])
    locationError.value = '组织定位已过期，请在当前局点重新选择组织。'
    return
  }
  if (!organizationsLoaded.value) return
  appliedLink = key
  const selectedNode = organizations.value.find(item => identity(item.org_id) === props.requestedOrgId)
  if (!selectedNode) {
    choose([])
    locationError.value = '当前局点未找到所选组织，请重新选择。'
    return
  }
  choose([identity(selectedNode.org_id)])
  activeTab.value = 'node-info'
}, { immediate: true })
const writer = useOrganizationInventoryCreate(props, () => organizations.value, loadOrganizations, id => {
  choose([id]); activeTab.value = 'node-info'
})
const { removeAuthorized, removeUnused, canCreate, canEdit, renameOnly, exactMoveAllowed, mode: organizationMode, editingId, parentAllowed, busy: createBusy, valid: createValid, visible: createVisible,
  form: createForm, error: createError, notice, open: openCreate, openEdit: openEditOrganization, close: closeCreate, save: saveCreate,
} = writer
// The native device writer already protects stable IDs and management
// addresses. Reuse its real edit/readback path; the organization workspace
// device operation only exposes the organization's member assignment.
function activeOrganizationTree(excluded = '') {
  const inactive = new Set(organizations.value.filter(item => item.retired).map(item => identity(item.org_id)))
  const prune = (items: typeof tree.value): typeof tree.value => items
    .filter(item => item.id !== excluded && !inactive.has(item.id))
    .map(item => ({ ...item, children: prune(item.children) }))
  return prune(tree.value)
}
const assignableTree = computed(() => activeOrganizationTree())
const parentTree = computed(() => activeOrganizationTree(organizationMode.value === 'edit' ? editingId.value : ''))
const moveWriter = useDeviceInventoryWrite(props, () => load(true))
const { capability: moveCapability, busy: moveBusy, visible: moveVisible, form: moveForm,
  permitted: movePermitted, state: moveState } = moveWriter
const moveFrom = ref<{ device: string; name: string; kind: string; organization: string; site: string; launch: string }>()
const moveTarget = ref('')
const moveChecking = ref(false)
const moveError = ref('')
let moveRequest: AbortController | undefined
function knownOrganization(value: string) {
  return value === '' || names.value.has(value)
}
function organizationPath(id: string): string {
  if (!id) return '未分组'
  const parts: string[] = []
  const visited = new Set<string>()
  let cursor = id
  while (cursor && !visited.has(cursor)) {
    visited.add(cursor)
    const item = organizations.value.find(org => identity(org.org_id) === cursor)
    if (!item) return '组织待核实'
    parts.unshift(item.name)
    cursor = identity(item.parent_org_id)
  }
  return parts.join(' / ')
}
const moveValid = computed(() => Boolean(moveFrom.value && movePermitted.value && organizationsLoaded.value
  && knownOrganization(moveTarget.value) && moveTarget.value !== moveFrom.value.organization))
function sameMoveScope(site: string, launch: string): boolean {
  const runtime = getRuntimeConfig()
  return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === site
    && runtime.integerPersistentReadOnly?.launchId === launch && props.expectedSiteId === site && props.expectedLaunchId === launch
}
async function openMove(row: InventoryDevice) {
  if (!moveCapability.value.update || moveBusy.value || moveChecking.value || createVisible.value
    || createBusy.value || row.retired || !organizationsLoaded.value) return
  const site = props.expectedSiteId, launch = props.expectedLaunchId
  if (!sameMoveScope(site, launch)) return
  moveError.value = ''; moveFrom.value = undefined; moveTarget.value = ''
  await moveWriter.openEdit(row)
  if (!sameMoveScope(site, launch) || !moveVisible.value || !movePermitted.value) return
  const organization = moveForm.organization
  if (!knownOrganization(organization)) { moveError.value = '设备当前组织无法核验，请刷新资料。'; return }
  moveFrom.value = { device: identity(row.device_id), name: moveForm.name, kind: moveForm.kind, organization, site, launch }
  moveTarget.value = organization
}
function closeMove() {
  if (!moveBusy.value && !moveChecking.value) {
    moveVisible.value = false
    moveFrom.value = undefined
    moveTarget.value = ''
    moveError.value = ''
  }
}
async function saveMove() {
  const from = moveFrom.value, target = moveTarget.value
  if (!from || !moveValid.value || moveBusy.value || moveChecking.value || !sameMoveScope(from.site, from.launch)) return
  moveError.value = ''
  const request = moveRequest = new AbortController()
  moveChecking.value = true
  try {
    // Re-read the original fields before handing the change to the standard
    // writer. Do not overwrite a concurrent name/type/organization edit.
    const actual = await getIntegerInventoryDetail(from.site, from.device, { signal: request.signal })
    if (request.signal.aborted || request !== moveRequest || !sameMoveScope(from.site, from.launch)) return
    if (identity(actual.site_id) !== from.site || actual.launch_id !== from.launch
      || identity(actual.device.device_id) !== from.device || actual.device.retired
      || actual.device.name !== from.name || actual.device.kind !== from.kind
      || identity(actual.device.org_id) !== from.organization || !knownOrganization(target)) {
      throw new Error('设备或组织资料已变化，请关闭后重新读取。')
    }
    moveForm.organization = target
    await moveWriter.save()
  } catch (cause) {
    if (!request.signal.aborted && sameMoveScope(from.site, from.launch)) {
      moveError.value = cause instanceof Error ? cause.message : '设备归属资料无法核验'
    }
  } finally {
    if (request === moveRequest) { moveRequest = undefined; moveChecking.value = false }
  }
}
function resetMove() {
  moveRequest?.abort(); moveRequest = undefined; moveChecking.value = false
  moveFrom.value = undefined; moveTarget.value = ''; moveError.value = ''
}
watch(() => [props.expectedSiteId, props.expectedLaunchId], resetMove, { flush: 'sync' })
onBeforeUnmount(resetMove)
function refresh() { void loadOrganizations(); void load(true); void writer.refreshCapability(); void moveWriter.refreshCapability() }
function more(part: 'addresses' | 'ports' | 'fit_aps') {
  if (currentRow.value && !detailLoading.value) void showDetail(currentRow.value, part)
}
watch(() => [props.expectedSiteId, props.expectedLaunchId], () => { activeTab.value = 'devices' })
</script>

<template>
  <section class="infrastructure-workbench" aria-label="组织结构工作台">
    <header class="workbench-header" :aria-busy="loading">
      <div class="site-title"><strong>{{ siteName || '当前局点' }}</strong><span>组织结构</span></div>
      <el-button :loading="loading" :disabled="moveVisible || moveChecking" @click="refresh">刷新</el-button>
      <el-button type="primary" :disabled="!canCreate || createBusy || moveVisible || moveChecking" @click="openCreate(group)">新增节点</el-button>
      <el-button disabled title="组织批量操作尚未接入">批量操作</el-button>
    </header>
    <el-alert v-if="notice" :title="notice.text" :type="notice.type" :closable="false" />
    <el-alert v-if="locationError" :title="locationError" type="warning" :closable="false" />
    <el-alert v-if="organizationError" :title="organizationError" type="error" :closable="false" />
    <div class="workbench-columns" :class="{ 'navigation-collapsed': collapsed }">
      <nav class="organization" aria-label="组织结构树">
        <DeviceGroupPanel :groups="[]" :counts="[]" :selection="group ? [group] : []"
          :organization-tree="tree" :manage-disabled="true" :expanded="!collapsed" @toggle="collapsed = !collapsed" @select="choose" />
      </nav>
      <main class="organization-main" :class="'density-' + density">
        <div class="node-breadcrumb">
          <span>{{ siteName || '当前局点' }}</span><b>/</b><span>{{ node ? label(node.kind) : '组织结构' }}</span><b>/</b><strong>{{ locationName }}</strong>
          <RouterLink v-if="node && organizationsLoaded"
            :to="{ name: 'rail-trackside-ap-business', query: {
              org_id: identity(node.org_id), org_site: expectedSiteId, org_launch: expectedLaunchId, org_children: '1'
            } }">查看本组织及已登记子组织的轨旁 AP</RouterLink>
        </div>
        <nav class="node-tabs" aria-label="节点工作区页签">
          <button v-for="tab in tabs" :key="tab.id" type="button" :aria-pressed="activeTab === tab.id" @click="activeTab = tab.id">{{ tab.label }}</button>
        </nav>
        <section v-show="activeTab === 'devices'" class="tab-workspace devices-workspace" aria-label="设备列表">
          <div class="list-toolbar">
            <label class="device-search"><input v-model="searchInput" type="search" maxlength="100" aria-label="搜索当前节点设备" placeholder="搜索设备名称、管理 IP" @keyup.enter="searchDevices" /></label>
            <el-button :disabled="loading" @click="searchDevices">搜索</el-button>
            <el-select v-model="density" class="kind-filter" aria-label="表格密度">
              <el-option value="compact" label="紧凑" /><el-option value="normal" label="标准" /><el-option value="comfortable" label="舒展" />
            </el-select>
          </div>
          <el-alert v-if="error" :title="error" type="error" :closable="false" />
          <div v-loading="loading && loaded" class="organization-table" :aria-busy="loading">
            <el-skeleton v-if="loading && !loaded" :rows="6" />
            <el-empty v-else-if="!rows.length" :description="error ? '设备资料暂不可用' : '没有符合条件的设备'" />
            <NcDataTable v-else table-id="organization-devices-v2" route-key="/rail-transit/infrastructure"
              :data="rows" :columns="columns" :compact="density === 'compact'" row-key="device_id" height="100%" @row-dblclick="showDetail($event)">
              <template #cell-retired="{ row }"><el-tag :type="row.retired ? 'warning' : 'info'">{{ row.retired ? '已退役' : '在库' }}</el-tag></template>
              <template #cell-actions="{ row }"><el-button link type="primary" @click="showDetail(row)">详情</el-button>
                <el-button link :disabled="!moveCapability.update || row.retired || moveBusy || moveChecking || createVisible || !organizationsLoaded"
                  @click="openMove(row)">调整归属</el-button></template>
            </NcDataTable>
          </div>
          <div class="list-toolbar">
            <span>第 {{ page }} 页 · 当前 {{ rows.length }} 台</span>
            <el-select v-model="size" class="kind-filter" aria-label="每页设备数"><el-option v-for="n in [25, 50, 100]" :key="n" :value="n" :label="n + ' 台/页'" /></el-select>
            <el-button :disabled="loading || page <= 1" @click="previousPage">上一页</el-button>
            <el-button :disabled="loading || next === null" @click="nextPage">下一页</el-button>
          </div>
        </section>
        <section v-if="activeTab === 'node-info'" class="tab-workspace detail-workspace" aria-label="节点信息">
          <header class="tab-heading"><div><h3>{{ locationName }}</h3><p>已持久化的静态组织资料</p></div><el-button :disabled="!node || node.retired || !canEdit || createBusy || moveVisible || moveChecking"
            @click="node && openEditOrganization(identity(node.org_id))">编辑节点</el-button><el-button v-if="removeAuthorized" type="danger" plain :disabled="!node || node.retired || node.kind === 'line' || node.parent_org_id === null || children.length > 0 || createBusy || createVisible || moveVisible || moveChecking" @click="node && removeUnused(node)">退役空组织</el-button></header>
          <dl v-if="node" class="node-info-grid">
            <div><dt>节点名称</dt><dd>{{ node.name }}{{ node.retired ? '（已退役）' : '' }}</dd></div>
            <div><dt>节点类别</dt><dd>{{ label(node.kind) }}</dd></div>
            <div><dt>上级组织</dt><dd>{{ node.parent_org_id === null ? '无' : names.get(identity(node.parent_org_id)) ?? '组织待核实' }}</dd></div>
            <div><dt>直接下级</dt><dd>{{ children.length }}</dd></div>
          </dl>
          <el-empty v-else description="请选择一个组织节点查看资料" />
          <ul v-if="node && children.length"><li v-for="child in children" :key="identity(child.org_id)"><el-button link @click="choose([identity(child.org_id)])">{{ child.name }}</el-button></li></ul>
        </section>
        <section v-if="gapText" class="tab-workspace detail-workspace"><el-alert :title="gapText" type="info" :closable="false" /></section>
      </main>
    </div>
    <el-dialog :model-value="createVisible" :title="organizationMode === 'edit' ? '编辑组织节点' : '新增组织'" width="min(470px, 95vw)"
      :close-on-click-modal="false" :show-close="!createBusy" :close-on-press-escape="!createBusy" @close="closeCreate">
      <el-alert v-if="createError" :title="createError" type="error" :closable="false" />
      <el-form label-width="85px" :disabled="createBusy" @submit.prevent="saveCreate">
        <el-form-item label="组织类型">
          <el-select v-if="organizationMode === 'create'" v-model="createForm.kind" aria-label="组织类型">
            <el-option v-for="choice in organizationCreateKinds" :key="choice.kind" :label="choice.label" :value="choice.kind" />
          </el-select>
          <span v-else>{{ label(createForm.kind) }}（保持原类别）</span>
        </el-form-item>
        <el-form-item label="上级组织" :required="organizationMode === 'create'">
          <el-tree-select v-model="createForm.parent" :data="parentTree" node-key="id" :props="{ value: 'id', label: 'label', children: 'children' }"
            check-strictly filterable :disabled="organizationMode === 'edit' && renameOnly" :clearable="organizationMode === 'edit' && !renameOnly && !exactMoveAllowed" :value-on-clear="''"
            :placeholder="organizationMode === 'edit' ? '无上级组织' : '请选择上级组织'" aria-label="上级组织" />
          <small v-if="organizationMode === 'edit' && !parentAllowed">上级组织不能是自己或下级节点。</small>
        </el-form-item>
        <p v-if="organizationMode === 'edit'">{{ renameOnly ? '仅修改已核验节点的名称；原组织整数身份、上级组织和直属设备归属保持不变。' : exactMoveAllowed ? '移动组织时请仅修改上级组织，原组织身份、子节点及设备归属保持不变；名称可另行编辑。' : '仅更新名称及上级组织，原组织整数身份和直属设备归属保持不变。' }}</p>
        <el-form-item label="组织名称" required>
          <el-input v-model="createForm.name" :maxlength="255" aria-label="组织名称" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="createBusy" @click="closeCreate">取消</el-button>
        <el-button type="primary" :disabled="!(organizationMode === 'edit' ? canEdit : canCreate) || !createValid || createBusy" :loading="createBusy" @click="saveCreate">保存</el-button>
      </template>
    </el-dialog>
    <el-dialog :model-value="moveVisible" title="调整设备组织归属" width="min(550px, 95vw)"
      :close-on-click-modal="false" :show-close="!moveBusy && !moveChecking" :close-on-press-escape="!moveBusy && !moveChecking" @close="closeMove">
      <el-alert v-if="moveError || moveState" :title="moveError || moveState" type="warning" :closable="false" />
      <el-skeleton v-if="moveBusy && !moveFrom" :rows="3" />
      <el-form v-else-if="moveFrom" label-width="90px" :disabled="moveBusy || moveChecking" @submit.prevent="saveMove">
        <el-form-item label="设备">{{ moveFrom.name }}</el-form-item>
        <el-form-item label="当前归属">{{ organizationPath(moveFrom.organization) }}</el-form-item>
        <el-form-item label="目标组织">
          <el-tree-select v-model="moveTarget" :data="assignableTree" node-key="id" :props="{ value: 'id', label: 'label', children: 'children' }"
            check-strictly filterable clearable :value-on-clear="''" placeholder="未分组" aria-label="目标组织" />
          <small>{{ organizationPath(moveTarget) }}</small>
        </el-form-item>
        <p>只调整当前设备的组织归属，不修改设备名称、类型、管理地址或历史身份。</p>
      </el-form>
      <template #footer>
        <el-button :disabled="moveBusy || moveChecking" @click="closeMove">取消</el-button>
        <el-button type="primary" :disabled="!moveValid || moveBusy || moveChecking" :loading="moveBusy || moveChecking" @click="saveMove">保存归属</el-button>
      </template>
    </el-dialog>
    <ContextPanel v-if="selected" id="organization-device-context" title="设备详情" mode="open" kind="device" @update:mode="mode => { if (mode === 'closed') closeDetail() }">
      <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" />
      <el-skeleton v-if="detailLoading && !detail" :rows="4" />
      <template v-if="detail">
        <header class="tab-heading"><h3>{{ detail.device.name }}</h3><el-tag>{{ detail.device.retired ? '已退役' : '在库' }}</el-tag></header>
        <dl class="node-info-grid"><div><dt>类型</dt><dd>{{ label(detail.device.kind) }}</dd></div>
          <div><dt>组织</dt><dd>{{ detail.device.org_id === null ? '未分组' : names.get(identity(detail.device.org_id)) ?? '组织待核实' }}</dd></div>
          <div v-if="detail.device.kind === 'fit_ap'"><dt>关联 AC</dt><dd>{{ detail.controller_name ?? '未关联' }}</dd></div></dl>
        <h4>管理地址</h4><ul><li v-for="address in detail.addresses.items" :key="identity(address.address_id)">{{ address.role === 'PRIMARY' ? '主管理地址' : '备用管理地址' }} · {{ address.address }}</li></ul>
        <el-button v-if="detail.addresses.has_more" link @click="more('addresses')">加载更多地址</el-button>
        <h4>端口</h4><ul><li v-for="port in detail.ports.items" :key="identity(port.port_id)">{{ port.name }}</li></ul>
        <el-button v-if="detail.ports.has_more" link @click="more('ports')">加载更多端口</el-button>
        <template v-if="detail.device.kind === 'ac'">
          <h4>关联 FIT-AP</h4><ul><li v-for="ap in detail.fit_aps.items" :key="identity(ap.device_id)">{{ ap.name }}</li></ul>
          <el-button v-if="detail.fit_aps.has_more" link @click="more('fit_aps')">加载更多 FIT-AP</el-button>
        </template>
      </template>
    </ContextPanel>
  </section>
</template>

<style scoped src="./infrastructureWorkspace.css"></style>
<style scoped>
.organization { min-height: 0; overflow: auto; }
@container (max-width: 740px) {
  .workbench-columns { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(100px, .33fr) minmax(0, 1fr); }
  .workbench-columns.navigation-collapsed { grid-template-rows: auto minmax(0, 1fr); }
  .node-info-grid { grid-template-columns: 1fr; }
  .node-tabs { gap: 12px; overflow-x: auto; }
}
</style>
