import { apiRequest } from './client'
import type {
  NetworkComponentMode,
  NetworkComponentName,
  NetworkComponentsSnapshot,
  RuntimeSelfCheckSnapshot,
  SystemSettingsSnapshot,
  SystemSettingsValues,
  RawCaptureSnapshot,
} from '../types/systemSettings'

export const getSystemSettings = () => apiRequest<SystemSettingsSnapshot>('/api/settings')
export const reloadSystemSettings = () => apiRequest<SystemSettingsSnapshot>('/api/settings/reload', { method: 'POST' })
export const getRuntimeSelfCheck = () => apiRequest<RuntimeSelfCheckSnapshot>('/api/settings/self-check')
export const saveSystemSettings = (values: SystemSettingsValues, expectedVersion: string) => apiRequest<SystemSettingsSnapshot>('/api/settings', { method: 'PUT', body: JSON.stringify({ ...values, expected_version: expectedVersion }) })

export interface TracksideOpticalSettingsSnapshot {
  threshold_dbm: number | null
  version: string | null
  default_threshold_dbm: number
}

type OpticalSettingsScope = { siteId: string; launchId: string }

function opticalSettingsPath(scope: OpticalSettingsScope): string {
  const params = new URLSearchParams({ site_id: scope.siteId, requested_launch_id: scope.launchId })
  return '/api/v2/integer/catalog/trackside-ap/optical-settings?' + params.toString()
}

export const getTracksideOpticalSettings = (scope: OpticalSettingsScope) =>
  apiRequest<TracksideOpticalSettingsSnapshot>(opticalSettingsPath(scope), { coalesce: false })

export const saveTracksideOpticalSettings = (scope: OpticalSettingsScope, threshold: number, expectedVersion: string | null) =>
  apiRequest<TracksideOpticalSettingsSnapshot>(opticalSettingsPath(scope), {
    method: 'PUT',
    body: JSON.stringify({ threshold_dbm: threshold, expected_version: expectedVersion }),
  })

export const getNetworkComponents = () => apiRequest<NetworkComponentsSnapshot>('/api/settings/network-components')
export const saveNetworkComponent = (
  componentName: NetworkComponentName,
  mode: NetworkComponentMode,
  customPath: string,
  expectedVersion: string,
) => apiRequest<NetworkComponentsSnapshot>(`/api/settings/network-components/${componentName}`, {
  method: 'PUT',
  body: JSON.stringify({ mode, custom_path: customPath, expected_version: expectedVersion }),
})

export const getRawCaptureSnapshot = () => apiRequest<RawCaptureSnapshot>('/api/diagnostic/raw-captures')
export const deleteRawCapture = (captureId: string) => apiRequest<{ deleted: number }>(
  `/api/diagnostic/raw-captures/${encodeURIComponent(captureId)}`,
  { method: 'DELETE' },
)
export const clearRawCaptures = () => apiRequest<{ deleted: number }>(
  '/api/diagnostic/raw-captures/clear',
  { method: 'POST', body: '{}' },
)
