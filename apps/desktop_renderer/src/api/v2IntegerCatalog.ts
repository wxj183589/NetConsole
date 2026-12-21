import { apiRequest } from './client'

export type IntegerWireId = number | string

export interface IntegerRuntimeReady {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  status: 'ready'
  profile?: 'persistent-readonly'
}

export interface IntegerCatalogDevice {
  device_id: IntegerWireId
  name: string
  kind: string
  org_id: IntegerWireId | null
  retired: boolean
}

export interface IntegerCatalogDevicePage {
  launch_id: string
  site_id: IntegerWireId
  items: IntegerCatalogDevice[]
  next_cursor: IntegerWireId | null
  has_more: boolean
}

export function getIntegerRuntimeReady(signal?: AbortSignal): Promise<IntegerRuntimeReady> {
  return apiRequest<IntegerRuntimeReady>(
    '/api/v2/integer/ready',
    signal ? { signal, coalesce: false } : { coalesce: false },
  )
}

export function listIntegerCatalogDevices(
  siteId: string,
  options: { afterId?: IntegerWireId; limit?: number; signal?: AbortSignal } = {},
): Promise<IntegerCatalogDevicePage> {
  const params = new URLSearchParams({ site_id: siteId, limit: String(options.limit ?? 500) })
  if (options.afterId !== undefined) params.set('after_id', String(options.afterId))
  return apiRequest<IntegerCatalogDevicePage>(
    `/api/v2/integer/catalog/devices?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}

export interface IntegerCatalogOrganization {
  org_id: IntegerWireId
  parent_org_id: IntegerWireId | null
  name: string
  kind: string
}

export interface IntegerCatalogOrganizationPage {
  launch_id: string
  site_id: IntegerWireId
  items: IntegerCatalogOrganization[]
  next_cursor: IntegerWireId | null
  has_more: boolean
}

export function listIntegerCatalogOrganizations(
  siteId: string,
  options: { afterId?: IntegerWireId; signal?: AbortSignal } = {},
): Promise<IntegerCatalogOrganizationPage> {
  const params = new URLSearchParams({ site_id: siteId, limit: '100' })
  if (options.afterId !== undefined) params.set('after_id', String(options.afterId))
  return apiRequest<IntegerCatalogOrganizationPage>(
    `/api/v2/integer/catalog/organizations?${params}`,
    options.signal ? { signal: options.signal, coalesce: false } : { coalesce: false },
  )
}
