export interface ApprovedCatalogActivation {
  readonly root: string
  readonly markerSha256: string
  readonly siteId: string
  readonly pythonExecutable: string
  readonly backendSourceRoot: string
}

export interface OwnedPersistentCatalog {
  readonly baseUrl: string
  readonly launchId: string
  readonly siteId: string
  readonly token: string
  close(): Promise<void>
}

export function dispatchCatalogDesktopEntry<T>(argv: readonly string[], packaged: boolean, entry: {
  legacy: () => T; catalog: () => T; blocked: () => T
}): T

export function launchApprovedCatalog(approved: ApprovedCatalogActivation): Promise<OwnedPersistentCatalog>
