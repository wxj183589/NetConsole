import { reactive, ref } from 'vue'
import { defineStore } from 'pinia'

import type { DeviceManagementQueryState } from '../types/deviceManagement'

export const DEVICE_MANAGEMENT_QUERY_DEFAULTS: DeviceManagementQueryState = {
  search: '',
  group: '',
  vendor: '',
  device_type: '',
  connection_status: '',
  connection_status_values: [],
  project_phase: 'all',
  work_scope_status: 'included',
  debugging_status: 'all',
  group_values: [],
  vendor_values: [],
  device_type_values: [],
  device_category_values: [],
  device_subcategory_values: [],
  project_phase_values: [],
  work_scope_status_values: ['included'],
  debugging_status_values: [],
  sort_by: 'default',
  sort_order: 'asc',
  page: 1,
  page_size: 50,
}

function copyState(state: DeviceManagementQueryState): DeviceManagementQueryState {
  return {
    ...state,
    group_values: [...state.group_values],
    connection_status_values: [...state.connection_status_values],
    vendor_values: [...state.vendor_values],
    device_type_values: [...state.device_type_values],
    device_category_values: [...state.device_category_values],
    device_subcategory_values: [...state.device_subcategory_values],
    project_phase_values: [...state.project_phase_values],
    work_scope_status_values: [...state.work_scope_status_values],
    debugging_status_values: [...state.debugging_status_values],
  }
}

export const useDeviceManagementQueryStore = defineStore('device-management-query', () => {
  const statesBySite = reactive<Record<string, DeviceManagementQueryState>>({})
  const activeSiteId = ref('')

  function ensure(siteId: string): DeviceManagementQueryState {
    const key = String(siteId || '').trim()
    if (!key) throw new Error('设备管理状态缺少局点标识')
    if (!statesBySite[key]) statesBySite[key] = copyState(DEVICE_MANAGEMENT_QUERY_DEFAULTS)
    return statesBySite[key]
  }

  function activateSite(siteId: string): DeviceManagementQueryState {
    const key = String(siteId || '').trim()
    const state = ensure(key)
    activeSiteId.value = key
    return copyState(state)
  }

  function save(siteId: string, state: DeviceManagementQueryState): void {
    Object.assign(ensure(siteId), copyState(state))
  }

  function read(siteId: string): DeviceManagementQueryState {
    return copyState(ensure(siteId))
  }

  return { statesBySite, activeSiteId, activateSite, save, read }
})

const deviceTabStorageKey = 'netconsole.device-management.tabs.v1'

export interface DeviceTabState {
  filters: DeviceManagementQueryState
  selectedUuids: string[]
  detailUuid: string
}

function readDeviceTabs(): Record<string, DeviceTabState> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(deviceTabStorageKey) || '{}')
    if (value && typeof value === 'object' && !Array.isArray(value)) return value as Record<string, DeviceTabState>
  } catch { /* The page still restores its in-memory defaults. */ }
  return {}
}

export function readDeviceTabState(siteId: string, tabId: string): DeviceTabState | undefined {
  if (!siteId || !tabId) return
  const saved = readDeviceTabs()[JSON.stringify([siteId, tabId])]
  if (!saved?.filters || !Array.isArray(saved.selectedUuids) || typeof saved.detailUuid !== 'string') return
  try {
    return {
      filters: copyState(saved.filters),
      selectedUuids: saved.selectedUuids.filter(value => typeof value === 'string'),
      detailUuid: saved.detailUuid,
    }
  } catch { /* Ignore settings from an incompatible previous tab-state schema. */ }
}

export function saveDeviceTabState(siteId: string, tabId: string, state: DeviceTabState): void {
  if (!siteId || !tabId) return
  const latest = readDeviceTabs()
  const key = JSON.stringify([siteId, tabId])
  delete latest[key]
  latest[key] = state
  try {
    localStorage.setItem(deviceTabStorageKey, JSON.stringify(Object.fromEntries(Object.entries(latest).slice(-40))))
  } catch { /* Storage quota does not affect the running page. */ }
}
