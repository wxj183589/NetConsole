import { app, BrowserWindow, ipcMain } from 'electron'
import { existsSync, realpathSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { launchApprovedCatalog, type ApprovedCatalogActivation, type OwnedPersistentCatalog } from '../../scripts/persistent-catalog-launch.mjs'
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
  presentReadOnly: (session: OwnedPersistentCatalog) => Promise<void> = presentPersistentCatalog,
): Promise<void> {
  let owned: OwnedPersistentCatalog | undefined
  // Do not let Electron's default last-window action race the owned child
  // drain. The opt-in entry exits only after close() has delivered proof.
  const keepAlive = () => undefined
  app.on('window-all-closed', keepAlive)
  try {
    app.setName('NetConsole V2 Catalog')
    const approved = await loadApproved()
    if (!approved || (presentReadOnly === presentPersistentCatalog && !('operatorDirectory' in approved))) {
      throw new Error('Catalog activation unavailable')
    }
    owned = await launchApprovedCatalog(approved)
    await presentReadOnly(owned)
    await owned.close()
    app.exit(0)
  } catch {
    if (owned) await owned.close().catch(() => undefined)
    process.stderr.write('NETCONSOLE_PERSISTENT_CATALOG_UNAVAILABLE\n')
    app.exit(78)
  } finally {
    app.removeListener('window-all-closed', keepAlive)
  }
}

async function presentPersistentCatalog(owned: OwnedPersistentCatalog): Promise<void> {
  // The fixed child holds this independently protected runtime directory
  // until close. The Chromium partition is ephemeral and unrelated to V1.
  const profile = join(operatorDirectory(), 'catalog-runtime')
  app.setPath('userData', profile)
  await app.whenReady()
  const target = owned.baseUrl + '/network/devices?persistent_catalog=1'
  const webPreferences = secureWebPreferences(join(__dirname, '../preload/persistent-catalog.cjs'), false)
  const window = new BrowserWindow({
    title: 'NetConsole V2 · 只读目录', show: false, width: 1120, height: 760,
    webPreferences: { ...webPreferences, partition: 'v2-catalog-' + owned.launchId },
  })
  const closing = new Promise<void>(resolveClose => window.once('closed', resolveClose))
  const onQuit = (event: { preventDefault(): void }) => {
    if (!window.isDestroyed()) { event.preventDefault(); window.close() }
  }
  app.on('before-quit', onQuit)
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
    await window.webContents.session.cookies.set({
      url: owned.baseUrl, name: 'netconsole_desktop_session', value: owned.token,
      path: '/', httpOnly: true, sameSite: 'strict',
    })
    await window.loadURL(target)
    if (!window.isDestroyed()) window.show()
    await closing
  } finally {
    ipcMain.removeHandler(channel)
    app.removeListener('before-quit', onQuit)
    if (!window.isDestroyed()) window.destroy()
  }
}
