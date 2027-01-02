import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { createIntegerCatalogDevice, updateIntegerCatalogDevice, retireIntegerCatalogDevice, getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { changeDeviceBackupAddress, changeDevicePrimaryAddress, getDeviceManagementAddressRoles, getIntegerInventoryDetail,
  moveDeviceOrganizations, registerDeviceReplacement, retireDeviceSelection, swapDeviceManagementAddressRoles,
  type DeviceBatchMoveDestination, type DeviceManagementAddressRoles, type InventoryDetail, type InventoryDevice } from '../../api/v2DeviceInventory'
import { apiErrorDetail } from '../../api/client'
import { getRuntimeConfig } from '../../platform/runtime'
import { t } from '../../i18n/runtime'
import { useConfirm } from '../../components/feedback/useConfirm'
import { identity, inventoryWriteReady, inventoryDeviceCreateReady, inventoryDeviceRetireReady, inventoryBackupAddReady, inventoryPrimaryAddReady,inventoryDeviceBatchOrganizationReady,inventoryDeviceBatchRetireReady,inventoryDeviceBatchCreateReady,inventoryPortCreateReady,inventoryFitApControllerCreateReady,inventoryFitApControllerReplaceReady } from './deviceInventoryIdentity'
import type { InventoryScope } from './useDeviceInventory'
import { inventoryBackupAddressChangeReady, inventoryDeviceReplacementReady, inventoryManagementAddressRoleSwapReady,
  inventoryPrimaryAddressChangeReady, supportsManagementAddressChange } from './deviceInventoryIdentity'

type Permission = 'create' | 'update' | 'retire'
const disabled = () => ({ create: false, update: false, retire: false })
type Capability = Record<Permission, boolean>
const selectedByUnattendedPlan = 'stop and drain the unattended plan before retiring its devices'
const vehicleMrRetirementConflict = 'VEHICLE_MR_ASSIGNMENT_BLOCKS_RETIREMENT'
const unattendedRetirementMessage = () => t('devices.batch.retire_active_plan', '设备仍在无人值守采集计划中。请停止计划并确认采集任务已排空，再退役所选设备。')

function comparableAddress(value: string | null): string | null {
  if (value?.includes(':')) {
    try { return new URL(`http://[${value}]`).hostname.slice(1, -1) } catch { return value }
  }
  return value
}

export type ManagementAddressRole = 'PRIMARY' | 'BACKUP'

export function canonicalManagementAddress(input: string): string {
  const address = input.trim()
  if (address.includes(':') && /^[0-9a-f:.]+$/i.test(address)) {
    try { return new URL('http://[' + address + ']').hostname.slice(1, -1) } catch { return '' }
  }
  const octets = address.split('.')
  return octets.length === 4 && octets.every(value => /^(0|[1-9][0-9]{0,2})$/.test(value) && Number(value) <= 255) ? address : ''
}

export function activeManagementAddress(detail: InventoryDetail, role: ManagementAddressRole) {
  if (!supportsManagementAddressChange(detail.device.kind) || detail.device.retired
    || detail.addresses.has_more !== false || detail.addresses.next_cursor !== null) return
  const matches = detail.addresses.items.filter(item => item.role === role)
  const address = matches[0]
  if (matches.length === 1 && address?.address && canonicalManagementAddress(address.address) === address.address) return address
}

function matchesManagementAddressRoles(detail: InventoryDetail, roles: DeviceManagementAddressRoles): boolean {
  const primary = activeManagementAddress(detail, 'PRIMARY')
  const backup = activeManagementAddress(detail, 'BACKUP')
  return detail.addresses.items.length === 2 && !!primary && !!backup
    && identity(primary.address_id) === identity(roles.primary_address_id) && primary.address === roles.primary_address
    && identity(backup.address_id) === identity(roles.backup_address_id) && backup.address === roles.backup_address
}

function canonicalOrg(value: string) {
  if (!value) return null
  const id = identity(value)
  return BigInt(id) <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(id) : id
}

export function useDeviceInventoryWrite(scope: InventoryScope, reload: () => Promise<boolean>) {
  const capability = ref<Capability>(disabled())
  const capabilityRefreshing = ref(false)
  const busy = ref(false)
  const state = ref('')
  const batchRetireSummary = ref('')
  const batchOrganizationAllowed=ref(false)
  const batchCreateAllowed=ref(false)
  const portCreateAllowed=ref(false)
  const fitApControllerCreateAllowed=ref(false)
  const fitApControllerReplaceAllowed=ref(false)
  const batchRetireAtomicAllowed=ref(false)
  const batchOrganizationSummary=ref('')
  const visible = ref(false)
  const mode = ref<'create' | 'edit'>('create')
  const editing = ref('')
  const editorLoading = ref(false)
  const baselineAddresses = ref('')
  const baselineAddressIds = ref('')
  const baselineAddressRows = ref<{ id: string; role: string; address: string }[]>([])
  const baselineComplete = ref(false)
  const addressCorrectionAuthorized = ref(false)
  const backupAddAuthorized = ref(false)
  const primaryAddAuthorized = ref(false)
  const metadataOnly = ref(false)
  const ordinaryCreate = ref(false)
  const replacementAllowed = ref(false)
  const primaryAddressChangeAllowed = ref(false)
  const backupAddressChangeAllowed = ref(false)
  const addressRoleSwapAllowed = ref(false)
  const addressChangeAllowed = (role: ManagementAddressRole) =>
    role === 'PRIMARY' ? primaryAddressChangeAllowed.value : backupAddressChangeAllowed.value
  const baselineDevice = ref<{ name: string; kind: string; organization: string }>()
  const form = reactive({ name: '', kind: 'other', organization: '', primary: '', backup: '' })
  const { confirm } = useConfirm()
  let statusRequest: AbortController | undefined
  let readbackRequest: AbortController | undefined
  let generation = 0
  let mounted = true

  function active(site: string, launch: string, stamp = generation): boolean {
    if (!mounted || stamp !== generation || scope.expectedSiteId !== site || scope.expectedLaunchId !== launch) return false
    try {
      const runtime = getRuntimeConfig()
      return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === site
        && runtime.integerPersistentReadOnly?.launchId === launch
    } catch { return false }
  }
  function verifyBinding(result: { site_id: number | string; launch_id: string }, site: string, launch: string) {
    if (identity(result.site_id) !== site || result.launch_id !== launch) throw new Error('写入回执与当前局点不匹配')
  }

  async function refreshCapability(): Promise<boolean> {
    statusRequest?.abort()
    capabilityRefreshing.value = true
    capability.value = disabled()
    addressCorrectionAuthorized.value = false
    backupAddAuthorized.value = false
    primaryAddAuthorized.value = false
    metadataOnly.value = false
    ordinaryCreate.value = false
    replacementAllowed.value = false
    primaryAddressChangeAllowed.value = false
    backupAddressChangeAllowed.value = false
    addressRoleSwapAllowed.value = false
    batchOrganizationAllowed.value=false;batchRetireAtomicAllowed.value=false;batchCreateAllowed.value=false;portCreateAllowed.value=false;fitApControllerCreateAllowed.value=false;fitApControllerReplaceAllowed.value=false
    const request = statusRequest = new AbortController()
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) { capabilityRefreshing.value = false; return false }
    try {
      const result = await getIntegerRuntimeReady(request.signal)
      if (request.signal.aborted || statusRequest !== request || !active(site, launch, stamp)) return false
      const full = inventoryWriteReady(result, site, launch)
      const update = inventoryWriteReady(result, site, launch, true)
      ordinaryCreate.value = !full && inventoryDeviceCreateReady(result, site, launch)
      const retire = full || inventoryDeviceRetireReady(result, site, launch)
      replacementAllowed.value = inventoryDeviceReplacementReady(result, site, launch)
      primaryAddressChangeAllowed.value = inventoryPrimaryAddressChangeReady(result, site, launch)
      backupAddressChangeAllowed.value = inventoryBackupAddressChangeReady(result, site, launch)
      addressRoleSwapAllowed.value = inventoryManagementAddressRoleSwapReady(result, site, launch)
      batchOrganizationAllowed.value=inventoryDeviceBatchOrganizationReady(result,site,launch)
      batchRetireAtomicAllowed.value=inventoryDeviceBatchRetireReady(result,site,launch)
      batchCreateAllowed.value=inventoryDeviceBatchCreateReady(result,site,launch)
      portCreateAllowed.value=inventoryPortCreateReady(result,site,launch)
      fitApControllerCreateAllowed.value=inventoryFitApControllerCreateReady(result,site,launch)
      fitApControllerReplaceAllowed.value=inventoryFitApControllerReplaceReady(result,site,launch)
      if (!update && !ordinaryCreate.value && !retire) return false
      metadataOnly.value = !full
      capability.value = { create: full || ordinaryCreate.value, update, retire }
      addressCorrectionAuthorized.value = full && result.address_correction_enabled === true
      backupAddAuthorized.value = !full && inventoryBackupAddReady(result, site, launch)
      primaryAddAuthorized.value = !full && inventoryPrimaryAddReady(result, site, launch)
      return true
    } catch { return false }
    finally { if (statusRequest === request) capabilityRefreshing.value = false }
  }

  function openCreate(organization: string) {
    if (!capability.value.create || busy.value) return
    mode.value = 'create'; editing.value = ''; state.value = ''; clearAddressBaseline()
    Object.assign(form, { name: '', kind: 'other', organization: organization === '__ungrouped__' ? '' : organization, primary: '', backup: '' })
    visible.value = true
  }
  function addressSignature(detail: Awaited<ReturnType<typeof getIntegerInventoryDetail>>) {
    return JSON.stringify([detail.addresses.has_more, detail.addresses.next_cursor,
      ...detail.addresses.items.map(item => [identity(item.address_id), item.role, item.address])])
  }
  function addressIdSignature(detail: Awaited<ReturnType<typeof getIntegerInventoryDetail>>) {
    return JSON.stringify([detail.addresses.has_more, detail.addresses.next_cursor,
      ...detail.addresses.items.map(item => [identity(item.address_id), item.role])])
  }
  function clearAddressBaseline() {
    baselineAddresses.value = ''; baselineAddressIds.value = ''; baselineAddressRows.value = []
    baselineComplete.value = false; baselineDevice.value = undefined
  }
  function oldRoleAddress(role: 'PRIMARY' | 'BACKUP') {
    return baselineAddressRows.value.find(item => item.role === role)?.address ?? null
  }
  const addressRoleShapeValid = computed(() => baselineComplete.value
    && baselineAddressRows.value.every(item => item.role === 'PRIMARY' || item.role === 'BACKUP')
    && new Set(baselineAddressRows.value.map(item => item.role)).size === baselineAddressRows.value.length
    && new Set(baselineAddressRows.value.map(item => item.id)).size === baselineAddressRows.value.length)
  const addressListRequired = computed(() => mode.value === 'edit'
    && Boolean(baselineAddresses.value) && !addressRoleShapeValid.value)
  const addressListNotice = computed(() => !baselineComplete.value
    ? t('devices.editor.addresses_incomplete', '仅显示已加载地址。请在设备详情加载更多地址；此处仅编辑基础信息。')
    : new Set(baselineAddressRows.value.map(item => item.role)).size !== baselineAddressRows.value.length
      ? t('devices.editor.multiple_addresses', '同一角色有多个地址，仅编辑基础信息，已有地址保持不变。')
      : t('devices.editor.address_shape_unverified', '地址结构未确认，仅编辑基础信息，已有地址保持不变。'))
  function canAddBackup() {
    return mode.value === 'edit' && backupAddAuthorized.value && addressRoleShapeValid.value
      && oldRoleAddress('PRIMARY') !== null && oldRoleAddress('BACKUP') === null
  }
  function canAddPrimary() {
    return mode.value === 'edit' && primaryAddAuthorized.value && addressRoleShapeValid.value && oldRoleAddress('PRIMARY') === null
  }
  function canCorrectAddress(role: 'PRIMARY' | 'BACKUP') {
    return mode.value === 'edit' && addressRoleShapeValid.value
      && (addressCorrectionAuthorized.value && oldRoleAddress(role) !== null || role === 'BACKUP' && canAddBackup() || role === 'PRIMARY' && canAddPrimary())
  }
  async function openEdit(row: InventoryDevice) {
    if (!capability.value.update || row.retired || busy.value) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    mode.value = 'edit'; editing.value = identity(row.device_id); state.value = ''; clearAddressBaseline()
    Object.assign(form, { name: '', kind: 'other', organization: '', primary: '', backup: '' })
    visible.value = true; editorLoading.value = true; busy.value = true
    const request = readbackRequest = new AbortController()
    try {
      const actual = await getIntegerInventoryDetail(site, editing.value, { signal: request.signal })
      if (!active(site, launch, stamp) || request.signal.aborted) return
      verifyBinding(actual, site, launch)
      if (identity(actual.device.device_id) !== editing.value || actual.device.retired) throw new Error('设备编辑身份已变化')
      baselineDevice.value = { name: actual.device.name, kind: actual.device.kind, organization: identity(actual.device.org_id) }
      baselineAddresses.value = addressSignature(actual)
      baselineAddressIds.value = addressIdSignature(actual)
      baselineAddressRows.value = actual.addresses.items.map(item => ({ id: identity(item.address_id), role: item.role, address: item.address }))
      baselineComplete.value = !actual.addresses.has_more && actual.addresses.next_cursor === null
      Object.assign(form, { name: actual.device.name, kind: actual.device.kind,
        organization: actual.device.org_id === null ? '' : identity(actual.device.org_id),
        primary: actual.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? '',
        backup: actual.addresses.items.find(item => item.role === 'BACKUP')?.address ?? '' })
    } catch (cause) {
      if (active(site, launch, stamp)) state.value = cause instanceof Error ? cause.message : '设备编辑资料读取失败'
    } finally {
      if (stamp === generation) { busy.value = false; editorLoading.value = false }
    }
  }

  const permitted = computed(() => mode.value === 'create' ? capability.value.create : capability.value.update && Boolean(baselineAddresses.value))

  async function save() {
    if (!visible.value || !permitted.value || busy.value) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    const action = mode.value === 'create' ? 'create' : 'update'
    const original = editing.value
    let orgId: ReturnType<typeof canonicalOrg>
    try { orgId = canonicalOrg(form.organization) } catch { state.value = '组织选择无效'; return }
    const payload = { name: form.name.trim(), kind: form.kind, org_id: orgId }
    const primary = form.primary.trim() || null, backup = form.backup.trim() || null
    const correction = action === 'update' && (
      comparableAddress(primary) !== comparableAddress(oldRoleAddress('PRIMARY'))
      || comparableAddress(backup) !== comparableAddress(oldRoleAddress('BACKUP'))
    )
    const addingBackup = correction && canAddBackup() && backup !== null
      && comparableAddress(primary) === comparableAddress(oldRoleAddress('PRIMARY'))
    const addingPrimary = correction && canAddPrimary() && primary !== null
      && comparableAddress(backup) === comparableAddress(oldRoleAddress('BACKUP'))
    const addingAddress = addingPrimary || addingBackup
    if (correction && !addingAddress && (!addressCorrectionAuthorized.value || !addressRoleShapeValid.value
      || Boolean(primary) !== Boolean(oldRoleAddress('PRIMARY')) || Boolean(backup) !== Boolean(oldRoleAddress('BACKUP')))) {
      state.value = backupAddAuthorized.value || primaryAddAuthorized.value ? '仅允许一次补充一个缺失管理地址，不得改变已有地址。'
        : '仅允许已批准的未采集地址校正，不得新增、删除或混淆主备地址。'
      return
    }
    if (!payload.name || payload.name.length > 255) { state.value = '请输入有效设备名称'; return }
    if (action === 'create' && ordinaryCreate.value && !primary) { state.value = '请输入主管理地址，备用地址可选。'; return }
    if (!active(site, launch, stamp)) return
    busy.value = true
    state.value = ''
    let wrote = false
    let dispatched = false
    let ordinaryAllocation = false
    try {
      if (!await refreshCapability() || !active(site, launch, stamp) || !capability.value[action]) throw new Error('当前运行范围未授权写入')
      if (action === 'create' && ordinaryCreate.value && !primary) throw new Error('请输入主管理地址，备用地址可选。')
      ordinaryAllocation = action === 'create' && ordinaryCreate.value
      if (action === 'update' && metadataOnly.value && payload.kind !== baselineDevice.value?.kind) {
        throw new Error('普通基础资料编辑不得改变设备类型')
      }
      const originalDevice = baselineDevice.value
      if (action === 'update' && originalDevice && ['switch', 'ac'].includes(originalDevice.kind)
        && !['switch', 'ac'].includes(payload.kind)) {
        const accepted = await confirm({ type:'WARNING',
          title:t('devices.editor.kind_change_title','更改设备类型会影响配置历史入口'),
          message:t('devices.editor.kind_change_history','设备「{name}」（ID {id}）改为其他类型后，已有配置快照数据保留，但配置中心的历史查看、对比和导出入口将不可用。请先保存需要的配置证据，再确认继续。')
            .replace('{name}',()=>originalDevice.name).replace('{id}',original),
          confirmText:t('devices.editor.kind_change_confirm','继续更改类型') })
        if (!accepted || !active(site, launch, stamp) || !visible.value || mode.value !== 'edit'
          || editing.value !== original || baselineDevice.value !== originalDevice) return
        if (form.kind !== payload.kind || form.name.trim() !== payload.name || canonicalOrg(form.organization) !== payload.org_id
          || form.primary.trim() !== (primary ?? '') || form.backup.trim() !== (backup ?? '')) {
          throw new Error(t('devices.editor.kind_change_stale','设备资料已变化，请重新保存并确认。'))
        }
        if (!await refreshCapability() || !active(site, launch, stamp) || !capability.value.update || metadataOnly.value) {
          throw new Error(t('devices.editor.kind_change_unavailable','当前运行范围未授权设备类型修改。'))
        }
      }
      if (correction) {
        if (addingBackup ? !canAddBackup() : addingPrimary ? !canAddPrimary() : !addressCorrectionAuthorized.value) throw new Error(addingAddress ? '当前局点未获管理地址新增授权' : '当前局点未获管理地址校正授权')
        const request = readbackRequest = new AbortController()
        const current = await getIntegerInventoryDetail(site, original, { signal: request.signal })
        if (!active(site, launch, stamp) || request.signal.aborted) return
        verifyBinding(current, site, launch)
        if (identity(current.device.device_id) !== original || current.device.retired
          || addressSignature(current) !== baselineAddresses.value) throw new Error('管理地址资料已变化，请关闭后重新读取')
        // Address writes carry the editable archive fields as well as both roles.
        const baseline = baselineDevice.value
        if (!baseline || current.device.name !== baseline.name || current.device.kind !== baseline.kind
          || identity(current.device.org_id) !== baseline.organization) {
          throw new Error('设备档案已变化，未提交管理地址；请关闭后重新读取。')
        }
      }
      dispatched = true
      const result = action === 'create'
        ? await createIntegerCatalogDevice(site, { ...payload, primary_address: primary, backup_address: backup })
        : await updateIntegerCatalogDevice(site, original, {
          ...payload,
          expected_name: baselineDevice.value!.name,
          expected_kind: baselineDevice.value!.kind,
          expected_org_id: baselineDevice.value!.organization || null,
          ...(correction ? {
            primary_address: primary, backup_address: backup,
            expected_primary_address: oldRoleAddress('PRIMARY'),
            expected_backup_address: oldRoleAddress('BACKUP'),
          } : {}),
        })
      wrote = true
      if (!active(site, launch, stamp)) return
      verifyBinding(result, site, launch)
      const id = identity(result.device_id)
      if (action === 'update' && id !== original) throw new Error('设备身份回执不一致')
      const request = readbackRequest = new AbortController()
      const actual = await getIntegerInventoryDetail(site, id, { signal: request.signal })
      if (!active(site, launch, stamp) || request.signal.aborted) return
      verifyBinding(actual, site, launch)
      if (identity(actual.device.device_id) !== id || actual.device.name !== payload.name || actual.device.kind !== payload.kind
        || identity(actual.device.org_id) !== identity(payload.org_id) || actual.device.retired) throw new Error('设备保存后的真实读回未确认')
      if (action === 'update' && !correction && addressSignature(actual) !== baselineAddresses.value) throw new Error('管理地址身份读回不一致')
      if (correction && !addingAddress && (addressIdSignature(actual) !== baselineAddressIds.value
        || comparableAddress(actual.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null) !== comparableAddress(primary)
        || comparableAddress(actual.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null) !== comparableAddress(backup))) {
        throw new Error('管理地址校正后的整数身份或地址读回不一致')
      }
      if (addingAddress && (actual.addresses.has_more || actual.addresses.next_cursor !== null
        || actual.addresses.items.length !== baselineAddressRows.value.length + 1
        || baselineAddressRows.value.some(old => !actual.addresses.items.some(item => identity(item.address_id) === old.id
          && item.role === old.role && comparableAddress(item.address) === comparableAddress(old.address)))
        || comparableAddress(actual.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null) !== comparableAddress(primary)
        || comparableAddress(actual.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null) !== comparableAddress(backup)
        || new Set(actual.addresses.items.map(item => identity(item.address_id))).size !== actual.addresses.items.length
      )) throw new Error('新增管理地址的整数身份未确认')
      if (ordinaryAllocation && (
        actual.addresses.has_more || actual.addresses.next_cursor !== null
        || actual.addresses.items.length !== (backup ? 2 : 1)
        || new Set(actual.addresses.items.map(item => item.role)).size !== actual.addresses.items.length
        || new Set(actual.addresses.items.map(item => identity(item.address_id))).size !== actual.addresses.items.length
      )) throw new Error('新增设备的管理地址整数身份未确认')
      if (action === 'create' && (
        comparableAddress(actual.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null) !== comparableAddress(primary)
        || comparableAddress(actual.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null) !== comparableAddress(backup)
      )) throw new Error('新增设备管理地址读回不一致')
      visible.value = false
      const reloaded = await reload().catch(() => false)
      if (active(site, launch, stamp)) {
        if (reloaded) ElMessage.success(action === 'create' ? '设备已创建' : '设备已保存')
        else ElMessage.warning(t('devices.editor.refresh_failed', '设备写入已回读确认，但列表刷新失败，请手动刷新核对。'))
        // Caller may present this exact, already verified product readback.
        // Never return a submission receipt or an unconfirmed/stale response.
        return actual
      }
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      const failure = apiErrorDetail(cause)
      const failureStatus = failure.status ?? 0
      if (!wrote && dispatched && failureStatus === 409 && failure.code === 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED') {
        state.value = t('devices.editor.static_capacity_exceeded', '基础资料超过快照容量上限，变更未写入。')
        return
      }
      const identityConflict = !wrote && dispatched && failure.code === 'HTTP_ERROR' && (
        ordinaryAllocation && failureStatus === 400
          && failure.originalMessage === 'ordinary device identity already exists; reconcile before new allocation'
        || action === 'update' && failureStatus === 409
          && failure.originalMessage === 'device identity already exists; reconcile before editing'
      )
      const uncertain = wrote || (dispatched && (
        (ordinaryAllocation || addingAddress) && failureStatus === 409 && !identityConflict
        || ![400, 401, 403, 404, 409, 422].includes(failureStatus)
      ))
      state.value = uncertain ? '写入结果或真实读回未确认；请刷新核对，不要重复提交。'
        : cause instanceof Error ? cause.message : '设备保存失败'
      if (identityConflict && !uncertain) {
        state.value = t('devices.editor.identity_conflict','相同名称、类型、组织及主管理地址的设备已存在（包括退役设备），本次未写入。请核对或调整后重试。')
      }
      if (correction && dispatched && !uncertain) {
        const detail = apiErrorDetail(cause)
        if (detail.status === 400 && detail.originalMessage.toLowerCase().includes('no collection evidence')) {
          state.value = '局点已有采集证据、历史或来源绑定，不能直接校正已使用的地址。'
        } else if ([401, 403, 404, 405].includes(detail.status)) {
          state.value = '当前局点未获管理地址校正授权。'
        }
      }
      if (uncertain) { visible.value = false; ElMessage.warning(state.value); await reload() }
    } finally {
      if (stamp === generation) { busy.value = false; void refreshCapability() }
    }
  }

  async function retire(row: InventoryDevice) {
    if (!capability.value.retire || row.retired || busy.value) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    const id = identity(row.device_id)
    const selected = { device_id: id, name: row.name, kind: row.kind, org_id: identity(row.org_id) || null,
      primary_address: row.primary_address, backup_address: row.backup_address }
    const requiresExactRetirement = metadataOnly.value || batchRetireAtomicAllowed.value
    let exactRetirement = false
    busy.value = true
    let confirmed = false
    let wrote = false
    let dispatched = false
    try {
      if (!await confirm({ type: 'WARNING', title: '退役设备', message: `确定退役设备「${selected.name}」？`,
        detail: '退役保留设备整数身份及历史引用，不永久删除业务数据。',
        confirmText: '确认退役', width: 'min(720px, calc(100vw - 32px))' })) return
      confirmed = true
      if (!active(site, launch, stamp)) return
      if (!await refreshCapability() || !active(site, launch, stamp) || !capability.value.retire) throw new Error('当前运行范围未授权退役')
      exactRetirement = batchRetireAtomicAllowed.value
      if ((requiresExactRetirement || metadataOnly.value) && !exactRetirement) throw new Error('当前运行范围未授权退役')
      const beforeRequest = readbackRequest = new AbortController()
      const before = await getIntegerInventoryDetail(site, id, { signal: beforeRequest.signal })
      if (!active(site, launch, stamp) || beforeRequest.signal.aborted) return
      verifyBinding(before, site, launch)
      if (identity(before.device.device_id) !== id || before.device.retired || before.device.name !== selected.name
        || before.device.kind !== selected.kind || identity(before.device.org_id) !== (selected.org_id ?? '')
        || comparableAddress(before.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null) !== comparableAddress(selected.primary_address)
        || comparableAddress(before.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null) !== comparableAddress(selected.backup_address)) {
        throw new Error('所选设备已变更，请核对当前资料')
      }
      dispatched = true
      const result = exactRetirement
        ? await retireDeviceSelection(site, launch, [selected])
        : await retireIntegerCatalogDevice(site, id)
      wrote = true
      if (!active(site, launch, stamp)) return
      verifyBinding(result, site, launch)
      const receiptMatches = exactRetirement
        ? 'device_ids' in result && result.device_ids.length === 1 && identity(result.device_ids[0]) === id
        : 'device_id' in result && identity(result.device_id) === id
      if (!receiptMatches || result.retired !== true) throw new Error('设备退役回执未确认')
      const request = readbackRequest = new AbortController()
      const actual = await getIntegerInventoryDetail(site, id, { signal: request.signal })
      if (!active(site, launch, stamp) || request.signal.aborted) return
      verifyBinding(actual, site, launch)
      if (identity(actual.device.device_id) !== id || !actual.device.retired) throw new Error('设备退役后的真实读回未确认')
      const reloaded = await reload().catch(() => false)
      if (active(site, launch, stamp)) {
        if (reloaded) ElMessage.success('设备已退役，历史身份保留')
        else ElMessage.warning(t('devices.editor.retire_refresh_failed', '设备退役已回读确认，历史身份保留，但列表刷新失败，请手动刷新核对。'))
      }
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      const detail = apiErrorDetail(cause)
      if (dispatched && !wrote && detail.status === 409 && detail.originalMessage === selectedByUnattendedPlan) {
        ElMessage.warning(unattendedRetirementMessage())
        return
      }
      if (dispatched && !wrote && detail.status === 409 && detail.code === vehicleMrRetirementConflict) {
        ElMessage.warning(detail.message)
        return
      }
      if (exactRetirement && dispatched && !wrote && detail.status === 409) {
        if (detail.originalMessage === 'selected device metadata changed or retired') {
          ElMessage.warning('所选设备资料已变化，未退役。请刷新后核对。')
          return
        }
        if (detail.originalMessage === 'current FIT-AP dependents must be explicitly selected') {
          ElMessage.warning('所选 AC 仍有在役 FIT-AP，未退役。')
          return
        }
      }
      const uncertain = wrote || (dispatched && ![400, 401, 403, 404, 422].includes(detail.status))
      ElMessage.warning(uncertain ? '退役结果或真实读回未确认；请刷新核对，不要重复提交。'
        : cause instanceof Error ? cause.message : '设备退役失败')
      if (uncertain) await reload()
    } finally {
      if (stamp === generation) { busy.value = false; if (confirmed) void refreshCapability() }
    }
  }


  async function replaceRetired(row: InventoryDevice) {
    if (!replacementAllowed.value || !row.retired || row.kind === 'fit_ap' || busy.value) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    const oldId = identity(row.device_id)
    busy.value = true
    let dispatched = false
    try {
      const request = readbackRequest = new AbortController()
      const previous = await getIntegerInventoryDetail(site, oldId, { signal: request.signal })
      if (!active(site, launch, stamp) || request.signal.aborted) return
      verifyBinding(previous, site, launch)
      const addresses = previous.addresses.items
      const primary = addresses.find(item => item.role === 'PRIMARY')
      const backup = addresses.find(item => item.role === 'BACKUP')
      const endpoint = primary ?? backup
      const old = previous.device
      if (identity(old.device_id) !== oldId || !old.retired || old.kind === 'fit_ap' || !endpoint
        || previous.addresses.has_more || previous.addresses.next_cursor !== null
        || addresses.length !== (primary && backup ? 2 : 1)) {
        throw new Error('登记替换需要已退役档案及明确的管理地址，请核对设备详情。')
      }
      if (!await confirm({ type: 'WARNING', title: '登记替换设备',
        message: `为「${old.name}」（原设备 ID ${oldId}，${primary ? '主管理' : '备用管理'}地址 ${endpoint.address}）登记新设备？`,
        detail: '新设备沿用上述安装资料，获得全新设备及地址 ID。旧设备保留历史；请为新设备重新配置所需的采集任务和连接。',
        confirmText: '确认登记新设备' })) return
      if (!active(site, launch, stamp)) return
      if (!await refreshCapability() || !active(site, launch, stamp) || !replacementAllowed.value) {
        throw new Error('当前局点未授权登记替换设备。')
      }
      dispatched = true
      const receipt = await registerDeviceReplacement(site, launch, oldId, {
        name: old.name, kind: old.kind, org_id: old.org_id, primary_address: primary?.address ?? null,
        backup_address: backup?.address ?? null, expected_primary_address_id: primary?.address_id ?? null,
        ...(backup && { expected_backup_address_id: backup.address_id }),
      })
      if (!active(site, launch, stamp)) return
      verifyBinding(receipt, site, launch)
      const newId = identity(receipt.device_id)
      if (!newId || newId === oldId || identity(receipt.old_device_id) !== oldId) throw new Error('替换身份回执不一致')
      const readback = { signal: request.signal, includeReplacements: true }
      const [result, original] = await Promise.all([
        getIntegerInventoryDetail(site, newId, readback),
        getIntegerInventoryDetail(site, oldId, readback),
      ])
      if (!active(site, launch, stamp) || request.signal.aborted) return
      verifyBinding(result, site, launch)
      verifyBinding(original, site, launch)
      if (identity(original.device.device_id) !== oldId || !original.device.retired
        || !original.replacements || identity(original.replacements.successor_id) !== newId
        || !result.replacements || identity(result.replacements.predecessor_id) !== oldId) {
        throw new Error('设备替换关系未确认')
      }
      const newAddresses = result.addresses.items
      const oldAddressIds = new Set(addresses.map(item => identity(item.address_id)))
      if (identity(result.device.device_id) !== newId || result.device.retired || result.device.name !== old.name
        || result.device.kind !== old.kind || identity(result.device.org_id) !== identity(old.org_id)
        || result.addresses.has_more || result.addresses.next_cursor !== null || newAddresses.length !== addresses.length
        || new Set(newAddresses.map(item => identity(item.address_id))).size !== newAddresses.length
        || newAddresses.some(item => !identity(item.address_id) || oldAddressIds.has(identity(item.address_id)))
        || !addresses.every(item => newAddresses.some(saved => saved.role === item.role && saved.address === item.address))) {
        throw new Error('换新设备或管理地址身份未确认')
      }
      const reloaded = await reload().catch(() => false)
      if (!active(site, launch, stamp)) return
      if (reloaded) ElMessage.success('替换设备已登记，新设备 ID ' + newId)
      else ElMessage.warning('替换设备已回读确认，列表刷新失败，请手动刷新。')
      return result
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      const failure = apiErrorDetail(cause)
      if (dispatched && failure.status === 409 && failure.code === 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED') {
        ElMessage.warning('基础资料超过快照容量上限，变更未写入。')
        return
      }
      if (failure.status === 409 && failure.originalMessage === 'this retired device already has a registered replacement') {
        ElMessage.warning('此退役设备已完成替换登记，请核对设备台账。')
      } else {
        ElMessage.warning(dispatched ? '登记结果或设备读回未确认，请刷新核对。'
          : cause instanceof Error ? cause.message : '设备替换预检失败。')
      }
      if (dispatched) await reload().catch(() => false)
    } finally {
      if (stamp === generation) { busy.value = false; void refreshCapability() }
    }
  }

  async function changeManagementAddress(previous: InventoryDetail, role: ManagementAddressRole, replacement: string, isCurrent: () => boolean,
    refreshInventory: () => Promise<boolean>): Promise<{ detail?: InventoryDetail } | undefined> {
    if (!addressChangeAllowed(role) || busy.value || !isCurrent()) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    const current = activeManagementAddress(previous, role)
    if (!current || canonicalManagementAddress(replacement) !== replacement || !replacement || replacement === current.address) return
    const label = role === 'PRIMARY' ? '主管理地址' : '备用管理地址'

    busy.value = true
    let dispatched = false
    try {
      verifyBinding(previous, site, launch)
      const deviceId = identity(previous.device.device_id)
      const oldId = identity(current.address_id)
      if (!deviceId || !oldId) throw new Error('设备或' + label + '身份无效')
      if (!await confirm({ type: 'WARNING', title: '变更' + label,
        message: '将「' + previous.device.name + '」的' + label + '从 ' + current.address + ' 改为 ' + replacement + '？',
        detail: '请先停止该设备的采集及控制台会话。已有历史仍关联原地址，请用新地址配置后续采集。'
          + (previous.device.kind === 'mr' ? '当前有效的车辆关联会随同一 MR 换址。' : ''),
        confirmText: '确认变更' })) return
      if (!active(site, launch, stamp) || !isCurrent()) return
      await refreshCapability()
      if (!active(site, launch, stamp) || !isCurrent()) return
      if (!addressChangeAllowed(role)) throw new Error('当前局点未授权变更' + label)

      dispatched = true
      const receipt = await (role === 'PRIMARY'
        ? changeDevicePrimaryAddress(site, launch, deviceId, { expected_primary_address_id: oldId,
          expected_primary_address: current.address, replacement_primary_address: replacement })
        : changeDeviceBackupAddress(site, launch, deviceId, { expected_backup_address_id: oldId,
          expected_backup_address: current.address, replacement_backup_address: replacement }))
      if (!active(site, launch, stamp)) return
      verifyBinding(receipt, site, launch)
      const newId = identity(receipt.address_id)
      const receiptAddress = 'primary_address' in receipt ? receipt.primary_address : receipt.backup_address
      if (receipt.model !== 'netconsole-v2-integer' || receipt.schema_version !== 1
        || (role === 'PRIMARY') !== ('primary_address' in receipt)
        || identity(receipt.device_id) !== deviceId || identity(receipt.old_address_id) !== oldId
        || !newId || previous.addresses.items.some(item => identity(item.address_id) === newId)
        || receiptAddress !== replacement) throw new Error('换址回执不一致')

      const request = readbackRequest = new AbortController()
      const result = await getIntegerInventoryDetail(site, deviceId, { signal: request.signal })
      if (!active(site, launch, stamp) || request.signal.aborted) return
      verifyBinding(result, site, launch)
      const saved = activeManagementAddress(result, role)
      if (identity(result.device.device_id) !== deviceId || result.device.kind !== previous.device.kind || !saved
        || identity(saved.address_id) !== newId || saved.address !== replacement
        || result.addresses.items.length !== previous.addresses.items.length
        || result.addresses.items.some(item => identity(item.address_id) === oldId)
        || previous.addresses.items.some(old => old !== current && !result.addresses.items.some(item =>
          identity(item.address_id) === identity(old.address_id) && item.role === old.role && item.address === old.address))) {
        throw new Error('新' + label + '未确认')
      }

      const reloaded = await refreshInventory().catch(() => false)
      if (!active(site, launch, stamp)) return
      if (isCurrent()) {
        if (reloaded) ElMessage.success(label + '已变更为 ' + saved.address)
        else ElMessage.warning('新' + label + '已核验，设备列表刷新失败，请手动刷新。')
      }
      return { detail: result }
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      if (dispatched) await refreshInventory().catch(() => false)
      if (!active(site, launch, stamp) || !isCurrent()) return
      const failure = apiErrorDetail(cause)
      if (failure.status === 409 && failure.originalMessage.includes('already belongs to current or historical Static data')) {
        ElMessage.warning('新地址已在当前或历史台账中登记，请核对后重新选择。')
      } else if (failure.status === 409 && /^drain |^stop and drain |requires confirmed .*drain/.test(failure.originalMessage)) {
        ElMessage.warning('请停止相关采集计划及控制台会话，等待任务结束后刷新核对。')
      } else if (failure.status === 409 && failure.originalMessage.startsWith('resolve future or conflicting vehicle assignments')) {
        ElMessage.warning('原 MR 地址有未来或冲突的车辆关联，请先在基础资料核对。')
      } else if (failure.status === 409 && failure.originalMessage.includes('enrolled local collector source endpoint')) {
        ElMessage.warning('原地址是已配置的本机采集源，请先调整采集源。')
      } else {
        ElMessage.warning(dispatched ? label + '变更结果未确认，请重新打开详情核对。'
          : cause instanceof Error ? cause.message : label + '变更预检失败。')
      }
      if (dispatched) return {}
    } finally {
      if (stamp === generation) busy.value = false
    }
  }

  async function swapManagementAddressRoles(previous: InventoryDetail, isCurrent: () => boolean,
    refreshInventory: () => Promise<boolean>): Promise<{ detail?: InventoryDetail } | undefined> {
    if (!addressRoleSwapAllowed.value || busy.value || !isCurrent()) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    const current = () => active(site, launch, stamp) && isCurrent()
    const deviceId = identity(previous.device.device_id)
    function verifyRoles(result: DeviceManagementAddressRoles) {
      verifyBinding(result, site, launch)
      const primaryId = identity(result.primary_address_id), backupId = identity(result.backup_address_id)
      if (identity(result.device_id) !== deviceId || !primaryId || !backupId || primaryId === backupId
        || result.primary_address === result.backup_address || (result.role_revision !== null
          && (typeof result.role_revision !== 'string' || !identity(result.role_revision)))) {
        throw new Error('管理地址角色回执不一致')
      }
      return { primaryId, backupId }
    }

    busy.value = true
    let dispatched = false
    try {
      const request = readbackRequest = new AbortController()
      const before = await getDeviceManagementAddressRoles(site, launch, deviceId, request.signal)
      if (!current() || request.signal.aborted) return
      const { primaryId, backupId } = verifyRoles(before)
      if (!matchesManagementAddressRoles(previous, before)) {
        await refreshInventory().catch(() => false)
        if (!current()) return
        ElMessage.warning('管理地址角色已变化，刷新后请重新核对并确认。')
        return {}
      }
      if (!await confirm({ type: 'WARNING', title: '互换主备管理地址',
        message: '互换「' + previous.device.name + '」的主备管理地址？'
          + '\n当前：主用 ' + before.primary_address + '，备用 ' + before.backup_address
          + '\n互换后：主用 ' + before.backup_address + '，备用 ' + before.primary_address,
        detail: '请先停止该设备的相关采集和控制台会话，等待任务排空。', confirmText: '确认互换' })) return
      if (!current()) return
      await refreshCapability()
      if (!current()) return
      if (!addressRoleSwapAllowed.value) {
        ElMessage.warning('当前局点未授权互换主备管理地址。')
        return
      }

      dispatched = true
      const receipt = await swapDeviceManagementAddressRoles(site, launch, deviceId, {
        expected_role_revision: before.role_revision,
        expected_primary_address_id: primaryId, expected_primary_address: before.primary_address,
        expected_backup_address_id: backupId, expected_backup_address: before.backup_address,
      })
      if (!current()) return
      const swapped = verifyRoles(receipt)
      if (receipt.role_revision === null || BigInt(receipt.role_revision) <= BigInt(before.role_revision ?? '0')
        || swapped.primaryId !== backupId || swapped.backupId !== primaryId
        || receipt.primary_address !== before.backup_address || receipt.backup_address !== before.primary_address) {
        throw new Error('主备管理地址互换回执不一致')
      }
      const result = await getIntegerInventoryDetail(site, deviceId, { signal: request.signal })
      if (!current() || request.signal.aborted) return
      verifyBinding(result, site, launch)
      if (identity(result.device.device_id) !== deviceId || result.device.kind !== previous.device.kind
        || !matchesManagementAddressRoles(result, receipt)) throw new Error('主备管理地址互换读回不一致')
      const reloaded = await refreshInventory().catch(() => false)
      if (!current()) return
      if (reloaded) ElMessage.success('主备管理地址已互换。')
      else ElMessage.warning('主备管理地址已核验，设备列表刷新失败，请手动刷新。')
      return { detail: result }
    } catch (cause) {
      if (!current()) return
      const failure = apiErrorDetail(cause)
      if (dispatched || failure.status === 409) {
        await refreshInventory().catch(() => false)
        if (!current()) return
        if (failure.status === 409 && /^(stop and drain |drain |.*requires confirmed .*drain)/.test(failure.originalMessage)) {
          ElMessage.warning('请停止相关采集计划及控制台会话，等待任务排空，再重新核对并确认。')
        } else {
          ElMessage.warning('主备管理地址互换结果未确认，刷新后请重新核对并确认。')
        }
        return {}
      }
      ElMessage.warning('无法核验当前主备管理地址，请刷新后重试。')
    } finally {
      if (stamp === generation) busy.value = false
    }
  }

  async function retireBatch(rows: InventoryDevice[]) {
    if (!capability.value.retire || busy.value || rows.length < 2 || rows.length > 100 || rows.some(row => row.retired)) return
    if(batchRetireAtomicAllowed.value)return await batchEdit(rows,null,"",true) ? rows.map(row => identity(row.device_id)) : []
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    const selection = rows.map(row => ({ ...row, id: identity(row.device_id) }))
    if (new Set(selection.map(row => row.id)).size !== selection.length) return
    busy.value = true
    batchRetireSummary.value = ''
    let confirmed = false
    let completed = 0
    const completedIds: string[] = []
    let stopped = false
    let dispatched = false
    let recoveryMessage = '请刷新核对，不要重复提交。'
    try {
      if (!await confirm({ type: 'WARNING', title: '批量退役设备',
        message: `确定逐项退役所选 ${selection.length} 台设备？
`
          + selection.map(row => `${row.name}（${row.primary_address ?? row.backup_address ?? '无管理地址'}）`).join('、')
          + '。逐项确认，不是原子批处理；遇到未确认或失败即停止，已退役项保留原整数身份及历史引用。',
        confirmText: '确认逐项退役', width: 'min(960px, calc(100vw - 32px))' })) return
      confirmed = true
      if (!active(site, launch, stamp)) return
      for (const row of selection) {
        dispatched = false
        if (!active(site, launch, stamp)) return
        const beforeRequest = readbackRequest = new AbortController()
        const before = await getIntegerInventoryDetail(site, row.id, { signal: beforeRequest.signal })
        if (!active(site, launch, stamp) || beforeRequest.signal.aborted) return
        verifyBinding(before, site, launch)
        if (identity(before.device.device_id) !== row.id || before.device.retired || before.device.name !== row.name
          || before.device.kind !== row.kind || identity(before.device.org_id) !== identity(row.org_id)
          || comparableAddress(before.addresses.items.find(item => item.role === 'PRIMARY')?.address ?? null) !== comparableAddress(row.primary_address)
          || comparableAddress(before.addresses.items.find(item => item.role === 'BACKUP')?.address ?? null) !== comparableAddress(row.backup_address)) {
          throw new Error('所选设备已变更，请核对当前资料')
        }
        if (!await refreshCapability() || !active(site, launch, stamp) || !capability.value.retire) {
          throw new Error('当前运行范围未授权退役')
        }
        if (metadataOnly.value || batchRetireAtomicAllowed.value) {
          recoveryMessage = '退役权限已变化，请刷新后按当前权限重新确认。'
          throw new Error('当前运行范围未授权逐项退役')
        }
        dispatched = true
        const result = await retireIntegerCatalogDevice(site, row.id)
        if (!active(site, launch, stamp)) return
        verifyBinding(result, site, launch)
        if (identity(result.device_id) !== row.id || result.retired !== true) throw new Error('退役回执未确认')
        const afterRequest = readbackRequest = new AbortController()
        const after = await getIntegerInventoryDetail(site, row.id, { signal: afterRequest.signal })
        if (!active(site, launch, stamp) || afterRequest.signal.aborted) return
        verifyBinding(after, site, launch)
        if (identity(after.device.device_id) !== row.id || !after.device.retired) throw new Error('退役读回未确认')
        completed++
        completedIds.push(row.id)
        dispatched = false
        batchRetireSummary.value = `已核验退役 ${completed}/${selection.length} 台`
      }
    } catch {
      stopped = true
      if (!active(site, launch, stamp)) return
      const name = selection[completed]?.name
      batchRetireSummary.value = `已核验退役 ${completed} 台；${name ? `「${name}」` : '下一台设备'}${dispatched ? '结果未确认' : '校验失败（未执行写入）'}；未执行后续 ${selection.length - completed - (name ? 1 : 0)} 台。${recoveryMessage}`
      ElMessage.warning(batchRetireSummary.value)
    } finally {
      if (active(site, launch, stamp)) {
        if (completed || stopped) await reload().catch(() => undefined)
        if (active(site, launch, stamp)) {
          if (!stopped && completed === selection.length) ElMessage.success(batchRetireSummary.value + '，历史身份保留')
          busy.value = false
          if (confirmed) void refreshCapability()
        }
      } else if (stamp === generation) {
        busy.value = false
        batchRetireSummary.value = ''
      }
    }
    if (active(site, launch, stamp)) return completedIds
  }

  async function batchEdit(rows:InventoryDevice[],destination:DeviceBatchMoveDestination|null,label:string,retiring=false):Promise<boolean>{
    const permitted=()=>retiring?batchRetireAtomicAllowed.value:batchOrganizationAllowed.value
    if(!permitted()||busy.value||rows.length<1||rows.length>100||rows.some(row=>row.retired))return false
    const site=scope.expectedSiteId,launch=scope.expectedLaunchId,stamp=generation
    if(!active(site,launch,stamp))return false
    const target = destination ? { ...destination, ancestors: destination.ancestors.map(([id, name]): [string, string] => [id, name]) } : null
    const selection=rows.map(r=>({device_id:identity(r.device_id),name:r.name,kind:r.kind,org_id:identity(r.org_id)||null,primary_address:r.primary_address,backup_address:r.backup_address}))
    const expected=new Set(selection.map(r=>r.device_id))
    if(expected.size!==selection.length)return false
    const summary=retiring?batchRetireSummary:batchOrganizationSummary
    summary.value='';busy.value=true
    let dispatched=false
    let confirmed=false
    try{
      if(!await confirm({type:"WARNING",title:retiring?"批量退役设备（保留历史）":"批量调整设备组织",message:(retiring?`一次性退役所选 ${selection.length} 台？含AC时必须明确选择全部仍在役FIT-AP。`:`将所选 ${selection.length} 台调整至「${label}」？`)
        +selection.map(r=>`
${r.name}（${r.primary_address??r.backup_address??"无管理地址"}）`).join("")
        +"。保留整数身份、地址、端口、工程关联和历史。任一资料不匹配则整批不写入。",confirmText:retiring?"确认批量退役":"确认调整"}))return false
      confirmed=true
      if(!active(site,launch,stamp))return false
      const ready = await refreshCapability()
      if(!active(site,launch,stamp))return false
      if (!ready || !permitted()) {
        summary.value = t('devices.batch.preflight_unconfirmed', '当前运行状态或批量操作权限未确认，未执行写入。请刷新后重新选择设备。')
        ElMessage.warning(summary.value)
        return false
      }
      dispatched=true
      const receipt=retiring?await retireDeviceSelection(site,launch,selection):await moveDeviceOrganizations(site,launch,selection,target)
      if(!active(site,launch,stamp))return false
      verifyBinding(receipt,site,launch)
      const ids=receipt.device_ids.map(identity)
      if(ids.length!==expected.size||new Set(ids).size!==expected.size||ids.some(id=>!expected.has(id)))throw new Error("批量回执未核实")
      if(retiring){
        if(!("retired" in receipt)||receipt.retired!==true)throw new Error("退役未核实")
        summary.value=`已独立读回 ${ids.length} 台退役结果，保留历史身份和引用。`
      }else{
        if(!("changed_ids" in receipt)||identity(receipt.org_id)!==(target?.org_id??"")||receipt.changed_ids.some(i=>!expected.has(identity(i))))throw new Error("组织调整未核实")
        summary.value=`已独立读回 ${ids.length} 台，其中 ${receipt.changed_ids.length} 台归属已调整。`
      }
      const reloaded = await reload().catch(() => false)
      if (!active(site,launch,stamp)) return false
      if (!reloaded) {
        summary.value = '批量写入已回读确认，但列表刷新失败，请手动刷新核对。'
        ElMessage.warning(summary.value)
        // The mutation and independent readback succeeded. Release the frozen
        // selection so stale rows cannot be submitted again after refresh failure.
        return true
      }
      ElMessage.success(summary.value)
      return active(site,launch,stamp)
    }catch(cause){
      if(active(site,launch,stamp)){
        const detail=apiErrorDetail(cause)
        if (retiring && dispatched && detail.status === 409 && detail.originalMessage === selectedByUnattendedPlan) {
          summary.value = unattendedRetirementMessage()
          ElMessage.warning(summary.value)
          return false
        }
        if (retiring && dispatched && detail.status === 409 && detail.code === vehicleMrRetirementConflict) {
          summary.value = detail.message
          ElMessage.warning(summary.value)
          return false
        }
        if (!retiring && detail.status === 409 && detail.originalMessage === 'batch destination device identity conflict') {
          summary.value = t('devices.batch.organization_conflict', '调整会使目标组织内出现相同名称、类型和主地址的设备档案（含退役档案），整批未写入。')
        } else if (!retiring && detail.status === 409 && ['destination organization changed', 'destination organization retired', 'destination organization path changed'].includes(detail.originalMessage)) {
          summary.value = t('devices.batch.organization_target_changed', '目标组织已变化或退役，整批未写入。请刷新组织结构后重新选择目标。')
        } else {
          summary.value=detail.status===409&&detail.originalMessage.includes("current FIT-AP dependents")?"所选AC仍有在役FIT-AP未明确选中，整批未退役。":detail.status===409&&detail.originalMessage.includes("selected device metadata changed")?"所选设备资料已变化，整批未写入。":dispatched?"批量结果未确认，请刷新核对，不要重复提交。":"未执行写入。"
        }
        ElMessage.warning(summary.value);if(dispatched)await reload().catch(()=>undefined)
      }
      return false
    }finally{if(active(site,launch,stamp)){busy.value=false;if(confirmed)void refreshCapability()}}
  }

  function reset() {
    generation++; statusRequest?.abort(); readbackRequest?.abort()
    capabilityRefreshing.value = false
    replacementAllowed.value = false
    primaryAddressChangeAllowed.value = false
    backupAddressChangeAllowed.value = false
    addressRoleSwapAllowed.value = false
    capability.value = disabled(); visible.value = false; editing.value = ''; busy.value = false; editorLoading.value = false; clearAddressBaseline(); addressCorrectionAuthorized.value = false; metadataOnly.value = false; ordinaryCreate.value = false; state.value = ''; batchRetireSummary.value = '';batchOrganizationAllowed.value=false;batchRetireAtomicAllowed.value=false;batchOrganizationSummary.value='';batchCreateAllowed.value=false;portCreateAllowed.value=false;fitApControllerCreateAllowed.value=false;fitApControllerReplaceAllowed.value=false
  }
  watch(() => [scope.expectedSiteId, scope.expectedLaunchId], () => { reset(); void refreshCapability() }, { immediate: true })
  onBeforeUnmount(() => { mounted = false; reset() })

  return { capability, capabilityRefreshing, metadataOnly, ordinaryCreate, busy, state, visible, mode, form, editorLoading, permitted, refreshCapability, openCreate, openEdit, save, retire, retireBatch, replaceRetired, replacementAllowed, changeManagementAddress, addressChangeAllowed, swapManagementAddressRoles, addressRoleSwapAllowed, batchRetireSummary, batchOrganizationAllowed,batchRetireAtomicAllowed,batchCreateAllowed,portCreateAllowed,fitApControllerCreateAllowed,fitApControllerReplaceAllowed,batchOrganizationSummary,batchEdit, canCorrectAddress, canAddBackup, canAddPrimary, addressListRequired, addressListNotice, editorAddresses: baselineAddressRows }
}
