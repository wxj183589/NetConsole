import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { moveIntegerCatalogOrganization, retireUnusedIntegerCatalogOrganization, createIntegerCatalogOrganization, renameIntegerCatalogOrganization, updateIntegerCatalogOrganization, type IntegerOrganizationKind } from '../../../api/v2OrganizationInventory'
import { getIntegerRuntimeReady, type IntegerCatalogOrganization } from '../../../api/v2IntegerCatalog'
import { getRuntimeConfig } from '../../../platform/runtime'
import { apiErrorDetail } from '../../../api/client'
import { identity, inventoryOrganizationMoveReady, inventoryWriteReady, inventoryOrganizationRenameReady, inventoryOrganizationCreateReady, inventoryOrganizationRemoveReady } from '../../../views/devices/deviceInventoryIdentity'
import { useConfirm } from '../../feedback/useConfirm'
import type { InventoryScope } from '../../../views/devices/useDeviceInventory'

export const organizationCreateKinds: { kind: IntegerOrganizationKind; label: string }[] = [
  { kind: 'station', label: '车站' },
  { kind: 'depot', label: '车辆段' },
  { kind: 'parking_yard', label: '停车场' },
  { kind: 'other', label: '其他组织' },
]

function wireParent(value: string) {
  const id = identity(value)
  return BigInt(id) <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(id) : id
}

export function useOrganizationInventoryCreate(
  scope: InventoryScope,
  organizations: () => IntegerCatalogOrganization[],
  reload: () => Promise<void>,
  select: (id: string) => void,
) {
  const { confirm } = useConfirm()
  const removeAuthorized = ref(false)
  const authorized = ref(false)
  const renameAuthorized = ref(false)
  const moveAuthorized = ref(false)
  const createAuthorized = ref(false)
  const editingRenameOnly = ref(false)
  const busy = ref(false)
  const visible = ref(false)
  const mode = ref<'create' | 'edit'>('create')
  const original = ref<IntegerCatalogOrganization>()
  const error = ref('')
  const notice = ref<{ type: 'success' | 'warning'; text: string }>()
  const form = reactive<{ name: string; kind: string; parent: string }>({ name: '', kind: 'station', parent: '' })
  let generation = 0
  let mounted = true
  let readyRequest: AbortController | undefined

  function active(site: string, launch: string, stamp: number): boolean {
    if (!mounted || stamp !== generation || scope.expectedSiteId !== site || scope.expectedLaunchId !== launch) return false
    try {
      const runtime = getRuntimeConfig()
      return runtime.hostType === 'electron' && runtime.integerPersistentReadOnly?.siteId === site
        && runtime.integerPersistentReadOnly?.launchId === launch
    } catch { return false }
  }
  async function refreshCapability(): Promise<boolean> {
    readyRequest?.abort()
    authorized.value = false
    renameAuthorized.value = false
    moveAuthorized.value = false
    createAuthorized.value = false
    removeAuthorized.value = false
    const request = readyRequest = new AbortController()
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return false
    try {
      const ready = await getIntegerRuntimeReady(request.signal)
      if (request.signal.aborted || request !== readyRequest || !active(site, launch, stamp)) return false
      authorized.value = inventoryWriteReady(ready, site, launch)
      renameAuthorized.value = inventoryOrganizationRenameReady(ready, site, launch)
      moveAuthorized.value = inventoryOrganizationMoveReady(ready, site, launch)
      createAuthorized.value = inventoryOrganizationCreateReady(ready, site, launch)
      removeAuthorized.value = inventoryOrganizationRemoveReady(ready, site, launch)
      return authorized.value || renameAuthorized.value || moveAuthorized.value || createAuthorized.value || removeAuthorized.value
    } catch { return false }
  }

  function knownParent(value: string): boolean {
    return Boolean(value && organizations().some(item => !item.retired && identity(item.org_id) === value))
  }
  function allowedEditParent(id: string, parent: string): boolean {
    if (!parent) return !exactMoveAllowed.value
    const byId = new Map(organizations().map(item => [identity(item.org_id), item]))
    const visited = new Set([id])
    let cursor = parent
    while (cursor) {
      if (visited.has(cursor)) return false
      visited.add(cursor)
      const row = byId.get(cursor)
      if (!row) return false
      cursor = identity(row.parent_org_id)
    }
    return true
  }
  const canCreate = computed(() => (authorized.value || createAuthorized.value) && organizations().length > 0)
  const canEdit = computed(() => (authorized.value || renameAuthorized.value) && organizations().length > 0)
  const exactMoveAllowed = computed(() => !authorized.value && moveAuthorized.value && !!original.value && original.value.kind !== "line" && original.value.parent_org_id !== null)
  const renameOnly = computed(() => (editingRenameOnly.value || !authorized.value && renameAuthorized.value) && !exactMoveAllowed.value)
  const editingId = computed(() => original.value ? identity(original.value.org_id) : '')
  const parentAllowed = computed(() => mode.value === 'create'
    ? knownParent(form.parent) : Boolean(editingId.value && allowedEditParent(editingId.value, form.parent)))
  const valid = computed(() => Boolean(form.name.trim()) && form.name.trim().length <= 255
    && !form.name.includes('\0') && parentAllowed.value
    && (mode.value === 'create' ? organizationCreateKinds.some(item => item.kind === form.kind)
      : Boolean(original.value && (form.name.trim() !== original.value.name || form.parent !== identity(original.value.parent_org_id)))))

  function open(selected: string): void {
    if (!canCreate.value || busy.value || !active(scope.expectedSiteId, scope.expectedLaunchId, generation)) return
    mode.value = 'create'; original.value = undefined; editingRenameOnly.value = false
    Object.assign(form, { name: '', kind: 'station', parent: knownParent(selected) ? selected : '' })
    error.value = ''
    notice.value = undefined
    visible.value = true
  }
  function openEdit(selected: string): void {
    if (!canEdit.value || busy.value || !active(scope.expectedSiteId, scope.expectedLaunchId, generation)) return
    const row = organizations().find(item => identity(item.org_id) === selected)
    if (!row || row.retired) return
    mode.value = 'edit'; original.value = { ...row }; editingRenameOnly.value = !authorized.value
    Object.assign(form, { name: row.name, kind: row.kind, parent: identity(row.parent_org_id) })
    error.value = ''
    notice.value = undefined
    visible.value = true
  }
  function close(): void {
    if (!busy.value) visible.value = false
  }

  async function save(): Promise<void> {
    if (!visible.value || !(mode.value === 'edit' ? canEdit.value : canCreate.value) || busy.value || !valid.value) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    const parent = form.parent
    const target = organizations().find(item => identity(item.org_id) === parent && !item.retired)
    const targetExpected = target ? { name: target.name, kind: target.kind, parent_id: target.parent_org_id } : undefined
    const editing = mode.value === 'edit'
    if (!editing && !targetExpected) return
    const previous = original.value ? { ...original.value } : undefined
    const name = form.name.trim(), kind = form.kind
    busy.value = true
    error.value = ''
    notice.value = undefined
    let dispatched = false
    let receivedReceipt = false
    try {
      // Editing starts from a fresh complete catalog; reject an already changed
      // source rather than silently overwriting it. Native writer still owns
      // the final transactional cycle/duplicate/authority checks.
      if (editing) {
        if (!previous) throw new Error('组织资料未核验')
        await reload()
        if (!active(site, launch, stamp)) return
        const current = organizations().find(item => identity(item.org_id) === identity(previous.org_id))
        if (!current || current.retired || current.name !== previous.name || current.kind !== previous.kind
          || identity(current.parent_org_id) !== identity(previous.parent_org_id)) {
          throw new Error('组织资料已经变化，请关闭后重新读取。')
        }
      }
      if (!await refreshCapability() || !active(site, launch, stamp) ||
        (editing ? !previous || !allowedEditParent(identity(previous.org_id), parent) : !knownParent(parent))) {
        throw new Error('当前局点没有组织写入授权，或上级组织已变更。')
      }
      const exactMove = editing && !!previous && !authorized.value && parent !== identity(previous.parent_org_id)
      if (exactMove) {
        if (!exactMoveAllowed.value || !targetExpected || !parent || name !== previous?.name || !knownParent(parent)) throw new Error("请单独修改上级组织，名称修改可另行保存。")
        if (!await confirm({ type: "WARNING", title: "移动组织", message: `确定将「${previous?.name}」移动至「${targetExpected.name}」？`, detail: "保留原组织身份、直属设备、子节点及历史引用；仅改变上级组织。", confirmText: "确认移动" })) return
        if (!active(site, launch, stamp)) return
        if (!await refreshCapability() || !active(site, launch, stamp) || !exactMoveAllowed.value) {
          throw new Error('当前局点没有组织写入授权，或上级组织已变更。')
        }
      }
      const exactRename = editing && !exactMove && (editingRenameOnly.value || !authorized.value)
      if (editing ? (exactRename
        ? !previous || !renameAuthorized.value || parent !== identity(previous.parent_org_id) || kind !== previous.kind
        : !authorized.value && !exactMove) : !authorized.value && !createAuthorized.value) {
        throw new Error('当前运行范围仅允许已核验组织名称修改，不能新增或移动组织。')
      }
      const existing = new Set(organizations().map(item => identity(item.org_id)))
      dispatched = true
      const result = exactMove && previous && targetExpected
        ? await moveIntegerCatalogOrganization(site, launch, identity(previous.org_id), { expected: { name: previous.name, kind: previous.kind, parent_id: previous.parent_org_id }, target_id: wireParent(parent), expected_target: targetExpected })
        : exactRename && previous
        ? await renameIntegerCatalogOrganization(site, identity(previous.org_id), {
          name, expected_name: previous.name, expected_kind: previous.kind,
          expected_parent_id: previous.parent_org_id,
        })
        : editing && previous
          ? await updateIntegerCatalogOrganization(site, identity(previous.org_id), {
            name, parent_id: parent ? wireParent(parent) : null,
            expected_name: previous.name, expected_kind: previous.kind,
            expected_parent_id: previous.parent_org_id,
          })
          : await createIntegerCatalogOrganization(site, launch, {
            name, kind: kind as IntegerOrganizationKind, parent_id: wireParent(parent), expected_parent: targetExpected!,
          })
      receivedReceipt = true
      if (!active(site, launch, stamp)) return
      if (exactMove && (!("parent_id" in result) || identity(result.parent_id as string) !== parent)) throw new Error("组织移动回执未确认")
      if (identity(result.site_id) !== site || result.launch_id !== launch) throw new Error('组织写入回执与当前局点不匹配')
      const id = identity(result.org_id)
      if (editing ? !previous || id !== identity(previous.org_id) : !id || existing.has(id)) throw new Error('组织身份回执未确认')
      await reload()
      if (!active(site, launch, stamp)) return
      const actual = organizations().find(item => identity(item.org_id) === id)
      if (!actual || actual.retired || actual.name !== name || actual.kind !== kind
        || identity(actual.parent_org_id) !== parent) throw new Error('组织写入后的真实读回未确认')
      visible.value = false
      select(id)
      notice.value = { type: 'success', text: editing ? '已保存组织并重新读取实际资料。' : '已新增组织并重新读取实际资料。' }
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      if (dispatched && !receivedReceipt) {
        const detail = apiErrorDetail(cause)
        if (detail.code === 'STATIC_SNAPSHOT_CAPACITY_EXCEEDED') {
          error.value = '基础资料超过快照容量上限，变更未写入。'
          return
        }
        if (!editing && detail.code === 'ORGANIZATION_PARENT_CHANGED') {
          form.parent = ''
          error.value = '上级组织已变化，请刷新后重新选择。'
          await reload()
          return
        }
        if ([400, 401, 403, 404, 405, 422].includes(detail.status)) {
          const message = detail.originalMessage.toLowerCase()
          error.value = message.includes('cycle') || message.includes('own parent')
            ? '上级组织不能是自己或下级组织。'
            : message.includes('duplicate') ? '目标上级下已存在同名同类别组织。'
            : message.includes('does not exist') ? '组织或上级组织已不存在，请刷新。'
            : editing ? '组织修改被拒绝，请核对授权和组织资料。' : '组织新增被拒绝，请核对授权和组织资料。'
          return
        }
      }
      if (dispatched) {
        visible.value = false
        notice.value = { type: 'warning', text: editing
          ? '组织修改结果未确认，请刷新核对实际组织结构，不要重复提交。'
          : '组织新增结果未确认，请刷新核对实际组织结构，不要重复提交。' }
        await reload()
      } else error.value = cause instanceof Error ? cause.message : '当前局点未授权组织写入'
    } finally {
      if (stamp === generation) { busy.value = false; void refreshCapability() }
    }
  }
  async function removeUnused(row: IntegerCatalogOrganization) {
    if (!removeAuthorized.value || busy.value || row.parent_org_id === null || row.kind === 'line' || row.retired) return
    const previous = { ...row }, id = identity(row.org_id), parent = identity(row.parent_org_id)
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    busy.value = true
    notice.value = undefined
    let dispatched = false
    let receipt = false
    try {
      if (!await confirm({ type: 'WARNING', title: '退役空组织', message: `确定退役「${previous.name}」？`,
        detail: '仅允许从未使用、无设备、子组织及工程关联的空节点。组织原身份及历史记录均会保留，不再用于新关联。',
        confirmText: '确认退役' })) return
      if (!active(site, launch, stamp)) return
      await reload()
      if (!active(site, launch, stamp)) return
      const refreshed = await refreshCapability()
      if (!active(site, launch, stamp)) return
      if (!refreshed || !removeAuthorized.value) {
        notice.value = { type: 'warning', text: '未执行退役：当前局点的组织退役授权已失效或无法确认。' }
        return
      }
      const current = organizations().find(item => identity(item.org_id) === id)
      if (!current || current.name !== previous.name || current.kind !== previous.kind ||
        identity(current.parent_org_id) !== parent) throw new Error('所选组织已变化，请重新核对。')
      dispatched = true
      const result = await retireUnusedIntegerCatalogOrganization(site, id, {
        expected_name: previous.name, expected_kind: previous.kind, expected_parent_id: previous.parent_org_id,
      })
      receipt = true
      if (!active(site, launch, stamp)) return
      if (identity(result.site_id) !== site || result.launch_id !== launch || identity(result.org_id) !== id ||
        result.retired !== true) throw new Error('移除回执未确认')
      await reload()
      if (!active(site, launch, stamp)) return
      if (!organizations().some(item => identity(item.org_id) === id && item.retired === true)) throw new Error('退役读回未确认')
      select(id)
      notice.value = { type: 'success', text:'已退役未使用空组织，原身份永久保留。' }
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      const status = apiErrorDetail(cause).status ?? 0
      const uncertain = receipt || (dispatched && ![400,401,403,404,422].includes(status))
      notice.value = { type:'warning', text: uncertain
        ? '退役结果未确认，请刷新核对，不要重复提交。'
        : '无法退役：当前仅允许无引用、无采集证据的空组织。' }
      if (uncertain) await reload()
    } finally {
      if (stamp === generation) { busy.value = false; void refreshCapability() }
    }
  }
  function reset() {
    generation++
    readyRequest?.abort()
    authorized.value = false
    renameAuthorized.value = false
    moveAuthorized.value = false
    createAuthorized.value = false
    removeAuthorized.value = false
    mode.value = 'create'; original.value = undefined; editingRenameOnly.value = false
    visible.value = false
    busy.value = false
    error.value = ''
    notice.value = undefined
  }
  watch(() => [scope.expectedSiteId, scope.expectedLaunchId], () => { reset(); void refreshCapability() }, { immediate: true })
  onBeforeUnmount(() => { mounted = false; reset() })
  return { removeAuthorized, removeUnused, canCreate, canEdit, renameOnly, exactMoveAllowed, mode, editingId, parentAllowed, busy, valid, visible, form, error, notice, open, openEdit, close, save, refreshCapability }
}
