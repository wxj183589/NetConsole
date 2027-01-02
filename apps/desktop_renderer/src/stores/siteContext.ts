import { ref } from 'vue'

import { getActiveSiteRuntimeContext } from '../api/siteStorage'
import { getIntegerCatalogSiteProfile, getIntegerRuntimeReady } from '../api/v2IntegerCatalog'
import { getRuntimeConfig } from '../platform/runtime'

export type SiteContextState = 'loading' | 'switching' | 'ready' | 'error'
export type SiteContextMode = 'legacy' | 'v2-product'

export interface SiteContext {
  siteId: string
  displayName: string
  revision: string
}

export const activeSiteContext = ref<SiteContext | null>(null)
export const siteContextState = ref<SiteContextState>('loading')
export const siteContextMode = ref<SiteContextMode>('legacy')

let refreshGeneration = 0
let refreshPromise: Promise<SiteContext | null> | null = null
let refreshController: AbortController | undefined
let refreshRequestKey = ''

export function siteContextFromRecord(value: unknown): SiteContext | null {
  if (!value || typeof value !== 'object') return null
  const record = value as Record<string, unknown>
  const siteId = String(record.site_id || record.siteId || '').trim()
  if (!siteId) return null
  return {
    siteId,
    displayName: String(record.display_name || record.site_name || record.displayName || '').trim(),
    revision: String(
      record.revision
      || record.switch_revision
      || record.runtime_revision
      || record.registry_revision
      || '',
    ).trim(),
  }
}

export function setActiveSiteContext(value: unknown): SiteContext | null {
  const context = siteContextFromRecord(value)
  if (!context) return null
  refreshController?.abort()
  refreshGeneration += 1
  refreshPromise = null
  refreshRequestKey = ''
  activeSiteContext.value = context
  siteContextState.value = 'ready'
  return context
}

export function markSiteContextSwitching(): void {
  refreshController?.abort()
  refreshGeneration += 1
  refreshPromise = null
  refreshRequestKey = ''
  siteContextState.value = 'switching'
}

export function markSiteContextRollback(): void {
  siteContextState.value = activeSiteContext.value ? 'ready' : 'error'
}

export function clearSiteContext(state: SiteContextState = 'loading'): void {
  refreshController?.abort()
  refreshGeneration += 1
  refreshPromise = null
  refreshRequestKey = ''
  activeSiteContext.value = null
  siteContextState.value = state
  // V2 mode is a trusted window binding; a backend restart must not reopen legacy site APIs.
  if (siteContextMode.value !== 'v2-product') siteContextMode.value = 'legacy'
}

export function setSiteContextMode(mode: SiteContextMode): void {
  if (siteContextMode.value !== mode) {
    refreshController?.abort()
    refreshGeneration += 1
    refreshPromise = null
    refreshRequestKey = ''
  }
  siteContextMode.value = mode
}

export function getSiteContextSnapshot(): SiteContext | null {
  return activeSiteContext.value ? { ...activeSiteContext.value } : null
}

export async function refreshSiteContext(): Promise<SiteContext | null> {
  const mode = siteContextMode.value
  const runtime = mode === 'v2-product' ? getRuntimeConfig() : undefined
  const scope = runtime?.integerPersistentReadOnly
  const requestKey = mode === 'v2-product'
    ? `v2:${runtime?.apiBaseUrl || ''}:${scope?.siteId || ''}:${scope?.launchId || ''}`
    : 'legacy'
  if (refreshPromise && refreshRequestKey === requestKey) return refreshPromise
  refreshController?.abort()
  const controller = new AbortController()
  const generation = ++refreshGeneration
  if (siteContextState.value !== 'switching') siteContextState.value = 'loading'
  refreshController = controller
  const request = (mode === 'v2-product'
    ? refreshV2SiteContext(scope, controller.signal, generation)
    : refreshLegacySiteContext(generation))
    .catch((cause) => {
      if (generation !== refreshGeneration || controller.signal.aborted) {
        return activeSiteContext.value
      }
      if (generation === refreshGeneration) {
        activeSiteContext.value = null
        siteContextState.value = 'error'
      }
      throw cause
    })
    .finally(() => {
      if (refreshPromise === request) {
        refreshPromise = null
        refreshRequestKey = ''
      }
      if (refreshController === controller) refreshController = undefined
    })
  refreshPromise = request
  refreshRequestKey = requestKey
  return request
}

async function refreshLegacySiteContext(generation: number): Promise<SiteContext | null> {
  const record = await getActiveSiteRuntimeContext()
  const context = siteContextFromRecord({
    site_id: record.active_site_id,
    display_name: record.sites.find((site) => site.active)?.display_name || '',
    registry_revision: record.registry_revision,
  })
  if (generation !== refreshGeneration) return activeSiteContext.value
  activeSiteContext.value = context
  // An empty active-site response is a valid "not selected" state;
  // reserve error for a failed request.
  siteContextState.value = 'ready'
  return context
}

async function refreshV2SiteContext(
  scope: { siteId: string; launchId: string } | undefined,
  signal: AbortSignal,
  generation: number,
): Promise<SiteContext | null> {
  if (!scope) throw new Error('V2 运行时绑定范围未加载')
  const ready = await getIntegerRuntimeReady(signal)
  if (
    ready.profile !== 'persistent-readonly'
    || ready.model !== 'netconsole-v2-integer'
    || ready.schema_version !== 1
    || ready.status !== 'ready'
    || String(ready.site_id) !== scope.siteId
    || ready.launch_id !== scope.launchId
  ) throw new Error('V2 运行时就绪范围不匹配')
  const profile = await getIntegerCatalogSiteProfile(scope.siteId, { signal })
  if (
    String(profile.site_id) !== scope.siteId
    || profile.launch_id !== scope.launchId
    || String(profile.site_profile?.site_id) !== scope.siteId
  ) throw new Error('V2 局点资料范围不匹配')
  if (generation !== refreshGeneration || signal.aborted) return activeSiteContext.value
  const context = siteContextFromRecord({
    site_id: scope.siteId,
    display_name: profile.site_profile.display_name,
    revision: profile.launch_id,
  })
  if (!context) throw new Error('V2 局点资料无效')
  activeSiteContext.value = context
  siteContextState.value = 'ready'
  return context
}
