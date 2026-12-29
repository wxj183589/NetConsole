import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { listIntegerInventory, getIntegerInventoryDetail, type InventoryDevice, type InventoryDetail } from '../../api/v2DeviceInventory'
import { listIntegerCatalogOrganizations, type IntegerCatalogOrganization, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { identity, organizationTree } from './deviceInventoryIdentity'
export { organizationTree } from './deviceInventoryIdentity'

export interface InventoryScope { expectedSiteId: string; expectedLaunchId: string; focusedDeviceId?: string }
export interface InventoryDetailPosition { fitApSearch: string; fitApCount: number }
interface InventoryPageState {
  page: number
  cursors: (IntegerWireId | undefined)[]
  next: IntegerWireId | null
  rows: InventoryDevice[]
}
interface InventoryDetailState {
  selected: string
  detail: InventoryDetail
  detailError: string
  fitApSearchInput: string
  fitApSearch: string
}
export function useDeviceInventory(scope: InventoryScope, includeReplacements = false) {
  const rows = ref<InventoryDevice[]>([])
  const organizations = ref<IntegerCatalogOrganization[]>([])
  const tree = computed(() => organizationTree(organizations.value))
  const names = computed(() => new Map(organizations.value.map(item => [identity(item.org_id), item.name])))
  const searchInput = ref('')
  const search = ref('')
  const group = ref('')
  const kind = ref('')
  const size = ref(50)
  const page = ref(1)
  const cursors = ref<(IntegerWireId | undefined)[]>([undefined])
  const next = ref<IntegerWireId | null>(null)
  const loading = ref(false)
  const loaded = ref(false)
  const error = ref('')
  const organizationError = ref('')
  const organizationsLoaded = ref(false)
  const selected = ref('')
  const detail = ref<InventoryDetail>()
  const detailLoading = ref(false)
  const detailError = ref('')
  const fitApSearchInput = ref('')
  const fitApSearch = ref('')
  let rowRequest: AbortController | undefined
  let orgRequest: AbortController | undefined
  let detailRequest: AbortController | undefined
  let failedPageTurn: 'previous' | 'next' | undefined

  const sameScope = (result: { site_id: IntegerWireId; launch_id: string }, site: string, launch: string) =>
    identity(result.site_id) === site && result.launch_id === launch
    && scope.expectedSiteId === site && scope.expectedLaunchId === launch

  function closeDetail() {
    detailRequest?.abort()
    detailRequest = undefined
    selected.value = ''
    detail.value = undefined
    detailLoading.value = false
    detailError.value = ''
    fitApSearchInput.value = ''; fitApSearch.value = ''
  }

  async function loadOrganizations() {
    orgRequest?.abort()
    const request = orgRequest = new AbortController()
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId
    organizations.value = []
    organizationsLoaded.value = false
    organizationError.value = ''
    const items: IntegerCatalogOrganization[] = []
    try {
      let afterId: IntegerWireId | undefined
      for (let pages = 0; pages < 100; pages++) {
        const result = await listIntegerCatalogOrganizations(site, { afterId, signal: request.signal })
        if (request.signal.aborted || orgRequest !== request) return
        if (!sameScope(result, site, launch)) throw new Error('组织结构局点已变更')
        items.push(...result.items)
        if (!result.has_more) {
          organizationTree(items)
          organizations.value = items
          organizationsLoaded.value = true
          return
        }
        if (result.next_cursor === null || (afterId !== undefined && BigInt(result.next_cursor) <= BigInt(afterId))) throw new Error('组织分页状态无效')
        afterId = result.next_cursor
      }
      throw new Error('组织数量超过当前浏览上限')
    } catch (cause) {
      if (!request.signal.aborted && orgRequest === request) organizationError.value = cause instanceof Error ? cause.message : '组织结构读取失败'
    }
  }

  async function load(reset = false, rollback?: InventoryPageState, preserveDetail = false): Promise<boolean> {
    const previousPage: InventoryPageState = {
      page: page.value, cursors: [...cursors.value], next: next.value, rows: rows.value,
    }
    const previousDetail: InventoryDetailState | undefined = !preserveDetail && detail.value && selected.value
      ? { selected: selected.value, detail: detail.value, detailError: detailError.value,
          fitApSearchInput: fitApSearchInput.value, fitApSearch: fitApSearch.value }
      : undefined
    rowRequest?.abort()
    if (!preserveDetail) closeDetail()
    if (reset) { page.value = 1; cursors.value = [undefined]; next.value = null }
    const request = rowRequest = new AbortController()
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId
    loading.value = true
    failedPageTurn = undefined
    if (reset) rows.value = []
    error.value = ''
    next.value = null
    try {
      const result = await listIntegerInventory(site, { search: search.value, organization: group.value, kind: kind.value },
        { limit: size.value, afterId: cursors.value[page.value - 1], signal: request.signal })
      if (request.signal.aborted || rowRequest !== request) return false
      if (!sameScope(result, site, launch)) throw new Error('设备目录局点已变更')
      const ids = result.items.map(item => identity(item.device_id))
      const tail = cursors.value[page.value - 1]
      if (ids.some((id, index) => (index ? BigInt(id) <= BigInt(ids[index - 1]) : tail !== undefined && BigInt(id) <= BigInt(tail)))
        || (result.has_more && (result.next_cursor === null || !ids.length || identity(result.next_cursor) !== ids.at(-1)))) {
        throw new Error('设备目录分页状态无效')
      }
      rows.value = result.items
      next.value = result.has_more ? result.next_cursor : null
      loaded.value = true
      return true
    } catch (cause) {
      if (!request.signal.aborted && rowRequest === request) {
        if (rollback) failedPageTurn = page.value < rollback.page ? 'previous' : 'next'
        const state = rollback ?? previousPage
        page.value = state.page
        cursors.value = [...state.cursors]
        next.value = state.next
        rows.value = state.rows
        if (previousDetail) {
          selected.value = previousDetail.selected
          detail.value = previousDetail.detail
          detailError.value = previousDetail.detailError
          fitApSearchInput.value = previousDetail.fitApSearchInput
          fitApSearch.value = previousDetail.fitApSearch
        }
        error.value = cause instanceof Error ? cause.message : '设备目录读取失败'
      }
      return false
    } finally {
      if (rowRequest === request) loading.value = false
    }
  }
  function searchDevices() { search.value = searchInput.value.trim(); void load(true) }
  function selectGroup(selection: string[]) { group.value = selection[0] ?? ''; void load(true) }
  function previousPage() {
    if (!loading.value && page.value > 1) {
      const previous = { page: page.value, cursors: [...cursors.value], next: next.value, rows: rows.value }
      page.value--
      void load(false, previous)
    }
  }
  function nextPage() {
    if (!loading.value && next.value !== null) {
      const previous = { page: page.value, cursors: [...cursors.value], next: next.value, rows: rows.value }
      cursors.value = [...cursors.value.slice(0, page.value), next.value]
      page.value++
      void load(false, previous)
    }
  }
  function retryPage() {
    if (loading.value) return
    if (failedPageTurn === 'previous') previousPage()
    else if (failedPageTurn === 'next') nextPage()
    else void load()
  }

  async function showDetail(row: Pick<InventoryDevice, 'device_id'>, part?: 'addresses' | 'ports' | 'fit_aps', position?: InventoryDetailPosition) {
    const id = identity(row.device_id)
    if (part && selected.value !== id) return
    if (!part) closeDetail()
    if (position) fitApSearchInput.value = fitApSearch.value = position.fitApSearch
    selected.value = id
    detailRequest?.abort()
    const request = detailRequest = new AbortController()
    const site = scope.expectedSiteId, launch = scope.expectedLaunchId
    const prior = detail.value
    detailLoading.value = true
    detailError.value = ''
    try {
      // Registration can add ports after a previously exhausted page.
      const cursor = part === 'ports' ? prior?.ports.items.at(-1)?.port_id : part ? prior?.[part].next_cursor : undefined
      if (part && (!prior || (part !== 'ports' && (cursor == null || !prior[part].has_more)))) return
      let result = await getIntegerInventoryDetail(site, id, {
        ...(part === 'addresses' ? { afterAddressId: cursor! } : part === 'ports' ? { afterPortId: cursor ?? undefined }
          : part === 'fit_aps' ? { afterFitApId: cursor! } : {}),
        ...(!part && includeReplacements ? { includeReplacements } : {}),
        fitApSearch: fitApSearch.value, signal: request.signal,
      })
      if (request.signal.aborted || request !== detailRequest || selected.value !== id) return
      if (!sameScope(result, site, launch) || identity(result.device.device_id) !== id) throw new Error('设备详情身份已变更')
      if (part === 'fit_aps' && result.device.kind !== 'ac') throw new Error('设备详情身份已变更')
      if (!part || part === 'addresses') validateIntegerPage(result.addresses, item => item.address_id, part ? cursor : undefined)
      if (!part || part === 'ports') validateIntegerPage(result.ports, item => item.port_id, part ? cursor : undefined)
      if (result.device.kind === 'ac' && (!part || part === 'fit_aps')) {
        validateFitApPage(result, part === 'fit_aps' ? cursor : undefined)
        // Re-read previously viewed pages from Static instead of restoring stale facts.
        while (position && result.fit_aps.items.length < position.fitApCount && result.fit_aps.has_more) {
          const after = result.fit_aps.next_cursor!
          const more = await getIntegerInventoryDetail(site, id, { afterFitApId: after,
            fitApSearch: position.fitApSearch, signal: request.signal })
          if (request.signal.aborted || request !== detailRequest || selected.value !== id) return
          if (!sameScope(more, site, launch) || identity(more.device.device_id) !== id || more.device.kind !== 'ac') throw new Error('设备详情身份已变更')
          validateFitApPage(more, after)
          result = { ...result, fit_aps: { ...more.fit_aps, items: [...result.fit_aps.items, ...more.fit_aps.items] },
            fit_ap_summary: more.fit_ap_summary }
        }
      }
      if (prior && part) {
        if (part === 'addresses') detail.value = { ...prior, addresses: { ...result.addresses, items: [...prior.addresses.items, ...result.addresses.items] } }
        else if (part === 'ports') detail.value = { ...prior, ports: { ...result.ports, items: [...prior.ports.items, ...result.ports.items] } }
        else detail.value = { ...prior, fit_aps: { ...result.fit_aps, items: [...prior.fit_aps.items, ...result.fit_aps.items] } }
      } else detail.value = result
    } catch (cause) {
      if (!request.signal.aborted && request === detailRequest) detailError.value = cause instanceof Error ? cause.message : '设备详情读取失败'
    } finally {
      if (request === detailRequest) detailLoading.value = false
    }
  }

  function validateFitApPage(result: InventoryDetail, after?: IntegerWireId | null) {
    const ids = result.fit_aps.items.map(item => identity(item.device_id))
    if (ids.some((id, index) => index ? BigInt(id) <= BigInt(ids[index - 1]) : after != null && BigInt(id) <= BigInt(after))
      || (result.fit_aps.has_more && (!ids.length || result.fit_aps.next_cursor === null
        || identity(result.fit_aps.next_cursor) !== ids.at(-1)))) throw new Error('关联 FIT-AP 分页状态无效')
  }
  function validateIntegerPage<T>(
    page: { items: T[]; has_more: boolean; next_cursor: IntegerWireId | null },
    getId: (item: T) => IntegerWireId,
    after?: IntegerWireId | null,
  ) {
    const ids = page.items.map(item => identity(getId(item)))
    if (ids.length > 100
      || ids.some((id, index) => index
        ? BigInt(id) <= BigInt(ids[index - 1]!)
        : after != null && BigInt(id) <= BigInt(after))
      || (page.has_more
        ? !ids.length || page.next_cursor === null || identity(page.next_cursor) !== ids.at(-1)
        : page.next_cursor !== null)) {
      throw new Error('设备详情分页状态无效')
    }
  }
  function searchFitAps() {
    if (!detailLoading.value && detail.value?.device.kind === 'ac') {
      void showDetail(detail.value.device, undefined, { fitApSearch: fitApSearchInput.value.trim(), fitApCount: 0 })
    }
  }

  function presentVerifiedDetail(result: InventoryDetail, expected?: InventoryDetail): boolean {
    // The writer's GET has already validated persistence. Reuse that real
    // response for the normal detail view; scope must still match.
    if (!sameScope(result, scope.expectedSiteId, scope.expectedLaunchId)) return false
    const id = identity(result.device.device_id)
    if (!id || result.device.retired) return false
    if (expected) {
      if (detail.value !== expected || selected.value !== id || detailLoading.value) return false
      detail.value = result
      return true
    }
    if (selected.value) return false
    closeDetail()
    selected.value = id
    detail.value = result
    return true
  }
  function stop() { rowRequest?.abort(); orgRequest?.abort(); closeDetail() }
  watch(() => [scope.expectedSiteId, scope.expectedLaunchId], () => {
    stop(); group.value = ''; search.value = ''; searchInput.value = ''; kind.value = ''; loaded.value = false
    void loadOrganizations(); if(scope.focusedDeviceId) void showDetail({device_id:scope.focusedDeviceId}); else void load(true)
  }, { immediate: true })
  watch([kind, size], () => void load(true))
  onBeforeUnmount(stop)

  return {
    rows, organizations, organizationsLoaded, tree, names, searchInput, search, group, kind, size, page, next, loading, loaded, error, organizationError,
    selected, detail, detailLoading, detailError, fitApSearchInput, fitApSearch, searchFitAps, load, loadOrganizations, searchDevices, selectGroup,
    previousPage, nextPage, retryPage, showDetail, closeDetail, presentVerifiedDetail,
  }
}
