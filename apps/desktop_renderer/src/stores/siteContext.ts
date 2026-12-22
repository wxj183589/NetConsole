import { ref } from 'vue'

import { getActiveSiteRuntimeContext } from '../api/siteStorage'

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
  refreshGeneration += 1
  refreshPromise = null
  activeSiteContext.value = context
  siteContextState.value = 'ready'
  return context
}

export function markSiteContextSwitching(): void {
  refreshGeneration += 1
  refreshPromise = null
  siteContextState.value = 'switching'
}

export function markSiteContextRollback(): void {
  siteContextState.value = activeSiteContext.value ? 'ready' : 'error'
}

export function clearSiteContext(state: SiteContextState = 'loading'): void {
  refreshGeneration += 1
  refreshPromise = null
  activeSiteContext.value = null
  siteContextState.value = state
  // V2 mode is a trusted window binding; a backend restart must not reopen legacy site APIs.
  if (siteContextMode.value !== 'v2-product') siteContextMode.value = 'legacy'
}

export function setSiteContextMode(mode: SiteContextMode): void {
  siteContextMode.value = mode
}

export function getSiteContextSnapshot(): SiteContext | null {
  return activeSiteContext.value ? { ...activeSiteContext.value } : null
}

export async function refreshSiteContext(): Promise<SiteContext | null> {
  if (refreshPromise) return refreshPromise
  const generation = ++refreshGeneration
  if (siteContextState.value !== 'switching') siteContextState.value = 'loading'
  const request = getActiveSiteRuntimeContext()
    .then((record) => {
      const context = siteContextFromRecord({
        site_id: record.active_site_id,
        display_name: record.sites.find((site) => site.active)?.display_name || '',
        registry_revision: record.registry_revision,
      })
      if (generation === refreshGeneration) {
        activeSiteContext.value = context
        // An empty active-site response is a valid "not selected" state;
        // reserve error for a failed request.
        siteContextState.value = 'ready'
      }
      return generation === refreshGeneration ? context : activeSiteContext.value
    })
    .catch((cause) => {
      if (generation === refreshGeneration) {
        activeSiteContext.value = null
        siteContextState.value = 'error'
      }
      if (generation === refreshGeneration) throw cause
      return activeSiteContext.value
    })
    .finally(() => {
      if (refreshPromise === request) refreshPromise = null
    })
  refreshPromise = request
  return request
}
