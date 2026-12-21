import { app, BrowserWindow, ipcMain, Menu } from 'electron'
import { existsSync, realpathSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { launchApprovedCatalog, type ApprovedCatalogActivation, type OwnedPersistentCatalog } from '../../scripts/persistent-catalog-launch.mjs'
import { runCatalogSiteWindows } from '../../scripts/persistent-catalog-switch.mjs'
import { installWindowSecurity, isTrustedRendererSender, secureWebPreferences } from './security'

/** The default source is the fixed per-user operator authority. There is no
 *  CLI, environment, renderer, or same-data-root alternative. */
export type ApprovedCatalogSource = () => Promise<ApprovedCatalogActivation | undefined>

const operatorDirectory = (): string => join(app.getPath('appData'), 'NetConsole-V2-Operator')
const channel = 'netconsole:v2-catalog:runtime'

const fixedOperatorApproval: ApprovedCatalogSource = async () => {
  if (process.platform !== 'win32' || app.isPackaged) return undefined
  const backendSourceRoot = resolve(app.getAppPath(), '..', '..', 'src')
  const pythonExecutable = resolve(app.getAppPath(), '..', '..', '.venv', 'Scripts', 'python.exe')
  if (![backendSourceRoot, pythonExecutable].every(path => existsSync(path) && realpathSync(path) === path)) {
    return undefined
  }
  // The private native child validates the fixed authority and independently
  // pinned control receipt before publishing a loopback listener.
  return { operatorDirectory: operatorDirectory(), pythonExecutable, backendSourceRoot }
}

export async function startSelectedPersistentCatalog(
  loadApproved: ApprovedCatalogSource = fixedOperatorApproval,
): Promise<void> {
  let stopping = false
  let currentWindow: BrowserWindow | undefined
  const keepAlive = () => undefined
  const onQuit = (event: { preventDefault(): void }) => {
    event.preventDefault()
    stopping = true
    if (currentWindow && !currentWindow.isDestroyed()) currentWindow.close()
  }
  app.on('window-all-closed', keepAlive)
  app.on('before-quit', onQuit)
  try {
    app.setName('NetConsole V2 Catalog')
    const approved = await loadApproved()
    if (!approved || !('operatorDirectory' in approved)) throw new Error('Catalog activation unavailable')
    await runCatalogSiteWindows({
      launch: (requestedSiteId) => launchApprovedCatalog(approved, { requestedSiteId }),
      present: (owned) => presentPersistentCatalog(owned, window => { currentWindow = window }, () => stopping),
      isStopping: () => stopping,
    })
    app.exit(0)
  } catch {
    process.stderr.write('NETCONSOLE_PERSISTENT_CATALOG_UNAVAILABLE\n')
    app.exit(78)
  } finally {
    app.removeListener('before-quit', onQuit)
    app.removeListener('window-all-closed', keepAlive)
  }
}

async function presentPersistentCatalog(
  owned: OwnedPersistentCatalog,
  setWindow: (window: BrowserWindow | undefined) => void,
  isStopping: () => boolean,
): Promise<string | undefined> {
  // The child holds the independently protected runtime directory. Per-site
  // sessions have separate ephemeral partitions, origins, tokens and windows.
  if (!app.isReady()) app.setPath('userData', join(operatorDirectory(), 'catalog-runtime'))
  await app.whenReady()
  if (isStopping()) return undefined
  const target = owned.baseUrl + '/network/devices?persistent_catalog=1'
  const webPreferences = secureWebPreferences(join(__dirname, '../preload/persistent-catalog.cjs'), false)
  const window = new BrowserWindow({
    title: 'NetConsole V2 · 只读目录', show: false, width: 1120, height: 760,
    webPreferences: { ...webPreferences, partition: 'v2-catalog-' + owned.launchId },
  })
  setWindow(window)
  const closing = new Promise<void>(resolveClose => window.once('closed', resolveClose))
  const partition = window.webContents.session
  let nextSite: string | undefined
  if (owned.siteChoices.length > 1) {
    window.setMenu(Menu.buildFromTemplate([{
      label: '局点',
      submenu: owned.siteChoices.map(siteId => ({
        label: `局点 ${siteId}`,
        enabled: siteId !== owned.siteId,
        click: () => {
          if (nextSite === undefined && !isStopping() && !window.isDestroyed()) {
            nextSite = siteId
            window.close()
          }
        },
      })),
    }]))
  }
  installWindowSecurity(window, () => [owned.baseUrl], () => [], false)
  window.webContents.on('will-navigate', (event, url) => { if (url !== target) event.preventDefault() })
  window.webContents.on('will-redirect', (event, url) => { if (url !== target) event.preventDefault() })
  ipcMain.handle(channel, event => {
    if (!isTrustedRendererSender(event, window, [owned.baseUrl]) || event.senderFrame?.url !== target) {
      throw new Error('Untrusted V2 Catalog renderer')
    }
    return {
      apiBaseUrl: owned.baseUrl, apiToken: owned.token,
      integerPersistentReadOnly: { siteId: owned.siteId, launchId: owned.launchId },
    }
  })
  try {
    await partition.cookies.set({
      url: owned.baseUrl, name: 'netconsole_desktop_session', value: owned.token,
      path: '/', httpOnly: true, sameSite: 'strict',
    })
    await window.loadURL(target)
    if (!window.isDestroyed()) window.show()
    await closing
    return nextSite
  } finally {
    ipcMain.removeHandler(channel)
    if (!window.isDestroyed()) window.destroy()
    setWindow(undefined)
    await partition.clearStorageData()
    await partition.closeAllConnections()
  }
}
