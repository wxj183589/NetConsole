import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export function runCatalogSiteWindows(options: {
  launch: (siteId?: string, context?: { returnOriginBinding?: string; copyReaderSelection?:Readonly<{directory:string;manifest_path:string}> }) => Promise<OwnedPersistentCatalog>
  present: (owned: OwnedPersistentCatalog, context?: { canReturnToSource: true }) => Promise<string | undefined>
  isStopping: () => boolean
  onCloseUnconfirmed?: (context?: { copyReadonly: boolean; terminal: true } | { copyReadonly: true; terminal: false }) => Promise<void>
  onReturnUnavailable?: () => Promise<void>
}): Promise<void>

export function bindCatalogWindowTitle(window: Electron.BrowserWindow, owned: OwnedPersistentCatalog, surface: 'catalog' | 'product'): void
export function catalogSiteLabel(owned:OwnedPersistentCatalog,siteId:string):string
export function catalogSiteMenu(owned: OwnedPersistentCatalog, selectSite: (siteId: string) => void, reopenCurrent?:()=>void): Electron.MenuItemConstructorOptions
export function catalogQuickPingPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogNativeLaunchPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogCollectorSourcePreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogSyslogPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions
export function catalogStaticImportPreparationMenu(showNotice: (notice: Electron.MessageBoxOptions) => void, packaged?: boolean): Electron.MenuItemConstructorOptions

export function requestReturnFromStoppedCopy(options: {
  owned: OwnedPersistentCatalog; canReturnToSource: boolean; isCurrent: () => boolean;
  confirm: () => Promise<boolean>;
}): Promise<'return-to-source' | undefined>

export function requestReopenStoppedCatalog(options: {
  owned: OwnedPersistentCatalog; isCurrent:()=>boolean; confirm:()=>Promise<boolean>;
}): Promise<'reopen-current-site'|undefined>
