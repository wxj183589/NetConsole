import { apiRequest } from './client'
import type { IntegerWireId } from './v2IntegerCatalog'

export type IntegerOrganizationKind = 'station' | 'depot' | 'parking_yard' | 'other'

export interface IntegerOrganizationCreate {
  name: string
  kind: IntegerOrganizationKind
  parent_id: IntegerWireId
  expected_parent: IntegerOrganizationExpectation
}

interface IntegerOrganizationReceipt {
  site_id: IntegerWireId
  launch_id: string
  org_id: IntegerWireId
}

/** The persistent owner, not the renderer, authorizes this single write. */
export function createIntegerCatalogOrganization(
  siteId: string, launchId: string, payload: IntegerOrganizationCreate,
): Promise<IntegerOrganizationReceipt> {
  return apiRequest<IntegerOrganizationReceipt>(
    `/api/v2/integer/catalog/organizations?site_id=${encodeURIComponent(siteId)}&requested_launch_id=${encodeURIComponent(launchId)}`,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface IntegerOrganizationEdit {
  name: string
  parent_id: IntegerWireId | null
  expected_name: string
  expected_kind: string
  expected_parent_id: IntegerWireId | null
}

/** Stable existing organization identity; kind and member identities are not edited. */
export function updateIntegerCatalogOrganization(
  siteId: string, organizationId: string, payload: IntegerOrganizationEdit,
): Promise<IntegerOrganizationReceipt> {
  return apiRequest<IntegerOrganizationReceipt>(
    `/api/v2/integer/catalog/organizations/${encodeURIComponent(organizationId)}?site_id=${encodeURIComponent(siteId)}`,
    { method: 'PUT', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface IntegerOrganizationRename {
  name: string
  expected_name: string
  expected_kind: string
  expected_parent_id: IntegerWireId | null
}

/** Exact optimistic rename; cannot move a node or replace its stable identity. */
export function renameIntegerCatalogOrganization(
  siteId: string, organizationId: string, payload: IntegerOrganizationRename,
): Promise<IntegerOrganizationReceipt> {
  return apiRequest<IntegerOrganizationReceipt>(
    `/api/v2/integer/catalog/organizations/${encodeURIComponent(organizationId)}/rename?site_id=${encodeURIComponent(siteId)}`,
    { method: 'PUT', body: JSON.stringify(payload), coalesce: false },
  )
}

/** Only native proof of unused empty organization permits removal. */
export function retireUnusedIntegerCatalogOrganization(
  siteId: string, organizationId: string, payload: Omit<IntegerOrganizationRename, 'name'>,
): Promise<IntegerOrganizationReceipt & { retired: true }> {
  return apiRequest(
    `/api/v2/integer/catalog/organizations/${encodeURIComponent(organizationId)}/retire?site_id=${encodeURIComponent(siteId)}`,
    { method: 'DELETE', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface IntegerOrganizationExpectation {
  name: string
  kind: string
  parent_id: IntegerWireId | null
}
export function moveIntegerCatalogOrganization(siteId: string, launchId: string, organizationId: string, payload: {
  expected: IntegerOrganizationExpectation; target_id: IntegerWireId; expected_target: IntegerOrganizationExpectation
}): Promise<IntegerOrganizationReceipt & { parent_id: IntegerWireId }> {
  return apiRequest(
    `/api/v2/integer/catalog/organizations/${encodeURIComponent(organizationId)}/move?site_id=${encodeURIComponent(siteId)}&requested_launch_id=${encodeURIComponent(launchId)}`,
    { method: 'PUT', body: JSON.stringify(payload), coalesce: false },
  )
}
