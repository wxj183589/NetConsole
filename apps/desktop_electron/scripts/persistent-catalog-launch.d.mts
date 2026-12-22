import type { StaticCatalogImportStatus } from './persistent-catalog-import-action.mjs'

interface DirectApprovedCatalogActivation {
  readonly controlDirectory: string
  readonly controlVolumeId: string
  readonly controlFileId: string
  readonly siteId: string
  readonly pythonExecutable: string
  readonly backendSourceRoot: string
}

interface FixedOperatorCatalogActivation {
  readonly operatorDirectory: string
  readonly pythonExecutable: string
  readonly backendSourceRoot: string
}

interface FixedPackagedCatalogActivation {
  readonly operatorDirectory: string
  readonly backendExecutable: string
}

export type ApprovedCatalogActivation =
  | DirectApprovedCatalogActivation
  | FixedOperatorCatalogActivation
  | FixedPackagedCatalogActivation

export function validateCatalogApproval(approval: unknown): ApprovedCatalogActivation

export type StaticExportResult = 'saved' | 'exists' | 'failed' | 'unconfirmed'

export interface OwnedPersistentCatalog {
  readonly baseUrl: string
  readonly launchId: string
  readonly siteId: string
  readonly token: string
  readonly siteChoices: readonly string[]
  readonly importSiteId?: string
  readonly importStaticSnapshot?: () => Promise<StaticCatalogImportStatus>
  readonly exportDirectory?: string
  readonly exportStaticSnapshot?: (filename: string) => Promise<StaticExportResult>
  close(): Promise<void>
}

export function dispatchCatalogDesktopEntry<T>(argv: readonly string[], packaged: boolean, entry: {
  legacy: () => T; catalog: () => T; product: () => T; blocked: () => T
}): T

export function launchApprovedCatalog(approved: ApprovedCatalogActivation, options?: { requestedSiteId?: string; timeoutMs?: number; surface?: 'catalog' | 'product' }): Promise<OwnedPersistentCatalog>

export function catalogChildInvocation(surface: 'catalog' | 'product', parentEnv: Record<string, string | undefined>, packaged?: boolean): { args: string[]; env: Record<string, string | undefined> }
