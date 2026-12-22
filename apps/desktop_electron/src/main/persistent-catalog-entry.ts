import { app, BrowserWindow, dialog, ipcMain, Menu } from 'electron'
import { existsSync, realpathSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { launchApprovedCatalog, type ApprovedCatalogActivation, type OwnedPersistentCatalog } from '../../scripts/persistent-catalog-launch.mjs'
import { runStaticCatalogImport } from '../../scripts/persistent-catalog-import-action.mjs'
import { runStaticCatalogExport } from '../../scripts/persistent-catalog-export-action.mjs'
import { bindCatalogWindowTitle, catalogCollectorSourcePreparationMenu, catalogNativeLaunchPreparationMenu, catalogQuickPingPreparationMenu, catalogSiteMenu, catalogSyslogPreparationMenu, catalogStaticImportPreparationMenu, runCatalogSiteWindows } from '../../scripts/persistent-catalog-switch.mjs'
import { installWindowSecurity, isTrustedRendererSender, secureWebPreferences } from './security'

/** Both source and packaged launchers use the fixed per-user operator authority.
 *  The packaged launcher receives only the fixed package-owned Backend path. */
export type ApprovedCatalogSource = () => Promise<ApprovedCatalogActivation | undefined>
export type PersistentCatalogSurface = 'catalog' | 'product'

const operatorDirectory = (): string => join(app.getPath('appData'), 'NetConsole-V2-Operator')
const channel = 'netconsole:v2-catalog:runtime'

const fixedOperatorApproval: ApprovedCatalogSource = async () => {
  if (process.platform !== 'win32') return undefined
  if (app.isPackaged) {
    const backendExecutable = resolve(process.resourcesPath, 'backend', 'NetConsoleBackend.exe')
    if (!existsSync(backendExecutable) || realpathSync(backendExecutable) !== backendExecutable) return undefined
    return { operatorDirectory: operatorDirectory(), backendExecutable }
  }
  const backendSourceRoot = resolve(app.getAppPath(), '..', '..', 'src')
  const pythonExecutable = resolve(app.getAppPath(), '..', '..', '.venv', 'Scripts', 'python.exe')
  if (![backendSourceRoot, pythonExecutable].every(path => existsSync(path) && realpathSync(path) === path)) {
    return undefined
  }
  return { operatorDirectory: operatorDirectory(), pythonExecutable, backendSourceRoot }
}

export async function startSelectedPersistentCatalog(
  loadApproved: ApprovedCatalogSource = fixedOperatorApproval,
  surface: PersistentCatalogSurface = 'catalog',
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
    app.setName(surface === 'product' ? 'NetConsole V2' : 'NetConsole V2 Catalog')
    const approved = await loadApproved()
    if (!approved || !('operatorDirectory' in approved)) throw new Error('Catalog activation unavailable')
    await runCatalogSiteWindows({
      launch: (requestedSiteId) => launchApprovedCatalog(approved, { requestedSiteId, surface }),
      present: (owned) => presentPersistentCatalog(owned, window => { currentWindow = window }, () => stopping, surface),
      isStopping: () => stopping,
      onCloseUnconfirmed: async () => {
        process.stderr.write('NETCONSOLE_V2_OWNED_SHUTDOWN_UNCONFIRMED\n')
        await app.whenReady()
        await dialog.showMessageBox({
          type: 'warning', title: 'NetConsole V2 · 停止尚未确认',
          message: '旧局点后端关闭或采集排空尚未确认，禁止切站和退出。',
          detail: '保留原后端所有权与退出证据，不会因超时强制结束进程。请等待正常停止，必要时按已批准的人工恢复流程核查。再次核验只检查原后端的关闭证明，不重复发送停止命令。',
          buttons: ['再次核验'], defaultId: 0, cancelId: 0, noLink: true,
        })
      },
    })
    app.exit(0)
  } catch {
    process.stderr.write(surface === 'product'
      ? 'NETCONSOLE_V2_PRODUCT_UNAVAILABLE\n'
      : 'NETCONSOLE_PERSISTENT_CATALOG_UNAVAILABLE\n')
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
  surface: PersistentCatalogSurface,
): Promise<string | undefined> {
  // The child holds the independently protected runtime directory. Per-site
  // sessions have separate ephemeral partitions, origins, tokens and windows.
  if (!app.isReady()) app.setPath('userData', join(operatorDirectory(), 'catalog-runtime'))
  await app.whenReady()
  if (isStopping()) return undefined
  const target = owned.baseUrl + `/network/devices?persistent_catalog=1${surface === 'product' ? '&v2_product=1' : ''}`
  const webPreferences = secureWebPreferences(join(__dirname, '../preload/persistent-catalog.cjs'), false)
  const window = new BrowserWindow({
    title: surface === 'product' ? 'NetConsole V2 · 基础资料' : 'NetConsole V2 · 只读目录',
    show: false, width: 1120, height: 760,
    webPreferences: { ...webPreferences, partition: 'v2-catalog-' + owned.launchId },
  })
  bindCatalogWindowTitle(window, owned, surface)
  setWindow(window)
  const closing = new Promise<void>(resolveClose => window.once('closed', resolveClose))
  const partition = window.webContents.session
  let nextSite: string | undefined
  let fileActionPending: Promise<void> | undefined
  const menu: Electron.MenuItemConstructorOptions[] = []
  const isCurrent = () => !window.isDestroyed() && !isStopping() && nextSite === undefined
  const fileMenu: Electron.MenuItemConstructorOptions[] = []
  if (owned.exportDirectory && owned.exportStaticSnapshot) {
    fileMenu.push({
      label: '导出基础资料快照',
      click: () => {
        if (fileActionPending || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await runStaticCatalogExport({
            owned, isCurrent,
            choose: defaultPath => dialog.showSaveDialog(window, {
              title: '导出基础资料快照',
              defaultPath,
              filters: [{ name: 'NetConsole V2 Static Snapshot', extensions: ['json'] }],
              properties: ['dontAddToRecent'],
            }),
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = {
            saved: '已保存当前局点的基础资料快照。',
            exists: '目标文件已存在，没有覆盖。请另选文件名。',
            outside: '只能保存到管理员预先批准的独立导出目录。',
            failed: '未能导出基础资料快照。',
            unconfirmed: '没有收到保存确认，请先检查已批准的导出目录，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result], type: result === 'saved' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if (owned.importSiteId && owned.importStaticSnapshot) {
    fileMenu.push({
      label: '首次导入基础资料快照',
      click: () => {
        if (fileActionPending || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await runStaticCatalogImport({
            owned, isCurrent,
            confirm: async siteId => (await dialog.showMessageBox(window, {
              type: 'question', title: '首次导入基础资料快照',
              message: `将已批准的基础资料快照导入新局点 ${siteId}？`,
              detail: '不会覆盖任何现有局点，不会自动启用或切换到新局点。',
              buttons: ['取消', '导入'], defaultId: 0, cancelId: 0, noLink: true,
            })).response === 1,
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = {
            imported: '新局点基础资料已导入，仍需单独登记后才能打开。',
            exists: '目标局点已存在或有未完成记录。没有覆盖，请先检查。',
            failed: '未能导入基础资料快照。',
            unconfirmed: '没有收到导入确认，请先检查目标局点，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result],
            type: result === 'imported' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if (fileMenu.length) menu.push({ label: '文件', submenu: fileMenu })
  menu.push(catalogSiteMenu(owned, siteId => {
    if (!fileActionPending && isCurrent()) {
      nextSite = siteId
      window.close()
    }
  }))
  if (surface === 'product') {
    const showPreparationNotice = (notice: Electron.MessageBoxOptions) => {
      if (!fileActionPending && isCurrent()) {
        fileActionPending = dialog.showMessageBox(window, notice).then(() => undefined)
          .catch(() => undefined).finally(() => { fileActionPending = undefined })
      }
    }
    menu.push(
      catalogQuickPingPreparationMenu(showPreparationNotice, app.isPackaged),
      catalogNativeLaunchPreparationMenu(showPreparationNotice, app.isPackaged),
      catalogCollectorSourcePreparationMenu(showPreparationNotice, app.isPackaged),
      catalogSyslogPreparationMenu(showPreparationNotice, app.isPackaged),
    )
    if (owned.importSiteId && owned.importStaticSnapshot) {
      menu.push(catalogStaticImportPreparationMenu(showPreparationNotice, app.isPackaged))
    }
  }
  window.setMenu(Menu.buildFromTemplate(menu))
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
    await fileActionPending
    await partition.clearStorageData()
    await partition.closeAllConnections()
  }
}
