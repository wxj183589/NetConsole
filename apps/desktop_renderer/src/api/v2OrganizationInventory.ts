import { apiRequest } from './client'
import type { IntegerWireId } from './v2IntegerCatalog'

export type IntegerOrganizationKind = 'station' | 'depot' | 'parking_yard' | 'other'

export interface IntegerOrganizationCreate {
  name: string
  kind: IntegerOrganizationKind
  parent_id: IntegerWireId
}

interface IntegerOrganizationReceipt {
  site_id: IntegerWireId
  launch_id: string
  org_id: IntegerWireId
}

/** The persistent owner, not the renderer, authorizes this single write. */
export function createIntegerCatalogOrganization(
  siteId: string, payload: IntegerOrganizationCreate,
): Promise<IntegerOrganizationReceipt> {
  return apiRequest<IntegerOrganizationReceipt>(
    `/api/v2/integer/catalog/organizations?site_id=${encodeURIComponent(siteId)}`,
    { method: 'POST', body: JSON.stringify(payload), coalesce: false },
  )
}

export interface IntegerOrganizationEdit {
  name: string
  parent_id: IntegerWireId | null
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
