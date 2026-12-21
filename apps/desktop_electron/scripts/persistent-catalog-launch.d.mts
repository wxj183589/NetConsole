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

export type ApprovedCatalogActivation = DirectApprovedCatalogActivation | FixedOperatorCatalogActivation

export interface OwnedPersistentCatalog {
  readonly baseUrl: string
  readonly launchId: string
  readonly siteId: string
  readonly token: string
  readonly siteChoices: readonly string[]
  close(): Promise<void>
}

export function dispatchCatalogDesktopEntry<T>(argv: readonly string[], packaged: boolean, entry: {
  legacy: () => T; catalog: () => T; blocked: () => T
}): T

export function launchApprovedCatalog(approved: ApprovedCatalogActivation, options?: { requestedSiteId?: string; timeoutMs?: number }): Promise<OwnedPersistentCatalog>
