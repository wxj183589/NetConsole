import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export function runCatalogSiteWindows(options: {
  launch: (siteId?: string) => Promise<OwnedPersistentCatalog>
  present: (owned: OwnedPersistentCatalog) => Promise<string | undefined>
  isStopping: () => boolean
  onCloseUnconfirmed?: (context?: { copyReadonly: true; terminal: boolean }) => Promise<void>
}): Promise<void>

export function bindCatalogWindowTitle(window: Electron.BrowserWindow, owned: OwnedPersistentCatalog, surface: 'catalog' | 'product'): void
export function catalogSiteMenu(owned: OwnedPersistentCatalog, selectSite: (siteId: string) => void): Electron.MenuItemConstructorOptions
export function catalogQuickPingPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogNativeLaunchPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogCollectorSourcePreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogSyslogPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogStaticImportPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
