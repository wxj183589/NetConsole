import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { createIntegerCatalogOrganization, type IntegerOrganizationKind } from '../../../api/v2OrganizationInventory'
import { getIntegerRuntimeReady, type IntegerCatalogOrganization } from '../../../api/v2IntegerCatalog'
import { getRuntimeConfig } from '../../../platform/runtime'
import { identity, inventoryWriteReady } from '../../../views/devices/deviceInventoryIdentity'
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
  const authorized = ref(false)
  const busy = ref(false)
  const visible = ref(false)
  const error = ref('')
  const notice = ref<{ type: 'success' | 'warning'; text: string }>()
  const form = reactive<{ name: string; kind: IntegerOrganizationKind; parent: string }>({ name: '', kind: 'station', parent: '' })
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
    const request = readyRequest = new AbortController()
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return false
    try {
      const ready = await getIntegerRuntimeReady(request.signal)
      if (request.signal.aborted || request !== readyRequest || !active(site, launch, stamp)) return false
      authorized.value = inventoryWriteReady(ready, site, launch)
      return authorized.value
    } catch { return false }
  }

  function knownParent(value: string): boolean {
    return Boolean(value && organizations().some(item => identity(item.org_id) === value))
  }
  const canCreate = computed(() => authorized.value && organizations().length > 0)
  const valid = computed(() => Boolean(form.name.trim()) && form.name.trim().length <= 255
    && !form.name.includes('\0') && organizationCreateKinds.some(item => item.kind === form.kind)
    && knownParent(form.parent))

  function open(selected: string): void {
    if (!canCreate.value || busy.value || !active(scope.expectedSiteId, scope.expectedLaunchId, generation)) return
    Object.assign(form, { name: '', kind: 'station', parent: knownParent(selected) ? selected : '' })
    error.value = ''
    notice.value = undefined
    visible.value = true
  }
  function close(): void {
    if (!busy.value) visible.value = false
  }

  async function save(): Promise<void> {
    if (!visible.value || !canCreate.value || busy.value || !valid.value) return
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId, stamp = generation
    if (!active(site, launch, stamp)) return
    const parent = form.parent
    const payload = { name: form.name.trim(), kind: form.kind, parent_org_id: wireParent(parent) }
    busy.value = true
    error.value = ''
    notice.value = undefined
    let dispatched = false
    try {
      if (!await refreshCapability() || !active(site, launch, stamp) || !knownParent(parent)) {
        throw new Error('当前局点没有组织写入授权，或上级组织已变更。')
      }
      const existing = new Set(organizations().map(item => identity(item.org_id)))
      // A POST is never retried. No URL or user-visible name can confer the write capability.
      dispatched = true
      const result = await createIntegerCatalogOrganization(site, payload)
      if (!active(site, launch, stamp)) return
      if (identity(result.site_id) !== site || result.launch_id !== launch) throw new Error('组织写入回执与当前局点不匹配')
      const id = identity(result.org_id)
      if (!id || existing.has(id)) throw new Error('新增组织身份回执未确认')
      // Refresh the entire real keyset-paginated organization tree, not a synthetic row.
      await reload()
      if (!active(site, launch, stamp)) return
      const actual = organizations().find(item => identity(item.org_id) === id)
      if (!actual || actual.name !== payload.name || actual.kind !== payload.kind
        || identity(actual.parent_org_id) !== parent) throw new Error('组织新增后的真实读回未确认')
      visible.value = false
      select(id)
      notice.value = { type: 'success', text: '已新增组织并重新读取实际资料。' }
    } catch (cause) {
      if (!active(site, launch, stamp)) return
      if (dispatched) {
        visible.value = false
        notice.value = { type: 'warning', text: '组织新增结果未确认，请刷新核对实际组织结构，不要重复提交。' }
        await reload()
      } else error.value = cause instanceof Error ? cause.message : '当前局点未授权组织写入'
    } finally {
      if (stamp === generation) { busy.value = false; void refreshCapability() }
    }
  }
  function reset() {
    generation++
    readyRequest?.abort()
    authorized.value = false
    visible.value = false
    busy.value = false
    error.value = ''
    notice.value = undefined
  }
  watch(() => [scope.expectedSiteId, scope.expectedLaunchId], () => { reset(); void refreshCapability() }, { immediate: true })
  onBeforeUnmount(() => { mounted = false; reset() })
  return { canCreate, busy, valid, visible, form, error, notice, open, close, save, refreshCapability }
}
