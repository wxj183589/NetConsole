import { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, shell, type IpcMainInvokeEvent } from 'electron'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import {
  DESKTOP_IPC,
  V2_MESH_PREVIEW_CHECKPOINT_KEY, V2_MESH_PREVIEW_CHECKPOINT_LIFETIME_MS, V2_MESH_PREVIEW_IPC,
  type AppInfo,
  type V2NativeCollectionOperation,
  type V2NativeCollectionRequest,
  type V2NativeCollectionResult,
  type V2NativeTerminalRequest, type V2NativeTerminalResult, type V2NativeTerminalSnapshotRequest,
  type V2OpticalBatchTarget,
  type V2AcResourceBatchTarget,
  type V2ConfigBatchTarget,
  type V2ConfigSaveForceResult,
  type V2OpticalBatchResult,
  type V2SwitchBatchRequest,
  type V2SwitchBatchResult,
  type V2SwitchBatchTarget,
  type V2MeshCycleRequest, type V2MeshCycleResult,
  type V2MeshBatchRequest,
  type V2MeshBatchResult,
  type V2MeshBatchTarget,
  type WorkspaceWindowSnapshot,
} from '../shared/bridge'
import { validateArtifactFileName, validateChooseSavePathOptions, validateClipboardText, validateRendererReadyReport, validateSiteId, validateV2ConfigSaveForceRequest, validateV2MeshPreviewCheckpoint, validateWorkspaceWindowSnapshot } from '../shared/validation'
import { createPersistentShellScope, createPersistentNativeCollectionScope, finishPersistentNativeCollection } from '../../scripts/persistent-shell-scope.mjs'
import { resolveDesktopBackgroundColor } from './config'
import { existsSync, lstatSync, realpathSync } from 'node:fs'
import { basename, dirname, join, normalize, resolve } from 'node:path'
import { isFitApOpticalSelection, launchApprovedCatalog, type ApprovedCatalogActivation, type NativeTerminalOpenResult, type OwnedPersistentCatalog } from '../../scripts/persistent-catalog-launch.mjs'
import { promptFirstSiteName } from './first-site-name-dialog'
import { resolveDesktopStorageContext } from './development-data-root'
import { runPersistentFirstImport } from '../../scripts/persistent-first-run.mjs'
import { runStaticCatalogImport, runSelectedStaticImport } from '../../scripts/persistent-catalog-import-action.mjs'
import { runStaticCatalogExport, runSelectedStaticExport } from '../../scripts/persistent-catalog-export-action.mjs'
import { runMachineReturnExport, runMachineTransferExport, runMachineTransferImportWithNotice } from '../../scripts/persistent-machine-transfer-action.mjs'
import { runCopyRecovery, runSelectedStoppedCopy } from '../../scripts/persistent-copy-recovery-action.mjs'
import { runTracksideApExcelExport } from '../../scripts/persistent-trackside-ap-export-action.mjs'
import { bindCatalogWindowTitle, catalogSiteLabel, catalogCollectorSourcePreparationMenu, catalogNativeLaunchPreparationMenu, catalogQuickPingPreparationMenu, catalogSiteMenu, catalogSyslogPreparationMenu, catalogStaticImportPreparationMenu, requestReturnFromStoppedCopy, requestReopenStoppedCatalog, runCatalogSiteWindows } from '../../scripts/persistent-catalog-switch.mjs'
import { promptFitApCredential } from './fit-ap-credential-dialog'
import { savePeerDescriptor } from '../../scripts/persistent-peer-descriptor-save.mjs'
import { saveNativeTerminalSnapshot } from '../../scripts/persistent-terminal-snapshot.mjs'
import { saveNativeSftpDownload, createNativeSftpSavedReceipts } from '../../scripts/persistent-sftp-download.mjs'
import { uploadNativeSftpFile } from '../../scripts/persistent-sftp-upload.mjs'
import { deleteNativeSftpFile } from '../../scripts/persistent-sftp-delete.mjs'
import { renameNativeSftpFile } from '../../scripts/persistent-sftp-rename.mjs'
import { createNativeSftpDirectory } from '../../scripts/persistent-sftp-directory.mjs'
import { saveNativeConfigExport, validateNativeConfigExport } from '../../scripts/persistent-config-export.mjs'
import { BackendDownloadManager } from './backend-download'
import { GrantedPathRegistry } from './path-access'
import { validatePersistentArtifactRequest } from './persistent-artifact-download'
import { installWindowSecurity, isTrustedRendererSender, secureWebPreferences } from './security'
import { runConfirmedSwitchTarget, runSwitchBatchInWaves } from './switch-batch'
import { requestDeviceDiagnosticBatch } from './device-diagnostic-batch'
import { runMeshBatchAfterConfirmation } from './mesh-batch'
import { runConfirmedConfigSaveForce } from './config-save-force'
import { UiPreferenceStore } from './ui-preferences'
/** Both source and packaged launchers use the fixed per-user operator authority.
 *  The packaged launcher receives only the fixed package-owned Backend path. */
export type ApprovedCatalogSource = () => Promise<ApprovedCatalogActivation | undefined>
export type PersistentCatalogSurface = 'catalog' | 'product'

const operatorDirectory = (): string => process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'
  ? join(resolveDesktopStorageContext(process.env).runtimeRoot, 'electron', 'operator')
  : join(app.getPath('appData'), 'NetConsole-V2-Operator')
const channel = 'netconsole:v2-catalog:runtime'
const nativeCollectionChannel = 'netconsole:v2-catalog:native-collection'
const configBatchChannel = 'netconsole:v2-catalog:config-batch'
const configSaveForceChannel = 'netconsole:v2-catalog:config-save-force'
const opticalBatchChannel = 'netconsole:v2-catalog:optical-batch'
const acResourceBatchChannel = 'netconsole:v2-catalog:ac-resource-batch'
const switchBatchChannel = 'netconsole:v2-catalog:switch-batch'
const switchBatchCancelChannel = 'netconsole:v2-catalog:switch-batch-cancel'
const meshCycleChannel = 'netconsole:v2-catalog:mesh-cycle'
const meshBatchChannel = 'netconsole:v2-catalog:mesh-batch'
const meshBatchCancelChannel = 'netconsole:v2-catalog:mesh-batch-cancel'
const recoverNativeCollectionChannel = 'netconsole:v2-catalog:recover-collection'
const localSshChannel = 'netconsole:v2-catalog:configure-ssh'
const peerDescriptorSaveChannel = 'netconsole:v2-catalog:peer-descriptor-save'
const nativeTerminalSnapshotChannel = 'netconsole:v2-catalog:terminal-snapshot'
const nativeTerminalChannel = 'netconsole:v2-catalog:native-terminal'
const nativeSftpRevealChannel = 'netconsole:v2-catalog:sftp-reveal'
const nativeSftpDownloadChannel = 'netconsole:v2-catalog:sftp-download'
const nativeSftpUploadChannel = 'netconsole:v2-catalog:sftp-upload'
const nativeSftpDeleteChannel = 'netconsole:v2-catalog:sftp-delete'
const nativeSftpRenameChannel = 'netconsole:v2-catalog:sftp-rename'
const nativeSftpDirectoryChannel = 'netconsole:v2-catalog:sftp-mkdir'
const nativeConfigExportChannel = 'netconsole:v2-catalog:config-export'
type ProductNativeCollectionOperation = V2NativeCollectionOperation | 'switch-port-inventory'
type ProductNativeCollectionRequest = Omit<V2NativeCollectionRequest, 'operation'> & {
  readonly operation: ProductNativeCollectionOperation
}
type ProductOwnedPersistentCatalog = OwnedPersistentCatalog & {
  readonly switchPortInventoryCredentialScope?: NonNullable<OwnedPersistentCatalog['switchCredentialScope']>
  readonly provideSwitchPortInventoryCredential?: NonNullable<OwnedPersistentCatalog['provideSwitchCredential']>
  readonly collectSwitchPortInventory?: NonNullable<OwnedPersistentCatalog['collectSwitchLldp']>
  readonly startAcResourceBatch?: (targets: readonly V2AcResourceBatchTarget[]) => Promise<{status:'accepted' | 'unconfirmed';batchId:string} | 'failed' | 'cancelled'>
}

function validateNativeCollectionRequest(value: unknown): ProductNativeCollectionRequest {
  if (!value || typeof value !== 'object') throw new Error('Invalid V2 native collection request')
  const request = value as Record<string, unknown>
  const radioScoped = ['mr-channel-busy', 'mr-radio-statistics'].includes(request.operation as string)
  const opticalSelection = request.operation === 'fit-ap' && isFitApOpticalSelection(request.opticalSelection)
    ? request.opticalSelection : undefined
  if (!['fit-ap', 'switch-lldp', 'switch-port-inventory', 'ac-fit-ap-resources', 'mr-mesh-link', 'mr-mesh-switch-history', 'mr-channel-busy', 'mr-radio-statistics', 'ac-mesh-link', 'config-snapshot', 'device-diagnostic'].includes(request.operation as string)
    || Object.keys(request).length !== (radioScoped || opticalSelection ? 4 : 3)
    || (radioScoped ? ![1, 2, 3].includes(request.radio as number) : request.radio !== undefined)
    || typeof request.deviceId !== 'string' || !/^[1-9][0-9]{0,18}$/.test(request.deviceId)
    || typeof request.addressId !== 'string' || !/^[1-9][0-9]{0,18}$/.test(request.addressId)
    || BigInt(request.deviceId) > 9223372036854775807n || BigInt(request.addressId) > 9223372036854775807n) {
    throw new Error('Invalid V2 native collection scope')
  }
  return {
    operation: request.operation as ProductNativeCollectionOperation,
    deviceId: request.deviceId,
    addressId: request.addressId,
    ...(radioScoped ? { radio: request.radio as 1 | 2 | 3 } : {}),
    ...(opticalSelection ? { opticalSelection } : {}),
  }
}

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

async function reopenAfterFirstRun(): Promise<boolean> {
  const { PORTABLE_EXECUTABLE_DIR: directory, PORTABLE_EXECUTABLE_FILE: wrapper,
    PORTABLE_EXECUTABLE_APP_FILENAME: packageName } = process.env
  if (process.platform !== 'win32' || !app.isPackaged
    || (directory === undefined && wrapper === undefined && packageName === undefined)) {
    app.relaunch()
    return true
  }

  const localPath = /^[a-z]:\\[^:\u0000]*$/iu
  const pathKey = (path: string) => normalize(path).toLowerCase()
  if (packageName !== 'netconsole-v2-product' || !wrapper || !directory
    || !localPath.test(wrapper) || !localPath.test(directory) || !/\.exe$/iu.test(wrapper)
    || pathKey(dirname(wrapper)) !== pathKey(directory)) return false

  try {
    const wrapperFile = lstatSync(wrapper, { bigint: true })
    const currentFile = lstatSync(process.execPath, { bigint: true })
    if (!wrapperFile.isFile() || pathKey(realpathSync.native(wrapper)) !== pathKey(wrapper)
      || (wrapperFile.dev === currentFile.dev && wrapperFile.ino === currentFile.ino)) return false

    // The first-run Backend has exited. Start the outer launcher independently
    // so the old wrapper can clean up its own extracted Electron process.
    const child = spawn(wrapper, process.argv.slice(1), {
      cwd: directory, detached: true, shell: false, stdio: 'ignore',
    })
    await once(child, 'spawn')
    child.unref()
    return true
  } catch {
    return false
  }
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
    // First run means the OS-known operator profile does not exist at all.
    // Existing/partial native authority is never removed or re-provisioned.
    let firstRun=false
    try { lstatSync(approved.operatorDirectory) }
    catch (cause) { if ((cause as NodeJS.ErrnoException).code==='ENOENT') firstRun=true; else throw cause }
    if (surface==='product' && firstRun) {
      if (!app.isReady()) app.setPath('userData',process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'
        ? join(approved.operatorDirectory,'catalog-runtime')
        : join(app.getPath('appData'),'NetConsole-V2-FirstRun'))
      await app.whenReady()
      if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') {
        console.info('NETCONSOLE_V2_PRODUCT_FIRST_RUN_READY')
        app.exit(0)
        return
      }
      const proceed=await dialog.showMessageBox({type:'question',title:'NetConsole V2 首次使用',
        message:'尚未建立 V2 局点。请选择新建空局点，或导入完整 V2 基础资料轻量包。',
        detail:'软件会创建专用新数据目录，不覆盖现有数据，也不会自动开始采集。',buttons:['取消','新建空局点','导入轻量包'],defaultId:0,cancelId:0})
      if (![1,2].includes(proceed.response)) {app.exit(0);return}
      const status=await runPersistentFirstImport(approved,{
        ...(proceed.response===1 ? {chooseName:promptFirstSiteName} : {choosePackage:()=>dialog.showOpenDialog({title:'选择 V2 完整基础资料包',filters:[{name:'NetConsole V2 Static',extensions:['json']}],properties:['openFile','dontAddToRecent']})}),
        chooseParent:()=>dialog.showOpenDialog({title:'选择用于创建全新 V2 数据目录的父目录',properties:['openDirectory','dontAddToRecent']}),
        confirm: async preview => (await dialog.showMessageBox({type:'question',title:'确认首次导入并打开局点',
          message:`创建并打开「${preview.display_name}」？`,detail:`组织 ${preview.organizations} · 设备 ${preview.devices}\n新数据目录：${preview.target}\n`
            + (preview.source_snapshot_sha256!==null && preview.source_snapshot_sha256!==preview.installed_snapshot_sha256?'旧 V2 包将补齐默认 Syslog 设置，不启动采集。\n':'')
            + (preview.source_snapshot_sha256===null?'将创建全新空白整数局点。':'仅导入已核验的基础数据。如包含保存的无人值守方案，仅保存配置，不启动采集。')+' 创建新原生保护目录，不覆盖已有 DATA 或权限。',buttons:['取消','确认创建并打开'],defaultId:0,cancelId:0})).response===1,
      })
      if (status!=='created') {
        if (status!=='cancelled') await dialog.showMessageBox({type:'warning',message:'首次局点初始化未确认。',detail:'不会重新初始化、覆盖已有文件或自动恢复。请保留可能已创建的目录和证据，检查后再处理。'})
        app.exit(status==='cancelled'?0:78);return
      }
      // A fresh process uses the enrolled catalog-runtime profile.
      if (!await reopenAfterFirstRun()) {
        await dialog.showMessageBox({ type: 'warning', title: 'NetConsole V2 · 请重新打开软件',
          message: '首次局点登记已确认。请重新打开原来的 NetConsole V2 便携版程序。',
          buttons: ['关闭软件'], noLink: true })
        app.exit(78)
        return
      }
      app.exit(0)
      return
    }
    await runCatalogSiteWindows({
      launch: async (requestedSiteId, context) => {
        if (requestedSiteId?.startsWith('copy:')) {
          try {
            return await launchApprovedCatalog(approved, {
              copyReaderDigest: requestedSiteId.slice(5), copyReaderSelection:context?.copyReaderSelection,surface, timeoutMs: 600_000,
            })
          } catch (error) {
            await app.whenReady()
            await dialog.showMessageBox({
              type: 'warning', message: '独立副本未能打开。请核实单独的只读许可及来源清单。',
              detail: '不会写入副本或使用旧版数据库。如原局点已安全关闭，将按原有恢复流程重新核验。',
            })
            throw error
          }
        }
        return launchApprovedCatalog(approved, { requestedSiteId, surface, returnOriginBinding: context?.returnOriginBinding })
      },
      present: (owned, context) => presentPersistentCatalog(
        owned as ProductOwnedPersistentCatalog,
        window => { currentWindow = window }, () => stopping, surface, context?.canReturnToSource === true,
      ),
      isStopping: () => stopping,
      onReturnUnavailable: async () => {
        await app.whenReady()
        await dialog.showMessageBox({
          type: 'warning', title: 'NetConsole V2 · 原局点未能重新打开',
          message: '只读副本已关闭，原局点重新核验或启动失败。',
          detail: '不会自动打开其他局点或重新打开副本。请核实原局点已有的授权及数据目录后再打开软件。',
        })
      },
      onCloseUnconfirmed: async context => {
        process.stderr.write('NETCONSOLE_V2_OWNED_SHUTDOWN_UNCONFIRMED\n')
        await app.whenReady()
        if (context?.copyReadonly) {
          await dialog.showMessageBox(context.terminal ? {
            type: 'warning', title: 'NetConsole V2 · 副本异常退出',
            message: '已确认只读副本后端进程退出，但没有正常关闭证明。',
            detail: '本次操作未确认正常结束。不会自动切站、重新打开副本或启动采集。请核查后重新打开软件。',
            buttons: ['关闭软件'], defaultId: 0, cancelId: 0, noLink: true,
          } : {
            type: 'warning', title: 'NetConsole V2 · 副本关闭尚未确认',
            message: '只读副本历史查询尚未确认停止，禁止切站和退出。',
            detail: '等待已发出的关闭命令完成。再次核验只观察原后端，不重复发送命令或强制结束进程。',
            buttons: ['再次核验'], defaultId: 0, cancelId: 0, noLink: true,
          })
          return
        }
        if (context?.terminal) {
          await dialog.showMessageBox({
            type: 'warning', title: 'NetConsole V2 · 局点后端异常退出',
            message: '已确认本局点后端进程退出，缺少正常停机证明。',
            detail: '采集排空和归档状态尚未确认，软件不会自动重开局点或恢复采集。请保留数据和日志。重新打开软件时，如局点显示只读，请联系维护人员核查。',
            buttons: ['关闭软件'], defaultId: 0, cancelId: 0, noLink: true,
          })
          return
        }
        await dialog.showMessageBox({
          type: 'warning', title: 'NetConsole V2 · 停止尚未确认',
          message: '旧局点后端关闭或采集排空尚未确认，禁止切站和退出。',
          detail: '保留原后端所有权与退出证据，不会因超时强制结束进程。请等待正常停止，必要时按已批准的人工恢复流程核查。再次核验只检查原后端的关闭证明，不重复发送停止命令。',
          buttons: ['再次核验'], defaultId: 0, cancelId: 0, noLink: true,
        })
      },
    })
    app.exit(0)
  } catch (error) {
    process.stderr.write(surface === 'product'
      ? 'NETCONSOLE_V2_PRODUCT_UNAVAILABLE\n'
      : 'NETCONSOLE_PERSISTENT_CATALOG_UNAVAILABLE\n')
    const reason = (error as { startupReason?: unknown } | null)?.startupReason
    if (surface === 'product' && (reason === 'DATABASE_BUSY' || reason === 'DATABASE_SIDECARS_REQUIRE_REVIEW')) {
      try {
        await app.whenReady()
        await dialog.showMessageBox({
          type: 'warning', title: 'NetConsole V2 · 局点未能打开',
          ...(reason === 'DATABASE_BUSY' ? {
            message: '当前局点的数据库正在使用。',
            detail: '请等待其他会话正常结束，然后重新打开软件。',
          } : {
            message: '当前局点存在需要核查的 SQLite 日志或辅助文件。',
            detail: '请保留数据库、辅助文件和运行日志，核实上一次运行是否结束，并联系维护人员。软件不会自动恢复或清理这些文件。',
          }),
        })
      } catch { /* A failed dialog must not change the startup result. */ }
    }
    app.exit(78)
  } finally {
    app.removeListener('before-quit', onQuit)
    app.removeListener('window-all-closed', keepAlive)
  }
}

async function presentPersistentCatalog(
  owned: ProductOwnedPersistentCatalog,
  setWindow: (window: BrowserWindow | undefined) => void,
  isStopping: () => boolean,
  surface: PersistentCatalogSurface,
  canReturnToSource = false,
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
    show: false,
    ...(surface === 'product'
      ? { width: 1280, height: 800, minWidth: 1024, minHeight: 680 }
      : { width: 1120, height: 760 }),
    webPreferences: { ...webPreferences, partition: 'v2-catalog-' + owned.launchId },
  })
  bindCatalogWindowTitle(window, owned, surface)
  setWindow(window)
  const closing = new Promise<void>(resolveClose => window.once('closed', resolveClose))
  const partition = window.webContents.session
  let nextSite: string | undefined
  let windowCloseRequested = false
  window.once('close', () => { windowCloseRequested = true })
  let fileActionPending: Promise<unknown> | undefined
  const savedSftpReceipts=createNativeSftpSavedReceipts()
  const nativeCollectionScope = createPersistentNativeCollectionScope()
  let configBatchFenced = false
  let opticalBatchFenced = false
  let acResourceBatchFenced = false
  type CollectionBatchKind = 'optical' | 'ac-resource' | 'config' | 'switch' | 'mesh' | 'mesh-cycle' | 'device-diagnostic' | 'config-save-force'
  const collectionBatchPending = new Set<CollectionBatchKind>()
  let cancelMeshBatch: (() => void) | undefined
  let activeSwitchBatch:{id:string;controller:AbortController}|undefined
  const fileActionBusy = () => Boolean(fileActionPending) || collectionBatchPending.size > 0
    || nativeCollectionScope.busyForFile() || opticalBatchFenced || acResourceBatchFenced || configBatchFenced
  const configSaveForceAvailable = surface === 'product' && !owned.copyReadonly
    && owned.configSaveForceEnabled === true && Boolean(owned.prepareConfigSaveForce)
    && Boolean(owned.localSshStatus && owned.saveLocalSsh && owned.resetLocalSsh)
    && owned.runtimeCollectionOperations?.includes('config-snapshot') === true
  const menu: Electron.MenuItemConstructorOptions[] = []
  const isCurrent = () => !window.isDestroyed() && !isStopping() && nextSite === undefined
  const fileMenu: Electron.MenuItemConstructorOptions[] = []
  if (owned.exportSelectedStatic || (owned.exportDirectory && owned.exportStaticSnapshot)) {
    fileMenu.push({
      label: '导出基础资料快照',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const exportAction = owned.exportSelectedStatic ? runSelectedStaticExport : runStaticCatalogExport
          const result = await exportAction({
            owned, isCurrent,
            confirm: async path => (await dialog.showMessageBox(window, {
              type: 'question', title: '导出基础资料快照',
              message: '将当前局点的基础资料保存到选定文件？',
              detail: path + '\n只导出 Static 基础资料，不包括原始日志、任务或历史。已有文件不会被覆盖。',
              buttons: ['取消', '确认导出'], defaultId: 0, cancelId: 0,
            })).response === 1,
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
            outside: '请选择独立的本地文件夹及有效的 JSON 文件名。',
            failed: '未能导出基础资料快照。',
            unconfirmed: '没有收到保存确认，请先检查选定文件，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result], type: result === 'saved' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if (surface === 'product' && owned.exportDirectory && owned.exportTracksideApWorkbook) {
    fileMenu.push({
      label: '导出轨旁 AP 业务 Excel',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await runTracksideApExcelExport({
            owned, isCurrent,
            choose: defaultPath => dialog.showSaveDialog(window, {
              title: '导出轨旁 AP 业务 Excel',
              defaultPath,
              filters: [{ name: 'Excel 工作簿', extensions: ['xlsx'] }],
              properties: ['dontAddToRecent'],
            }),
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = {
            saved: '已保存当前局点的轨旁 AP 业务 Excel。',
            exists: '目标文件已存在，没有覆盖。请另选文件名。',
            outside: '只能保存到管理员预先批准的独立导出目录。',
            failed: '未能导出完整轨旁 AP 业务 Excel；请检查当前局点的数据及文件名。',
            unconfirmed: '没有收到保存确认，请先检查已批准的导出目录，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result], type: result === 'saved' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if ((owned.previewSelectedStatic && owned.importSelectedStatic) || (owned.importSiteId && owned.importPreview && owned.importStaticSnapshot)) {
    const enrolledSelectionImport = Boolean(owned.previewSelectedStatic && owned.importSelectedStatic)
    fileMenu.push({
      label: '导入 V2 轻量包（Static）',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const importAction = owned.previewSelectedStatic && owned.importSelectedStatic ? runSelectedStaticImport : runStaticCatalogImport
          const result = await importAction({
            owned, isCurrent,
            choose: () => dialog.showOpenDialog(window, {
              title: '选择 V2 基础资料轻量包',
              filters: [{ name: 'NetConsole V2 Static Snapshot', extensions: ['json'] }],
              properties: ['openFile', 'dontAddToRecent'],
            }),
            confirm: async preview => (await dialog.showMessageBox(window, {
              type: 'question', title: '导入 V2 轻量包（Static）',
              message: `将已核验的 V2 轻量 Static 快照导入新局点 ${preview.display_name}？`,
              detail: `文件：${preview.filename}（V2 格式 ${preview.snapshot_schema}）\n`
                + `组织 ${preview.organizations} · 设备 ${preview.devices} · 管理地址 ${preview.management_addresses} · 端口 ${preview.ports}\n`
                + `AC/FIT-AP 关联 ${preview.fit_ap_ac} · 区间 ${preview.rail_segments} · AP 区间关联 ${preview.fit_ap_segments} · 车辆 ${preview.vehicles}\n`
                + (preview.device_metadata !== undefined ? `已确认设备档案属性 ${preview.device_metadata} 条\n` : '未包含设备档案扩展属性\n')
                + (preview.organization_retirements !== undefined ? `已退役组织 ${preview.organization_retirements} 条\n` : '')
                + (preview.unattended_plan_options !== undefined ? `无人值守方案：${preview.unattended_plan_options?'已包含，目标 '+preview.unattended_plan_targets+' 项':'未设置'}（仅保存，不自动启动采集）\n` : '')
                + (preview.unattended_plan_ac_targets !== undefined ? `AC/FIT-AP 资源目标 ${preview.unattended_plan_ac_targets} 项\n` : '')
                + (preview.fit_ap_assignment_periods !== undefined ? `FIT-AP 关联周期 ${preview.fit_ap_assignment_periods} 条\n` : '')
                + (preview.fit_ap_segment_assignment_periods !== undefined ? `FIT-AP 区间关联有效期 ${preview.fit_ap_segment_assignment_periods} 条\n` : '')
                + (preview.unattended_plan_switch_targets !== undefined ? `交换机采集目标 ${preview.unattended_plan_switch_targets} 项\n` : '')
                + (preview.unattended_plan_dedicated_targets !== undefined ? `轨旁光衰或 AC Mesh-Link 周期目标 ${preview.unattended_plan_dedicated_targets} 项\n` : '')
                + (preview.unattended_plan_radio_targets !== undefined ? `MR 射频周期目标 ${preview.unattended_plan_radio_targets} 项\n` : '')
                + (preview.device_engineering_attributes !== undefined ? `设备工程属性 ${preview.device_engineering_attributes} 条\n` : '')
                + (preview.vehicle_device_address_assignments !== undefined ? `车辆设备地址关联 ${preview.vehicle_device_address_assignments} 条\n` : '')
                + (preview.device_replacements !== undefined ? `设备替换关系 ${preview.device_replacements} 条\n` : '')
                + (preview.management_address_periods !== undefined ? `管理地址有效期 ${preview.management_address_periods} 条\n` : '')
                + (preview.fit_ap_point_metadata !== undefined ? `FIT-AP 点位资料 ${preview.fit_ap_point_metadata} 条\n` : '')
                + (preview.fit_ap_station_overrides !== undefined ? `FIT-AP 车站覆盖 ${preview.fit_ap_station_overrides} 条\n` : '')
                + (preview.fit_ap_point_directions !== undefined ? `FIT-AP 线路方向 ${preview.fit_ap_point_directions} 条\n` : '')
                + (preview.vehicle_operating_stations !== undefined ? `车辆运营站点 ${preview.vehicle_operating_stations} 条 / 运营区间 ${preview.vehicle_operating_segments} 条\n` : '')
                + (preview.device_organization_periods !== undefined ? `设备组织归属有效期 ${preview.device_organization_periods} 条\n` : '')
                + (preview.fit_ap_controller_transitions !== undefined ? `FIT-AP 控制器归属历史 ${preview.fit_ap_controller_transitions} 条\n` : '')
                + (preview.fit_ap_mac_periods !== undefined ? `FIT-AP 物理 MAC 有效期 ${preview.fit_ap_mac_periods} 条\n` : '')
                + `Syslog 配置：${preview.has_syslog_settings ? '包含' : enrolledSelectionImport ? '不包含，将初始化 V2 默认监听配置（不启动采集）' : '不包含'}\nSHA-256：${preview.snapshot_sha256}\n`
                + (enrolledSelectionImport ? '使用包内核验的整数局点/资源身份，独立登记新局点；目标重复、高水位冲突或未结束意图时拒绝，不覆盖已有局点。重启后可切换，不导入 Raw、Tasks 或 History。'
                  : '使用包内核验的整数局点/资源身份；目标重复或冲突时拒绝，不覆盖现有局点。该切片不携带 Raw、Tasks 或 History，不会自动启用或切换到新局点。'),
              buttons: ['取消', '导入'], defaultId: 0, cancelId: 0, noLink: true,
            })).response === 1,
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = {
            imported: enrolledSelectionImport ? 'V2 轻量 Static 包已导入并独立登记。请正常退出并重启后，从局点菜单选择。' : 'V2 轻量 Static 包已导入新局点，仍需单独登记后才能打开。',
            exists: '目标局点已存在或有重复/冲突记录。没有覆盖，请先检查。',
            failed: '未能导入 V2 轻量 Static 包。',
            unconfirmed: '没有收到导入确认，请先检查目标局点，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result],
            type: result === 'imported' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  } else if (surface === 'product' && !owned.copyReadonly) {
    fileMenu.push({ label: '导入 V2 轻量包（Static）（尚未核验）', enabled: false })
  }
  if (surface === 'product' && owned.exportSelectedStaticUpgrade && owned.previewSelectedStaticUpgrade && owned.applySelectedStaticUpgrade) {
    fileMenu.push({
      label:'导出 V2 基础资料升级包…',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending=(async()=>{
          const base=await dialog.showOpenDialog(window,{title:'选择上一个经核验的完整 Static 快照',filters:[{name:'V2 Static',extensions:['json']}],properties:['openFile','dontAddToRecent']})
          if (!isCurrent() || base.canceled || !base.filePaths[0]) return
          const destination=await dialog.showSaveDialog(window,{title:'保存基础资料升级包',defaultPath:'NetConsole-V2-Static-Upgrade.json',filters:[{name:'V2 Static Upgrade',extensions:['json']}],properties:['dontAddToRecent']})
          if (!isCurrent() || destination.canceled || !destination.filePath) return
          if ((await dialog.showMessageBox(window,{type:'question',title:'确认导出基础资料升级',message:'对照选定的上一版资料，导出当前局点已核验的数据变更？',
            detail:'只允许新增、首次确认既有 AP 缺失关联、改名称、已确认档案字段更新和安全软退役；不修改已有地址、身份和关联。不导出历史、Raw 或任务，不覆盖已有文件。',buttons:['取消','导出'],defaultId:0,cancelId:0})).response!==1 || !isCurrent()) return
          const result=await owned.exportSelectedStaticUpgrade!(base.filePaths[0],destination.filePath)
          if (isCurrent()) await dialog.showMessageBox(window,{type:result==='saved'?'info':'warning',
            message:result==='saved'?'已保存带前一版摘要的 V2 基础资料升级包。':result==='exists'?'目标文件已存在，未覆盖。':result==='unconfirmed'?'导出结果未确认，请先检查目标文件。':'不能导出升级包：前一版必须是同局点完整资料，只允许新增、首次确认 AP 关联、明确改名、已确认档案字段更新及安全软退役，不能改变已有身份或引用。'})
        })().catch(()=>undefined).finally(()=>{fileActionPending=undefined})
      },
    },{
      label:'导入 V2 基础资料升级包…',
      click:()=>{
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending=(async()=>{
          const chosen=await dialog.showOpenDialog(window,{title:'选择已核验的 V2 基础资料升级包',filters:[{name:'V2 Static Upgrade',extensions:['json']}],properties:['openFile','dontAddToRecent']})
          if (!isCurrent() || chosen.canceled || !chosen.filePaths[0]) return
          const result=await owned.previewSelectedStaticUpgrade!(chosen.filePaths[0])
          if (!isCurrent()) return
          if (typeof result==='string') {
            await dialog.showMessageBox(window,{type:result==='unchanged'?'info':'warning',
              message:result==='unchanged'?'当前基础资料已与所选升级包的目标版本完全一致，未执行任何写入。':'无法预览：必须与当前局点及前一版资料完全一致，仅允许新增、首次确认 AP 关联、改名、无人值守保存方案、档案字段更新和安全软退役；普通轻量包不作为升级凭证。'})
            return
          }
          const labels:Record<string,string>={organizations:'组织',devices:'设备',management_addresses:'管理地址',ports:'端口',
            fit_ap_ac:'AC/FIT-AP 关联',rail_segments:'区间',fit_ap_segments:'AP 区间关联',vehicles:'车辆',
            vehicle_device_address_assignments:'车辆设备地址关联',device_metadata:'设备档案'}
          const changes:Record<string,string>={device_replacements:'设备替换',site_renames:'局点改名',fit_ap_ac_confirmations:'既有 AP 首次确认 AC',fit_ap_segment_confirmations:'既有 AP 首次确认区间',fit_ap_controller_reassignments:'FIT-AP 改派 AC',device_metadata_confirmations:'设备档案首次确认',device_metadata_updates:'设备档案更新',device_renames:'设备改名',unattended_plan_changes:'无人值守保存方案',device_retirements:'设备退役',organization_renames:'组织改名',organization_retirements:'组织退役'}
          const detail=Object.entries(result.preview.counts).map(([key,count])=>`${changes[key]??labels[key]}：${changes[key]?'变更':'新增'} ${count}`).join('\n')
          const review=result.preview.review??[]
          const changed=Object.entries(result.preview.counts).filter(([key])=>!!changes[key]).reduce((sum,[,n])=>sum+n,0)
          const reviewed=review.map(([kind,before,after])=>`${changes[kind]}：${JSON.stringify(before)}${(kind==='device_replacements'||kind.endsWith('renames')||kind==='unattended_plan_changes')?' → '+JSON.stringify(after):kind.startsWith('device_metadata_')?'：'+after:kind.startsWith('fit_ap_')?' → '+JSON.stringify(after):''}`).join('\n')
          const reviewDetail=reviewed?(reviewed+(changed>review.length?`\n（另有 ${changed-review.length} 项变更；完整计数见上方）`:'')):''

          if ((await dialog.showMessageBox(window,{type:'question',title:'确认基础资料升级',message:'将核验完成的新增、首次确认 AP 关联、改名、无人值守保存方案、已确认档案字段更新及软退役写入当前局点？',
            detail:detail+'\n'+reviewDetail+'\n已有整数身份、地址及历史事实不会更改。请先停止采集，写入成功后会保存新的基础资料版本。若首次引入无人值守方案扩展，将建立受控 Static 备份；仅保存方案，不启动采集。',buttons:['取消','确认升级'],defaultId:0,cancelId:0})).response!==1 || !isCurrent()) return
          const applied=await owned.applySelectedStaticUpgrade!(result.previewId)
          if (isCurrent()) await dialog.showMessageBox(window,{type:applied==='imported'?'info':'warning',
            message:applied==='imported'?'基础资料已更新。请刷新相关业务页面或重启软件，历史不受影响。':applied==='unconfirmed'?'升级结果未确认，已提交数据可能存在。请停止操作，保留当前数据及证据，不要重复提交。':'升级被拒绝或未完成，请检查采集停止状态、版本及已有资料冲突。'})
        })().catch(()=>undefined).finally(()=>{fileActionPending=undefined})
      },
    })
  }
  if (surface === 'product' && owned.machineTransferDirectory
      && owned.exportMachineTransfer && owned.importMachineTransfer) {
    fileMenu.push({
      label: '导出 V2 主机资源交换包',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await runMachineTransferExport({
            owned, isCurrent,
            choose: defaultPath => dialog.showSaveDialog(window, {
              title: '导出 V2 主机资源交换包', defaultPath,
              filters: [{ name: 'NetConsole V2 Machine Transfer', extensions: ['zip'] }],
              properties: ['dontAddToRecent'],
            }),
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = {
            saved: '已导出主机资源交换包。该包只包含整数 Static 资源，接收端会建立本地 ID 映射。',
            exists: '目标文件已存在，没有覆盖。请另选文件名。',
            unsupported_static_extension: '当前增量格式无法完整表示组织退役或已退役/缺失的设备档案，请使用完整 Static 快照；未导出任何数据。',
            unchanged: '当前 Static 资源没有变化，没有生成新的增量交换包。',
            recovered: '已核对并恢复上次交换包的修订记录。此次未生成新交换包。',
            outside: '只能保存到管理员预先批准的交换目录。',
            failed: '未能导出主机资源交换包。',
            unconfirmed: '没有收到导出确认，请先检查交换目录，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result], type: result === 'saved' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
    for (const kind of ['base', 'lldp', 'optical', 'mrMesh', 'acMesh']) if (kind === 'optical' ? owned.exportMachineOpticalReturn : kind === 'lldp' ? owned.exportMachineLldpReturn : kind === 'mrMesh' ? owned.exportMachineMrMeshReturn : kind === 'acMesh' ? owned.exportMachineAcMeshReturn : owned.exportMachineReturn) fileMenu.push({
      label: kind === 'optical' ? '导出 V2 FIT-AP 光衰回传包' : kind === 'lldp' ? '导出 V2 交换机 LLDP 回传包' : kind === 'mrMesh' ? '导出 V2 MR Mesh-Link 回传包' : kind === 'acMesh' ? '导出 V2 AC Mesh-Link 回传包' : '导出 V2 采集结果回传包（AC/FIT-AP、交换机端口）',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await runMachineReturnExport({
            owned, isCurrent, lldp: kind === 'lldp', optical: kind === 'optical', mrMesh: kind === 'mrMesh', acMesh: kind === 'acMesh',
            confirm: async () => (await dialog.showMessageBox(window, {
              type: 'question',
              message: kind === 'optical' ? '导出已完成的 FIT-AP 光衰采集结果？' : kind === 'lldp' ? '导出已完成的交换机 LLDP 采集结果？' : kind === 'mrMesh' ? '导出已完成的 MR Mesh-Link 采集结果？' : kind === 'acMesh' ? '导出已完成的 AC Mesh-Link 采集结果？' : '导出已完成的 AC/FIT-AP 资源及交换机端口采集结果？',
              detail: '回传包包含获准来源的原始响应、事实及任务关联。仅保存到管理员单独批准的交换目录；不包含其他采集类型。每次导出有大小上限，可继续导出剩余结果。',
              buttons: ['取消', '确认导出'], defaultId: 0, cancelId: 0,
            })).response === 1,
            choose: defaultPath => dialog.showSaveDialog(window, {
              title: kind === 'optical' ? '导出 V2 FIT-AP 光衰回传包' : kind === 'lldp' ? '导出 V2 交换机 LLDP 回传包' : kind === 'mrMesh' ? '导出 V2 MR Mesh-Link 回传包' : kind === 'acMesh' ? '导出 V2 AC Mesh-Link 回传包' : '导出 V2 采集结果回传包', defaultPath,
              filters: [{ name: 'NetConsole V2 Machine Return', extensions: ['zip'] }],
              properties: ['dontAddToRecent'],
            }),
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = {
            saved: '已保存增量回传包。若还有待回传的结果，可继续导出到另一个文件。',
            exists: '目标文件已存在，没有覆盖。请另选文件名。',
            unsupported_static_extension: '当前增量格式无法完整表示组织退役或已退役/缺失的设备档案；未导出回传包。',
            unchanged: '没有新增的已核实采集结果或 Static 资源变更。',
            recovered: '已核对并恢复上次回传包的修订记录。此次未生成新包，可继续另行导出。',
            outside: '只能保存到管理员预先批准的交换目录。',
            failed: '未能验证或导出回传包。请检查批准范围、数据完整性及现有交换状态。',
            unconfirmed: '没有收到导出确认，请先检查交换目录，不要直接重试。',
          }
          await dialog.showMessageBox(window, { message: messages[result],
            type: result === 'saved' ? 'info' : 'warning' })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
    fileMenu.push({
      label: '导入从机 V2 回传包',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const notice = await runMachineTransferImportWithNotice({
            owned, isCurrent, siteLabel: catalogSiteLabel(owned, owned.siteId), operationLabel: '通用 V2 从机回传',
            choose: options => dialog.showOpenDialog(window, { ...options, properties: ['openFile', 'dontAddToRecent'] }),
            confirm: async filename => (await dialog.showMessageBox(window, {
              type: 'question', title: '导入从机 V2 回传包',
              message: `将交换目录中的从机回传包 ${filename} 导入「${catalogSiteLabel(owned, owned.siteId)}」？`,
              detail: '将核对已登记来源和代次，按所选包实际包含的有效资源及采集记录提交；重复包不会重复写入，版本冲突会拒绝。',
              buttons: ['取消', '导入'], defaultId: 0, cancelId: 0, noLink: true,
            })).response === 1,
          })
          if (isCurrent() && notice) await dialog.showMessageBox(window, notice)
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  for (const kind of ['heartbeat','quickPing','syslog','mrMesh','acMesh','runtimeLldp','runtimeOptical','runtimeBase'] as const) {
    const quickPing = kind === 'quickPing', syslog = kind === 'syslog', mrMesh = kind === 'mrMesh', acMesh = kind === 'acMesh', runtimeLldp = kind === 'runtimeLldp', runtimeOptical = kind === 'runtimeOptical', runtimeBase = kind === 'runtimeBase'
    const label = runtimeBase ? 'AC/FIT-AP 资源及交换机端口' : runtimeOptical ? 'FIT-AP 光衰' : runtimeLldp ? '交换机 LLDP' : acMesh ? 'AC Mesh-Link' : mrMesh ? 'MR Mesh-Link' : syslog ? 'Syslog' : quickPing ? '快速 Ping' : 'Heartbeat'
    if ((mrMesh || acMesh) && surface === 'product' && owned.machineTransferDirectory && owned.exportMachineTransfer && owned.importMachineTransfer) continue
    if (surface !== 'product' || !owned.machineTransferDirectory ||
        !(runtimeBase ? owned.exportMachineRuntimeBaseReturn && owned.importMachineRuntimeBaseReturn : runtimeOptical ? owned.exportMachineRuntimeOpticalReturn && owned.importMachineRuntimeOpticalReturn : runtimeLldp ? owned.exportMachineRuntimeLldpReturn && owned.importMachineRuntimeLldpReturn : acMesh ? owned.exportMachineAcMeshReturn && owned.importMachineAcMeshReturn : mrMesh ? owned.exportMachineMrMeshReturn && owned.importMachineMrMeshReturn : syslog ? owned.exportMachineSyslogReturn && owned.importMachineSyslogReturn : quickPing ? owned.exportMachineQuickPingReturn && owned.importMachineQuickPingReturn :
                      owned.exportMachineHeartbeatReturn && owned.importMachineHeartbeatReturn)) continue
    fileMenu.push({
      label: `导出 V2 ${label} 回传包…`,
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await runMachineReturnExport({
            owned, isCurrent, heartbeat: !quickPing && !syslog && !mrMesh && !acMesh && !runtimeLldp && !runtimeOptical && !runtimeBase, quickPing, syslog, mrMesh, acMesh, runtimeLldp, runtimeOptical, runtimeBase,
            confirm: async () => (await dialog.showMessageBox(window, {
              type: 'question', title: `导出 ${label} 回传包`,
              message: `导出本机已完成的 ${label} 采集记录？`,
              detail: runtimeBase ? '请停止采集并排空。仅包含本机已完成的 AC/FIT-AP 资源和交换机端口采集原始响应、事实、任务及基础资源增量。' : runtimeOptical ? '请停止采集并排空。包含本机已完成的 FIT-AP 光衰原始响应、接口光功率事实及基础资源增量。' : runtimeLldp ? '请停止采集并排空。包含本机来源已完成的 LLDP 原始命令回显、邻居事实、任务及基础资源增量。' : acMesh || mrMesh ? '请停止采集并排空。仅包含本机已完成的 Mesh-Link 原始命令回显、已验证事实及基础资源增量。' : syslog ? '请停止采集并排空。包含本机已确认完整的 Syslog 原始封段、事实、任务和基础资源增量；包括原来未关联或有歧义的记录。保存到已登记交换目录。' : '请先停止采集并排空。包含本机来源的原始探测记录、事实、任务和基础资源增量；其他来源及其他采集类型不导出。保存到已登记交换目录。',
              buttons: ['取消', '确认导出'], defaultId: 0, cancelId: 0,
            })).response === 1,
            choose: defaultPath => dialog.showSaveDialog(window, { title: `导出 ${label} 回传包`, defaultPath,
              filters: [{ name: `NetConsole V2 ${label}`, extensions: ['zip'] }], properties: ['dontAddToRecent'] }),
          }).catch(() => 'failed' as const)
          if (!isCurrent() || result === 'cancelled' || result === 'unavailable') return
          const messages = { unsupported_static_extension: '当前增量格式无法完整表示组织退役或已退役/缺失的设备档案；未导出回传包。', saved: `${label} 增量回传包已保存。`, unchanged: `没有新的完整 ${label} 记录。`,
            recovered: '已恢复上一包的修订记录，此次没有重复导出。', exists: '文件已存在，未覆盖。',
            outside: '请选择已登记交换目录。', failed: '导出失败，请检查采集是否停止、来源和证据是否完整。',
            unconfirmed: '未收到确认，请先检查交换目录及已保存文件。' }
          await dialog.showMessageBox(window, {message:messages[result],type:result === 'saved' ? 'info':'warning'})
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    }, {
      label: `导入 V2 ${label} 回传包…`,
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const notice = await runMachineTransferImportWithNotice({
            owned, isCurrent, siteLabel: catalogSiteLabel(owned, owned.siteId), operationLabel: label, heartbeat: !quickPing && !syslog && !mrMesh && !acMesh && !runtimeLldp && !runtimeOptical && !runtimeBase, quickPing, syslog, mrMesh, acMesh, runtimeLldp, runtimeOptical, runtimeBase,
            choose: options => dialog.showOpenDialog(window, { ...options, properties: ['openFile', 'dontAddToRecent'] }),
            confirm: async filename => (await dialog.showMessageBox(window, {
              type: 'question', title: `导入 ${label} 回传包`, message: `将 ${filename} 导入「${catalogSiteLabel(owned, owned.siteId)}」的 ${label} 业务？`,
              detail: '请先停止采集。只接收当前局点已登记的其他电脑来源和代次，核对与所选业务对应的原始证据；不会导回本机或重复写入，也不接收其他采集类型。',
              buttons: ['取消', '确认导入'], defaultId: 0, cancelId: 0,
            })).response === 1,
          })
          if (isCurrent() && notice) await dialog.showMessageBox(window, notice)
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  for (const [prepare, label] of [
    [owned.prepareConfigSchemaUpgrade, '配置采集中心'],
    [owned.prepareConfigSaveForceSchemaUpgrade, '设备配置保存'],
    [owned.prepareDeviceDiagnosticSchemaUpgrade, '设备诊断与软件版本'],
    [owned.prepareMrSwitchHistorySchemaUpgrade, 'MR 主链路切换记录'],
    [owned.prepareQuickPingHistorySchemaUpgrade, 'Quick Ping 统一历史'],
    [owned.prepareMrMeshLinkCurrentSchemaUpgrade, 'MR Mesh-Link Current'],
    [owned.prepareAcMeshLinkHistorySchemaUpgrade, 'AC Mesh-Link 历史'],
    [owned.prepareMrRadioStatisticsSchemaUpgrade, 'MR 射频统计'],
    [owned.prepareMrOnlineSessionSchemaUpgrade, '在线 MR 会话记录'],
    [owned.prepareSyslogReporterRoleSchemaUpgrade, 'WMESH 报告来源角色记录'],
    [owned.prepareVehicleQualityExportSchemaUpgrade, '车辆探测质量报告'],
  ] as const) {
    if (surface !== 'product' || !prepare || owned.copyReadonly) continue
    fileMenu.push({
      label: `启用${label}（一次性数据库升级）…`,
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending=(async()=>{
          const picked=await dialog.showOpenDialog(window,{title:'选择独立整站备份目录',properties:['openDirectory','dontAddToRecent']})
          if (picked.canceled || picked.filePaths.length!==1 || !isCurrent()) return
          const prepared=await prepare(picked.filePaths[0]!)
          if (typeof prepared==='string') {
            await dialog.showMessageBox(window,{type:'warning',message:'无法确认独立私有备份目录。未停止采集、未修改数据库。请更换本机私有目录。'})
            return
          }
          const confirmed=await dialog.showMessageBox(window,{
            type:'question',title:`${label}数据库一次性升级`,
            message:`先停止当前局点全部任务，保全整站独立备份，再升级${label}所需表结构？`,
            detail:`已核验备份位置：${prepared.target}\n不会覆盖或清空原局点，不迁移旧版数据。成功后重新打开本局点；未确认时保持停止。大数据量备份可能需要较长时间。`,
            buttons:['取消','停止、备份并升级'],defaultId:0,cancelId:0,
          })
          if(confirmed.response!==1||!isCurrent())return
          const result=await prepared.run().catch(()=>'unconfirmed' as const)
          if(!window.isDestroyed()){
            const messages={upgraded:`整站备份已核验，${label}结构升级及冷读确认。现在重新打开当前局点。`,
              rolled_back:'升级未通过，相关数据库已核对原始字节。保留备份，原局点保持停止。',
              failed:'升级条件未确认，未执行结构变更。原局点保持停止。',
              unconfirmed:'升级或备份最终状态尚未确认。不会自动重开局点；请保留备份，不要重复执行。'}
            await dialog.showMessageBox(window,{type:result==='upgraded'?'info':'warning',message:messages[result]})
            if(result==='upgraded'&&owned.configSchemaUpgradeConfirmed===true&&!isStopping()) nextSite='restart-config-schema'
            window.close()
          }
        })().catch(()=>undefined).finally(()=>{fileActionPending=undefined})
      },
    })
  }
  if(surface==='product'&&owned.prepareSelectedStoppedCopy&&!owned.copyReadonly){
    const prepare=owned.prepareSelectedStoppedCopy
    fileMenu.push({label:'停止并复制整站 Data…',click:()=>{
      if(fileActionBusy()||!isCurrent())return
      fileActionPending=runSelectedStoppedCopy({
        prepare,isCurrent,isWindowAlive:()=>!window.isDestroyed(),
        choose:async()=>{
          const picked=await dialog.showOpenDialog(window,{title:'选择独立整站复制父目录',properties:['openDirectory','dontAddToRecent']})
          return !picked.canceled&&picked.filePaths.length===1?picked.filePaths[0]:undefined
        },
        confirm:async prepared=>{
          const confirmed=await dialog.showMessageBox(window,{type:'question',title:'停止并复制整站 Data',
            message:'停止当前局点全部任务、排空数据、关闭后端后复制？',
            detail:`复制至：${prepared.target}\n不会覆盖已有目录，不修改原始数据。大数据量核验可能需要较长时间。停止后将关闭本窗口，不自动重启。`,
            buttons:['取消','停止并复制'],defaultId:0,cancelId:0,noLink:true})
          return confirmed.response===1
        },
        report:message=>dialog.showMessageBox(window,message),
        getBackendStatus:owned.getBackendStatus,closeWindow:()=>window.close(),
      }).catch(()=>undefined).finally(()=>{fileActionPending=undefined})
    }})
  }
  if (surface === 'product' && !owned.prepareSelectedStoppedCopy && owned.stoppedSiteCopyTarget && owned.copyStoppedSite) {
    const copyStoppedSite = owned.copyStoppedSite
    fileMenu.push({
      label: '停止并复制整站 Data…',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const confirmation = await dialog.showMessageBox(window, {
            type: 'question', title: '停止并复制整站 Data',
            message: `停止局点 ${owned.siteId} 的采集、排空写入并关闭后端后复制？`,
            detail: `独立批准的目标：${owned.stoppedSiteCopyTarget}\n不会覆盖已有目录。确认后本窗口将关闭，不会自动重启。独立打开副本仍需要相应读取授权。`,
            buttons: ['取消', '停止并复制'], defaultId: 0, cancelId: 0, noLink: true,
          })
          if (confirmation.response !== 1 || !isCurrent()) return
          const result = await copyStoppedSite().catch(() => 'unconfirmed' as const)
          if (!window.isDestroyed()) {
            const messages = {
              saved: '已复制整站 Data，并保存源清单与结果证据。请按独立读取授权打开副本。',
              exists: '目标或复制证据已存在，没有覆盖。请检查独立批准目录。',
              failed: '未确认复制条件，未执行整站复制。',
              unconfirmed: '复制结果尚未确认。可能仍在写入，请勿重复操作。关闭不会强制结束后端。',
            }
            await dialog.showMessageBox(window, { message: messages[result], type: result === 'saved' ? 'info' : 'warning' })
            window.close()
          }
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if(surface==='product'&&owned.prepareCopyRecovery&&!owned.copyReadonly){
    const prepare=owned.prepareCopyRecovery
    fileMenu.push({label:'将整站备份恢复至独立目录（只读）…',click:()=>{
      if(fileActionBusy()||!isCurrent())return
      fileActionPending=runCopyRecovery({
        prepare,isCurrent,
        choose:async kind=>{
          const selection=await dialog.showOpenDialog(window,kind==='manifest'
            ?{title:'选择原采集电脑生成的独立源清单',filters:[{name:'V2 源清单',extensions:['json']}],properties:['openFile','dontAddToRecent']}
            :{title:kind==='source'?'选择已停机的整站 Data 备份目录':'选择独立恢复父目录',properties:['openDirectory','dontAddToRecent']})
          return !selection.canceled&&selection.filePaths.length===1?selection.filePaths[0]:undefined
        },
        confirm:async prepared=>{
          const confirmation=await dialog.showMessageBox(window,{type:'question',title:'恢复整站备份（只读）',
            message:`恢复局点 ${prepared.siteId} 的完整备份至独立新目录？`,
            detail:`目标：${prepared.target}\n原源清单 SHA-256：${prepared.manifestSha256}\n仅恢复数据用于只读查询，不导入现有正式局点，不恢复采集权限。原备份和当前局点保持不变。`,
            buttons:['取消','确认恢复'],defaultId:0,cancelId:0,noLink:true})
          return confirmation.response===1
        },
        report:message=>dialog.showMessageBox(window,message),
      }).catch(()=>undefined).finally(()=>{fileActionPending=undefined})
    }})
  }
  if(surface==='product'&&owned.previewSelectedCopyReader&&!owned.copyReadonly){
    const preview=owned.previewSelectedCopyReader
    fileMenu.push({label:'独立打开整站副本（只读）…',click:()=>{
      if(fileActionBusy()||!isCurrent())return
      fileActionPending=(async()=>{
        const picked=await dialog.showOpenDialog(window,{title:'选择独立的已复制 Data 目录',properties:['openDirectory','dontAddToRecent']})
        if(picked.canceled||picked.filePaths.length!==1||!isCurrent())return
        const manifest=await dialog.showOpenDialog(window,{title:'单独选择原采集电脑生成的源完整性清单',filters:[{name:'V2 源清单',extensions:['json']}],properties:['openFile','dontAddToRecent']})
        if(manifest.canceled||manifest.filePaths.length!==1||!isCurrent())return
        const prepared=await preview(picked.filePaths[0]!,manifest.filePaths[0]!)
        if(typeof prepared==='string'){
          await dialog.showMessageBox(window,{type:'warning',message:'副本或独立源清单无效。不会修改数据。'})
          return
        }
        const result=await dialog.showMessageBox(window,{type:'question',title:'独立只读打开整站副本',
          message:`关闭当前局点，只读打开副本局点 ${prepared.siteId}？`,
          detail:`副本：${prepared.directory}\n所选源清单 SHA-256：${prepared.manifestSha256}\n请确认此清单来自可信的原采集现场。独立后端将逐文件校验，不启动采集、不写入副本。`,
          buttons:['取消','只读打开'],defaultId:0,cancelId:0,noLink:true})
        if(result.response!==1||!isCurrent()||!prepared.confirm())return
        nextSite='copy:'+prepared.digest
        window.close()
      })().catch(()=>undefined).finally(()=>{fileActionPending=undefined})
    }})
  }
  if (surface === 'product' && owned.copyReaderScope && !owned.copyReadonly) {
    const copyReader = owned.copyReaderScope
    fileMenu.push({
      label: '打开已独立批准的整站副本（只读）…',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await dialog.showMessageBox(window, {
            type: 'question', message: `关闭当前局点后只读打开副本局点 ${copyReader.siteId}？`,
            detail: `独立批准的副本：${copyReader.directory}\n不会写入副本或启动采集。大规模完整性核验可能需要数分钟。`,
            buttons: ['取消', '打开副本'], defaultId: 0, cancelId: 0, noLink: true,
          })
          if (result.response !== 1 || !isCurrent()) return
          nextSite = 'copy:' + copyReader.digest
          window.close()
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if (surface === 'product' && owned.copyReadonly && canReturnToSource) {
    fileMenu.push({
      label: '关闭只读副本并返回原局点…',
      click: () => {
        if (fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await requestReturnFromStoppedCopy({
            owned, canReturnToSource, isCurrent,
            confirm: async () => (await dialog.showMessageBox(window, {
              type: 'question', title: '返回原局点',
              message: '关闭当前只读副本后，重新打开此前使用的原局点？',
              detail: '先停止历史查询并确认副本后端正常关闭，再独立核验原局点授权。不会写入副本或自动启动采集。',
              buttons: ['取消', '返回原局点'], defaultId: 0, cancelId: 0, noLink: true,
            })).response === 1,
          })
          if (result === undefined || !isCurrent()) return
          nextSite = result
          window.close()
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    })
  }
  if (fileMenu.length) menu.push({ label: '文件', submenu: fileMenu })
  menu.push(catalogSiteMenu(owned, siteId => {
    if (!fileActionBusy() && isCurrent()) {
      nextSite = siteId
      window.close()
    }
  }, surface === 'product' && !owned.copyReadonly ? () => {
    if (fileActionBusy() || !isCurrent()) return
    fileActionPending = (async () => {
      let cancelled = false
      const choice = await requestReopenStoppedCatalog({
        owned,isCurrent,
        confirm: async () => {
          const result=await dialog.showMessageBox(window,{type:'question',title:'重新打开当前局点',
            message:'关闭已停止采集的当前局点，然后重新打开同一局点？',
            detail:'将确认旧后端和所有原生资源正常关闭，再读取同一套持久数据并建立全新运行。不会重建数据库、覆盖数据或自动开始采集。',
            buttons:['取消','重新打开'],defaultId:0,cancelId:0,noLink:true})
          cancelled=result.response!==1
          return !cancelled
        },
      })
      if (!isCurrent() || cancelled) return
      if (choice===undefined) {
        await dialog.showMessageBox(window,{type:'warning',title:'当前局点尚不能重新打开',
          message:'还未确认所有采集排空。请在无人值守页面停止并确认已停止后再打开当前局点。',
          detail:'不会关闭仍在运行的局点，也不会启动第二个后端。'})
        return
      }
      nextSite=choice
      window.close()
    })().catch(()=>undefined).finally(()=>{fileActionPending=undefined})
  } : undefined))
  if (surface === 'product' && !owned.copyReadonly) {
    const showPreparationNotice = (notice: Electron.MessageBoxOptions) => {
      if (!fileActionBusy() && isCurrent()) {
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
    if (!owned.previewSelectedStatic) menu.push(catalogStaticImportPreparationMenu(showPreparationNotice, app.isPackaged))
    menu.push({
      label: '采集结果回传',
      submenu: [{
        label: '独立审批与回传说明…',
        click: () => showPreparationNotice({
          type: 'info', title: 'V2 采集结果回传授权',
          message: '基础资料的 Static 导出许可不包含 Raw/Facts 回传。菜单不会签发授权或执行命令。',
          detail: '停止采集、排空并正常关闭 V2 后，在 Windows 本地操作员交互控制台执行：\n'
            + (app.isPackaged
              ? '.\\resources\\backend\\NetConsoleBackend.exe --v2-machine-return-prepare --confirm-return-approval'
              : 'python -m netconsole.backend.v2_product_machine_return_prepare --confirm-return-approval')
            + '\n核对控制台自动读取的已登记局点、采集来源及批准目录，明确键入 APPROVE RETURN。'
            + '现有授权不会覆盖；该授权只允许已完成的 AC/FIT-AP 资源和交换机端口采集结果回传。'
            + '\n若另需 LLDP 回传，单独执行上述命令但使用 --confirm-lldp-return-approval，明确键入 APPROVE LLDP RETURN。原授权不自动扩大；接收端也应按相同步骤独立批准 LLDP 回传。'
            + '\nFIT-AP 光衰使用 --confirm-optical-return-approval，明确键入 APPROVE OPTICAL RETURN；接收端同样独立批准。'
            + '重新打开产品后，只有独立授权有效才会出现对应导出菜单。',
        }),
      }],
    })
  }
  const nativeCollectors = surface === 'product' ? [
    { scope: owned.fitApCredentialScope, provide: owned.provideFitApCredential, collect: owned.collectFitApOptical,
      operation: 'fit-ap' as const, label: '轨旁 AP', task: 'AP 光衰', device: owned.fitApCredentialScope?.fit_ap_id },
    { scope: owned.switchCredentialScope, provide: owned.provideSwitchCredential, collect: owned.collectSwitchLldp,
      operation: 'switch-lldp' as const, label: '交换机', task: '交换机 LLDP', device: owned.switchCredentialScope?.device_id },
    { scope: owned.switchPortInventoryCredentialScope, provide: owned.provideSwitchPortInventoryCredential,
      collect: owned.collectSwitchPortInventory, operation: 'switch-port-inventory' as const,
      label: '交换机端口', task: '交换机端口', device: owned.switchPortInventoryCredentialScope?.device_id },
    { scope: owned.acResourceCredentialScope, provide: owned.provideAcResourceCredential, collect: owned.collectAcResource,
      operation: 'ac-fit-ap-resources' as const, label: 'AC/FIT-AP', task: 'AC/FIT-AP 资源', device: owned.acResourceCredentialScope?.ac_id },
    { scope: owned.mrMeshCredentialScope, provide: owned.provideMrMeshCredential, collect: owned.collectMrMesh,
      operation: 'mr-mesh-link' as const, label: 'MR Mesh-Link', task: 'MR Mesh-Link', device: owned.mrMeshCredentialScope?.device_id },
    { scope: owned.acMeshCredentialScope, provide: owned.provideAcMeshCredential, collect: owned.collectAcMesh,
      operation: 'ac-mesh-link' as const, label: 'AC Mesh-Link', task: 'AC Mesh-Link', device: owned.acMeshCredentialScope?.device_id },
  ] : []
  for (const collector of nativeCollectors) {
    const { scope, provide, collect, label, task, device } = collector
    if (!scope || !provide || !collect) continue
    const actionId = 'v2-' + collector.operation + '-collect'
    let submitted = false
    let accepted = false
    let collectionRequested = false
    menu.push({ label, submenu: [{
      label: `为批准的 ${task} 任务提供 SSH 凭据`,
      click: () => {
        if (fileActionBusy() || submitted || !isCurrent()) return
        fileActionPending = (async () => {
          const result = await promptFitApCredential(window, scope, isCurrent, credentials => {
            submitted = true
            return provide(credentials)
          }, collector.operation)
          if (!isCurrent() || result === 'cancelled') return
          accepted = result === 'accepted'
          const action = windowMenu.getMenuItemById(actionId)
          if (action) action.enabled = accepted
          await dialog.showMessageBox(window, {
            type: result === 'accepted' ? 'info' : 'warning',
            message: result === 'accepted' ? '一次性凭据已交给当前任务；尚未启动采集。' : '凭据没有得到确认；请勿重复提交。',
          })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    }, {
      id: actionId, label: `执行已批准的 ${task} 采集`, enabled: false,
      click: () => {
        if (!accepted || collectionRequested || fileActionBusy() || !isCurrent()) return
        fileActionPending = (async () => {
          const confirm = await dialog.showMessageBox(window, {
            type: 'question', message: `采集局点 ${scope.site_id} · 设备 ${device} (${scope.address}) ${task}？`,
            detail: '这将执行一次已批准的实际采集，并先保存原始日志。',
            buttons: ['取消', '采集'], cancelId: 0, defaultId: 0, noLink: true,
          })
          if (confirm.response !== 1 || !isCurrent()) return
          collectionRequested = true
          const action = windowMenu.getMenuItemById(actionId)
          if (action) action.enabled = false
          const result = await collect()
          if (!isCurrent()) return
          await dialog.showMessageBox(window, {
            type: result.status === 'observed' ? 'info' : 'warning',
            message: { observed: `本次 ${task} 结果已持久化并发布。`, raw_only: '已保留原始数据，但未发布当前结果。',
              failed: '采集失败，未发布有效当前结果。', cancelled: '采集已取消，未发布当前结果。',
              unconfirmed: '采集结果尚未确认，请勿自动重试。' }[result.status],
          })
        })().catch(() => undefined).finally(() => { fileActionPending = undefined })
      },
    }] })
  }
  const windowMenu = Menu.buildFromTemplate(menu)
  window.setMenu(windowMenu)
  const releaseSiteLabels=owned.onSiteLabelsChanged?.(()=>{
    if(window.isDestroyed())return
    for(const siteId of owned.siteChoices){
      const item=windowMenu.getMenuItemById(`site-choice-${siteId}`)
      if(item)item.label=(siteId===owned.siteId?'当前局点：':'切换至：')+catalogSiteLabel(owned,siteId).replaceAll('&','&&')
    }
    window.setMenu(windowMenu)
  })
  if(releaseSiteLabels)window.once('closed',releaseSiteLabels)
  installWindowSecurity(window, () => [owned.baseUrl], () => [], false)
  window.webContents.on('will-navigate', (event, url) => { if (url !== target) event.preventDefault() })
  window.webContents.on('will-redirect', (event, url) => { if (url !== target) event.preventDefault() })
  const shellScope = createPersistentShellScope<IpcMainInvokeEvent>(
    window, target, event => isTrustedRendererSender(event, window, [owned.baseUrl]),
  )
  ipcMain.handle(channel, event => {
    if (!shellScope.bindRuntime(event)) {
      throw new Error('Untrusted V2 Catalog renderer')
    }
    return {
      apiBaseUrl: owned.baseUrl, apiToken: owned.token,
      integerPersistentReadOnly: { siteId: owned.siteId, launchId: owned.launchId },
      ...(surface === 'product' ? {
        ...(owned.localSshStatus && owned.saveLocalSsh && owned.resetLocalSsh ? { v2LocalSshConfiguration: true } : {}),
        ...(owned.startMeshCycle ? {v2MeshCycle:true as const} : {}),
        ...(owned.startConfigBatch ? { v2ConfigBatch: true as const } : {}),
        ...(configSaveForceAvailable ? { v2ConfigSaveForce: true as const } : {}),
        ...(owned.startOpticalBatch ? { v2OpticalBatch: true as const } : {}),
        ...(owned.startAcResourceBatch ? { v2AcResourceBatch: true as const } : {}),
        ...(owned.runtimeCollectionOperations?.includes('switch-lldp') && owned.runtimeCollectionOperations.includes('switch-port-inventory')
          ? { v2SwitchBatch: true as const } : {}),
        ...(owned.runtimeCollectionOperations?.length ? { v2RuntimeCollectionOperations: owned.runtimeCollectionOperations } : {}),
        ...(owned.runtimeTerminalEnabled ? { v2RuntimeTerminal: true } : {}),
        v2NativeCollectionScopes: [
          ...(owned.fitApCredentialScope ? [{
            operation: 'fit-ap' as const,
            deviceId: String(owned.fitApCredentialScope.fit_ap_id),
            addressId: String(owned.fitApCredentialScope.address_id),
          }] : []),
          ...(owned.switchCredentialScope ? [{
            operation: 'switch-lldp' as const,
            deviceId: String(owned.switchCredentialScope.device_id),
            addressId: String(owned.switchCredentialScope.address_id),
          }] : []),
          ...(owned.switchPortInventoryCredentialScope ? [{
            operation: 'switch-port-inventory' as const,
            deviceId: String(owned.switchPortInventoryCredentialScope.device_id),
            addressId: String(owned.switchPortInventoryCredentialScope.address_id),
          }] : []),
          ...(owned.acResourceCredentialScope ? [{
            operation: 'ac-fit-ap-resources' as const,
            deviceId: String(owned.acResourceCredentialScope.ac_id),
            addressId: String(owned.acResourceCredentialScope.address_id),
          }] : []),
          ...(owned.mrMeshCredentialScope ? [{
            operation: 'mr-mesh-link' as const,
            deviceId: String(owned.mrMeshCredentialScope.device_id),
            addressId: String(owned.mrMeshCredentialScope.address_id),
          }] : []),
          ...(owned.acMeshCredentialScope ? [{
            operation: 'ac-mesh-link' as const,
            deviceId: String(owned.acMeshCredentialScope.device_id),
            addressId: String(owned.acMeshCredentialScope.address_id),
          }] : []),
        ],
      } : {}),
    }
  })
  let workspaceSnapshot: WorkspaceWindowSnapshot | null = null
  const shellChannels: string[] = [
    DESKTOP_IPC.getAppInfo, DESKTOP_IPC.getBackendStatus,
    DESKTOP_IPC.getWorkspaceWindowState, DESKTOP_IPC.saveWorkspaceWindowState,
    DESKTOP_IPC.rendererReady,
  ]
  const requireShell = (event: IpcMainInvokeEvent) => {
    if (!shellScope.allowed(event) || !isCurrent()) throw new Error('Untrusted V2 product shell')
  }
  let meshPreviewWrite: Promise<void> | undefined
  if (surface === 'product' && !owned.copyReadonly) {
    const meshPreviewStore = new UiPreferenceStore(join(app.getPath('userData'), 'mesh-preview', validateSiteId(owned.siteId)))
    shellChannels.push(V2_MESH_PREVIEW_IPC.load, V2_MESH_PREVIEW_IPC.save)
    ipcMain.handle(V2_MESH_PREVIEW_IPC.load, async event => {
      requireShell(event)
      const value = await meshPreviewStore.get(V2_MESH_PREVIEW_CHECKPOINT_KEY)
      requireShell(event)
      return validateV2MeshPreviewCheckpoint(value)
    })
    ipcMain.handle(V2_MESH_PREVIEW_IPC.save, async (event, value: unknown) => {
      requireShell(event)
      const checkpoint = validateV2MeshPreviewCheckpoint(value)
      if (checkpoint && checkpoint.expiresAt > Date.now() + V2_MESH_PREVIEW_CHECKPOINT_LIFETIME_MS) {
        throw new TypeError('invalid V2 MESH preview checkpoint expiration')
      }
      meshPreviewWrite = meshPreviewStore.set(V2_MESH_PREVIEW_CHECKPOINT_KEY, checkpoint)
      await meshPreviewWrite
    })
  }
  ipcMain.handle(DESKTOP_IPC.writeClipboardText,(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product')return {success:false,error:'当前窗口不支持剪贴板写入'}
    try{
      clipboard.writeText(validateClipboardText(value))
      return {success:true}
    }catch{return {success:false,error:'无法写入系统剪贴板'}}
  })
  const artifactPaths = new GrantedPathRegistry()
  const nativeArtifactDownloads=new BackendDownloadManager({
    backend:{getRuntimeInfo:()=>({baseUrl:owned.baseUrl,apiToken:owned.token})},dialog:{
      showSaveDialog:(_window,options)=>dialog.showSaveDialog(window,options),
    },window,pathRegistry:artifactPaths,downloadsDirectory:()=>app.getPath('downloads'),exclusivePublication:true,
  })
  ipcMain.handle(DESKTOP_IPC.chooseSavePath, async (event, value: unknown) => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || fileActionBusy()) throw new Error('当前局点工作簿另存为不可用')
    const options = validateChooseSavePathOptions(value)
    if (options.directoryPath || validateArtifactFileName(options.suggestedName) !== '.xlsx'
      || options.filters?.some(item => item.extensions.some(extension => extension !== 'xlsx'))) {
      throw new TypeError('当前局点只接受 XLSX 另存为')
    }
    const pending = (async () => {
      const result = await dialog.showSaveDialog(window, { defaultPath: options.suggestedName, filters: options.filters })
      if (result.canceled || !result.filePath || !isCurrent()) return { cancelled: true }
      if (validateArtifactFileName(basename(result.filePath)) !== '.xlsx') throw new TypeError('请选择 XLSX 文件名')
      return { cancelled: false, path: await artifactPaths.grantSavePath(result.filePath) }
    })()
    fileActionPending = pending
    try { return await pending }
    finally { if (fileActionPending === pending) fileActionPending = undefined }
  })
  ipcMain.handle(DESKTOP_IPC.downloadBackendResource,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||fileActionPending)throw new Error('当前原生证据导出不可用')
    const request=validatePersistentArtifactRequest(value,{siteId:owned.siteId,launchId:owned.launchId})
    const pending=nativeArtifactDownloads.download(request)
    fileActionPending=pending
    try{return await pending}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  const requestNativeCollection = async (request: ProductNativeCollectionRequest, captureStarted?: (recover?: () => Promise<boolean>) => void,
    confirmedSwitchTarget?: V2SwitchBatchTarget, bindPreparedRecovery?: (recover:()=>Promise<boolean>)=>void): Promise<V2NativeCollectionResult> => {
    if (confirmedSwitchTarget) {
      if ((request.operation!=='mr-mesh-link'&&request.operation!=='ac-mesh-link')
        || request.deviceId !== confirmedSwitchTarget.device_id || request.addressId !== confirmedSwitchTarget.address_id) return { status: 'failed' }
      return runConfirmedSwitchTarget(request.operation, confirmedSwitchTarget, owned, isCurrent, captureStarted, bindPreparedRecovery)
    }
    if (owned.runtimeCollectionOperations?.includes(request.operation) && owned.prepareRuntimeCollection) {
      if (request.operation === 'fit-ap' && !request.opticalSelection) return { status: 'failed' }
      let opticalRecovery: (() => Promise<boolean>) | undefined
      const prepared = await owned.prepareRuntimeCollection(request.operation, request.deviceId, request.addressId, request.radio,
        request.operation === 'fit-ap' && bindPreparedRecovery ? recover => {
          bindPreparedRecovery(recover)
          opticalRecovery = recover
        } : undefined, request.opticalSelection)
      if (typeof prepared === 'string') return { status: prepared }
      const mesh=['mr-mesh-link','mr-mesh-switch-history','mr-channel-busy','mr-radio-statistics','ac-mesh-link'].includes(request.operation)
      const recover=opticalRecovery ?? (prepared.recover?()=>prepared.recover!(mesh):undefined)
      if(mesh&&recover)bindPreparedRecovery?.(recover)
      if (!isCurrent()) { await prepared.cancel(); return { status: 'unconfirmed' } }
      let credentials: 'accepted' | 'failed' | 'unconfirmed' | 'cancelled'
      const saved = prepared.localSshStatus ? await prepared.localSshStatus()
        : owned.localSshStatus ? await owned.localSshStatus(request.deviceId,request.addressId) : 'failed'
      if (prepared.localSshStatus && saved === 'unconfirmed') return { status: 'unconfirmed' }
      if (!isCurrent()) { await prepared.cancel(); return { status:'unconfirmed' } }
      if (typeof saved !== 'string' && saved.configured) {
        const choice = await dialog.showMessageBox(window,{
          type:'question', title:'采集登录凭据', message:`${prepared.scope.address} · ${prepared.scope.role === 'PRIMARY' ? '主管理地址' : '备用管理地址'}${request.radio === undefined ? '' : ' · Radio ' + request.radio}`,
          detail:'此地址已有本机加密凭据。明确选择用于本次采集，不改变已保存配置。',
          buttons:['使用已配置凭据','本次单独输入','取消'], defaultId:2,cancelId:2,
        })
        credentials = !isCurrent() ? 'cancelled' : choice.response === 0 ? await prepared.provideSaved(saved)
          : choice.response === 1 ? await promptFitApCredential(window,prepared.scope,isCurrent,prepared.provide,request.operation,request.radio)
          : 'cancelled'
      } else {
        credentials = await promptFitApCredential(window,prepared.scope,isCurrent,prepared.provide,request.operation,request.radio)
      }
      if (!isCurrent() || credentials !== 'accepted') {
        const cancelled = await prepared.cancel()
        return { status: cancelled === 'cancelled' && credentials !== 'unconfirmed' ? 'failed' : 'unconfirmed' }
      }
      const capture = prepared.collect()
      captureStarted?.(recover)
      const result = await capture
      // A non-success HTTP after dispatch does not prove that the native
      // owner never admitted a task or has already drained its resources.
      return result.status === 'failed' && request.operation !== 'device-diagnostic' ? { ...result, status: 'unconfirmed' } : result
    }
    const collector = nativeCollectors.find(item => item.operation === request.operation)
    if (!collector?.scope || !collector.provide || !collector.collect) throw new Error('V2 原生采集未获批准')
    const deviceId = String('fit_ap_id' in collector.scope
      ? collector.scope.fit_ap_id : 'device_id' in collector.scope ? collector.scope.device_id : collector.scope.ac_id)
    if (deviceId !== request.deviceId || String(collector.scope.address_id) !== request.addressId) {
      throw new Error('V2 原生采集目标不在当前批准范围')
    }
    const credentialResult = await promptFitApCredential(window, collector.scope, isCurrent, credentials => (
      collector.provide!(credentials)
    ), collector.operation)
    if (!isCurrent()) return { status: 'unconfirmed' }
    if (credentialResult !== 'accepted') {
      return { status: credentialResult === 'unconfirmed' ? 'unconfirmed' : 'failed' }
    }
    return await collector.collect()
  }
  const runOrdinaryNativeCollection = async (request: ProductNativeCollectionRequest, confirmedSwitchTarget?: V2SwitchBatchTarget,
    admitted?: () => void): Promise<V2NativeCollectionResult> => {
    const admission = nativeCollectionScope.reserve(request.deviceId, { operation: request.operation, addressId: request.addressId })
    let status: V2NativeCollectionResult['status'] = 'unconfirmed'
    const pending = requestNativeCollection(request, recover => {
      admission.captureStarted(recover)
      admitted?.()
    }, confirmedSwitchTarget, recover=>admission.bindPreparedRecovery(recover))
    admission.attach(pending)
    try {
      const result = await pending
      status = result.status
      return result
    } finally {
      admission.finish(status)
    }
  }
  const runSwitchBatchTarget=async(operation:V2SwitchBatchRequest['operation'],target:V2SwitchBatchTarget,
      admitted:(()=>void)|undefined,signal:AbortSignal)=>{
    if(signal.aborted)return {status:'not_submitted' as const}
    const ticket=nativeCollectionScope.reserve(target.device_id,{operation,addressId:target.address_id})
    let status='unconfirmed',confirmed=false
    const pending=runConfirmedSwitchTarget(operation,target,owned,isCurrent,recover=>{
      ticket.captureStarted(recover)
      admitted?.()
    },signal)
    ticket.attach(pending)
    try{
      const result=await pending
      status=result.status
      confirmed=result.drainConfirmed===true
      return result
    }finally{ticket.finish(status,confirmed)}
  }
  ipcMain.handle('netconsole:v2-catalog:device-diagnostic-batch', async (event, value: unknown) => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || fileActionPending || collectionBatchPending.has('device-diagnostic')
      || !isCurrent() || owned.runtimeCollectionOperations?.includes('device-diagnostic') !== true) return { status: 'failed', items: [] }
    collectionBatchPending.add('device-diagnostic')
    const authorized = () => surface === 'product' && !owned.copyReadonly && !fileActionPending
      && collectionBatchPending.has('device-diagnostic') && isCurrent()
      && owned.runtimeCollectionOperations?.includes('device-diagnostic') === true
    try {
      return await requestDeviceDiagnosticBatch(value, authorized, async targets => {
        const choice = await dialog.showMessageBox(window, {
          type: 'question',
          title: 'V2 设备诊断批量采集',
          message: `即将按顺序采集 ${targets.length} 个明确选择的设备管理地址`,
          detail: `${targets.map(target => `设备 ${target.device_id} / 地址 ${target.address_id}`).join('\n')}\n每个地址由现有 DEVICE_DIAGNOSTIC Owner 单独创建任务并保存 Raw 回执。`,
          buttons: ['确认采集', '取消'], defaultId: 1, cancelId: 1,
        })
        return isCurrent() && choice.response === 0
      }, target => runOrdinaryNativeCollection({
        operation: 'device-diagnostic', deviceId: target.device_id, addressId: target.address_id,
      }))
    } finally {
      collectionBatchPending.delete('device-diagnostic')
    }
  })
  async function monitorOpticalBatchFence(batchId:string) {
    // A private accepted group outlives its start IPC. Keep file/copy/site
    // actions fenced until the exact native group reports terminal drain.
    const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId,summary:'1'})
    while (isCurrent() && opticalBatchFenced) {
      try {
        const response=await fetch(owned.baseUrl+'/api/v2/integer/catalog/fit-ap-optical/batch/status?'+query,{
          headers:{'X-NetConsole-Session':owned.token},redirect:'error',signal:AbortSignal.timeout(3000),
        })
        if (response.ok && response.headers.get('cache-control')==='no-store') {
          const value=await response.json()
          if (value?.site_id===owned.siteId && value?.launch_id===owned.launchId && value?.batch_id===batchId
            && ['completed','cancelled','partial','failed'].includes(value.status)) { opticalBatchFenced=false;return }
        }
      } catch { /* Keep exact ownership fenced; a later authenticated response may resolve it. */ }
      await new Promise(resolve => setTimeout(resolve,1000))
    }
  }
  async function monitorAcResourceBatchFence(batchId:string) {
    const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId,summary:'1'})
    while (isCurrent() && acResourceBatchFenced) {
      try {
        const response=await fetch(owned.baseUrl+'/api/v2/integer/catalog/ac-fit-ap-resources/batch/status?'+query,{
          headers:{'X-NetConsole-Session':owned.token},redirect:'error',signal:AbortSignal.timeout(3000),
        })
        if (response.ok && response.headers.get('cache-control')==='no-store') {
          const value=await response.json()
          if (value?.site_id===owned.siteId && value?.launch_id===owned.launchId && value?.batch_id===batchId
            && ['completed','cancelled','partial','failed'].includes(value.status)) { acResourceBatchFenced=false; return }
        }
      } catch { /* Keep the accepted batch fenced and retry its exact status. */ }
      await new Promise(resolve => setTimeout(resolve,1000))
    }
  }
  async function monitorConfigBatchFence(batchId:string) {
    // A private accepted group outlives its start IPC. Keep file/copy/site
    // actions fenced until the exact native group reports terminal drain.
    const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId})
    while (isCurrent() && configBatchFenced) {
      try {
        const response=await fetch(owned.baseUrl+'/api/v2/integer/catalog/config-snapshot/batch?'+query,{
          headers:{'X-NetConsole-Session':owned.token},redirect:'error',signal:AbortSignal.timeout(3000),
        })
        if (!response.ok || response.headers.get('cache-control')!=='no-store') return
        const value=await response.json()
        if (value?.site_id!==owned.siteId || value?.launch_id!==owned.launchId || value?.batch_id!==batchId) return
        if (['completed','cancelled','partial','failed'].includes(value.status)) { configBatchFenced=false;return }
        if (!['running','preflight','drain_unconfirmed'].includes(value.status)) return
      } catch { return } // Unconfirmed ownership remains fenced until close.
      await new Promise(resolve => setTimeout(resolve,1000))
    }
  }
  ipcMain.handle(recoverNativeCollectionChannel,async(event,value:unknown):Promise<{status:'drained'|'unconfirmed'}>=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||fileActionPending|| !value || typeof value!=='object') return {status:'unconfirmed'}
    const request=value as Record<string,unknown>
    const valid=(v:unknown):v is string=>typeof v==='string'&&/^[1-9][0-9]{0,18}$/.test(v)&&BigInt(v)<=9223372036854775807n
    if(Object.keys(request).sort().join(',')!==(['mr-channel-busy', 'mr-radio-statistics'].includes(request.operation as string)?'addressId,deviceId,operation,radio':'addressId,deviceId,operation')||!valid(request.deviceId)||!valid(request.addressId)
      || (['mr-channel-busy', 'mr-radio-statistics'].includes(request.operation as string)&&![1,2,3].includes(request.radio as number))
      || (request.operation!=='fit-ap'&&request.operation!=='switch-lldp'&&request.operation!=='switch-port-inventory'&&request.operation!=='ac-fit-ap-resources'&&request.operation!=='mr-mesh-link'&&request.operation!=='mr-mesh-switch-history'&&request.operation!=='mr-channel-busy'&&request.operation!=='mr-radio-statistics'&&request.operation!=='ac-mesh-link'&&request.operation!=='config-snapshot'&&request.operation!=='device-diagnostic')||!owned.runtimeCollectionOperations?.includes(request.operation)) return {status:'unconfirmed'}
    const deviceId=request.deviceId,addressId=request.addressId
    const confirmed=await nativeCollectionScope.recover(deviceId,{operation:request.operation,addressId,radio:request.radio as 1|2|3|undefined})
    return {status:confirmed?'drained':'unconfirmed'}
  })
  ipcMain.handle(opticalBatchChannel, async (event,value:unknown): Promise<V2OpticalBatchResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || !owned.startOpticalBatch || fileActionPending || collectionBatchPending.has('optical') || opticalBatchFenced
      || !Array.isArray(value) || value.length < 1 || value.length > 1000) return {status:'failed'}
    const validId = (id:unknown): id is string => typeof id === 'string' && /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
    const targets: V2OpticalBatchTarget[] = []
    const devices = new Set<string>()
    for (const candidate of value) {
      if (!candidate || typeof candidate !== 'object' || Object.keys(candidate).sort().join(',') !== 'ac_id,address,address_id,device_id,role'
        || !validId(candidate.device_id) || !validId(candidate.address_id) || !validId(candidate.ac_id)
        || devices.has(candidate.device_id) || !['PRIMARY','BACKUP'].includes(candidate.role)
        || typeof candidate.address !== 'string' || candidate.address.length > 45 || !/^[0-9a-fA-F:.]+$/.test(candidate.address)) return {status:'failed'}
      devices.add(candidate.device_id)
      targets.push({device_id:candidate.device_id,address_id:candidate.address_id,ac_id:candidate.ac_id,role:candidate.role,address:candidate.address})
    }
    const pending = (async (): Promise<V2OpticalBatchResult> => {
      const choice = await dialog.showMessageBox(window,{
        type:'question', title:'轨旁 AP 批量光衰采集', message:`当前局点已选 ${targets.length} 个 AP 管理地址`,
        detail:`仅使用这些地址各自已保存的本机加密 SSH 凭据；如任何地址、关系或凭据缺失，全部暂停在预检，不自动替换。
${targets.slice(0,20).map(t => `${t.address} · ${t.role === 'PRIMARY' ? '主管理' : '备用'}`).join('\n')}${targets.length>20 ? `\n另有 ${targets.length-20} 个已选择地址，详见页面完整范围。` : ''}`,
        buttons:['使用所选地址保存的凭据并采集','取消'], defaultId:1,cancelId:1,
      })
      if (!isCurrent()) return {status:'unconfirmed'}
      if (choice.response !== 0) return {status:'cancelled'}
      const result = await owned.startOpticalBatch!(targets)
      if (typeof result !== 'string') {
        opticalBatchFenced=true
        void monitorOpticalBatchFence(result.batchId)
      }
      return typeof result === 'string' ? {status:result} : result
    })()
    collectionBatchPending.add('optical')
    try { return await pending }
    finally { collectionBatchPending.delete('optical') }
  })
  ipcMain.handle(acResourceBatchChannel, async (event,value:unknown): Promise<V2OpticalBatchResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || !owned.startAcResourceBatch || fileActionPending || collectionBatchPending.has('ac-resource') || acResourceBatchFenced
      || !Array.isArray(value) || value.length < 1 || value.length > 1000) return {status:'failed'}
    const validId = (id:unknown): id is string => typeof id === 'string' && /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
    const targets: V2AcResourceBatchTarget[] = []
    const devices = new Set<string>()
    for (const candidate of value) {
      if (!candidate || typeof candidate !== 'object' || Object.keys(candidate).sort().join(',') !== 'ac_id,address,address_id,role'
        || !validId(candidate.ac_id) || !validId(candidate.address_id) || devices.has(candidate.ac_id) || !['PRIMARY','BACKUP'].includes(candidate.role)
        || typeof candidate.address !== 'string' || candidate.address.length > 45 || !/^[0-9a-fA-F:.]+$/.test(candidate.address)) return {status:'failed'}
      devices.add(candidate.ac_id)
      targets.push({ac_id:candidate.ac_id,address_id:candidate.address_id,role:candidate.role,address:candidate.address})
    }
    const pending = (async (): Promise<V2OpticalBatchResult> => {
      const choice = await dialog.showMessageBox(window,{
        type:'question', title:'AC/FIT-AP 批量资源采集', message:`当前局点已选 ${targets.length} 个 AC 管理地址`,
        detail:`仅使用这些地址各自已保存的本机加密 SSH 凭据；如任何地址、关系或凭据缺失，全部暂停在预检，不自动替换。\n${targets.slice(0,20).map(t => `${t.address} · ${t.role === 'PRIMARY' ? '主管理' : '备用'}`).join('\n')}${targets.length>20 ? `\n另有 ${targets.length-20} 个已选择地址，详见页面完整范围。` : ''}`,
        buttons:['使用所选地址保存的凭据并采集','取消'], defaultId:1,cancelId:1,
      })
      if (!isCurrent()) return {status:'unconfirmed'}
      if (choice.response !== 0) return {status:'cancelled'}
      const result = await owned.startAcResourceBatch!(targets)
      if (typeof result !== 'string') {
        acResourceBatchFenced=true
        void monitorAcResourceBatchFence(result.batchId)
      }
      return typeof result === 'string' ? {status:result} : result
    })()
    collectionBatchPending.add('ac-resource')
    try { return await pending }
    finally { collectionBatchPending.delete('ac-resource') }
  })
  ipcMain.handle(meshCycleChannel,async(event,value:unknown):Promise<V2MeshCycleResult>=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.startMeshCycle||fileActionPending||collectionBatchPending.has('mesh-cycle'))return {status:'failed'}
    const request=value as V2MeshCycleRequest
    const validId=(id:unknown)=>typeof id==='string'&&/^[1-9][0-9]{0,18}$/.test(id)&&BigInt(id)<=9223372036854775807n
    if(!request||typeof request!=='object'||!['operation,periodSeconds,target','operation,periodSeconds,targets'].includes(Object.keys(request).sort().join(','))||
       !['mr-mesh-link','ac-mesh-link','mr-channel-busy','mr-radio-statistics'].includes(request.operation)||!owned.runtimeCollectionOperations?.includes(request.operation)||
       !Number.isInteger(request.periodSeconds)||request.periodSeconds<5||request.periodSeconds>3600)return {status:'failed'}
    const targets=request.targets??(request.target?[request.target]:[])
    const radioScoped = request.operation === 'mr-channel-busy' || request.operation === 'mr-radio-statistics'
    if((radioScoped&&request.targets!==undefined)||!Array.isArray(targets)||targets.length<1||targets.length>(radioScoped?1:2)||targets.some(target=>!target||typeof target!=='object'||Object.keys(target).sort().join(',')!==(radioScoped?'address,address_id,device_id,radio,role':'address,address_id,device_id,role')||
       !validId(target.device_id)||!validId(target.address_id)||!['PRIMARY','BACKUP'].includes(target.role)||
       typeof target.address!=='string'||target.address.length>45||!/^[0-9a-fA-F:.]+$/.test(target.address)||(radioScoped&&(!('radio' in target)||![1,2,3].includes(target.radio as number))))||new Set(targets.map(target=>target.device_id)).size!==targets.length)return {status:'failed'}
    // The explicit user confirmation and private launch request are fenced
    // briefly; the actual cycle executes in the existing shared native owner.
    const operationLabel = {
      'mr-mesh-link': '车载 MR Mesh-Link', 'ac-mesh-link': '地面 AC Mesh-Link',
      'mr-channel-busy': 'MR Channel Busy', 'mr-radio-statistics': 'MR 射频统计',
    }[request.operation]
    const pending=(async():Promise<V2MeshCycleResult>=>{
      const choice=await dialog.showMessageBox(window,{type:'question',title:operationLabel+' 周期只读采集',
        message:`${operationLabel} · ${targets.length} 个明确设备`,
        detail:`${targets.map(target=>`${target.address} · ${target.role==='PRIMARY'?'主管理':'备用'}${radioScoped&&'radio' in target?` · Radio ${target.radio}`:''}`).join('\n')}\n使用各地址本机已保存的加密 SSH 凭据。每轮实际采集并持久化后等待 ${request.periodSeconds} 秒再执行下一轮；共享调度，不补跑或自动替换目标。`,
        buttons:['确认启动','取消'],defaultId:1,cancelId:1})
      if(!isCurrent())return {status:'unconfirmed'}
      if(choice.response!==0)return {status:'cancelled'}
      const result=await owned.startMeshCycle!(request)
      return typeof result==='string'?{status:result}:result
    })()
    collectionBatchPending.add('mesh-cycle')
    try{return await pending}
    finally{collectionBatchPending.delete('mesh-cycle')}
  })
  ipcMain.handle(configBatchChannel, async (event,value:unknown): Promise<V2OpticalBatchResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || !owned.startConfigBatch || fileActionPending || collectionBatchPending.has('config')
      || !Array.isArray(value) || value.length < 1 || value.length > 64) return {status:'failed'}
    const validId = (id:unknown): id is string => typeof id === 'string' && /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
    const targets: V2ConfigBatchTarget[] = []
    const devices = new Set<string>()
    for (const candidate of value) {
      if (!candidate || typeof candidate !== 'object' || Object.keys(candidate).sort().join(',') !== 'address,address_id,device_id,role'
        || !validId(candidate.device_id) || !validId(candidate.address_id)
        || devices.has(candidate.device_id+":"+candidate.address_id) || !['PRIMARY','BACKUP'].includes(candidate.role)
        || typeof candidate.address !== 'string' || candidate.address.length > 45 || !/^[0-9a-fA-F:.]+$/.test(candidate.address)) return {status:'failed'}
      devices.add(candidate.device_id+":"+candidate.address_id)
      targets.push({device_id:candidate.device_id,address_id:candidate.address_id,role:candidate.role,address:candidate.address})
    }
    const pending = (async (): Promise<V2OpticalBatchResult> => {
      const choice = await dialog.showMessageBox(window,{
        type:'question', title:'批量只读配置采集', message:`当前局点已选 ${targets.length} 个设备管理地址`,
        detail:`仅使用这些地址各自已保存的本机加密 SSH 凭据；每个地址仅执行读取运行配置、保存配置。如任何地址或凭据缺失，全部暂停在预检，不自动替换。
${targets.slice(0,20).map(t => `${t.address} · ${t.role === 'PRIMARY' ? '主管理' : '备用'}`).join('\n')}${targets.length>20 ? `\n另有 ${targets.length-20} 个已选择地址，详见页面完整范围。` : ''}`,
        buttons:['使用所选地址保存的凭据并采集','取消'], defaultId:1,cancelId:1,
      })
      if (!isCurrent()) return {status:'unconfirmed'}
      if (choice.response !== 0) return {status:'cancelled'}
      const result = await owned.startConfigBatch!(targets)
      if (typeof result !== 'string') {
        configBatchFenced=true
        void monitorConfigBatchFence(result.batchId)
      } else if (result==='unconfirmed') configBatchFenced=true
      return typeof result === 'string' ? {status:result} : result
    })()
    collectionBatchPending.add('config')
    try { return await pending }
    finally { collectionBatchPending.delete('config') }
  })
  ipcMain.handle(configSaveForceChannel, async (event, value: unknown): Promise<V2ConfigSaveForceResult> => {
    requireShell(event)
    const request = validateV2ConfigSaveForceRequest(value)
    if (!configSaveForceAvailable || fileActionBusy()) {
      return { ...request, siteId: owned.siteId, launchId: owned.launchId, status: 'failed' }
    }
    collectionBatchPending.add('config-save-force')
    try {
      return await runConfirmedConfigSaveForce(request, owned, isCurrent, async plan => {
        const { target } = plan
        const choice = await dialog.showMessageBox(window, {
          type: 'warning', title: '确认保存设备配置',
          message: `${target.address} · ${target.role === 'PRIMARY' ? '主管理地址' : '备用地址'}`,
          detail: `设备 ${request.deviceId} · ${plan.kind} · ${plan.software_version}\nProfile ${plan.profile_id}\n固定命令：${plan.command}\n使用该地址本机已保存的 SSH 凭据。此操作会写入设备配置。`,
          buttons: ['取消', '确认执行 save force'], defaultId: 0, cancelId: 0, noLink: true,
        })
        return choice.response === 1
      })
    } finally {
      collectionBatchPending.delete('config-save-force')
    }
  })
  ipcMain.handle(switchBatchChannel, async (event, value: unknown): Promise<V2SwitchBatchResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || fileActionPending || collectionBatchPending.has('switch') || !value || typeof value !== 'object') {
      return { status: 'failed', items: [] }
    }
    const request = value as Record<string, unknown>
    if (Object.keys(request).sort().join(',') !== 'operation,request_id,targets'
      || typeof request.request_id!=='string'||!/^[a-f0-9]{32}$/.test(request.request_id)
      || (request.operation !== 'switch-lldp' && request.operation !== 'switch-port-inventory')
      || !owned.runtimeCollectionOperations?.includes(request.operation)
      || !Array.isArray(request.targets) || request.targets.length < 1 || request.targets.length > 64) {
      return { status: 'failed', items: [] }
    }
    const validId = (id: unknown): id is string => typeof id === 'string'
      && /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
    const targets: V2SwitchBatchTarget[] = []
    const devices = new Set<string>()
    for (const candidate of request.targets) {
      if (!candidate || typeof candidate !== 'object'
        || Object.keys(candidate).sort().join(',') !== 'address,address_id,device_id,role'
        || !validId(candidate.device_id) || !validId(candidate.address_id)
        || devices.has(candidate.device_id) || !['PRIMARY', 'BACKUP'].includes(candidate.role as string)
        || typeof candidate.address !== 'string' || candidate.address.length > 45
        || !/^[0-9a-fA-F:.]+$/.test(candidate.address)) {
        return { status: 'failed', items: [] }
      }
      devices.add(candidate.device_id as string)
      targets.push({
        device_id: candidate.device_id as string,
        address_id: candidate.address_id as string,
        role: candidate.role as V2SwitchBatchTarget['role'],
        address: candidate.address as string,
      })
    }
    const operation = request.operation as V2SwitchBatchRequest['operation']
    const dispatch={id:request.request_id as string,controller:new AbortController()}
    activeSwitchBatch=dispatch
    const pending = (async (): Promise<V2SwitchBatchResult> => {
      const choice = await dialog.showMessageBox(window, {
        type: 'question', title: operation === 'switch-lldp' ? '交换机 LLDP 批量采集' : '交换机端口批量采集',
        message: `当前局点已选 ${targets.length} 台交换机`,
        detail: `Renderer 将一次提交这些目标；每个目标仍由现有正式 owner、Scheduler、Raw/Facts/Tasks/History 链路负责。
仅使用各地址已保存的本机加密 SSH 凭据，不自动替换主备地址。
${targets.slice(0, 20).map(target => `${target.address} · ${target.role === 'PRIMARY' ? '主用' : '备用'}`).join('\n')}${targets.length > 20 ? `\n另有 ${targets.length - 20} 台交换机。` : ''}`,
        buttons: ['使用所选地址并采集', '取消'], defaultId: 1, cancelId: 1,
      })
      if (!isCurrent()) return { status: 'unconfirmed', items: [] }
      if (choice.response !== 0) return { status: 'cancelled', items: [] }
      return runSwitchBatchInWaves(targets,(target,admitted)=>runSwitchBatchTarget(operation,target,admitted,dispatch.controller.signal),
        true,dispatch.controller.signal)
    })()
    collectionBatchPending.add('switch')
    try { return await pending }
    finally { collectionBatchPending.delete('switch'); if(activeSwitchBatch===dispatch)activeSwitchBatch=undefined }
  })
  ipcMain.handle(switchBatchCancelChannel,(event,requestId:unknown)=>{
    requireShell(event)
    if(surface!=='product'||!isCurrent()||typeof requestId!=='string'||!activeSwitchBatch||activeSwitchBatch.id!==requestId)
      return {status:'idle' as const}
    activeSwitchBatch.controller.abort()
    return {status:'requested' as const}
  })
  ipcMain.handle(meshBatchChannel, async (event, value: unknown): Promise<V2MeshBatchResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || fileActionPending || collectionBatchPending.has('mesh') || !value || typeof value !== 'object') {
      return { status: 'failed', items: [] }
    }
    const request = value as Record<string, unknown>
    if (Object.keys(request).sort().join(',') !== 'operation,targets'
      || (request.operation !== 'mr-mesh-link' && request.operation !== 'ac-mesh-link')
      || !owned.runtimeCollectionOperations?.includes(request.operation as V2NativeCollectionOperation)
      || !Array.isArray(request.targets) || request.targets.length < 1 || request.targets.length > 64) {
      return { status: 'failed', items: [] }
    }
    const validId = (id: unknown): id is string => typeof id === 'string'
      && /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
    const targets: V2MeshBatchTarget[] = []
    const devices = new Set<string>()
    for (const candidate of request.targets) {
      if (!candidate || typeof candidate !== 'object'
        || Object.keys(candidate).sort().join(',') !== 'address,address_id,device_id,role'
        || !validId(candidate.device_id) || !validId(candidate.address_id)
        || devices.has(candidate.device_id) || !['PRIMARY', 'BACKUP'].includes(candidate.role as string)
        || typeof candidate.address !== 'string' || candidate.address.length > 45
        || !/^[0-9a-fA-F:.]+$/.test(candidate.address)) {
        return { status: 'failed', items: [] }
      }
      devices.add(candidate.device_id as string)
      targets.push({
        device_id: candidate.device_id as string,
        address_id: candidate.address_id as string,
        role: candidate.role as V2MeshBatchTarget['role'],
        address: candidate.address as string,
      })
    }
    const operation = request.operation as V2MeshBatchRequest['operation']
    const pending = runMeshBatchAfterConfirmation(
      targets,
      async () => (await dialog.showMessageBox(window, {
        type: 'question', title: operation === 'mr-mesh-link' ? 'MR Mesh-Link 批量采集' : 'AC Mesh-Link 批量采集',
        message: `当前局点已选 ${targets.length} 个 ${operation === 'mr-mesh-link' ? 'MR' : 'AC'} 目标`,
        detail: `Renderer 将一次提交这些目标；每个目标仍由现有正式 native owner、Scheduler、Raw/Facts/Tasks/History 链路独立负责。
仅使用所选管理地址的本机加密 SSH 凭据，不自动替换地址；批次由正式有界 Scheduler 负责跨设备并发。
${targets.slice(0, 20).map(target => `${target.address} · ${target.role === 'PRIMARY' ? '主用' : '备用'}`).join('\n')}${targets.length > 20 ? `\n另有 ${targets.length - 20} 个目标。` : ''}`,
        buttons: ['使用所选地址并采集', '取消'], defaultId: 1, cancelId: 1,
      })).response === 0,
      isCurrent,
      cancel => { cancelMeshBatch = cancel },
      (target, admitted) => runOrdinaryNativeCollection({
          operation, deviceId: target.device_id, addressId: target.address_id,
        }, target, admitted),
    )
    collectionBatchPending.add('mesh')
    try { return await pending }
    finally { collectionBatchPending.delete('mesh') }
  })
  ipcMain.handle(meshBatchCancelChannel, event => {
    requireShell(event)
    if (!cancelMeshBatch) return { status: 'idle' as const }
    cancelMeshBatch()
    return { status: 'requested' as const }
  })
  ipcMain.handle(localSshChannel, async (event, value: unknown) => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || !owned.localSshStatus || !owned.saveLocalSsh || !owned.resetLocalSsh
      || fileActionBusy() || !value || typeof value !== 'object') return { status: 'failed' }
    const request = value as Record<string,unknown>
    if (Object.keys(request).sort().join(',') !== 'addressId,deviceId'
      || typeof request.deviceId !== 'string' || typeof request.addressId !== 'string'
      || !/^[1-9][0-9]{0,18}$/.test(request.deviceId) || !/^[1-9][0-9]{0,18}$/.test(request.addressId)
      || BigInt(request.deviceId) > 9223372036854775807n || BigInt(request.addressId) > 9223372036854775807n) return { status: 'failed' }
    const pending = (async () => {
      const scope = await owned.localSshStatus!(request.deviceId as string,request.addressId as string)
      if (typeof scope === 'string' || !isCurrent()) return { status: typeof scope === 'string' ? scope : 'unconfirmed' }
      const canReset = scope.configured || scope.unreadable
      const choice = await dialog.showMessageBox(window, {
        type:'question', title:'设备 SSH 连接配置',
        message:`${scope.address}（${scope.role === 'PRIMARY' ? '主管理地址' : '备用管理地址'}）`,
        detail: scope.unreadable ? '本机凭据无法验证。可以明确重新配置或清除，均不会启动采集。' : scope.configured ? '已配置本机加密凭据。可重新设置或清除，均不会启动采集。' : '尚未配置本机凭据；配置不会启动采集。',
        buttons: canReset ? ['重新配置','清除配置','取消'] : ['配置凭据','取消'],
        cancelId: canReset ? 2 : 1, defaultId: canReset ? 2 : 1,
      })
      if (!isCurrent()) return { status:'unconfirmed' }
      if (choice.response === 0) return { status: await promptFitApCredential(window, scope, isCurrent, fields => owned.saveLocalSsh!(scope,fields)) }
      if (canReset && choice.response === 1) return { status: await owned.resetLocalSsh!(scope) }
      return { status:'cancelled' }
    })()
    fileActionPending = pending
    try { return await pending }
    finally { if (fileActionPending === pending) fileActionPending = undefined }
  })
  ipcMain.handle(nativeCollectionChannel, async (event, value: unknown): Promise<V2NativeCollectionResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly) throw new Error('V2 原生采集只允许正式产品入口')
    const request = validateNativeCollectionRequest(value)
    const ordinary = owned.runtimeCollectionOperations?.includes(request.operation) && owned.prepareRuntimeCollection
    if (fileActionPending || (!ordinary && fileActionBusy())) throw new Error('已有 V2 凭据或文件操作正在执行')
    if (ordinary) {
      const admission = nativeCollectionScope.reserve(request.deviceId,{operation:request.operation,addressId:request.addressId,radio:request.radio})
      let pending: Promise<V2NativeCollectionResult>
      pending = requestNativeCollection(request, recover => {
        admission.captureStarted(recover)
        // The private child prompt/credential protocol is still single-flight.
        // Its HTTP collection now has its own exact per-device ownership.
        if (fileActionPending === pending) fileActionPending = undefined
      }, undefined, recover=>admission.bindPreparedRecovery(recover))
      admission.attach(pending)
      fileActionPending = pending
      try {
        return await finishPersistentNativeCollection(admission, pending, request.operation === 'fit-ap')
      } finally {
        if (fileActionPending === pending) fileActionPending = undefined
      }
    }
    const pending = requestNativeCollection(request)
    fileActionPending = pending
    try {
      return await pending
    } finally {
      if (fileActionPending === pending) fileActionPending = undefined
    }
  })
  ipcMain.handle(nativeTerminalChannel, async (event, value: unknown): Promise<V2NativeTerminalResult> => {
    requireShell(event)
    if (surface !== 'product' || owned.copyReadonly || !owned.runtimeTerminalEnabled || !owned.prepareRuntimeTerminal || fileActionBusy())
      throw new Error('当前产品终端连接不可用')
    const request = value as V2NativeTerminalRequest
    const id = (v: unknown): v is string => typeof v === 'string' && /^[1-9][0-9]{0,18}$/.test(v) && BigInt(v)<=9223372036854775807n
    if (!request || typeof request !== 'object' || Object.keys(request).length!==3 || !id(request.deviceId) || !id(request.addressId)
      || !['SSH','TELNET'].includes(request.protocol)) throw new Error('终端连接选择范围无效')
    const pending = (async (): Promise<V2NativeTerminalResult> => {
      const prepared = await owned.prepareRuntimeTerminal!(request.deviceId,request.addressId,request.protocol)
      if (typeof prepared === 'string') return {status:prepared}
      if (!isCurrent()) { await prepared.cancel(); return {status:'cancelled'} }
      const terminalResult = (result: NativeTerminalOpenResult): V2NativeTerminalResult => {
        if (!isCurrent()) return {status:'unconfirmed'}
        if (typeof result === 'string') return {status:result}
        if ('drain' in result) {
          const { drain } = result
          if (drain.site_id !== owned.siteId || drain.launch_id !== owned.launchId
              || drain.device_id !== request.deviceId || drain.address_id !== request.addressId
              || drain.role !== prepared.scope.role || drain.address !== prepared.scope.address
              || !id(drain.session_handle)) return {status:'unconfirmed'}
          return result
        }
        return {status:'opened',session:result}
      }
      if (request.protocol==='SSH' && owned.localSshStatus) {
        const saved=await owned.localSshStatus(request.deviceId,request.addressId)
        if (!isCurrent()) { await prepared.cancel(); return {status:'cancelled'} }
        if (typeof saved!=='string' && saved.configured && !saved.unreadable
            && saved.site_id===prepared.scope.site_id && saved.device_id===prepared.scope.device_id
            && saved.address_id===prepared.scope.address_id && saved.role===prepared.scope.role && saved.address===prepared.scope.address) {
          const choice=await dialog.showMessageBox(window,{
            type:'question',message:`连接 ${prepared.scope.address}（${prepared.scope.role==='PRIMARY'?'主用':'备用'}）`,
            detail:'已保存本机 SSH 凭据，可直接使用或临时输入一次。凭据不会传回界面。',
            buttons:['取消','使用已保存凭据','临时输入'],cancelId:0,defaultId:1,noLink:true,
          })
          if (!isCurrent() || choice.response===0) { await prepared.cancel(); return {status:'cancelled'} }
          if (choice.response===1) {
            return terminalResult(await prepared.useSaved(saved.scope_key))
          }
        }
      }
      let connection: V2NativeTerminalResult | undefined
      const outcome = await promptFitApCredential(window,prepared.scope,isCurrent,async credential=>{
        connection = terminalResult(await prepared.provide(credential))
        if (connection.status === 'opened') return 'accepted'
        return connection.status === 'unconfirmed' ? 'unconfirmed' : 'failed'
      })
      if (connection && isCurrent()) return connection
      await prepared.cancel().catch(()=>undefined)
      return {status:outcome==='cancelled'?'cancelled':outcome==='unconfirmed'?'unconfirmed':'failed'}
    })()
    fileActionPending=pending
    try { return await pending }
    finally { if (fileActionPending===pending) fileActionPending=undefined }
  })
  ipcMain.handle(peerDescriptorSaveChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||fileActionBusy())return {status:'failed'}
    const pending=savePeerDescriptor({owned,request:value,isCurrent,
      choose:name=>dialog.showSaveDialog(window,{title:'保存来源登记或设备配对文件',defaultPath:name,filters:[{name:'JSON',extensions:['json']}],properties:['dontAddToRecent']})})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeTerminalSnapshotChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||fileActionBusy())
      throw new Error('当前产品终端快照保存不可用')
    const pending=saveNativeTerminalSnapshot({owned,request:value as V2NativeTerminalSnapshotRequest,isCurrent,
      confirm:async({address,role,protocol,truncated})=>(await dialog.showMessageBox(window,{
        type:'warning',title:'保存当前终端缓冲文本',message:`${protocol} ${address}（${role==='PRIMARY'?'主管理地址':'备用管理地址'}）`,
        detail:`仅保存当前显示缓冲区文本，不是完整录制或历史日志。${truncated?' 本次超过容量，已截断。':''}\n终端显示可能包含设备回显的敏感信息，请核对后选择本机文本文件。不会自动持续记录。`,
        buttons:['取消','确认保存'],defaultId:0,cancelId:0})).response===1,
      choose:name=>dialog.showSaveDialog(window,{title:'保存当前终端缓冲文本',defaultPath:name,filters:[{name:'文本',extensions:['txt']}],properties:['dontAddToRecent']})})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeSftpDownloadChannel,async(event,value:unknown)=>{
    requireShell(event)
    if (surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||fileActionPending) throw new Error('当前产品 SFTP 下载不可用')
    const request=value as {handle:string;remotePath:string}
    if (!request||typeof request!=='object'||Object.keys(request).length!==2||typeof request.handle!=='string'||typeof request.remotePath!=='string')
      throw new Error('SFTP 下载选择无效')
    let receipt:string|undefined
    const pending=saveNativeSftpDownload({owned,handle:request.handle,remotePath:request.remotePath,isCurrent,
      onPublished:proof=>{receipt=savedSftpReceipts.remember(request.handle,proof)},
      choose:suggested=>dialog.showSaveDialog(window,{title:'保存远程文件',defaultPath:suggested})})
    fileActionPending=pending
    try{const status=await pending;return {status,...(status==='saved'&&receipt?{receipt}:{})}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeSftpRevealChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||fileActionBusy())return {revealed:false}
    const request=value as {handle:string;receipt:string}
    if(!request||typeof request!=='object'||Object.keys(request).sort().join(',')!=='handle,receipt'||typeof request.handle!=='string'||typeof request.receipt!=='string')return {revealed:false}
    const pending=savedSftpReceipts.reveal(request.handle,request.receipt,isCurrent,path=>shell.showItemInFolder(path))
    fileActionPending=pending
    try{return {revealed:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeSftpDirectoryChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||!owned.prepareRuntimeSftpDirectory||fileActionBusy())
      throw new Error('当前产品 SFTP 目录新建不可用')
    const request=value as {handle:string;remoteDirectory:string;name:string}
    if(!request||typeof request!=='object'||Object.keys(request).sort().join(',')!=='handle,name,remoteDirectory'
      ||typeof request.handle!=='string'||typeof request.remoteDirectory!=='string'||typeof request.name!=='string')throw new Error('SFTP 目录选择无效')
    const pending=createNativeSftpDirectory({owned,handle:request.handle,remoteDirectory:request.remoteDirectory,name:request.name,isCurrent,
      confirm:async({remotePath,address,role})=>(await dialog.showMessageBox(window,{type:'question',title:'新建远程目录',
        message:`SSH ${address}（${role==='PRIMARY'?'主管理地址':'备用管理地址'}）`,detail:`将在所选远程路径新建一个目录：\n${remotePath}\n不会创建父目录、覆盖、删除或改名。`,
        buttons:['取消','确认新建'],defaultId:0,cancelId:0})).response===1})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeSftpRenameChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||!owned.prepareRuntimeSftpRename||fileActionBusy())
      throw new Error('当前产品 SFTP 文件改名不可用')
    const request=value as {handle:string;remoteSource:string;name:string}
    if(!request||typeof request!=='object'||Object.keys(request).sort().join(',')!=='handle,name,remoteSource'
      ||typeof request.handle!=='string'||typeof request.remoteSource!=='string'||typeof request.name!=='string')throw new Error('SFTP 文件选择无效')
    const pending=renameNativeSftpFile({owned,handle:request.handle,remoteSource:request.remoteSource,name:request.name,isCurrent,
      confirm:async({remoteSource,remotePath,address,role})=>(await dialog.showMessageBox(window,{type:'question',title:'改名远程文件',
        message:`SSH ${address}（${role==='PRIMARY'?'主管理地址':'备用管理地址'}）`,detail:`将改名所选远程文件：\n${remoteSource}\n→ ${remotePath}\n不会覆盖或移动至其他目录。`,
        buttons:['取消','确认改名'],defaultId:0,cancelId:0})).response===1})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeSftpDeleteChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||!owned.prepareRuntimeSftpDelete||fileActionBusy())
      throw new Error('当前产品 SFTP 文件删除不可用')
    const request=value as {handle:string;remoteSource:string}
    if(!request||typeof request!=='object'||Object.keys(request).sort().join(',')!=='handle,remoteSource'
      ||typeof request.handle!=='string'||typeof request.remoteSource!=='string')throw new Error('SFTP 文件选择无效')
    const pending=deleteNativeSftpFile({owned,handle:request.handle,remoteSource:request.remoteSource,isCurrent,
      confirm:async({remoteSource,address,role})=>(await dialog.showMessageBox(window,{type:'warning',title:'删除远程文件',
        message:`SSH ${address}（${role==='PRIMARY'?'主管理地址':'备用管理地址'}）`,detail:`将永久删除所选远程文件：\n${remoteSource}\n无法撤销；仅删除这个文件，不删除目录或递归处理。`,
        buttons:['取消','确认永久删除'],defaultId:0,cancelId:0})).response===1})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeSftpUploadChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeTerminalEnabled||!owned.prepareRuntimeSftpUpload||fileActionBusy())
      throw new Error('当前产品 SFTP 上传不可用')
    const request=value as {handle:string;remoteDirectory:string}
    if(!request||typeof request!=='object'||Object.keys(request).sort().join(',')!=='handle,remoteDirectory'
        ||typeof request.handle!=='string'||typeof request.remoteDirectory!=='string')throw new Error('SFTP 上传选择无效')
    const pending=uploadNativeSftpFile({owned,handle:request.handle,remoteDirectory:request.remoteDirectory,isCurrent,
      choose:()=>dialog.showOpenDialog(window,{title:'选择要上传的单个本机文件',properties:['openFile','dontAddToRecent']}),
      confirm:async({localPath,remotePath,address,role,bytes})=>(await dialog.showMessageBox(window,{
        type:'question',title:'确认 SFTP 上传',message:`向 ${address}（${role==='PRIMARY'?'主管理地址':'备用管理地址'}）创建新文件？`,
        detail:`本机文件：${localPath}\n远程目标：${remotePath}\n大小：${bytes} 字节。不会覆盖已有文件。上传中断后可能留下不完整的新文件，不会自动删除或改名。`,
        buttons:['取消','确认上传'],defaultId:0,cancelId:0,
      })).response===1})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(nativeConfigExportChannel,async(event,value:unknown)=>{
    requireShell(event)
    if(surface!=='product'||owned.copyReadonly||!owned.runtimeCollectionOperations?.includes('config-snapshot')||fileActionBusy())
      throw new Error('当前产品配置导出不可用')
    const request=validateNativeConfigExport(value)
    const pending=saveNativeConfigExport({owned,request,isCurrent,
      choose:(suggested,format)=>dialog.showSaveDialog(window,{title:'保存本机配置证据',defaultPath:suggested,
        filters:format==='txt'?[{name:'TXT 文本',extensions:['txt']}]:format==='zip'
          ?[{name:'ZIP 配置快照',extensions:['zip']}]:[{name:'JSON 配置证据',extensions:['json']}]})})
    fileActionPending=pending
    try{return {status:await pending}}
    finally{if(fileActionPending===pending)fileActionPending=undefined}
  })
  ipcMain.handle(DESKTOP_IPC.getAppInfo, async (event): Promise<AppInfo> => {
    requireShell(event)
    const appInfo = { version: app.getVersion(), platform: process.platform, isPackaged: app.isPackaged }
    const backendBuild = windowCloseRequested ? { status: 'UNKNOWN' as const } : await owned.getBackendBuild()
    if (windowCloseRequested || !isCurrent() || !shellScope.allowed(event)) {
      return { ...appInfo, backendBuild: { status: 'UNKNOWN' } }
    }
    return { ...appInfo, backendBuild }
  })
  ipcMain.handle(DESKTOP_IPC.getBackendStatus, async event => {
    requireShell(event)
    const result = await owned.getBackendStatus()
    requireShell(event)
    return result
  })
  ipcMain.handle(DESKTOP_IPC.getWorkspaceWindowState, event => {
    requireShell(event)
    return { windowId: 'main', snapshot: workspaceSnapshot }
  })
  ipcMain.handle(DESKTOP_IPC.saveWorkspaceWindowState, (event, value: unknown) => {
    requireShell(event)
    const snapshot = validateWorkspaceWindowSnapshot(value)
    if (snapshot.windowId !== 'main') throw new Error('Foreign workspace window')
    workspaceSnapshot = snapshot
  })
  ipcMain.handle(DESKTOP_IPC.rendererReady, (event, value: unknown) => {
    if (!shellScope.allowed(event) || !isCurrent()) return
    try {
      const report = validateRendererReadyReport(value)
      if ('resolvedTheme' in report) {
        window.setBackgroundColor(resolveDesktopBackgroundColor(report.resolvedTheme))
      } else if ((!report.surface || report.surface === 'main')
        && (report.siteId === undefined || report.siteId === owned.siteId)
        && (report.phase !== 'interactive' || report.siteId === owned.siteId)) {
        // The renderer's report is diagnostic only, not independent backend health or admission proof.
        console.info('NETCONSOLE_V2_RENDERER_PHASE', report.phase)
      }
    } catch { /* Reject malformed reports without logging caller payload. */ }
  })
  const recoverInterruptedWriter = () => {
    if (!isCurrent() || windowCloseRequested || fileActionPending || owned.interruptedWriterExited?.() !== true) return
    nextSite = 'recover-interrupted-site'
    window.destroy()
  }
  const removeStatus = owned.onBackendStatusChanged(status => {
    recoverInterruptedWriter()
    if (!window.isDestroyed()) window.webContents.send(DESKTOP_IPC.backendStatusChanged, status)
  })
  try {
    recoverInterruptedWriter()
    if (nextSite === 'recover-interrupted-site') return nextSite
    await partition.cookies.set({
      url: owned.baseUrl, name: 'netconsole_desktop_session', value: owned.token,
      path: '/', httpOnly: true, sameSite: 'strict',
    })
    await window.loadURL(target)
    if (!window.isDestroyed()) window.show()
    await closing
    return nextSite
  } catch (error) {
    if (nextSite === 'recover-interrupted-site') return nextSite
    throw error
  } finally {
    ipcMain.removeHandler(channel)
    ipcMain.removeHandler(nativeCollectionChannel)
    ipcMain.removeHandler(opticalBatchChannel)
    ipcMain.removeHandler(acResourceBatchChannel)
    activeSwitchBatch?.controller.abort()
    ipcMain.removeHandler('netconsole:v2-catalog:device-diagnostic-batch')
    ipcMain.removeHandler(switchBatchChannel)
    ipcMain.removeHandler(switchBatchCancelChannel)
    ipcMain.removeHandler(meshBatchChannel)
    ipcMain.removeHandler(meshBatchCancelChannel)
    ipcMain.removeHandler(meshCycleChannel)
    ipcMain.removeHandler(configBatchChannel)
    ipcMain.removeHandler(configSaveForceChannel)
    ipcMain.removeHandler(recoverNativeCollectionChannel)
    ipcMain.removeHandler(localSshChannel)
    ipcMain.removeHandler(nativeTerminalChannel)
    ipcMain.removeHandler(peerDescriptorSaveChannel)
    ipcMain.removeHandler(nativeTerminalSnapshotChannel)
    ipcMain.removeHandler(nativeSftpDownloadChannel)
    ipcMain.removeHandler(nativeSftpRevealChannel)
    ipcMain.removeHandler(nativeSftpUploadChannel)
    ipcMain.removeHandler(nativeSftpDirectoryChannel)
    ipcMain.removeHandler(nativeSftpRenameChannel)
    ipcMain.removeHandler(nativeSftpDeleteChannel)
    ipcMain.removeHandler(nativeConfigExportChannel)
    ipcMain.removeHandler(DESKTOP_IPC.downloadBackendResource)
    ipcMain.removeHandler(DESKTOP_IPC.chooseSavePath)
    ipcMain.removeHandler(DESKTOP_IPC.writeClipboardText)
    for (const shellChannel of shellChannels) ipcMain.removeHandler(shellChannel)
    removeStatus()
    workspaceSnapshot = null
    if (!window.isDestroyed()) window.destroy()
    setWindow(undefined)
    await Promise.allSettled([nativeArtifactDownloads.shutdown(), fileActionPending, nativeCollectionScope.drainHttp(), meshPreviewWrite])
    artifactPaths.clear()
    await partition.clearStorageData()
    await partition.closeAllConnections()
  }
}
