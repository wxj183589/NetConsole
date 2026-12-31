<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { routerKey } from 'vue-router'
import { Edit, MoreFilled, Plus, Refresh, View } from '@element-plus/icons-vue'
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import type { NcDataTableContextMenuItem } from '../../components/table/NcDataTableContextMenu'
import { currentNativeConsoleScope, openNativeDeviceConsole } from '../../composables/useNativeDeviceConsole'
import { isFeatureEnabled } from '../../features'
import DeviceGroupPanel from './DeviceGroupPanel.vue'
import DevicePaneDivider from './DevicePaneDivider.vue'
import DeviceBatchImportDialog from './DeviceBatchImportDialog.vue'
import FitApControllerRegistration from './FitApControllerRegistration.vue'
import FitApMacPeriodEditor from './FitApMacPeriodEditor.vue'
import DevicePortRegistration from './DevicePortRegistration.vue'
import DeviceInventoryFacts from './DeviceInventoryFacts.vue'
import SwitchManagementAddressHistory from './SwitchManagementAddressHistory.vue'
import V2DeviceDiagnosticPanel from './V2DeviceDiagnosticPanel.vue'
import { deviceDensityOptions, deviceLayoutKey, devicePaneLimits, readDeviceLayout } from './deviceLayout'
import { loadUiPreference, readUiPreference, saveUiPreference } from '../../platform/uiPreferences'
import type { InventoryDetail, InventoryDevice } from '../../api/v2DeviceInventory'
import { useDeviceInventory, type InventoryDetailPosition } from './useDeviceInventory'
import { activeManagementAddress, canonicalManagementAddress, useDeviceInventoryWrite, type ManagementAddressRole } from './useDeviceInventoryWrite'
import { t } from '../../i18n/runtime'
import { apiErrorDetail } from '../../api/client'
import { identity, supportsManagementAddressChange } from './deviceInventoryIdentity'
import { downloadBackendResource, getRuntimeConfig, getPlatformAdapter } from '../../platform/runtime'
import { exportDefinition } from '../../platform/exportActionRegistry'
import { renameIntegerCatalogOrganization } from '../../api/v2OrganizationInventory'
import { createIntegerCatalogOrganization, type IntegerOrganizationKind } from '../../api/v2OrganizationInventory'

const props = defineProps<{ expectedSiteId: string; expectedLaunchId: string; organizationRenameEnabled?: boolean; organizationCreateEnabled?: boolean; enrolledHistoryRead?: boolean }>()
const inventory = useDeviceInventory(props)
const consoleError = ref('')
const consoleMenu: NcDataTableContextMenuItem<InventoryDevice>[] = [{
  key: 'native-console',
  label: '打开控制台',
  visible: () => isFeatureEnabled('module.console') && Boolean(currentNativeConsoleScope()),
  disabled: ({ row, columnKey }) => row.retired || (columnKey === 'backup_address'
    ? !row.backup_address : columnKey === 'primary_address' ? !row.primary_address : !(row.primary_address || row.backup_address)),
  action: async ({ row, columnKey }) => {
    const scope = currentNativeConsoleScope()
    if (!scope || scope.siteId !== props.expectedSiteId || scope.launchId !== props.expectedLaunchId) return
    const role = columnKey === 'backup_address' ? 'BACKUP' : columnKey === 'primary_address' ? 'PRIMARY' : undefined
    consoleError.value = ''
    try { await openNativeDeviceConsole(scope, { deviceId: identity(row.device_id), role }) }
    catch { consoleError.value = '无法打开控制台工作区' }
  },
}]
const router = inject(routerKey, undefined)
const {
  rows, tree, organizations, names, searchInput, search, group, kind, size, page, next, loading, loaded, error, organizationError,
  selected, detail, detailLoading, detailError, load, loadOrganizations, searchDevices, selectGroup,
  previousPage, nextPage, showDetail, closeDetail, presentVerifiedDetail,
  fitApSearchInput, fitApSearch, searchFitAps,
} = inventory
const assignableTree = computed(() => {
  const disabled = new Set(organizations.value.filter(item=>item.retired).map(item=>String(item.org_id)))
  const filter = (nodes: typeof tree.value): typeof tree.value => nodes.filter(node=>!disabled.has(node.id))
    .map(node=>({...node,children:filter(node.children)}))
  return filter(tree.value)
})
const sshConfigBusy = ref(false)
const sshConfigStatus = ref('')
let sshConfigRevision = 0
const sshConfigAvailable = computed(() => {
  try { return getRuntimeConfig().v2LocalSshConfiguration === true && getRuntimeConfig().integerPersistentReadOnly?.siteId === props.expectedSiteId
    && getRuntimeConfig().integerPersistentReadOnly?.launchId === props.expectedLaunchId }
  catch { return false }
})
async function configureSsh(addressId: string) {
  if (!sshConfigAvailable.value || !detail.value || detail.value.device.retired || sshConfigBusy.value) return
  const site=props.expectedSiteId, launch=props.expectedLaunchId, deviceId=identity(detail.value.device.device_id), revision=sshConfigRevision
  const active=()=>revision===sshConfigRevision && site===props.expectedSiteId && launch===props.expectedLaunchId && detail.value?.device.device_id != null
    && identity(detail.value.device.device_id)===deviceId
  sshConfigBusy.value=true; sshConfigStatus.value=''
  try {
    const action=getPlatformAdapter().configureV2Ssh
    if (!action) throw new Error('设备连接配置入口不可用')
    const result=await action({deviceId,addressId})
    if (active()) sshConfigStatus.value=result.status==='accepted' ? '本机凭据配置已确认'
      : result.status==='cancelled' ? '' : '凭据配置未确认；请重新打开配置核对。'
  } catch { if (active()) sshConfigStatus.value='设备连接配置不可用。' }
  finally { if (revision === sshConfigRevision) sshConfigBusy.value=false }
}
watch([()=>props.expectedSiteId,()=>props.expectedLaunchId,()=>detail.value?.device.device_id],()=>{
  sshConfigRevision++
  sshConfigBusy.value=false
  sshConfigStatus.value=''
}, {flush:'sync'})
onBeforeUnmount(()=>sshConfigRevision++)
const labels: Record<string, string> = { switch: '交换机', ac: '无线控制器 AC', fit_ap: 'FIT-AP', mr: 'MR', other: '其他' }
const ordinaryLabels: Record<string, string> = { switch: '交换机', ac: '无线控制器 AC', mr: 'MR', other: '其他' }
const organizationName = (row: InventoryDevice) => row.org_id === null ? '未分组' : names.value.get(String(row.org_id)) ?? '组织待核实'
const writer = useDeviceInventoryWrite(props, () => load(true))
const { capability, metadataOnly, ordinaryCreate, busy, state, visible, mode, form, editorLoading, permitted, refreshCapability, openCreate, openEdit, save, retire, retireBatch, batchRetireSummary, batchOrganizationAllowed,batchRetireAtomicAllowed,batchCreateAllowed,portCreateAllowed,fitApControllerCreateAllowed,fitApControllerReplaceAllowed,batchOrganizationSummary,batchEdit, canCorrectAddress, canAddBackup, canAddPrimary } = writer
const { addressListRequired, addressListNotice, editorAddresses, replacementAllowed, replaceRetired } = writer
const { changeManagementAddress, addressChangeAllowed, swapManagementAddressRoles, addressRoleSwapAllowed } = writer
const addressEditor = ref<{ detail: InventoryDetail; role: ManagementAddressRole }>()
const replacementAddress = ref('')
const addressDialog = computed({
  get: () => Boolean(addressEditor.value),
  set: (open: boolean) => { if (!open) addressEditor.value = undefined },
})
const activeAddress = (role: ManagementAddressRole) => computed(() => {
  if (detail.value && !detailError.value && currentDetailScope()) return activeManagementAddress(detail.value, role)
})
const selectedPrimary = activeAddress('PRIMARY')
const selectedBackup = activeAddress('BACKUP')
const canSwapAddressRoles = computed(() => addressRoleSwapAllowed.value && detail.value?.addresses.items.length === 2
  && selectedPrimary.value && selectedBackup.value && selectedPrimary.value.address !== selectedBackup.value.address)
let addressDetailGeneration = 0
const editorCurrentAddress = computed(() => addressEditor.value && activeManagementAddress(addressEditor.value.detail, addressEditor.value.role))
const editorAddressLabel = computed(() => addressEditor.value?.role === 'BACKUP' ? '备用管理地址' : '主管理地址')
const editorRoleName = computed(() => addressEditor.value?.role.toLowerCase() ?? 'primary')
const canonicalReplacement = computed(() => canonicalManagementAddress(replacementAddress.value))
const replacementError = computed(() => {
  if (!replacementAddress.value.trim()) return ''
  if (!canonicalReplacement.value) return '输入有效的 IPv4 或 IPv6 地址'
  if (canonicalReplacement.value === editorCurrentAddress.value?.address) return '新地址须与当前地址不同'
  return ''
})
const organizationRenameOpen = ref(false)
const organizationRenameId = ref('')
const organizationRenameName = ref('')
const organizationRenameError = ref('')
const organizationRenameBusy = ref(false)
const organizationRenameTarget = computed(() => organizations.value.find(row => identity(row.org_id) === organizationRenameId.value))
const organizationCreateOpen = ref(false)
const organizationCreateName = ref('')
const organizationCreateKind = ref<IntegerOrganizationKind>('station')
const organizationCreateParent = ref('')
const organizationCreateError = ref('')
const organizationCreateBusy = ref(false)
const organizationCreateKinds: Array<{ value: IntegerOrganizationKind; label: string }> = [
  { value: 'station', label: '车站' }, { value: 'depot', label: '车辆段' },
  { value: 'parking_yard', label: '停车场' }, { value: 'other', label: '其他' },
]
watch(organizationRenameId, id => {
  const target = organizations.value.find(row => identity(row.org_id) === id)
  organizationRenameName.value = target?.name ?? ''
  organizationRenameError.value = ''
})
function openOrganizationRename() {
  if (props.organizationRenameEnabled !== true || busy.value || !organizations.value.length) return
  organizationRenameId.value = organizations.value.find(row => !row.retired)?.org_id.toString() ?? ''
  organizationRenameError.value = ''
  organizationRenameOpen.value = true
}
function openOrganizationCreate() {
  if (props.organizationCreateEnabled !== true || busy.value || !organizations.value.length) return
  organizationCreateName.value = ''
  organizationCreateKind.value = 'station'
  organizationCreateParent.value = identity(organizations.value.find(row => !row.retired)?.org_id ?? null)
  organizationCreateError.value = ''
  organizationCreateOpen.value = true
}
async function saveOrganizationCreate() {
  const name = organizationCreateName.value.trim()
  const parent = organizations.value.find(row => identity(row.org_id) === organizationCreateParent.value)
  if (props.organizationCreateEnabled !== true || organizationCreateBusy.value || busy.value || !name || !parent || parent.retired) return
  const site = props.expectedSiteId, launchId = props.expectedLaunchId
  organizationCreateBusy.value = true
  organizationCreateError.value = ''
  try {
    const result = await createIntegerCatalogOrganization(site, launchId, {
      name, kind: organizationCreateKind.value, parent_id: identity(parent.org_id),
      expected_parent: { name: parent.name, kind: parent.kind, parent_id: parent.parent_org_id },
    })
    if (props.expectedSiteId !== site || props.expectedLaunchId !== launchId
        || identity(result.site_id) !== site || result.launch_id !== launchId || !result.org_id) {
      throw new Error('组织创建回执与当前局点不匹配')
    }
    await loadOrganizations()
    if (props.expectedSiteId !== site || props.expectedLaunchId !== launchId) return
    const readback = organizations.value.find(row => identity(row.org_id) === identity(result.org_id))
    if (!readback || readback.name !== name || readback.kind !== organizationCreateKind.value
        || identity(readback.parent_org_id) !== identity(parent.org_id)) {
      throw new Error('新组织读回与创建目标不一致，请刷新后核对')
    }
    organizationCreateOpen.value = false
    organizationCreateName.value = ''
    organizationCreateParent.value = ''
    await refresh()
  } catch (cause) {
    if (props.expectedSiteId === site && props.expectedLaunchId === launchId) {
      if (apiErrorDetail(cause).code === 'ORGANIZATION_PARENT_CHANGED') {
        organizationCreateParent.value = ''
        organizationCreateError.value = '上级组织已变化，请刷新后重新选择。'
        await loadOrganizations()
      } else organizationCreateError.value = cause instanceof Error ? cause.message : '组织创建未确认'
    }
  } finally { organizationCreateBusy.value = false }
}
async function saveOrganizationRename() {
  const target = organizationRenameTarget.value
  const name = organizationRenameName.value.trim()
  if (props.organizationRenameEnabled !== true || organizationRenameBusy.value || busy.value
      || !target || target.retired || !name || !currentInventoryScope()) return
  const site = props.expectedSiteId, launchId = props.expectedLaunchId, id = identity(target.org_id)
  organizationRenameBusy.value = true
  organizationRenameError.value = ''
  try {
    const result = await renameIntegerCatalogOrganization(site, id, {
      name, expected_name: target.name, expected_kind: target.kind, expected_parent_id: target.parent_org_id,
    })
    if (props.expectedSiteId !== site || props.expectedLaunchId !== launchId) return
    if (identity(result.site_id) !== site || result.launch_id !== launchId || identity(result.org_id) !== id) {
      throw new Error(t('devices.inventory.organization_receipt_mismatch', '组织改名回执与当前局点或组织不匹配'))
    }
    await loadOrganizations()
    if (props.expectedSiteId !== site || props.expectedLaunchId !== launchId) return
    const readback = organizations.value.find(row => identity(row.org_id) === id)
    if (!readback || readback.name !== name || readback.kind !== target.kind
        || identity(readback.parent_org_id) !== identity(target.parent_org_id)) {
      throw new Error(t('devices.inventory.organization_readback_mismatch', '组织名称读回与目标不一致，请刷新后核对'))
    }
    organizationRenameOpen.value = false
    organizationRenameId.value = ''
    await load(true)
  } catch (cause) {
    if (props.expectedSiteId === site && props.expectedLaunchId === launchId) {
      organizationRenameError.value = cause instanceof Error ? cause.message : t('devices.inventory.organization_rename_failed', '组织改名未确认')
    }
  } finally { organizationRenameBusy.value = false }
}
// Keep user-selected immutable identity snapshots across ordinary keyset pages
// and filters, never across an owner/launch switch. Only current-page events
// may add or remove current-page rows.
const selection = ref<InventoryDevice[]>([])
const selectionNotice = ref('')
const batchDestination=ref('')
const importOpen=ref(false)
watch([()=>props.expectedSiteId,()=>props.expectedLaunchId],()=>importOpen.value=false)
watch([()=>props.expectedSiteId,()=>props.expectedLaunchId],()=>batchDestination.value='')
const batchDestinationOptions = computed(() => {
  const all = new Map(organizations.value.map(row => [identity(row.org_id), row]))
  const options = organizations.value.filter(row => !row.retired).map(row => {
    const ancestors: [string, string][] = []
    const seen = new Set([identity(row.org_id)])
    let parentId = row.parent_org_id
    let valid = true
    while (parentId !== null) {
      const id = identity(parentId)
      const parent = all.get(id)
      if (!parent || parent.retired || seen.has(id)) {
        valid = false
        break
      }
      ancestors.push([id, parent.name])
      seen.add(id)
      parentId = parent.parent_org_id
    }
    const label = [...ancestors.map(([, name]) => name).reverse(), row.name].join(' / ')
    return { row, ancestors, label, valid }
  })
  const counts = new Map<string, number>()
  for (const option of options) {
    counts.set(option.label, (counts.get(option.label) ?? 0) + 1)
  }
  return options.map(option => ({ ...option, valid: option.valid && counts.get(option.label) === 1 }))
})
async function applyBatchOrganization() {
  if (!batchDestination.value) return
  const option = batchDestinationOptions.value.find(item => identity(item.row.org_id) === batchDestination.value)
  if (batchDestination.value !== '__ungrouped__' && !option?.valid) return
  const destination = option ? {
    org_id: identity(option.row.org_id), name: option.row.name, kind: option.row.kind,
    parent_org_id: identity(option.row.parent_org_id) || null, ancestors: option.ancestors,
  } : null
  if (await batchEdit(selection.value, destination, option?.label ?? '未分组')) {
    batchDestination.value = ''
    clearSelection()
  }
}
async function retireSelected(){
  if(selection.value.length===1){await retire(selection.value[0]);return}
  const retired = new Set(await retireBatch(selection.value))
  selection.value = selection.value.filter(row => !retired.has(identity(row.device_id)))
  void restorePageSelection()
}

const inventoryTable = ref<{ clearSelection?: () => void; toggleRowSelection?: (row: InventoryDevice, selected?: boolean) => void }>()
const canWrite = computed(() => capability.value.create || capability.value.update || capability.value.retire)
const canSelect = computed(() => loaded.value && !error.value && currentInventoryScope())
const currentPageIds = computed(() => new Set(rows.value.map(row => identity(row.device_id))))
const selectedOnPage = computed(() => selection.value.filter(row => currentPageIds.value.has(identity(row.device_id))).length)
let selectionRestoreGeneration = 0
let restoringSelection = false

function snapshotMatches(before: InventoryDevice, after: InventoryDevice): boolean {
  return identity(before.device_id) === identity(after.device_id) && before.name === after.name
    && before.kind === after.kind && identity(before.org_id) === identity(after.org_id)
    && before.retired === after.retired && before.primary_address === after.primary_address
    && before.backup_address === after.backup_address
}

function canCopyDraft(row: InventoryDevice): boolean {
  return capability.value.create && ordinaryCreate.value && !busy.value && !loading.value && !row.retired
    && canSelect.value && currentInventoryScope() && getRuntimeConfig().hostType === 'electron'
    && rows.value.some(current => snapshotMatches(row, current))
    && (row.org_id === null || batchDestinationOptions.value.some(option => option.valid
      && identity(option.row.org_id) === identity(row.org_id)))
}
function copyAsNew(row: InventoryDevice) {
  if (!canCopyDraft(row)) return
  openCreate(identity(row.org_id))
  form.kind = row.kind
}

async function restorePageSelection() {
  const generation = ++selectionRestoreGeneration
  restoringSelection = true
  await nextTick()
  if (generation !== selectionRestoreGeneration) return
  const table = inventoryTable.value
  if (table && canSelect.value) {
    const byId = new Map(rows.value.map(row => [identity(row.device_id), row]))
    const valid = selection.value.filter(row => {
      const current = byId.get(identity(row.device_id))
      return !current || snapshotMatches(row, current)
    })
    if (valid.length !== selection.value.length) {
      selectionNotice.value = '部分所选设备资料已变化，已取消这些选择，请重新核对。'
      selection.value = valid
    }
    const selectedIds = new Set(valid.map(row => identity(row.device_id)))
    table.clearSelection?.()
    for (const row of rows.value) {
      if (selectedIds.has(identity(row.device_id))) table.toggleRowSelection?.(row, true)
    }
  }
  await nextTick()
  if (generation === selectionRestoreGeneration) restoringSelection = false
}

function clearSelection() {
  selection.value = []
  selectionNotice.value = ''
  void restorePageSelection()
}
function updateSelection(currentRows: InventoryDevice[]) {
  if (restoringSelection || loading.value || busy.value || !canSelect.value) return
  const byId = new Map(rows.value.map(row => [identity(row.device_id), row]))
  const retained = selection.value.filter(row => !byId.has(identity(row.device_id)))
  const seen = new Set<string>()
  for (const row of currentRows) {
    const id = identity(row.device_id)
    const actual = byId.get(id)
    if (!actual || actual.retired || seen.has(id) || !snapshotMatches(row, actual)) continue
    seen.add(id)
    retained.push({ ...actual })
  }
  if (retained.length > 100) {
    selectionNotice.value = '最多选择 100 台设备，本次超限选择未保存。'
    void restorePageSelection()
    return
  }
  selection.value = retained
  selectionNotice.value = ''
}

// Wait for this page to reach the table before restoring its checkboxes.
watch(rows, () => { void restorePageSelection() })
watch(inventoryTable, () => { void restorePageSelection() })
watch(canSelect, value => {
  if (value) void restorePageSelection()
  else clearSelection()
}, { flush: 'sync' })
watch(() => [props.expectedSiteId, props.expectedLaunchId], clearSelection, { flush: 'sync' })
onBeforeUnmount(() => { selectionRestoreGeneration++; selection.value = [] })
const columns = computed<NcTableColumn<InventoryDevice>[]>(() => [
  ...(canSelect.value ? [{ key: 'selection', label: '', type: 'selection' as const, valueType: 'selection' as const, fixed: 'left' as const, hideable: false,
    columnAttrs: { selectable: (row: InventoryDevice) => !row.retired && !busy.value && !loading.value } }] : []),
  { key: 'name', label: '设备名称', valueType: 'name', fixed: 'left', stretch: 'priority', stretchWeight: 5, minWidth: 220, maxWidth: 680 },
  { key: 'primary_address', label: '管理 IP', valueType: 'ip', minWidth: 160, stretch: 'normal', displayValue: row => row.primary_address ?? '—' },
  { key: 'backup_address', label: '备用管理 IP', valueType: 'ip', minWidth: 160, stretch: 'normal', displayValue: row => row.backup_address ?? '—' },
  { key: 'kind', label: '设备类型', valueType: 'text', minWidth: 132, displayValue: row => labels[row.kind] ?? '未分类' },
  { key: 'organization', label: '组织归属', valueType: 'text', minWidth: 160, displayValue: organizationName },
  { key: 'retired', label: '资源状态', valueType: 'status', cellKind: 'tag', width: 112, stretch: 'none' },
  { key: 'actions', label: '操作', valueType: 'actions', cellKind: 'actions', actionLabels: ['详情', '编辑', '更多'], width: 184, fixed: 'right', stretch: 'none' },
])
const layout = ref(readDeviceLayout(readUiPreference(deviceLayoutKey, null)))
const workspaceElement = ref<HTMLElement>()
const workspaceWidth = ref(0)
const groupWidthPreview = ref<number | null>(null)
const groupExpandedOverride = ref<boolean | null>(null)
let layoutEdited = false
const narrowWorkspace = computed(() => workspaceWidth.value > 0 && workspaceWidth.value < 1100)
const wideWorkspace = computed(() => workspaceWidth.value >= 2000)
const groupExpanded = computed(() => groupExpandedOverride.value ?? !narrowWorkspace.value)
const groupWidth = computed(() => groupWidthPreview.value ?? layout.value.groupWidth ?? (wideWorkspace.value ? 232 : 200))
const contextWidth = computed(() => layout.value.contextWidth ?? (wideWorkspace.value ? 384 : 320))
function setLayout(patch: Partial<typeof layout.value>) {
  layoutEdited = true
  layout.value = { ...layout.value, ...patch }
  void saveUiPreference(deviceLayoutKey, { ...layout.value }).catch(() => undefined)
}
watch(workspaceElement, (element, _, cleanup) => {
  if (!element || typeof ResizeObserver === 'undefined') return
  const observer = new ResizeObserver(([entry]) => { if (entry) workspaceWidth.value = Math.round(entry.contentRect.width) })
  observer.observe(element)
  cleanup(() => observer.disconnect())
})
let mounted = true
onMounted(async () => {
  const stored = await loadUiPreference(deviceLayoutKey, layout.value)
  if (mounted && !layoutEdited) layout.value = readDeviceLayout(stored)
})
onBeforeUnmount(() => { mounted = false })
const currentRow = computed(() => rows.value.find(row => String(row.device_id) === selected.value))
const savedDetailId = ref('')
const detailRow = computed<InventoryDevice | undefined>(() => {
  const record = detail.value
  if (!record || savedDetailId.value !== selected.value || !currentDetailScope()
    || detailLoading.value || detailError.value) return undefined
  return {
    ...record.device,
    primary_address: record.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null,
    backup_address: record.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null,
  }
})
const actionRow = computed(() => currentRow.value ?? detailRow.value)
function editDetail() {
  if (currentDetailScope() && !detailLoading.value && actionRow.value) void openEdit(actionRow.value)
}
function retireDetail() {
  if (currentDetailScope() && !detailLoading.value && actionRow.value) void retire(actionRow.value)
}
async function presentWrite(operation: () => ReturnType<typeof save>) {
  const site = props.expectedSiteId, launch = props.expectedLaunchId
  const actual = await operation()
  if (!actual || props.expectedSiteId !== site || props.expectedLaunchId !== launch) return
  const runtime = getRuntimeConfig()
  if (runtime.hostType !== 'electron' || runtime.integerPersistentReadOnly?.siteId !== site
    || runtime.integerPersistentReadOnly?.launchId !== launch) return
  try {
    if (presentVerifiedDetail(actual)) {
      detailTrail.value = []
      savedDetailId.value = identity(actual.device.device_id)
    }
  } catch { /* Never present malformed or stale readback. */ }
}
function saveAndPresent() { return presentWrite(save) }
function replaceDetail() {
  const row = actionRow.value
  if (currentDetailScope() && !detailLoading.value && row) void presentWrite(() => replaceRetired(row))
}
function openAddressEditor(role: ManagementAddressRole) {
  const current = role === 'PRIMARY' ? selectedPrimary.value : selectedBackup.value
  if (!addressChangeAllowed(role) || !current || !detail.value || busy.value) return
  replacementAddress.value = ''
  addressEditor.value = { detail: detail.value, role }
}
async function submitAddress() {
  const editor = addressEditor.value
  if (!editor || !canonicalReplacement.value || replacementError.value) return
  const { detail: previous, role } = editor
  const isCurrent = () => detail.value === previous && !detailError.value && currentDetailScope()
  const result = await changeManagementAddress(previous, role, canonicalReplacement.value, isCurrent, () => load(false, undefined, true))
  if (!result || !isCurrent()) return
  addressDialog.value = false
  if (!result.detail) closeInventoryDetail()
  else if (presentVerifiedDetail(result.detail, previous)) savedDetailId.value = identity(result.detail.device.device_id)
}
async function swapAddressRoles() {
  const previous = detail.value
  if (!previous || !canSwapAddressRoles.value || loading.value || sshConfigBusy.value || addressEditor.value) return
  const generation = addressDetailGeneration
  const isCurrent = () => addressDetailGeneration === generation && detail.value === previous
    && !detailError.value && currentDetailScope()
  const result = await swapManagementAddressRoles(previous, isCurrent, () => load(false, undefined, true))
  if (!result || !isCurrent()) return
  if (!result.detail) await showDetail(previous.device)
  else if (presentVerifiedDetail(result.detail, previous)) savedDetailId.value = identity(result.detail.device.device_id)
}
watch([() => props.expectedSiteId, () => props.expectedLaunchId, detail, detailLoading], () => {
  addressDetailGeneration++
  addressEditor.value = undefined
}, { flush: 'sync' })
watch(selected, id => { if (id !== savedDetailId.value) savedDetailId.value = '' })
const detailTrail = ref<({ deviceId: string } & InventoryDetailPosition)[]>([])
function openDetail(row: InventoryDevice) {
  detailTrail.value = []
  void showDetail(row)
}
function closeInventoryDetail() {
  detailTrail.value = []
  closeDetail()
}
function currentDetailScope(): boolean {
  try {
    const record = detail.value
    const runtime = getRuntimeConfig()
    return Boolean(record && !detailLoading.value && runtime.hostType === 'electron'
      && runtime.integerPersistentReadOnly?.siteId === props.expectedSiteId
      && runtime.integerPersistentReadOnly?.launchId === props.expectedLaunchId
      && identity(record.site_id) === props.expectedSiteId && record.launch_id === props.expectedLaunchId
      && identity(record.device.device_id) === selected.value)
  } catch { return false }
}
function currentDetailConsoleScope() {
  if (!detail.value || detail.value.device.retired || detailError.value || !currentDetailScope() || !isFeatureEnabled('module.console')) return
  const scope = currentNativeConsoleScope()
  if (scope?.siteId === props.expectedSiteId && scope.launchId === props.expectedLaunchId) return scope
}
const detailConsoleAvailable = computed(() => Boolean(currentDetailConsoleScope()))
async function openDetailConsole(address: InventoryDetail['addresses']['items'][number]) {
  const scope = currentDetailConsoleScope()
  const record = detail.value
  if (!scope || !record || !record.addresses.items.includes(address) || (address.role !== 'PRIMARY' && address.role !== 'BACKUP')) return
  consoleError.value = ''
  try {
    await openNativeDeviceConsole(scope, { deviceId: identity(record.device.device_id), addressId: identity(address.address_id), role: address.role })
  } catch {
    const current = currentDetailConsoleScope()
    if (detail.value === record && current?.siteId === scope.siteId && current.launchId === scope.launchId) {
      consoleError.value = '无法打开控制台工作区'
    }
  }
}
function openRelatedDevice(id: string, role: 'controller' | 'fit_ap') {
  if (!currentDetailScope() || !detail.value || detailTrail.value.length >= 20 || id === selected.value) return
  const record = detail.value
  try {
    const linked = role === 'controller'
      ? record.device.kind === 'fit_ap' && record.controller_id !== null && identity(record.controller_id) === id
      : record.device.kind === 'ac' && record.fit_aps.items.some(item => identity(item.device_id) === id)
    if (!linked) return
    detailTrail.value = [...detailTrail.value, { deviceId: selected.value, fitApSearch: fitApSearch.value,
      fitApCount: record.fit_aps.items.length }]
    void showDetail({ device_id: id })
  } catch { /* Invalid relationship evidence cannot navigate. */ }
}
function returnToPreviousDevice() {
  const previous = detailTrail.value.at(-1)
  if (!previous || detailLoading.value) return
  const runtime = getRuntimeConfig()
  if (runtime.hostType !== 'electron' || runtime.integerPersistentReadOnly?.siteId !== props.expectedSiteId
    || runtime.integerPersistentReadOnly?.launchId !== props.expectedLaunchId) return
  detailTrail.value = detailTrail.value.slice(0, -1)
  void showDetail({ device_id: previous.deviceId }, undefined, previous)
}
watch(() => [props.expectedSiteId, props.expectedLaunchId], () => { detailTrail.value = [] }, { flush: 'sync' })
watch(selected, value => { if (!value) detailTrail.value = [] })
const detailOrganization = computed(() => {
  try {
    const record = detail.value
    if (!record || record.device.org_id === null || !router
      || identity(record.site_id) !== props.expectedSiteId || record.launch_id !== props.expectedLaunchId) return ''
    const id = identity(record.device.org_id)
    return names.value.has(id) ? id : ''
  } catch { return '' }
})
const organizationNavigationError = ref('')
watch(selected, () => { organizationNavigationError.value = '' })
function openOrganization() {
  const id = detailOrganization.value
  const runtime = getRuntimeConfig()
  if (!id || !router || runtime.hostType !== 'electron'
    || runtime.integerPersistentReadOnly?.siteId !== props.expectedSiteId
    || runtime.integerPersistentReadOnly?.launchId !== props.expectedLaunchId) return
  organizationNavigationError.value = ''
  const site = props.expectedSiteId, launch = props.expectedLaunchId, deviceId = selected.value
  void router.push({ name: 'rail-transit-infrastructure', query: {
    org_id: id, org_site: site, org_launch: launch,
  } }).catch(() => {
    if (props.expectedSiteId === site && props.expectedLaunchId === launch && selected.value === deviceId) {
      organizationNavigationError.value = '组织结构工作区暂不可用。'
    }
  })
}
function refresh() { void loadOrganizations(); void load(true); void refreshCapability() }
function moreDetail(part: 'addresses' | 'ports' | 'fit_aps') {
  if (currentDetailScope() && detail.value) void showDetail(detail.value.device, part)
}
const exportBusy = ref(false)
const exportMessage = ref('')
let exportRevision = 0
watch(() => [props.expectedSiteId, props.expectedLaunchId, group.value, kind.value, search.value], () => {
  exportRevision++; exportMessage.value = ''
}, { flush: 'sync' })
watch(selection, () => { exportRevision++; exportMessage.value = '' }, { flush: 'sync', deep: true })
onBeforeUnmount(() => exportRevision++)
function currentInventoryScope() {
  const runtime = getRuntimeConfig().integerPersistentReadOnly
  return runtime?.siteId === props.expectedSiteId && runtime.launchId === props.expectedLaunchId
}
async function exportInventory(selectedOnly = false, format: 'csv' | 'xlsx' = 'csv') {
  if (exportBusy.value || busy.value || loading.value || !loaded.value || error.value || (!selectedOnly && !rows.value.length)) return
  if (!currentInventoryScope()) return
  const revision = exportRevision
  const csvFilters = exportDefinition('devices.csv').filters
  const xlsxFilters = exportDefinition('devices.archive_xlsx').filters
  const query: Record<string, string> = { site_id: props.expectedSiteId, requested_launch_id: props.expectedLaunchId }
  if (format === 'xlsx') query.format = format
  if (selectedOnly) {
    const ids = selection.value.map(row => identity(row.device_id))
    if (!ids.length || ids.length > 100 || new Set(ids).size !== ids.length) return
    query.mode = 'selected'; query.selected_ids = ids.join(',')
  } else {
    if (group.value === '__ungrouped__') query.unassigned = 'true'
    else if (group.value) query.org_id = group.value
    if (kind.value) query.kind = kind.value
    if (search.value) query.search = search.value
  }
  exportBusy.value = true; exportMessage.value = ''
  try {
    const result = await downloadBackendResource({ apiPath: '/api/v2/integer/catalog/device-archive/export', query,
      suggestedName: 'NetConsole-V2-设备档案.' + format, filters: format === 'xlsx' ? xlsxFilters : csvFilters })
    if (revision !== exportRevision || !currentInventoryScope()) return
    if (result.status === 'saved') exportMessage.value = format === 'xlsx'
      ? t(selectedOnly ? 'devices.inventory.xlsx_selected_saved' : 'devices.inventory.xlsx_saved', selectedOnly ? '已保存勾选设备的档案 XLSX。' : '已保存当前筛选范围的设备档案 XLSX。')
      : selectedOnly ? t('devices.inventory.csv_selected_saved', '已保存勾选设备的档案 CSV。') : t('devices.inventory.csv_saved', '已保存当前筛选范围的设备档案 CSV。')
    else if (result.status === 'started') exportMessage.value = t('devices.inventory.csv_started', '浏览器已开始下载，尚未确认本地保存。')
    else if (result.status === 'failed') exportMessage.value = format === 'xlsx'
      ? t('devices.inventory.xlsx_failed', 'XLSX 导出未确认。请检查保存位置。范围超过 5000 台或 16 MiB 时请缩小筛选。')
      : t('devices.inventory.csv_failed', 'CSV 导出未确认。请检查保存位置。范围超过 5000 台或 16 MiB 时请缩小筛选。')
  } catch {
    if (revision === exportRevision && currentInventoryScope()) exportMessage.value = format === 'xlsx'
      ? t('devices.inventory.xlsx_failed', 'XLSX 导出未确认。请检查保存位置。范围超过 5000 台或 16 MiB 时请缩小筛选。')
      : t('devices.inventory.csv_failed', 'CSV 导出未确认。请检查保存位置。范围超过 5000 台或 16 MiB 时请缩小筛选。')
  } finally { exportBusy.value = false }
}
</script>

<template>
  <section class="device-management" :data-density="layout.density" aria-label="设备管理">
    <DeviceBatchImportDialog v-if="importOpen" v-model="importOpen" :expected-site-id="expectedSiteId" :expected-launch-id="expectedLaunchId" :destinations="batchDestinationOptions" @created="refresh"/>
    <div ref="workspaceElement" class="device-workspace" :class="{ 'is-narrow': narrowWorkspace }"
      :style="{ '--device-group-width': groupWidth + 'px', '--device-context-width': contextWidth + 'px' }">
      <DeviceGroupPanel id="device-group-pane" :groups="[]" :counts="[]" :organization-tree="tree"
        :selection="group ? [group] : []" :expanded="groupExpanded" manage-disabled
        @select="selectGroup" @toggle="groupExpandedOverride = !groupExpanded">
        <el-alert v-if="organizationError" :title="organizationError" type="error" :closable="false">
          <el-button link @click="loadOrganizations()">重试</el-button>
        </el-alert>
      </DeviceGroupPanel>
      <DevicePaneDivider v-if="groupExpanded && !narrowWorkspace" label="调整组织结构宽度" controls="device-group-pane"
        side="left" :width="groupWidth" v-bind="devicePaneLimits.group"
        @preview="groupWidthPreview = $event" @resize="setLayout({ groupWidth: $event })" />
      <div class="device-main">
        <div class="content-card device-list-heading">
          <div class="device-heading-title"><h1>设备管理</h1><small>{{ canWrite ? '基础资料 · 可编辑' : '基础资料 · 只读' }} · 局点 {{ expectedSiteId }}<template v-if="!canWrite"> · 当前会话未确认设备写权限</template></small></div>
          <div class="action-bar">
            <el-button data-testid="inventory-create" type="primary" :icon="Plus" :disabled="!capability.create || busy" @click="openCreate(group)">新建设备</el-button>
            <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
            <el-button data-testid="inventory-batch-import" :disabled="!batchCreateAllowed||busy" @click="importOpen=true">导入</el-button>
            <el-button v-if="organizationRenameEnabled" data-testid="inventory-organization-manage" :disabled="busy||loading||!organizations.length" @click="openOrganizationRename">{{ t('devices.inventory.organization_manage', '管理组织名称') }}</el-button>
            <el-button v-if="organizationCreateEnabled" data-testid="inventory-organization-create" :disabled="busy||loading||!organizations.length" @click="openOrganizationCreate">{{ t('devices.inventory.organization_create', '新建组织') }}</el-button>
            <el-button :loading="exportBusy" :disabled="exportBusy || busy || loading || !loaded || !!error || !rows.length"
              :title="t('devices.inventory.csv_help', '导出当前筛选范围的只读档案，包含全部管理地址。不是四列 Excel 导入模板，也不是完整备份。')"
              @click="exportInventory()">{{ t('devices.inventory.csv_export', '导出 CSV') }}</el-button>
            <el-button :loading="exportBusy" :disabled="exportBusy || busy || loading || !loaded || !!error || !rows.length"
              :title="t('devices.inventory.xlsx_help', '导出当前筛选范围的只读设备档案 XLSX，包含全部管理地址。')"
              @click="exportInventory(false, 'xlsx')">{{ t('devices.inventory.xlsx_export', '导出 XLSX') }}</el-button>
            <el-dropdown trigger="click">
              <el-button :icon="MoreFilled">更多操作</el-button>
              <template #dropdown><el-dropdown-menu>
                <el-dropdown-item v-for="option in deviceDensityOptions" :key="option.value"
                  :disabled="layout.density === option.value" @click="setLayout({ density: option.value })">{{ option.label }}</el-dropdown-item>
                <el-dropdown-item disabled>分组管理（未授权）</el-dropdown-item>
                <el-dropdown-item disabled>其他批量更新（未接管）</el-dropdown-item>
              </el-dropdown-menu></template>
            </el-dropdown>
          </div>
        </div>
        <p v-if="exportMessage" class="content-card device-batch-bar" role="status">{{ exportMessage }}</p>
        <p v-if="batchOrganizationSummary" class="content-card device-batch-bar" role="status">{{batchOrganizationSummary}}</p>
        <p v-if="batchRetireSummary" class="content-card device-batch-bar" role="status">{{ batchRetireSummary }}</p>
        <div v-if="selection.length" class="content-card device-batch-bar" role="group" aria-label="已选设备操作">
          <span>已选 {{ selection.length }} 台 · 本页 {{ selectedOnPage }} 台</span>
          <el-button :loading="exportBusy" :disabled="exportBusy || busy || loading || !loaded || !!error || selection.length > 100" @click="exportInventory(true)">{{t('devices.inventory.csv_selected_export','导出勾选 CSV')}}</el-button>
          <el-button :loading="exportBusy" :disabled="exportBusy || busy || loading || !loaded || !!error || selection.length > 100" @click="exportInventory(true, 'xlsx')">{{ t('devices.inventory.xlsx_selected_export', '导出勾选 XLSX') }}</el-button>
          <el-button link :disabled="busy" @click="clearSelection">清空选择</el-button>
          <el-button :icon="Edit" :disabled="selection.length !== 1 || selectedOnPage !== 1 || selection[0].retired || !capability.update || busy || loading" @click="openEdit(selection[0])">编辑</el-button>
          <el-button type="danger" plain :disabled="selection.length > 100 || (selection.length === 1 && selectedOnPage !== 1) || selection.some(row => row.retired || row.kind === 'fit_ap') || !capability.retire || busy || loading" @click="retireSelected">{{ selection.length === 1 ? '退役' : batchRetireAtomicAllowed ? '批量退役' : '逐项退役' }}</el-button>
          <template v-if="batchOrganizationAllowed">
            <el-select v-model="batchDestination" data-testid="inventory-batch-destination" placeholder="选择目标组织" :disabled="busy||loading"><el-option label="未分组" value="__ungrouped__"/><el-option v-for="o in batchDestinationOptions" :key="identity(o.row.org_id)" :label="o.label" :value="identity(o.row.org_id)" :disabled="!o.valid"/></el-select>
            <el-button data-testid="inventory-batch-organization" :disabled="!batchDestination||busy||loading" @click="applyBatchOrganization">批量调整组织</el-button>
          </template>
          <small v-if="selection.length > 1">{{batchRetireAtomicAllowed?"批量退役一次性写入；保留历史。":"退役逐项核验，非原子批处理。"}}</small>
          <small v-else-if="selectedOnPage === 0">单台编辑、退役需返回该设备所在页面核对。</small>
        </div>
        <p v-if="selectionNotice" class="content-card device-batch-bar" role="status">{{ selectionNotice }}</p>
        <div class="content-card filters filters--compact">
          <div class="filter-core-row inventory-filter-row">
            <el-input v-model="searchInput" maxlength="100" clearable aria-label="搜索名称或地址"
              placeholder="搜索名称或地址" @keyup.enter="searchDevices" @clear="searchDevices" />
            <el-button :disabled="loading" @click="searchDevices">搜索</el-button>
            <el-select v-model="kind" clearable placeholder="全部类型" aria-label="设备类型">
              <el-option v-for="(label, value) in ordinaryLabels" :key="value" :value="value" :label="label" />
            </el-select>
          </div>
        </div>
        <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon>
          <el-button link @click="load()">重试</el-button>
        </el-alert>
        <el-alert v-if="consoleError" :title="consoleError" type="error" :closable="false" />
        <div v-loading="loading && loaded" class="content-card table-card" :aria-busy="loading">
          <div class="device-table-host" tabindex="-1">
            <el-skeleton v-if="loading && !loaded" :rows="6" />
            <el-empty v-else-if="!rows.length" :description="error ? '设备资料暂不可用' : !loaded ? '尚未读取' : search || group || kind ? '没有符合当前筛选条件的设备' : page > 1 ? '本页没有设备' : '当前局点暂无设备'" />
            <NcDataTable v-else ref="inventoryTable" :stripe="false" compact table-id="device-inventory-v2" route-key="/devices"
              :data="rows" :columns="columns" :context-menu-items="consoleMenu" row-key="device_id" height="100%" @selection-change="updateSelection" @row-dblclick="openDetail($event)">
              <template #cell-retired="{ row }"><span class="device-status-pill" :data-tone="row.retired ? 'warning' : 'info'">{{ row.retired ? '已退役' : '在库' }}</span></template>
              <template #cell-actions="{ row }">
                <div class="device-row-actions">
                  <el-button link type="primary" :icon="View" @click="openDetail(row)">详情</el-button>
                  <el-button link :disabled="!capability.update || row.retired || busy" @click="openEdit(row)">编辑</el-button>
                  <el-dropdown trigger="click"><el-button link :icon="MoreFilled">更多</el-button>
                    <template #dropdown><el-dropdown-menu><el-dropdown-item @click="openDetail(row)">设备资料</el-dropdown-item>
                      <el-dropdown-item :disabled="!canCopyDraft(row)" @click="copyAsNew(row)">{{t('devices.inventory.copy_as_new','复制为新建')}}</el-dropdown-item>
                      <el-dropdown-item :disabled="!capability.retire || row.retired || row.kind === 'fit_ap' || busy" @click="retire(row)">退役设备</el-dropdown-item>
                    </el-dropdown-menu></template>
                  </el-dropdown>
                </div>
              </template>
            </NcDataTable>
          </div>
          <div class="inventory-pagination">
            <span v-if="loading">正在读取设备列表</span>
            <span v-else-if="error">第 {{ page }} 页 · {{ rows.length ? '保留上次读取结果' : '设备数量未知' }}</span>
            <span v-else>第 {{ page }} 页 · 当前 {{ rows.length }} 台</span>
            <el-select v-model="size" aria-label="每页设备数"><el-option v-for="n in [20, 50, 100, 200]" :key="n" :label="n + ' 台/页'" :value="n" /></el-select>
            <el-button :disabled="loading || page <= 1" @click="previousPage">上一页</el-button>
            <el-button :disabled="loading || next === null" @click="nextPage">下一页</el-button>
          </div>
        </div>
      </div>
      <div v-if="selected" class="device-detail-drawer" @keydown.esc.stop="closeInventoryDetail">
        <ContextPanel :preferred-width="contextWidth" id="device-context-pane" mode="open" kind="device" title="设备详情"
          @update:mode="mode => { if (mode === 'closed') closeInventoryDetail() }">
          <div class="device-context-body">
            <el-button v-if="detailTrail.length" link :disabled="detailLoading" @click="returnToPreviousDevice">返回上一级设备</el-button>
            <el-skeleton v-if="detailLoading && !detail" :rows="4" />
            <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" />
            <template v-if="detail">
              <div class="device-detail-summary"><h2>{{ detail.device.name }}</h2><span class="device-status-pill">{{ detail.device.retired ? '已退役' : '在库' }}</span></div>
              <el-alert v-if="savedDetailId === selected && !currentRow" title="设备已保存并核对实际资料；不在当前筛选结果或本页中。"
                type="success" :closable="false" />
              <section class="device-detail-section"><h3>基础资料</h3><dl>
                <dt>组织</dt><dd>{{ detail.device.org_id === null ? '未分组' : names.get(String(detail.device.org_id)) ?? '组织待核实' }}
                  <el-button v-if="detailOrganization" link type="primary" @click="openOrganization">查看所属组织</el-button><p v-if="organizationNavigationError" role="status">{{ organizationNavigationError }}</p></dd>
                <dt>类型</dt><dd>{{ labels[detail.device.kind] ?? '未分类' }}</dd>
                <template v-if="detail.device.kind === 'fit_ap'"><dt>关联 AC</dt><dd>
                  <el-button v-if="detail.controller_id !== null" link type="primary" :disabled="detailLoading || detailTrail.length >= 20"
                    @click="openRelatedDevice(String(detail.controller_id), 'controller')">{{ detail.controller_name || '查看已关联 AC' }}</el-button>
                  <span v-else>未关联</span>
                  <FitApControllerRegistration v-if="!detail.device.retired&&(detail.controller_id===null?fitApControllerCreateAllowed:fitApControllerReplaceAllowed)" :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail" :names="names" :disabled="busy||detailLoading" @saved="()=>detail&&showDetail(detail.device)" @refresh="()=>detail&&showDetail(detail.device)"/>
                </dd><template v-if="!detail.device.retired && detail.controller_id !== null && fitApControllerReplaceAllowed">
                  <dt>物理 MAC</dt><dd><FitApMacPeriodEditor :site-id="expectedSiteId" :launch-id="expectedLaunchId"
                    :detail="detail" :disabled="busy || detailLoading" /></dd>
                </template></template>
              </dl></section>
              <section class="device-detail-section"><h3>管理地址</h3><dl>
                <template v-for="address in detail.addresses.items" :key="String(address.address_id)">
                  <dt>{{ address.role === 'PRIMARY' ? '主管理地址' : '备用管理地址' }}</dt>
                  <dd class="device-address">
                    {{ address.address }}
                    <el-button v-if="detailConsoleAvailable && (address.role === 'PRIMARY' || address.role === 'BACKUP')" link
                      :aria-label="'打开控制台 ' + address.address" @click="openDetailConsole(address)">控制台</el-button>
                    <el-button v-if="sshConfigAvailable && !detail.device.retired" link :disabled="sshConfigBusy || busy" @click="configureSsh(String(address.address_id))">SSH 配置</el-button>
                    <el-button v-if="addressChangeAllowed('PRIMARY') && address === selectedPrimary" type="primary" link
                      data-testid="inventory-change-primary-address" :disabled="busy || loading || sshConfigBusy"
                      @click="openAddressEditor('PRIMARY')">变更主管理地址</el-button>
                    <el-button v-if="addressChangeAllowed('BACKUP') && address === selectedBackup" type="primary" link
                      data-testid="inventory-change-backup-address" :disabled="busy || loading || sshConfigBusy"
                      @click="openAddressEditor('BACKUP')">变更备用管理地址</el-button>
                  </dd>
                </template>
              </dl><p v-if="sshConfigStatus" role="status">{{ sshConfigStatus }}</p><p v-if="!detail.addresses.items.length">未配置管理地址</p>
                <el-button v-if="detail.addresses.has_more" link :disabled="detailLoading" @click="moreDetail('addresses')">加载更多地址</el-button>
                <el-button v-if="canSwapAddressRoles" type="primary" link data-testid="inventory-swap-address-roles"
                  :disabled="busy || loading || sshConfigBusy" @click="swapAddressRoles">互换主备管理地址</el-button>
                <SwitchManagementAddressHistory v-if="enrolledHistoryRead && supportsManagementAddressChange(detail.device.kind) && currentDetailScope() && !detailError"
                  :key="[selected, selectedPrimary?.address_id, selectedBackup?.address_id].join(':')" :site-id="expectedSiteId"
                  :launch-id="expectedLaunchId" :device-id="selected" :device-kind="detail.device.kind" />
              </section>
              <section class="device-detail-section"><h3>端口</h3>
                <p v-if="!detail.ports.items.length">暂无端口资料</p>
                <ul class="inventory-related-list"><li v-for="port in detail.ports.items" :key="String(port.port_id)">{{ port.name }}</li></ul>
                <el-button v-if="detail.ports.has_more" link :disabled="detailLoading" @click="moreDetail('ports')">加载更多端口</el-button>
                <DevicePortRegistration v-if="portCreateAllowed" :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail" :disabled="busy||detailLoading" @created="showDetail(detail.device, 'ports')"/>
              </section>
              <section v-if="detail.device.kind === 'ac'" class="device-detail-section"><h3>关联 FIT-AP</h3>
                <el-input v-model="fitApSearchInput" data-testid="fit-ap-search" maxlength="100" clearable
                  :aria-label="t('device_inventory.fit_ap.search_label', '查找关联 FIT-AP 名称或地址')"
                  :placeholder="t('device_inventory.fit_ap.search_placeholder', '搜索名称或地址')" :disabled="detailLoading"
                  @keydown.enter="currentDetailScope() && searchFitAps()" />
                <el-button link :disabled="detailLoading" @click="currentDetailScope() && searchFitAps()">{{ t('device_inventory.fit_ap.search', '查找 FIT-AP') }}</el-button>
                <p v-if="!detail.fit_aps.items.length">{{ fitApSearch ? t('device_inventory.fit_ap.no_match', '没有匹配的 FIT-AP') : t('device_inventory.fit_ap.none', '暂无关联 FIT-AP') }}</p>
                <ul class="inventory-related-list"><li v-for="ap in detail.fit_aps.items" :key="String(ap.device_id)">
                  <el-button link type="primary" :disabled="detailLoading || detailTrail.length >= 20" @click="openRelatedDevice(String(ap.device_id), 'fit_ap')">{{ ap.name }}</el-button><span v-if="ap.retired"> · 已退役</span>
                </li></ul>
                <el-button v-if="detail.fit_aps.has_more" link :disabled="detailLoading" @click="moreDetail('fit_aps')">加载更多 FIT-AP</el-button>
              </section>
              <DeviceInventoryFacts v-if="detail.device.kind === 'switch' || detail.device.kind === 'fit_ap'"
                :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail"
                :enrolled-history-read="enrolledHistoryRead" />
              <V2DeviceDiagnosticPanel v-if="detail.device.kind === 'switch' || detail.device.kind === 'ac' || detail.device.kind === 'mr'"
                :site-id="expectedSiteId" :launch-id="expectedLaunchId" :detail="detail" />
              <div class="device-detail-actions">
                <el-button :disabled="!capability.update || detail.device.retired || busy || !actionRow"
                  @click="editDetail">编辑</el-button>
                <el-button type="danger" plain :disabled="!capability.retire || detail.device.retired || detail.device.kind === 'fit_ap' || busy || !actionRow"
                  @click="retireDetail">退役</el-button>
                <el-button v-if="replacementAllowed && detail.device.retired && detail.device.kind !== 'fit_ap'"
                  data-testid="inventory-register-replacement" :disabled="busy || detailLoading || !actionRow"
                  @click="replaceDetail">登记替换设备</el-button>
              </div>
            </template>
          </div>
        </ContextPanel>
      </div>
    </div>
    <el-dialog v-model="organizationRenameOpen" :title="t('devices.inventory.organization_manage', '管理组织名称')" width="min(560px, 92vw)" :close-on-click-modal="!organizationRenameBusy" :close-on-press-escape="!organizationRenameBusy">
      <el-form label-width="90px" :disabled="organizationRenameBusy">
        <el-form-item :label="t('devices.inventory.organization_select', '组织')"><el-select v-model="organizationRenameId" data-testid="organization-rename-id" :placeholder="t('devices.inventory.organization_select', '选择组织')">
          <el-option v-for="organization in organizations" :key="identity(organization.org_id)" :value="identity(organization.org_id)"
            :label="organization.name + ' · ' + organization.kind + ' · ' + identity(organization.org_id)" :disabled="organization.retired" />
        </el-select></el-form-item>
        <el-form-item :label="t('devices.inventory.organization_name', '名称')"><el-input v-model="organizationRenameName" data-testid="organization-rename-name" maxlength="255" /></el-form-item>
      </el-form>
      <el-alert v-if="organizationRenameError" :title="organizationRenameError" type="error" :closable="false" />
      <template #footer>
        <el-button :disabled="organizationRenameBusy" @click="organizationRenameOpen=false">取消</el-button>
        <el-button data-testid="organization-rename-save" type="primary" :loading="organizationRenameBusy" :disabled="organizationRenameBusy||!organizationRenameName.trim()||!organizationRenameId" @click="saveOrganizationRename">{{ t('devices.inventory.organization_save_name', '保存名称') }}</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="organizationCreateOpen" :title="t('devices.inventory.organization_create', '新建组织')" width="min(560px, 92vw)" :close-on-click-modal="!organizationCreateBusy" :close-on-press-escape="!organizationCreateBusy">
      <el-form label-width="90px" :disabled="organizationCreateBusy">
        <el-form-item :label="t('devices.inventory.organization_name', '名称')"><el-input v-model="organizationCreateName" data-testid="organization-create-name" maxlength="255" /></el-form-item>
        <el-form-item label="类型"><el-select v-model="organizationCreateKind" data-testid="organization-create-kind"><el-option v-for="item in organizationCreateKinds" :key="item.value" :label="item.label" :value="item.value" /></el-select></el-form-item>
        <el-form-item label="上级组织"><el-select v-model="organizationCreateParent" data-testid="organization-create-parent" placeholder="选择上级组织"><el-option v-for="organization in organizations" :key="identity(organization.org_id)" :value="identity(organization.org_id)" :label="organization.name + ' · ' + organization.kind" :disabled="organization.retired" /></el-select></el-form-item>
      </el-form>
      <el-alert v-if="organizationCreateError" :title="organizationCreateError" type="error" :closable="false" />
      <template #footer><el-button :disabled="organizationCreateBusy" @click="organizationCreateOpen=false">取消</el-button><el-button data-testid="organization-create-save" type="primary" :loading="organizationCreateBusy" :disabled="organizationCreateBusy||!organizationCreateName.trim()||!organizationCreateParent" @click="saveOrganizationCreate">保存</el-button></template>
    </el-dialog>
    <el-dialog v-model="addressDialog" :title="'变更' + editorAddressLabel" width="min(480px, 92vw)"
      :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy">
      <el-form label-width="100px" :disabled="busy" @submit.prevent="submitAddress">
        <el-form-item label="当前地址"><span class="primary-address-current">{{ editorCurrentAddress?.address }}</span></el-form-item>
        <el-form-item label="新地址" :error="replacementError">
          <el-input v-model="replacementAddress" :data-testid="'inventory-new-' + editorRoleName + '-address'" maxlength="45"
            :aria-label="'新' + editorAddressLabel" autocomplete="off" placeholder="IPv4 / IPv6" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="busy" @click="addressDialog = false">取消</el-button>
        <el-button :data-testid="'inventory-submit-' + editorRoleName + '-address'" type="primary" :loading="busy"
          :disabled="busy || !addressEditor || !addressChangeAllowed(addressEditor.role) || !canonicalReplacement || Boolean(replacementError)"
          @click="submitAddress">变更地址</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="visible" :title="mode === 'create' ? '新建设备' : '编辑设备'"
      width="min(1120px, 96vw)" top="4vh" :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy">
      <el-alert v-if="state" :title="state" type="warning" show-icon :closable="false" />
      <el-skeleton v-if="editorLoading" :rows="6" />
      <el-form v-else label-width="118px" class="device-write-form" :disabled="busy">
        <div class="form-grid">
          <section class="form-section"><h3>基础信息</h3>
            <el-form-item label="设备名称 *"><el-input v-model="form.name" data-testid="inventory-device-name" maxlength="255" /></el-form-item>
            <el-form-item label="组织归属"><el-tree-select v-model="form.organization" :data="assignableTree" node-key="id"
              :props="{ value: 'id', label: 'label', children: 'children' }" check-strictly clearable filterable
              placeholder="未分组" style="width:100%" /></el-form-item>
            <el-form-item label="设备类型"><el-select v-model="form.kind" :disabled="mode === 'edit' && metadataOnly" style="width:100%">
              <el-option v-for="(label,value) in (mode === 'edit' ? labels : ordinaryLabels)" :key="value" :label="label" :value="value" />
            </el-select></el-form-item>
          </section>
          <section class="form-section"><h3>连接</h3>
            <template v-if="addressListRequired">
              <dl class="inventory-editor-addresses" data-testid="inventory-editor-addresses">
                <template v-for="item in editorAddresses" :key="item.id">
                  <dt>{{ item.role === 'PRIMARY' ? t('devices.editor.primary_address', '主管理地址') : item.role === 'BACKUP' ? t('devices.editor.backup_address', '备用管理地址') : item.role }}</dt>
                  <dd>{{ item.address }}</dd>
                </template>
              </dl>
              <el-alert :title="addressListNotice" type="info" :closable="false" />
            </template>
            <template v-else>
              <el-form-item :label="mode === 'create' && ordinaryCreate ? '主管理地址 *' : '主管理地址'"><el-input v-model="form.primary" data-testid="inventory-primary-address" :disabled="mode === 'edit' && !canCorrectAddress('PRIMARY')" /></el-form-item>
              <el-form-item :label="mode === 'create' && ordinaryCreate ? '备用地址（可选）' : '备用管理地址'"><el-input v-model="form.backup" data-testid="inventory-backup-address" :disabled="mode === 'edit' && !canCorrectAddress('BACKUP')" /></el-form-item>
              <el-alert v-if="mode === 'edit'" :title="canAddPrimary() ? '可补充缺失的主管理地址，已有管理地址及历史身份保持不变。' : canAddBackup() ? '可补充缺失的备用地址，主管理地址及历史整数身份保持不变。' : canCorrectAddress('PRIMARY') || canCorrectAddress('BACKUP')
                ? '仅可校正尚无采集证据的既有地址，后端将独立核验。已使用地址不得直接修改；不能新增或删除主备角色。'
                : '已有管理地址的整数身份受历史引用保护，当前不可校正、替换或删除。'" type="info" :closable="false" />
            </template>
          </section>
        </div>
      </el-form>
      <template #footer><div class="write-footer"><span>只保存当前局点已授权的基础资料。</span><div>
        <el-button :disabled="busy" @click="visible = false">取消</el-button>
        <el-button data-testid="inventory-save" type="primary" :loading="busy" :disabled="editorLoading || !permitted" @click="saveAndPresent">保存</el-button>
      </div></div></template>
    </el-dialog>
  </section>
</template>

<style scoped src="./deviceWorkspace.css"></style>
<style scoped>
.inventory-filter-row { grid-template-columns: minmax(180px, 2fr) auto minmax(120px, 1fr); }
.inventory-pagination { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; padding: 8px 12px 0; }
.inventory-pagination :deep(.el-select) { width: 120px; }
.inventory-related-list { padding-inline-start: 20px; overflow-wrap: anywhere; }
.inventory-editor-addresses { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 8px 16px; max-height: 260px; overflow: auto; }
.inventory-editor-addresses dd { margin: 0; overflow-wrap: anywhere; }
.primary-address-current { overflow-wrap: anywhere; }
</style>
