import { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, nativeImage, Notification as ElectronNotification, screen, shell, Tray } from 'electron'
import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { requireLegacyPackagedStartup } from './rc-packaged-identity.mjs'

import { DESKTOP_IPC, DESKTOP_SESSION_COOKIE, DESKTOP_SESSION_HEADER, type CloseToTrayState, type DesktopResolvedTheme, type NativeActionResult, type RendererHostReport, type RendererRecoveryState, type RendererWorkloadReport, type SiteStorageRestartRequest, type TaskWindowContext, type WorkspaceWindowOpenRequest, type WorkspaceWindowSnapshot, type WorkspaceWindowStateResult } from '../shared/bridge'
import { BackendActiveSiteStartupError, PythonBackendManager, type BackendRestartShutdown, type BackendRuntimeInfo } from './backend-manager'
import { DailyRestartSchedule, DEFAULT_DAILY_RESTART, readDailyRestartResult } from './daily-restart'
import { validateDailyRestartSettings } from '../shared/validation'
import type { DailyRestartSettings } from '../shared/bridge'
import { prepareWarmBackendHandoff } from './backend-handoff'
import { waitForExpectedSiteContext } from './site-context-readiness'
import { DesktopBootstrapStore } from './bootstrap'
import { DESKTOP_SAFE_BACKGROUND_COLOR, isDevelopmentMenuEnabled, loadDesktopConfig, resolveDesktopBackgroundColor, type DesktopConfig } from './config'
import { registerDesktopIpc, type DesktopIpcRegistration } from './ipc'
import { createFileLogger, type DesktopLogger, type ManagedDesktopLogger } from './logger'
import { formatTraySyncDiagnostic } from './tray-sync-diagnostic'
import { buildChildProcessGoneDiagnostic, logDevelopmentGpuFeatureStatus } from './gpu-diagnostics'
import { ensureDesktopRuntimePaths, resolveDesktopStorageContext } from './development-data-root'
import { formatDesktopDataRootConfigurationError, resolveDesktopDataRootConfiguration } from './data-root-configuration'
import {
  defaultPortableDataRoot,
  detectPortableMode,
  PortableDataRootStore,
  PortableDataRootUnavailableError,
} from './portable-data-root'
import { GrantedPathRegistry } from './path-access'
import { UiPreferenceStore } from './ui-preferences'
import { DetachedTerminalWindowManager } from './terminal-window-manager'
import { TerminalSync } from './terminal-sync'
import { ExternalToolStore } from './external-tool-store'
import { ExternalToolService } from './external-tool-service'
import { launchExternalToolElevated } from './elevated-tool-launcher'
import { readExternalToolSystemSettings } from './external-tool-settings'
import { StartupTimeline } from './startup-timeline'
import { RuntimeResourceMonitor } from './runtime-resource-monitor'
import { StartupProgressPage } from './startup-progress-page'
import { ShutdownProgressPage } from './shutdown-progress-page'
import { getManagedWindowTitle, setManagedWindowTitle } from './window-title'
import { readIntegerRuntimeTestStartupArguments, startIntegerRuntimeTestWindow, type IntegerRuntimeTestSession } from './integer-runtime-test-window'
import {
  installRendererDiagnostics,
  safeDiagnosticUrl,
  type RendererFailureActions,
  type RendererProcessFailure,
} from './renderer-diagnostics'
import { NETCONSOLE_WINDOW_TITLE, resolveDesktopIconPath, resolveTrayIconPath } from './branding'
import {
  MANAGED_RENDERER_OPEN_LOGS_ACTION,
  MANAGED_RENDERER_OPEN_MAIN_TASKS_ACTION,
  MANAGED_RENDERER_RETRY_ACTION,
  MANAGED_RENDERER_SAFE_RECOVERY_ACTION,
  ManagedRendererRetryNavigation,
  ManagedWindowErrorCoordinator,
  RendererThemeDisplayGate,
} from './renderer-theme-display-gate'
import { TaskNotificationController } from './task-notification'
import { TrayController, type TrayMenuItem, type TraySiteSummary } from './tray-controller'
import { WorkspaceLayoutStore, type WorkspaceWindowBounds } from './workspace-layout-store'
import { WorkspaceWindowController } from './workspace-window-controller'
import {
  installMainWindowStartup,
  MAIN_WINDOW_DEFAULT_HEIGHT,
  MAIN_WINDOW_DEFAULT_WIDTH,
} from './main-window-startup'
import {
  desktopSessionCookiePath,
  installWindowSecurity,
  isAllowedNavigation,
  isTrustedRendererSender,
  secureWebPreferences,
} from './security'

// Resolve package identity before selecting any storage, legacy portable
// fallback, or single-instance lock. Missing/malformed packaged metadata and
// any RC identity fail closed until the paired RC Backend is ready.
if (app.isPackaged) {
  requireLegacyPackagedStartup(
    () => JSON.parse(readFileSync(join(app.getAppPath(), 'package.json'), 'utf8')),
    () => {
      console.error('NETCONSOLE_PACKAGED_STARTUP_IDENTITY_BLOCKED')
      app.exit(78)
    },
  )
}

let desktopDataRootResolution!: ReturnType<typeof resolveDesktopDataRootConfiguration>
let desktopStorageContext!: ReturnType<typeof resolveDesktopStorageContext>
let desktopStartupConfigurationError: unknown
let integerRuntimeStartup: ReturnType<typeof readIntegerRuntimeTestStartupArguments> | undefined
let integerRuntimeDesktopConfig: Pick<DesktopConfig, 'backendExecutable' | 'projectRoot' | 'devServerUrl'> | undefined
let integerRuntimeStartupError: unknown
try {
  integerRuntimeStartup = readIntegerRuntimeTestStartupArguments(undefined, undefined, app.isPackaged)
} catch (cause) {
  integerRuntimeStartupError = cause
}
const integerRuntimeRequested = Boolean(integerRuntimeStartup || integerRuntimeStartupError)
const portableAppRoot = !integerRuntimeRequested && app.isPackaged ? resolve(dirname(process.execPath)) : undefined
const portableMode = portableAppRoot
  ? detectPortableMode({ portableAppRoot, environment: process.env })
  : false
const portableDataRootFallbackPath = portableAppRoot && portableMode
  ? join(app.getPath('userData'), 'portable-data-root.json')
  : undefined
const portableDataRootStore = portableAppRoot && portableMode
  ? new PortableDataRootStore(portableAppRoot, undefined, portableDataRootFallbackPath)
  : undefined

if (integerRuntimeStartupError) {
  desktopStartupConfigurationError = integerRuntimeStartupError
} else {
  try {
    if (integerRuntimeStartup) {
      // Verify the pinned backend path before TEST storage creation or any
      // Electron legacy/bootstrap access.
      const config = loadDesktopConfig({
        isPackaged: app.isPackaged,
        appPath: app.getAppPath(),
        resourcesPath: process.resourcesPath,
        resolvedDataRoot: integerRuntimeStartup.dataRoot,
        storageMode: 'isolated_test',
        portableMode: false,
      })
      integerRuntimeDesktopConfig = {
        backendExecutable: config.backendExecutable,
        projectRoot: config.projectRoot,
        devServerUrl: config.devServerUrl,
      }
    }
    if (integerRuntimeStartup) initializeDesktopStorage(integerRuntimeStartup.dataRoot, 'environment')
    else initializeDesktopStorage()
  } catch (cause) {
    // DataRoot failures happen before app.whenReady(). Keep the process alive
    // long enough to show a useful recovery dialog instead of an opaque JS
    // exception, without selecting any fallback path.
    desktopStartupConfigurationError = cause
  }
}

function initializeDesktopStorage(
  rootOverride?: string,
  rootSource: 'environment' | 'portable_configuration' = 'portable_configuration',
): void {
  const resolution = rootOverride
    ? {
      dataRoot: resolve(rootOverride),
      source: rootSource,
    }
    : resolveDesktopDataRootConfiguration({
      portableAppRoot,
      portableMode,
      portableDataRootFallbackPath,
    })
  try {
    desktopDataRootResolution = resolution
    desktopStorageContext = resolveDesktopStorageContext({
      ...process.env,
      NETCONSOLE_DATA_ROOT: resolution.dataRoot,
    }, undefined, process.platform, {
      portableMode,
      portableAppRoot,
    })
    ensureDesktopRuntimePaths(desktopStorageContext)
    app.setPath('userData', desktopStorageContext.userDataRoot)
    app.setPath('sessionData', desktopStorageContext.sessionDataRoot)
    app.setPath('cache', desktopStorageContext.cacheRoot)
    app.setPath('logs', desktopStorageContext.logsRoot)
    app.setPath('crashDumps', desktopStorageContext.crashDumpsRoot)
    app.setPath('temp', desktopStorageContext.tempRoot)
    assertElectronStoragePaths()
    app.enableSandbox()
  } catch (cause) {
    if (
      !rootOverride
      && resolution.source === 'portable_default'
      && portableMode
    ) {
      throw new PortableDataRootUnavailableError(resolution.dataRoot, cause)
    }
    throw cause
  }
}

let mainWindow: BrowserWindow | undefined
let workspaceWindowController: WorkspaceWindowController | undefined
let workspaceLayoutStore: WorkspaceLayoutStore | undefined
let trayController: TrayController | undefined
let taskNotificationController: TaskNotificationController | undefined
let trayAvailable = false
let closeToTrayEnabled = true
let explicitQuitRequested = false
let desktopSiteSwitching = false
let backend: PythonBackendManager | undefined
let integerRuntimeSession: IntegerRuntimeTestSession | undefined
let createManagedBackend: ((dataRoot: string, activeSiteId: string, warmReplacement?: boolean) => PythonBackendManager) | undefined
let backendStatusUnsubscribe: (() => void) | undefined
const retiringBackends = new Set<PythonBackendManager>()
let allowQuit = false
let shuttingDown = false
let applicationRestartRequested = false
let plannedApplicationRestart: (BackendRestartShutdown & { startedAt: number }) | undefined
let restartSchedule: DailyRestartSchedule
let lastRestartResult: ReturnType<typeof readDailyRestartResult> = null
let restartTimer: ReturnType<typeof setInterval> | undefined
let lastRestartDeferral = ''
let backendHandoffInFlight = false
let restartSettingsSaving = false
const unsavedSystemSettings = new WeakSet<Electron.WebContents>()
const restartLaunchArgument = '--netconsole-restart-at='
// scripts/dev.mjs owns the Vite process and handles this supervised exit.
const developmentRestartExitCode = 75
const recoveredRestartStartedAt = Number(process.argv.find(arg => arg.startsWith(restartLaunchArgument))?.slice(restartLaunchArgument.length))
let restartRecoveryReported = false
let requestedExitCode = 0
let shutdownStartedAt: bigint | undefined
let shutdownPromise: Promise<void> | undefined
let smokeWatchdogTimer: NodeJS.Timeout | undefined
let smokeStableTimer: NodeJS.Timeout | undefined
let smokeRendererHealthy = false
let smokeRendererLoading = true
let smokeMainWindowStartupValidated = false
let taskCenterSmokeStarted = false
let workspaceTraySmokeStarted = false
const rendererOrigins = new Set<string>()
const connectionOrigins = new Set<string>()
const pathRegistry = new GrantedPathRegistry()
let rendererUrl = ''
let rendererDevelopment = false
let logger: DesktopLogger = () => undefined
let managedLogger: ManagedDesktopLogger | undefined
let desktopIpc: DesktopIpcRegistration | undefined
const startupStartedAt = process.hrtime.bigint()
let startupTimeline: StartupTimeline | undefined
let runtimeResourceMonitor: RuntimeResourceMonitor | undefined
let startupProgressPage: StartupProgressPage | undefined
let shutdownProgressPage: ShutdownProgressPage | undefined
let bootstrapStore: DesktopBootstrapStore | undefined
let uiPreferenceStore: UiPreferenceStore | undefined
let terminalWindowManager: DetachedTerminalWindowManager<BrowserWindow> | undefined
let desktopDataRoot = ''
let desktopRuntimeMode: 'DEV' | 'PRODUCTION' = 'PRODUCTION'
let desktopTheme: DesktopResolvedTheme = 'dark'
const overlayWindows = new WeakSet<BrowserWindow>()
const windowDisplayGates = new WeakMap<BrowserWindow, RendererThemeDisplayGate>()
const windowErrorCoordinators = new WeakMap<BrowserWindow, ManagedWindowErrorCoordinator>()
const windowRetryNavigations = new WeakMap<BrowserWindow, ManagedRendererRetryNavigation>()
const windowRendererTargets = new WeakMap<BrowserWindow, string>()
const latestRendererWorkloads = new Map<number, RendererWorkloadReport>()
const rendererProcessFailures = new Map<number, RendererProcessFailure>()
const rendererRecoveries = new Map<number, RendererRecoveryState>()
let recentGpuProcessFailureAt = 0
const RENDERER_THEME_READY_TIMEOUT_MS = 10_000
const RECENT_GPU_FAILURE_WINDOW_MS = 15_000

const integerRuntimeMustFailClosed = integerRuntimeRequested && Boolean(desktopStartupConfigurationError)
const hasSingleInstanceLock = integerRuntimeMustFailClosed
  ? false
  : process.env.NETCONSOLE_ISOLATED_SMOKE === '1'
    ? true
    : app.requestSingleInstanceLock()
if (!hasSingleInstanceLock && !integerRuntimeMustFailClosed) app.quit()
if (integerRuntimeMustFailClosed) app.exit(1)

app.on('second-instance', () => {
  if (shuttingDown) {
    logger('ELECTRON_SECOND_INSTANCE_IGNORED', 'reason=shutdown_in_progress')
    return
  }
  void restoreApplicationWindow()
})

app.on('before-quit', (event) => {
  if (allowQuit) return
  event.preventDefault()
  beginShutdownAndExit()
})

app.on('window-all-closed', () => {
  if (trayAvailable && closeToTrayEnabled && !explicitQuitRequested) return
  requestExit(0)
})
process.once('SIGINT', () => requestExit(0))
process.once('SIGTERM', () => requestExit(0))

if (hasSingleInstanceLock) {
  void app.whenReady().then(async () => {
    if (desktopStartupConfigurationError) {
      if (desktopStartupConfigurationError instanceof PortableDataRootUnavailableError) {
        if (await recoverPortableDataRoot()) {
          desktopStartupConfigurationError = undefined
        } else {
          await showDesktopStartupConfigurationError(desktopStartupConfigurationError)
          return
        }
      }
    }
    if (desktopStartupConfigurationError) {
      await showDesktopStartupConfigurationError(desktopStartupConfigurationError)
      return
    }
    await startDesktop()
  }).catch((cause) => handleFatalStartup(cause))
}

async function recoverPortableDataRoot(): Promise<boolean> {
  if (!portableMode || !portableAppRoot || !portableDataRootStore) return false
  const result = await dialog.showOpenDialog({
    title: '选择 NetConsole 便携版数据目录',
    message: '便携版程序目录不可写，请选择一个可写的业务数据目录。不会自动迁移或覆盖旧数据。',
    properties: ['openDirectory', 'createDirectory'],
  })
  const selected = result.canceled ? undefined : result.filePaths[0]
  if (!selected) return false
  try {
    initializeDesktopStorage(selected)
    portableDataRootStore.save(resolve(selected) === defaultPortableDataRoot(portableAppRoot) ? undefined : selected)
    return true
  } catch (cause) {
    await dialog.showMessageBox({
      type: 'error',
      title: '便携版数据目录不可用',
      message: '未能使用所选数据目录',
      detail: formatDesktopDataRootConfigurationError(cause),
      buttons: ['退出'],
      noLink: true,
    })
    return false
  }
}

async function showDesktopStartupConfigurationError(cause: unknown): Promise<void> {
  const detail = formatDesktopDataRootConfigurationError(cause)
  await dialog.showMessageBox({
    type: 'error',
    title: 'NetConsole 启动配置未完成',
    message: 'NetConsole 未能安全确定业务数据目录',
    detail,
    buttons: ['退出'],
    noLink: true,
  })
  allowQuit = true
  app.quit()
}

function installIntegerCollectionTestMenu(
  window: BrowserWindow,
  { quickPing, syslog, heartbeat }: IntegerRuntimeTestSession['runtime'],
): void {
  let actionRunning = false
  const show = async (title: string, operation: () => Promise<string>): Promise<void> => {
    if (actionRunning || window.isDestroyed()) return
    actionRunning = true
    try {
      let message: string
      try {
        message = await operation()
      } catch {
        message = '操作未确认。此测试会话不会自动重试。'
      }
      if (!window.isDestroyed()) {
        await dialog.showMessageBox(window, { title, message, buttons: ['关闭'] }).catch(() => undefined)
      }
    } finally {
      actionRunning = false
    }
  }
  const entries: Electron.MenuItemConstructorOptions[] = []
  if (quickPing) {
    const title = 'V2 Quick Ping TEST'
    const describe = (state: Awaited<ReturnType<typeof quickPing.status>>): string =>
      `${state.state} · 样本 ${state.samples} · Raw 凭证 ${state.sealed_receipts}${state.drain_unconfirmed ? ' · 排空未确认' : ''}`
    entries.push({
      label: 'Quick Ping TEST',
      submenu: [
        { label: '启动（仅一次）', click: () => { void show(title, async () => describe(await quickPing.start())) } },
        { label: '状态', click: () => { void show(title, async () => describe(await quickPing.status())) } },
        { label: '已落地结果', click: () => { void show(title, async () => (await quickPing.facts()).facts
          .map((fact) => fact.outcome === 'REPLY' ? `收到回复：${fact.rtt_ms} ms` : '已确认无回复')
          .join('\n')) } },
        { label: '停止并排空', click: () => { void show(title, async () => describe(await quickPing.stop())) } },
      ],
    })
  }
  if (syslog) {
    const title = 'V2 Syslog TEST'
    const describe = (state: Awaited<ReturnType<typeof syslog.status>>): string =>
      `${state.state}${state.port === null ? '' : ` · 回环端口 ${state.port}`} · 已确认 Facts ${state.confirmed_facts}${state.observed_loss ? ' · 有已记录异常或丢弃' : ''}`
    entries.push({
      label: 'Syslog TEST',
      submenu: [
        { label: '启动 TCP / UDP（仅一次）', click: () => { void show(title, async () => describe(await syslog.start())) } },
        { label: '状态', click: () => { void show(title, async () => describe(await syslog.status())) } },
        { label: '停止并排空', click: () => { void show(title, async () => describe(await syslog.stop())) } },
      ],
    })
  }
  if (heartbeat) {
    const title = 'V2 Heartbeat TEST'
    const describe = (state: Awaited<ReturnType<typeof heartbeat.status>>): string =>
      `${state.state} · 已确认 Facts ${state.confirmed_facts} · Raw 凭证 ${state.sealed_receipts}${state.drain_unconfirmed ? ' · 排空未确认' : ''}`
    entries.push({
      label: 'Heartbeat TEST',
      submenu: [
        { label: '启动（仅一次）', click: () => { void show(title, async () => describe(await heartbeat.start())) } },
        { label: '状态', click: () => { void show(title, async () => describe(await heartbeat.status())) } },
        { label: '已落地结果', click: () => { void show(title, async () => (await heartbeat.facts()).facts
          .map((fact) => fact.outcome === 'REPLY' ? `收到回复：${fact.rtt_ms} ms` : '已确认超时')
          .join('\n')) } },
        { label: '停止并排空', click: () => { void show(title, async () => describe(await heartbeat.stop())) } },
      ],
    })
  }
  window.setMenu(Menu.buildFromTemplate(entries))
  window.setMenuBarVisibility(true)
}

async function startDesktop(): Promise<void> {
  if (integerRuntimeStartup) {
    const runtimeConfig = integerRuntimeDesktopConfig
    if (!runtimeConfig?.devServerUrl) throw new Error('Integer runtime TEST requires the trusted Vite Renderer URL')
    rendererDevelopment = true
    rendererUrl = runtimeConfig.devServerUrl
    const rendererOrigin = new URL(rendererUrl).origin
    rendererOrigins.add(rendererOrigin)
    const integerWindow = createMainWindow(
      true,
      isDevelopmentMenuEnabled(rendererUrl),
      NETCONSOLE_WINDOW_TITLE,
      undefined,
      false,
      false,
    )
    mainWindow = integerWindow
    integerWindow.on('closed', () => {
      if (mainWindow === integerWindow) mainWindow = undefined
    })
    const rendererTarget = buildWorkspaceRendererTarget('/', 'integer-test', 'main')
    rememberManagedRendererTarget(integerWindow, rendererTarget)
    const expectedSiteId = String(integerRuntimeStartup.siteId)
    const expectedLaunchId = integerRuntimeStartup.launchId
    let resolveRendererReady!: () => void
    let rejectRendererReady!: (cause: unknown) => void
    const rendererReady = new Promise<void>((resolve, reject) => {
      resolveRendererReady = resolve
      rejectRendererReady = reject
    })
    let rendererReadySettled = false
    const onRendererReady = (report: RendererHostReport, sourceWindow: unknown): void => {
      if (sourceWindow !== integerWindow || 'resolvedTheme' in report || rendererReadySettled) return
      if (report.phase === 'failed') {
        rendererReadySettled = true
        rejectRendererReady(new Error('Integer runtime Vue Renderer readiness failed'))
        return
      }
      if (report.phase !== 'interactive') return
      if (!report.healthOk || report.siteId !== expectedSiteId) {
        rendererReadySettled = true
        rejectRendererReady(new Error('Integer runtime Vue Renderer reported an unexpected site scope'))
        return
      }
      rendererReadySettled = true
      resolveRendererReady()
    }
    try {
      integerRuntimeSession = await startIntegerRuntimeTestWindow({
        BrowserWindow,
        pythonExecutable: runtimeConfig.backendExecutable,
        cwd: resolve(runtimeConfig.projectRoot, 'src'),
        rendererOrigin,
        existingWindow: integerWindow,
        rendererTarget,
        beforeLoad: async (runtime, _window, sessionToken) => {
          connectionOrigins.add(new URL(runtime.baseUrl).origin)
          const runtimeInfo: BackendRuntimeInfo = {
            baseUrl: runtime.baseUrl,
            apiToken: sessionToken,
          }
          await integerWindow.webContents.session.cookies.set({
            url: new URL(desktopSessionCookiePath(true), `${runtime.baseUrl}/`).toString(),
            name: DESKTOP_SESSION_COOKIE,
            value: runtimeInfo.apiToken,
            httpOnly: true,
            sameSite: 'strict',
            secure: false,
            path: desktopSessionCookiePath(true),
          })
          desktopIpc = registerDesktopIpc({
            ipcMain,
            dialog,
            shell,
            window: integerWindow,
            windowForEvent: (event) => BrowserWindow.fromWebContents(event.sender as Electron.WebContents)
              ?? integerWindow,
            appInfo: {
              version: app.getVersion(),
              platform: process.platform,
              isPackaged: app.isPackaged,
            },
            backend: {
              getStatus: () => ({ state: 'ready' as const, baseUrl: runtimeInfo.baseUrl }),
              getRuntimeInfo: () => runtimeInfo,
            },
            isTrustedSender: (event) => isTrustedRendererSender(event, integerWindow, [...rendererOrigins]),
            integerTest: { siteId: expectedSiteId, launchId: expectedLaunchId },
            onRendererReady,
            logger,
          })
        },
        waitForRendererReady: () => new Promise<void>((resolve, reject) => {
          const timeout = setTimeout(() => reject(new Error('Integer runtime Vue Renderer readiness timed out')), 30_000)
          rendererReady.then(() => {
            clearTimeout(timeout)
            resolve()
          }, (cause) => {
            clearTimeout(timeout)
            reject(cause)
          })
        }),
      })
      if (!integerRuntimeSession) throw new Error('Integer runtime TEST startup was not admitted')
      const runtime = integerRuntimeSession.runtime
      if ((integerRuntimeStartup.quickPingScope && !runtime.quickPing)
        || (integerRuntimeStartup.syslogScope && !runtime.syslog)
        || (integerRuntimeStartup.heartbeatScope && !runtime.heartbeat)) {
        throw new Error('Integer runtime TEST collection controller was not admitted')
      }
      if (integerRuntimeStartup.quickPingScope || integerRuntimeStartup.syslogScope || integerRuntimeStartup.heartbeatScope) {
        installIntegerCollectionTestMenu(integerWindow, runtime)
      }
      return
    } catch (cause) {
      requestExit(1)
      return
    }
  }

  bootstrapStore = new DesktopBootstrapStore(app.getPath('userData'))
  const bootstrapResult = bootstrapStore.loadForRuntime({ storageMode: desktopStorageContext.mode })
  const bootstrap = bootstrapResult.value
  const config = loadDesktopConfig({
    isPackaged: app.isPackaged,
    appPath: app.getAppPath(),
    resourcesPath: process.resourcesPath,
    userDataPath: app.getPath('userData'),
    resolvedDataRoot: desktopStorageContext.dataRoot,
    bootstrapActiveSiteId: bootstrap.active_site_id,
    storageMode: desktopStorageContext.mode,
    portableMode,
    portableAppRoot,
  })
  if (resolve(config.dataRoot) !== resolve(desktopStorageContext.dataRoot)) {
    throw new Error('Electron、Backend 和持久化配置的数据根不一致，已停止启动。')
  }
  desktopDataRoot = config.dataRoot
  // This is only the persisted startup hint passed to the Backend. The live
  // current site is always read from the Backend site API.
  const startupSiteId = config.activeSiteId ?? ''
  desktopRuntimeMode = config.runtimeMode === 'desktop-development' ? 'DEV' : 'PRODUCTION'
  managedLogger = createFileLogger(resolve(app.getPath('logs'), 'electron.log'), {
    minimumLevel: config.runtimeMode === 'desktop-development' ? 'DEBUG' : 'INFO',
  })
  logger = managedLogger
  runtimeResourceMonitor = new RuntimeResourceMonitor({
    logger,
    appMetrics: () => app.getAppMetrics(),
  })
  runtimeResourceMonitor.start()
  logger('ELECTRON_STORAGE_MODE', `mode=${desktopStorageContext.mode}`)
  logger('ELECTRON_RUNTIME_CONTRACT', `data_root=${desktopStorageContext.dataRoot} runtime_root=${desktopStorageContext.runtimeRoot}`)
  logger('NETCONSOLE_STORAGE_ROOT_SELECTED', `data_root=${config.dataRoot} source=${desktopDataRootResolution.source} fallback_used=false`)
  if (bootstrapResult.rejectedEphemeralRoot) logger('ELECTRON_BOOTSTRAP_EPHEMERAL_ROOT_REJECTED')
  startupTimeline = new StartupTimeline(
    logger,
    startupStartedAt,
    () => process.hrtime.bigint(),
    process.env.NETCONSOLE_ELECTRON_STARTUP_PROFILE === '1',
    process.env.NETCONSOLE_STARTUP_DETAILED_PROFILE === '1' ? randomUUID() : undefined,
  )
  const startupCorrelationId = startupTimeline.performanceSummary().correlation_id
  if (typeof startupCorrelationId === 'string') {
    logger('NETCONSOLE_STARTUP_DETAILED_PROFILE', `enabled=true correlation_id=${startupCorrelationId}`)
  }
  startupTimeline.mark('electron.app_ready')
  createManagedBackend = (dataRoot, activeSiteId, warmReplacement = false) => new PythonBackendManager({
    executable: config.backendExecutable,
    argumentsPrefix: config.backendArgumentsPrefix,
    projectRoot: config.projectRoot,
    dataRoot,
    ...(activeSiteId ? { activeSiteId } : {}),
    activeSiteMode: warmReplacement ? 'authorized_switch' : 'startup_hint',
    runtimeMode: config.runtimeMode,
    storageMode: config.storageMode,
    pythonPath: config.backendPythonPath,
    rendererOrigin: config.rendererOrigin,
    startupTimeoutMs: config.startupTimeoutMs,
    // A warm replacement cannot bind the fixed development port still owned
    // by the serving Backend. Port 0 keeps production behavior unchanged and
    // asks the development replacement to announce a free loopback port.
    environment: {
      ...(config.portableMode ? {
        NETCONSOLE_PORTABLE_MODE: '1',
        ...(config.portableAppRoot ? { NETCONSOLE_PORTABLE_APP_ROOT: config.portableAppRoot } : {}),
      } : {}),
      ...(warmReplacement ? {
        NETCONSOLE_DEV_BACKEND_PORT: '',
      } : {}),
      ...(typeof startupCorrelationId === 'string'
        ? { NETCONSOLE_STARTUP_CORRELATION_ID: startupCorrelationId }
        : {}),
    },
    ...(warmReplacement ? {
      warmHandoffOwnerId: readWarmHandoffOwnerId(dataRoot, activeSiteId),
    } : {}),
    logger,
    onStartupMilestone: (event) => startupTimeline?.mark(event),
    onStartupProgress: (progress) => {
      logger('ELECTRON_BACKEND_STARTUP_STAGE', `stage=${progress.stage} elapsed_ms=${progress.elapsedMs} pid=${progress.pid ?? 'none'}`)
      startupProgressPage?.update(progress.stage)
    },
    onShutdownProgress: (progress) => {
      const counts = [
        progress.activeTasks == null ? undefined : `任务 ${progress.activeTasks}`,
        progress.activeWorkers == null ? undefined : `工作进程 ${progress.activeWorkers}`,
      ].filter((value): value is string => Boolean(value))
      shutdownProgressPage?.update(
        progress.phase,
        counts.length > 0 ? `正在安全停止后台任务（${counts.join('，')}）` : '正在安全停止后台任务',
      )
    },
    onShutdownComponent: (trace) => {
      const counts = [
        trace.activeTasks == null ? undefined : `任务 ${trace.activeTasks}`,
        trace.activeWorkers == null ? undefined : `Worker ${trace.activeWorkers}`,
        trace.activeConnections == null ? undefined : `连接 ${trace.activeConnections}`,
      ].filter((value): value is string => Boolean(value))
      shutdownProgressPage?.update(
        trace.status === 'FAILED' || trace.status === 'TIMEOUT' ? 'shutdown_incomplete' : trace.phase,
        `${trace.componentName}：${trace.status}${counts.length ? `（${counts.join('，')}）` : ''}`,
      )
    },
  })
  backend = createManagedBackend(config.dataRoot, startupSiteId)
  const developmentMenu = isDevelopmentMenuEnabled(config.devServerUrl)
  if (!developmentMenu) Menu.setApplicationMenu(null)
  rendererDevelopment = Boolean(config.devServerUrl)
  logDevelopmentGpuFeatureStatus(
    rendererDevelopment,
    () => app.getGPUFeatureStatus() as unknown as Record<string, string>,
    logger,
  )
  uiPreferenceStore = new UiPreferenceStore(app.getPath('userData'))
  const storedRestart = await uiPreferenceStore.get('desktop.daily-restart')
  let restartSettings = DEFAULT_DAILY_RESTART
  if (storedRestart !== null) {
    try {
      restartSettings = validateDailyRestartSettings(storedRestart)
    } catch {
      logger('ELECTRON_RESTART_SETTINGS_INVALID')
    }
  }
  restartSchedule = new DailyRestartSchedule(restartSettings)
  lastRestartResult = readDailyRestartResult(await uiPreferenceStore.get('desktop.daily-restart-result'))
  const storedCloseToTray = await uiPreferenceStore.get('desktop.close-to-tray')
  closeToTrayEnabled = typeof storedCloseToTray === 'boolean' ? storedCloseToTray : true
  workspaceLayoutStore = new WorkspaceLayoutStore(app.getPath('userData'), (event) => logger(event))
  const externalToolStore = new ExternalToolStore(app.getPath('userData'), logger)
  const elevatedToolLauncherPath = app.isPackaged
    ? resolve(process.resourcesPath, 'native', 'netconsole-elevated-launcher.exe')
    : resolve(app.getAppPath(), 'dist', 'native', 'netconsole-elevated-launcher.exe')
  const externalToolService = new ExternalToolService({
    store: externalToolStore,
    spawn: (executable, arguments_, options) => spawn(executable, [...arguments_], options),
    reveal: (path) => shell.showItemInFolder(path),
    getExecutableIcon: async (path) => (await app.getFileIcon(path, { size: 'large' })).toDataURL(),
    getCustomIcon: async (path) => {
      const image = nativeImage.createFromPath(path)
      return image.isEmpty() ? null : image.toDataURL()
    },
    resolveSystemSettings: () => readExternalToolSystemSettings(backend!),
    elevatedLaunch: (request) => launchExternalToolElevated(elevatedToolLauncherPath, request),
    applicationExecutablePath: process.execPath,
    logger,
  })
  workspaceWindowController = new WorkspaceWindowController(workspaceLayoutStore, {
    createWindow: (role, bounds) => {
      const window = createMainWindow(
        rendererDevelopment,
        role === 'main' ? developmentMenu : false,
        NETCONSOLE_WINDOW_TITLE,
        role === 'workspace' ? bounds : undefined,
        process.platform === 'win32',
      )
      if (role === 'main') {
        mainWindow = window
        window.on('closed', () => {
          if (mainWindow === window) mainWindow = undefined
        })
      }
      installManagedWindowDiagnostics(window, role === 'main')
      return window
    },
    buildTarget: buildWorkspaceRendererTarget,
    prepareNavigation: (window, target) => {
      const browserWindow = window as BrowserWindow
      rememberManagedRendererTarget(browserWindow, target)
      armRendererThemeDisplay(browserWindow)
    },
    onTabTransferred: (window, event) => {
      (window as BrowserWindow).webContents.send(DESKTOP_IPC.workspaceTabTransferred, event)
    },
    loadLoadingPage: (window) => loadStatusPage(
      window as BrowserWindow,
      '正在加载 NetConsole…',
      '正在加载工作区和页面状态。',
    ),
    loadFailurePage: (window, title, detail) => loadStatusPage(
      window as BrowserWindow,
      title,
      detail,
      true,
    ),
    getWorkAreas: () => screen.getAllDisplays().map((display) => ({ ...display.workArea })),
    shouldHideMainToTray: () => trayAvailable && closeToTrayEnabled,
    isExplicitQuit: () => explicitQuitRequested || allowQuit,
    onMainHidden: () => trayController?.displayBackgroundHint(),
    onVisibleWindowCountChanged: handleVisibleBusinessWindowCount,
    logger: (event) => logger(event),
    timeoutMs: RENDERER_THEME_READY_TIMEOUT_MS,
  })
  mainWindow = workspaceWindowController.ensureMainWindow(false) as BrowserWindow
  startupTimeline.mark('electron.window_created')
  taskNotificationController = new TaskNotificationController({
    createNotification: (payload) => {
      if (!ElectronNotification.isSupported()) throw new Error('native notification unsupported')
      return new ElectronNotification({
        title: payload.title,
        body: payload.body,
        silent: payload.kind === 'success',
      })
    },
    activateTask: async (taskId) => {
      await openTaskWindow({ taskId })
    },
    isApplicationFocused: () => getAllDesktopWindows().some(
      (window) => !window.isDestroyed() && window.isFocused(),
    ),
    logger: (event) => logger(event),
  })
  trayController = new TrayController({
    createTray: () => {
      const iconPath = resolveTrayIconPath({
        isPackaged: app.isPackaged,
        appPath: app.getAppPath(),
        resourcesPath: process.resourcesPath,
      })
      if (!existsSync(iconPath)) {
        logger('ELECTRON_TRAY_ICON_FAILED')
        throw new Error('tray icon is unavailable')
      }
      return new Tray(iconPath)
    },
    buildMenu: (template: TrayMenuItem[]) => Menu.buildFromTemplate(
      template as Parameters<typeof Menu.buildFromTemplate>[0],
    ),
    showMainWindow: () => workspaceWindowController?.showMainWindow(),
    showTaskCenter: async () => { await openTaskWindow({}) },
    createWorkspaceWindow: async () => {
      await openWorkspaceWindow({ routeFullPath: '/', title: 'Dashboard' })
    },
    requestSiteSwitch: requestTraySiteSwitch,
    readSiteState: readTraySiteState,
    restartApplication,
    setCloseToTrayEnabled: async (enabled) => {
      await updateCloseToTrayEnabled(enabled)
    },
    explicitQuit: requestExplicitQuit,
    logger: (event) => logger(event),
  })
  trayAvailable = trayController.initialize()
  trayController.updateContext({
    backendState: 'starting',
    closeToTrayEnabled,
    visibleWindowCount: 1,
  })
  const observedTerminalWorkspaces = new WeakSet<Electron.WebContents>()
  const terminalSync = new TerminalSync({
    owner: sender => workspaceWindowController?.getAllManagedWindows().some(
      window => window.webContents === sender,
    ) ?? false,
    detached: sender => [...(terminalWindowManager?.bySession || [])].find(([, window]) => !window.isDestroyed() && window.webContents === sender)?.[0],
    ids: () => [...(terminalWindowManager?.bySession.keys() || [])],
    sendOwner: (event, sender) => {
      const windows = workspaceWindowController?.getAllManagedWindows() ?? []
      for (const window of windows) {
        const target = window as BrowserWindow
        if (event.type === 'targets' || target.webContents === sender) {
          target.webContents.send(DESKTOP_IPC.terminalSyncEvent, event)
        }
      }
    },
    sendDetached: (id, event) => {
      const window = terminalWindowManager?.bySession.get(id)
      if (window && !window.isDestroyed()) window.webContents.send(DESKTOP_IPC.terminalSyncEvent, event)
    },
  })
  terminalWindowManager = new DetachedTerminalWindowManager({
    onWindowChange: id => terminalSync.changed(id),
    create: () => {
      const window = createMainWindow(Boolean(config.devServerUrl), developmentMenu, 'NetConsole 终端')
      installManagedWindowDiagnostics(window, false)
      return window
    },
    target: id => {
      const target = new URL('/console', rendererUrl)
      target.searchParams.set('terminal_session', id)
      target.searchParams.set('netconsole_host', 'electron')
      return target.toString()
    },
    prepare: (window, target) => {
      rememberManagedRendererTarget(window, target)
      armRendererThemeDisplay(window)
      const id = new URL(target).searchParams.get('terminal_session')
      if (id) {
        window.webContents.on('render-process-gone', () => terminalSync.disconnected(id))
        window.webContents.on('did-start-navigation', () => terminalSync.disconnected(id))
      }
    },
    verify: async id => {
      const runtime = requireManagedBackend().getRuntimeInfo()
      const response = await fetch(`${runtime.baseUrl}/api/terminal/sessions/${id}/window-claim`, { method: 'POST', headers: { [DESKTOP_SESSION_HEADER]: runtime.apiToken } })
      if (!response.ok) throw new Error('终端已被挂载，请克隆独立会话')
    },
    closeSession: async id => {
      const runtime = requireManagedBackend().getRuntimeInfo()
      await fetch(`${runtime.baseUrl}/api/terminal/sessions/${id}`, { method: 'DELETE', headers: { [DESKTOP_SESSION_HEADER]: runtime.apiToken } })
    },
  })
  desktopIpc = registerDesktopIpc({
    terminalSync: (request, sender, url) => {
      const workspace = workspaceWindowController?.getAllManagedWindows()
        .find(window => window.webContents === sender) as BrowserWindow | undefined
      if (workspace && !observedTerminalWorkspaces.has(workspace.webContents)) {
        const contents = workspace.webContents
        observedTerminalWorkspaces.add(contents)
        contents.on('did-start-navigation', (_event, _url, isInPlace, isMainFrame) => {
          if (isMainFrame && !isInPlace) terminalSync.clear(contents)
        })
        contents.on('render-process-gone', () => terminalSync.clear(contents))
        contents.once('destroyed', () => terminalSync.clear(contents))
      }
      return terminalSync.request(request, sender, url)
    },
    openTerminalWindow: id => terminalWindowManager!.open(id),
    downloadsDirectory: () => app.getPath('downloads'),
    sftpDragRoot: join(desktopStorageContext.tempRoot, 'sftp-drag'),
    startNativeDrag: (event, files) => (event.sender as Electron.WebContents).startDrag({ file: files[0]!, files, icon: nativeImage.createFromPath(resolveDesktopIconPath({ isPackaged: app.isPackaged, appPath: app.getAppPath(), resourcesPath: process.resourcesPath })).resize({ width: 32, height: 32 }) }),
    ipcMain,
    dialog,
    shell,
    clipboard,
    window: mainWindow,
    windowForEvent: (event) => BrowserWindow.fromWebContents(event.sender as Electron.WebContents)
      ?? workspaceWindowController?.getMainWindow()
      ?? mainWindow,
    openTaskWindow,
    showTaskNotification: (payload) => (
      taskNotificationController?.show(payload) ?? { success: false, error: '系统通知不可用' }
    ),
    setTaskTrayStatus: (status) => trayController?.updateContext({
      activeTaskCount: status.active,
      failedTaskCount: status.failed,
      warningTaskCount: status.warning,
    }),
    openWorkspaceWindow,
    getWorkspaceWindowState: (window) => getWorkspaceWindowState(window),
    saveWorkspaceWindowState: (window, snapshot) => saveWorkspaceWindowState(window, snapshot),
    setWorkspaceWindowTitle: (window, title) => workspaceWindowController?.setWindowTitle(window, title),
    getCloseToTrayState,
    setCloseToTrayEnabled: updateCloseToTrayEnabled,
    restartBackend: restartManagedBackend,
    restartApplication,
    getDailyRestartState: async () => getDailyRestartState(),
    setDailyRestartSettings: saveDailyRestartSettings,
    reportUnsavedSystemSettings: (sender, dirty) => {
      const contents = sender as Electron.WebContents
      if (dirty) unsavedSystemSettings.add(contents)
      else unsavedSystemSettings.delete(contents)
    },
    refreshSiteContext: async () => { await refreshTraySiteState() },
    setSiteSwitching: (switching) => {
      desktopSiteSwitching = switching
      trayController?.updateContext({ siteSwitching: switching })
      if (!switching) void refreshTraySiteState()
    },
    appInfo: {
      version: app.getVersion(),
      platform: process.platform,
      isPackaged: app.isPackaged,
    },
    backend: {
      getStatus: () => requireManagedBackend().getStatus(),
      getRuntimeInfo: () => requireManagedBackend().getRuntimeInfo(),
    },
    pathRegistry,
    isTrustedSender: (event) => getAllDesktopWindows().some((window) => (
      isTrustedRendererSender(event, window, [...rendererOrigins])
    )),
    onRendererReady: handleRendererReady,
    onRendererWorkload: handleRendererWorkload,
    getRendererRecoveryState,
    logger,
    uiPreferenceStore,
    externalToolService,
  })
  bindManagedBackendStatus(backend)

  startupProgressPage = new StartupProgressPage({
    window: mainWindow,
    isDark: () => true,
  })
  await startupProgressPage.load()
  startupTimeline.mark('electron.loading_view_shown')

  try {
    startupProgressPage.update('backend.spawn_started')
    const runtime = await startBackendWithSiteRecovery(backend, mainWindow, config.dataRoot)
    startupProgressPage.update('backend.health_ready')
    startupTimeline.mark('backend.health_ready')
    const finishTrayContextStage = startupTimeline.beginStage(
      'startup.tray_context',
      'GET /api/v1/sites/runtime-context',
    )
    let startupSiteContext: DesktopSiteContext | null
    try {
      startupSiteContext = await refreshTraySiteState(runtime)
    } finally {
      finishTrayContextStage()
    }
    const backendOrigin = new URL(runtime.baseUrl).origin
    rendererUrl = config.devServerUrl ?? runtime.baseUrl
    const rendererOrigin = new URL(rendererUrl).origin
    rendererOrigins.add(rendererOrigin)
    connectionOrigins.add(rendererOrigin)
    connectionOrigins.add(backendOrigin)
    const cookiePath = desktopSessionCookiePath(Boolean(config.devServerUrl))
    const finishCookieStage = startupTimeline.beginStage(
      'startup.session_cookie',
      'Electron session.cookies.set',
    )
    try {
      await mainWindow.webContents.session.cookies.set({
        url: new URL(cookiePath, `${runtime.baseUrl}/`).toString(),
        name: DESKTOP_SESSION_COOKIE,
        value: runtime.apiToken,
        httpOnly: true,
        sameSite: 'strict',
        secure: false,
        path: cookiePath,
      })
    } finally {
      finishCookieStage()
    }
    if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') {
      await runManagedBackendWorkerTextSmoke(runtime)
    }
    if (desktopStorageContext.persistent && startupSiteContext) {
      bootstrapStore.save({
        schema_version: 1,
        data_root: desktopDataRoot,
        active_site_id: startupSiteContext.activeSiteId,
        runtime_mode: desktopRuntimeMode,
      })
    }
    trayController?.updateContext({ siteSwitching: false })
    const finishWorkspaceRestoreStage = startupTimeline.beginStage(
      'startup.workspace_state',
      'Electron WorkspaceWindowController.getWindowState',
    )
    let restoredMainState: ReturnType<WorkspaceWindowController['getWindowState']>
    try {
      restoredMainState = workspaceWindowController.getWindowState(mainWindow)
    } finally {
      finishWorkspaceRestoreStage()
    }
    const restoredMainRoute = restoredMainState.snapshot?.tabs.find(
      (tab) => tab.id === restoredMainState.snapshot?.activeTabId,
    )?.routeFullPath || '/'
    const mainRendererTarget = buildWorkspaceRendererTarget(
      restoredMainRoute,
      restoredMainState.windowId,
      'main',
    )
    rememberManagedRendererTarget(mainWindow, mainRendererTarget)
    startSmokeWatchdog()
    startupTimeline.mark('renderer.navigation_started')
    startupProgressPage.update('renderer.navigation_started')
    startupProgressPage.update('ready')
    startupProgressPage.dispose()
    startupProgressPage = undefined
    const rendererWindow = mainWindow
    rendererWindow.webContents.once('dom-ready', () => startupTimeline?.mark('renderer.dom_ready'))
    armRendererThemeDisplay(rendererWindow)
    void rendererWindow.loadURL(mainRendererTarget).then(
      () => workspaceWindowController?.restoreAdditionalWindows(),
    ).catch((cause) => {
      const message = cause instanceof Error ? cause.message : String(cause)
      if (/ERR_ABORTED/.test(message)) {
        logger('ELECTRON_RENDERER_NAVIGATION_SUPERSEDED')
        return
      }
      logger('ELECTRON_RENDERER_NAVIGATION_REJECTED', message)
      void showManagedWindowError(
        rendererWindow,
        'NetConsole 界面加载失败',
        '界面资源加载失败，请检查本机日志后重试。',
        true,
      )
      if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') requestExit(2)
    })
  } catch (cause) {
    startupProgressPage?.dispose()
    startupProgressPage = undefined
    if (mainWindow) {
      await showManagedWindowError(
        mainWindow,
        'NetConsole 启动失败',
        cause instanceof Error ? cause.message : '本地 Python 后端启动失败。',
        Boolean(windowRendererTargets.get(mainWindow)),
      )
    }
    if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') requestExit(2)
  }
}

async function startBackendWithSiteRecovery(
  manager: PythonBackendManager,
  window: BrowserWindow,
  dataRoot: string,
): Promise<BackendRuntimeInfo> {
  try {
    return await manager.start()
  } catch (cause) {
    if (!(cause instanceof BackendActiveSiteStartupError) || shuttingDown || window.isDestroyed()
      || process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') throw cause

    const candidates = cause.recoverySites
    const options = await dialog.showMessageBox(window, {
      type: 'warning',
      title: 'NetConsole 数据恢复',
      message: candidates.length ? '选择要启动的已登记局点' : '需要检查当前数据目录',
      detail: cause.message,
      buttons: ['取消', '打开数据目录', ...candidates.map(site => `${site.displayName} (${site.siteId})`)],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
    })
    const target = candidates[options.response - 2]
    if (options.response === 1) {
      const error = await shell.openPath(dataRoot)
      if (error) logger('ELECTRON_SITE_RECOVERY_DIRECTORY_OPEN_FAILED', error)
    }
    if (!target || shuttingDown || window.isDestroyed()) throw cause
    await manager.stop()
    manager.configureStorage(dataRoot, target.siteId)
    return manager.start()
  }
}

function workspaceTitleBarOverlay(theme: 'light' | 'dark'): Electron.TitleBarOverlayOptions {
  return { color: '#00000000', symbolColor: theme === 'dark' ? '#f2f4f7' : '#18212d', height: 44 }
}

function createMainWindow(
  development: boolean,
  developmentMenu = false,
  title = NETCONSOLE_WINDOW_TITLE,
  bounds?: WorkspaceWindowBounds,
  useTitleBarOverlay = false,
  installStartup = true,
): BrowserWindow {
  const window = new BrowserWindow({
    title,
    icon: resolveDesktopIconPath({
      isPackaged: app.isPackaged,
      appPath: app.getAppPath(),
      resourcesPath: process.resourcesPath,
    }),
    ...(bounds
      ? {
          x: bounds.x,
          y: bounds.y,
          width: bounds.width,
          height: bounds.height,
        }
      : {
          width: MAIN_WINDOW_DEFAULT_WIDTH,
          height: MAIN_WINDOW_DEFAULT_HEIGHT,
        }),
    minWidth: 1024,
    minHeight: 680,
    show: false,
    frame: true,
    ...(useTitleBarOverlay ? { titleBarStyle: 'hidden', titleBarOverlay: workspaceTitleBarOverlay('dark') } : {}),
    fullscreen: false,
    backgroundColor: DESKTOP_SAFE_BACKGROUND_COLOR,
    autoHideMenuBar: !developmentMenu,
    webPreferences: secureWebPreferences(
      resolve(__dirname, '..', 'preload', 'index.cjs'),
      development,
    ),
  })
  if (useTitleBarOverlay) overlayWindows.add(window)
  window.on('page-title-updated', (event) => {
    event.preventDefault()
    setManagedWindowTitle(window, getManagedWindowTitle(window, title))
  })
  setManagedWindowTitle(window, title)
  if (!bounds && installStartup) {
    installMainWindowStartup(
      window,
      () => ({ ...screen.getPrimaryDisplay().workArea }),
      (event) => logger(event),
    )
  }
  installWindowSecurity(
    window,
    () => [...rendererOrigins],
    () => [...connectionOrigins],
    development,
    (target) => logger('ELECTRON_NAVIGATION_BLOCKED', `target=${safeDiagnosticUrl(target)}`),
    () => logger('ELECTRON_UNMANAGED_DOWNLOAD_BLOCKED'),
  )
  const retryNavigation = new ManagedRendererRetryNavigation(
    window,
    () => retryManagedRenderer(window),
    () => logger('ELECTRON_RENDERER_RETRY_REJECTED'),
    (cause) => logger(
      'ELECTRON_RENDERER_RETRY_FAILED',
      `type=${cause instanceof Error ? cause.name : 'unknown'}`,
    ),
    openTasksInMainWindow,
    () => retryManagedRenderer(window, 'safe'),
    openElectronLogs,
  )
  const errorCoordinator = new ManagedWindowErrorCoordinator()
  const displayGate = new RendererThemeDisplayGate(window, {
    timeoutMs: RENDERER_THEME_READY_TIMEOUT_MS,
    renderTimeoutFallback: () => loadStatusPage(
      window,
      'NetConsole 界面启动超时',
      '界面没有在限定时间内完成主题和设置加载，请重试。',
      Boolean(windowRendererTargets.get(window)),
    ),
    onVisible: (reason) => {
      if (reason !== 'theme-ready') errorCoordinator.markVisible()
      logger('ELECTRON_WINDOW_VISIBLE', `reason=${reason}`)
    },
    onFallbackError: (reason, cause) => logger(
      'ELECTRON_WINDOW_FALLBACK_FAILED',
      `reason=${reason} type=${cause instanceof Error ? cause.name : 'unknown'}`,
    ),
  })
  windowDisplayGates.set(window, displayGate)
  windowErrorCoordinators.set(window, errorCoordinator)
  windowRetryNavigations.set(window, retryNavigation)
  const webContentsId = window.webContents.id
  window.once('closed', () => {
    displayGate.dispose()
    latestRendererWorkloads.delete(webContentsId)
    rendererProcessFailures.delete(webContentsId)
    rendererRecoveries.delete(webContentsId)
  })
  window.on('query-session-end', (event) => {
    logger('ELECTRON_WINDOWS_SESSION_END_REQUESTED')
    ;(event as { preventDefault?: () => void }).preventDefault?.()
    requestExit(0)
  })
  window.on('session-end', () => {
    logger('ELECTRON_WINDOWS_SESSION_ENDED')
    requestExit(0)
  })
  return window
}

async function restartManagedBackend(update: SiteStorageRestartRequest): Promise<void> {
  if (applicationRestartRequested || backendHandoffInFlight) throw new Error('NetConsole 正在重启或切换局点')
  backendHandoffInFlight = true
  try {
    await handoffManagedBackend(update)
  } finally {
    backendHandoffInFlight = false
  }
}

async function handoffManagedBackend(update: SiteStorageRestartRequest): Promise<void> {
  if (shuttingDown) throw new Error('NetConsole 正在安全退出，无法切换局点')
  const cookieWindow = getAllDesktopWindows()[0]
  if (!backend || !createManagedBackend || !cookieWindow || !bootstrapStore) throw new Error('desktop runtime is unavailable')
  if (!desktopStorageContext.persistent) throw new Error('隔离测试模式不允许修改正式局点或数据根')
  const currentBackend = backend
  const previousRuntime = currentBackend.getRuntimeInfo()
  const previousRoot = desktopDataRoot
  const previousContext = await readBackendSiteContext(previousRuntime.baseUrl, previousRuntime.apiToken)
  if (shuttingDown) throw new Error('NetConsole 正在安全退出，无法切换局点')
  if (!previousContext) throw new Error('无法读取 Backend 当前局点，已取消切换')
  const previousSite = previousContext.activeSiteId
  const nextRoot = update.dataRoot ?? previousRoot
  const nextSite = update.activeSiteId ?? previousSite
  logger('SITE_SWITCH_STARTED', `site_changed=${nextSite !== previousSite} data_root_changed=${nextRoot !== previousRoot}`)
  if (nextRoot !== previousRoot) {
    await restartManagedBackendForDataRoot(currentBackend, previousRoot, previousSite, nextRoot, nextSite)
    return
  }
  const workspaceCheckpoint = workspaceWindowController?.prepareSiteSwitchSnapshots()
  const candidate = createManagedBackend(nextRoot, nextSite, true)
  try {
    const handoffStartedAt = Date.now()
    await prepareWarmBackendHandoff({
      current: currentBackend,
      candidate,
      verify: async (runtime) => {
        await waitForExpectedSiteContext({
          read: () => readBackendSiteContext(runtime.baseUrl, runtime.apiToken),
          expectedSiteId: nextSite,
        })
      },
      commit: async (active, runtime) => {
        await applyManagedBackendRuntime(runtime, nextRoot, nextSite)
        // Shutdown must still own the previous Backend while Renderer reload is pending.
        retiringBackends.add(currentBackend)
        backend = active
        bindManagedBackendStatus(active)
        publishManagedBackendStatus(active.getStatus())
        await refreshTraySiteState(runtime)
      },
      rollback: async () => {
        backend = currentBackend
        retiringBackends.delete(currentBackend)
        bindManagedBackendStatus(currentBackend)
        await applyManagedBackendRuntime(previousRuntime, previousRoot, previousSite)
        publishManagedBackendStatus(currentBackend.getStatus())
        await refreshTraySiteState(previousRuntime)
      },
    })
    if (nextSite !== previousSite) {
      rendererRecoveries.clear()
      latestRendererWorkloads.clear()
    }
    logger(
      'SITE_SWITCH_BACKEND_HANDOFF_READY',
      `site_changed=${nextSite !== previousSite} data_root_changed=${nextRoot !== previousRoot} elapsed_ms=${Date.now() - handoffStartedAt}`,
    )
    setImmediate(() => {
      void reloadManagedRenderersAfterBackendRestart()
        .finally(() => retireManagedBackend(currentBackend))
    })
  } catch (cause) {
    if (candidate.isOwnedProcessAlive()) await retireManagedBackend(candidate)
    try {
      await restoreBackendSiteContext(previousRuntime, previousSite)
      const restored = await readBackendSiteContext(previousRuntime.baseUrl, previousRuntime.apiToken)
      if (!restored || restored.activeSiteId !== previousSite) throw new Error('previous site verification failed')
      await refreshTraySiteState(previousRuntime)
    } catch (restoreCause) {
      if (workspaceCheckpoint) workspaceWindowController?.restoreSiteSwitchSnapshots(workspaceCheckpoint)
      logger('SITE_SWITCH_FAILED', `stage=warm_handoff_restore restored=false type=${restoreCause instanceof Error ? restoreCause.name : 'unknown'}`)
      throw new Error('Backend 切换失败，原局点恢复失败，请重新启动应用。')
    }
    if (workspaceCheckpoint) workspaceWindowController?.restoreSiteSwitchSnapshots(workspaceCheckpoint)
    logger('SITE_SWITCH_FAILED', `stage=warm_handoff restored=true type=${cause instanceof Error ? cause.name : 'unknown'}`)
    throw new Error('Backend 切换失败，已恢复原局点。')
  }
}

async function saveDailyRestartSettings(settings: DailyRestartSettings) {
  if (applicationRestartRequested || restartSettingsSaving || shuttingDown) throw new Error('NetConsole 正在保存设置、重启或退出')
  restartSettingsSaving = true
  try {
    await uiPreferenceStore!.set('desktop.daily-restart', settings)
    restartSchedule.configure(settings)
    return getDailyRestartState()
  } finally {
    restartSettingsSaving = false
  }
}

function getDailyRestartState() {
  return restartSchedule.state(lastRestartResult, applicationRestartRequested)
}

async function recordRestartResult(outcome: NonNullable<typeof lastRestartResult>['outcome'], at = new Date()): Promise<void> {
  lastRestartResult = { at: at.toISOString(), outcome }
  try {
    await uiPreferenceStore!.set('desktop.daily-restart-result', lastRestartResult)
  } catch {
    logger('ELECTRON_APPLICATION_RESTART_RESULT_WRITE_FAILED')
  }
}

function hasUnsavedSystemSettings(): boolean {
  return getAllDesktopWindows().some(window => !window.isDestroyed() && unsavedSystemSettings.has(window.webContents))
}

async function restartApplication(): Promise<void> {
  if (await attemptApplicationRestart('manual_restart', new Date())) return
  throw new Error('当前有活动任务、连接或未保存的设置，请完成后重试。')
}

async function attemptApplicationRestart(reason: BackendRestartShutdown['reason'], plannedAt: Date): Promise<boolean> {
  const defer = (cause: string, activity: Record<string, number | boolean> = {}): false => {
    const key = plannedAt.getTime() + ':' + cause
    if (reason === 'manual_restart' || key !== lastRestartDeferral) {
      lastRestartDeferral = key
      logger('ELECTRON_APPLICATION_RESTART_DEFERRED', JSON.stringify({ reason, planned_at: plannedAt.toISOString(), cause, ...activity }))
    }
    return false
  }
  if (shuttingDown || applicationRestartRequested || desktopSiteSwitching || backendHandoffInFlight || retiringBackends.size || restartSettingsSaving) {
    return defer('desktop_busy')
  }
  if (hasUnsavedSystemSettings()) return defer('unsaved_system_settings')
  const currentBackend = backend
  if (!currentBackend || currentBackend.getStatus().state !== 'ready' || !bootstrapStore || !desktopIpc) return defer('backend_unavailable')
  if (!desktopIpc.reserveRestart()) return defer('active_downloads')
  applicationRestartRequested = true
  let ticket: string | undefined
  try {
    const reservation = await currentBackend.prepareRestart()
    if (!reservation.ready) return defer(reservation.reason, reservation.activity)
    ticket = reservation.ticket
    if (shuttingDown || desktopSiteSwitching || hasUnsavedSystemSettings()) return defer('desktop_busy_after_probe', reservation.activity)
    const currentRuntime = currentBackend.getRuntimeInfo()
    const currentContext = await readBackendSiteContext(currentRuntime.baseUrl, currentRuntime.apiToken)
    if (!currentContext || shuttingDown || desktopSiteSwitching || hasUnsavedSystemSettings()) return defer('desktop_state_changed', reservation.activity)
    if (desktopStorageContext.persistent) {
      bootstrapStore.save({
        schema_version: 1,
        data_root: desktopDataRoot,
        active_site_id: currentContext.activeSiteId,
        runtime_mode: desktopRuntimeMode,
      })
    }
    const startedAt = Date.now()
    plannedApplicationRestart = { ticket, reason, startedAt }
    logger('ELECTRON_APPLICATION_RESTART_STARTED', JSON.stringify({
      reason, planned_at: plannedAt.toISOString(), started_at: new Date(startedAt).toISOString(), ...reservation.activity,
    }))
    requestExit(0)
    return true
  } catch {
    return defer('restart_preflight_failed')
  } finally {
    if (!plannedApplicationRestart) {
      if (ticket) currentBackend.cancelRestart(ticket)
      desktopIpc.releaseRestart()
      applicationRestartRequested = false
    }
  }
}

async function restartManagedBackendForDataRoot(
  currentBackend: PythonBackendManager,
  previousRoot: string,
  previousSite: string,
  nextRoot: string,
  nextSite: string,
): Promise<void> {
  const previousPortableDataRoot = portableDataRootStore?.load()
  await currentBackend.stop()
  const workspaceCheckpoint = workspaceWindowController?.prepareSiteSwitchSnapshots()
  try {
    if (portableDataRootStore) {
      portableDataRootStore.save(
        resolve(nextRoot) === defaultPortableDataRoot(portableAppRoot!) ? undefined : nextRoot,
      )
    }
    currentBackend.configureStorage(nextRoot, nextSite)
    const runtime = await currentBackend.start()
    await applyManagedBackendRuntime(runtime, nextRoot, nextSite)
    const verified = await waitForExpectedSiteContext({
      read: () => readBackendSiteContext(runtime.baseUrl, runtime.apiToken),
      expectedSiteId: nextSite,
    })
    await refreshTraySiteState(runtime)
    logger('DATA_ROOT_BACKEND_RESTARTED')
    setImmediate(() => { void reloadManagedRenderersAfterBackendRestart() })
  } catch (cause) {
    if (portableDataRootStore) {
      try {
        portableDataRootStore.save(previousPortableDataRoot)
      } catch (restorePointerCause) {
        logger(
          'PORTABLE_DATA_ROOT_POINTER_RESTORE_FAILED',
          `type=${restorePointerCause instanceof Error ? restorePointerCause.name : 'unknown'}`,
        )
      }
    }
    try {
      await currentBackend.stop()
      currentBackend.configureStorage(previousRoot, previousSite)
      const restoredRuntime = await currentBackend.start()
      await applyManagedBackendRuntime(restoredRuntime, previousRoot, previousSite)
      await refreshTraySiteState(restoredRuntime)
    } catch (restoreCause) {
      if (workspaceCheckpoint) workspaceWindowController?.restoreSiteSwitchSnapshots(workspaceCheckpoint)
      logger('SITE_SWITCH_FAILED', `stage=data_root_restore restored=false type=${restoreCause instanceof Error ? restoreCause.name : 'unknown'}`)
      throw new Error('数据根切换失败，原 Backend 恢复失败，请重新启动应用。')
    }
    if (workspaceCheckpoint) workspaceWindowController?.restoreSiteSwitchSnapshots(workspaceCheckpoint)
    logger('SITE_SWITCH_FAILED', `stage=data_root_restart restored=true type=${cause instanceof Error ? cause.name : 'unknown'}`)
    throw new Error('数据根切换失败，已恢复原 Backend。')
  }
}

function requireManagedBackend(): PythonBackendManager {
  if (!backend) throw new Error('desktop runtime is unavailable')
  return backend
}

function readWarmHandoffOwnerId(dataRoot: string, targetSiteId: string): string {
  const path = resolve(dataRoot, 'runtime', 'locks', 'netconsole-backend.lock')
  let value: unknown
  try {
    value = JSON.parse(readFileSync(path, 'utf8'))
  } catch {
    throw new Error('当前 Backend 缺少可验证的 warm handoff owner')
  }
  if (!value || typeof value !== 'object') throw new Error('当前 Backend owner 无效')
  const owner = value as Record<string, unknown>
  const instanceId = typeof owner.instance_id === 'string' ? owner.instance_id : ''
  const activeSiteId = typeof owner.active_site_id === 'string' ? owner.active_site_id : ''
  const ownerRoot = typeof owner.data_root === 'string' ? owner.data_root : ''
  if (
    !/^[a-f0-9]{32}$/.test(instanceId)
    || !activeSiteId
    || activeSiteId === targetSiteId
    || resolve(ownerRoot) !== resolve(dataRoot)
  ) throw new Error('当前 Backend owner 与目标局点不满足 warm handoff 条件')
  return instanceId
}

function bindManagedBackendStatus(value: PythonBackendManager): void {
  backendStatusUnsubscribe?.()
  backendStatusUnsubscribe = value.onStatusChange(publishManagedBackendStatus)
}

function publishManagedBackendStatus(status: ReturnType<PythonBackendManager['getStatus']>): void {
  logger('ELECTRON_BACKEND_STATUS', `state=${status.state}`)
  const publicStatus = {
    state: status.state,
    ...(status.baseUrl ? { baseUrl: status.baseUrl } : {}),
    ...(status.error ? { error: '本地后端不可用' } : {}),
  }
  trayController?.updateContext({ backendState: status.state })
  void refreshTraySiteState()
  for (const window of getAllDesktopWindows()) {
    if (window && !window.isDestroyed()) window.webContents.send(DESKTOP_IPC.backendStatusChanged, publicStatus)
  }
  if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1' && status.state === 'failed') requestExit(2)
}

function retireManagedBackend(value: PythonBackendManager): Promise<void> {
  retiringBackends.add(value)
  return value.stop()
    .then(() => {
      retiringBackends.delete(value)
      logger('SITE_SWITCH_RETIRED_BACKEND_STOPPED')
    })
    .catch((cause) => {
      logger('SITE_SWITCH_RETIRED_BACKEND_STOP_FAILED', `type=${cause instanceof Error ? cause.name : 'unknown'}`)
    })
}

async function applyManagedBackendRuntime(runtime: BackendRuntimeInfo, dataRoot: string, activeSiteId: string): Promise<void> {
  const cookieWindow = getAllDesktopWindows()[0]
  if (!cookieWindow || !bootstrapStore) throw new Error('desktop runtime is unavailable')
  desktopDataRoot = dataRoot
  bootstrapStore.save({
    schema_version: 1,
    data_root: dataRoot,
    active_site_id: activeSiteId,
    runtime_mode: desktopRuntimeMode,
  })
  const backendOrigin = new URL(runtime.baseUrl).origin
  connectionOrigins.add(backendOrigin)
  const cookiePath = desktopSessionCookiePath(rendererDevelopment)
  await cookieWindow.webContents.session.cookies.set({
    url: new URL(cookiePath, `${runtime.baseUrl}/`).toString(),
    name: DESKTOP_SESSION_COOKIE,
    value: runtime.apiToken,
    httpOnly: true,
    sameSite: 'strict',
    secure: false,
    path: cookiePath,
  })
  if (!rendererDevelopment) {
    rendererUrl = runtime.baseUrl
    rendererOrigins.clear()
    rendererOrigins.add(backendOrigin)
  }
}

async function reloadManagedRenderersAfterBackendRestart(): Promise<void> {
  let reloaded = 0
  for (const window of getAllDesktopWindows()) {
    if (window.isDestroyed()) continue
    const previousTarget = windowRendererTargets.get(window)
    if (!previousTarget) continue
    try {
      const previousUrl = new URL(previousTarget)
      const nextTarget = new URL(`${previousUrl.pathname}${previousUrl.search}`, rendererUrl).toString()
      rememberManagedRendererTarget(window, nextTarget)
      armRendererThemeDisplay(window)
      await window.loadURL(nextTarget)
      reloaded += 1
    } catch (cause) {
      logger('SITE_SWITCH_FAILED', `stage=renderer_reload type=${cause instanceof Error ? cause.name : 'unknown'}`)
    }
  }
  logger('SITE_SWITCH_COMPLETED', `renderer_reloaded=${reloaded}`)
}

interface DesktopSiteContext {
  activeSiteId: string
  activeSiteName: string
  sites: TraySiteSummary[]
}

async function requestTraySiteSwitch(siteId: string): Promise<void> {
  if (shuttingDown || !mainWindow || mainWindow.isDestroyed() || !trayController) return
  trayController.updateContext({ siteSwitching: true })
  try {
    await workspaceWindowController?.showMainWindow()
    mainWindow.webContents.send(DESKTOP_IPC.traySiteSwitchRequested, siteId)
  } catch {
    trayController.updateContext({ siteSwitching: false })
    logger('ELECTRON_TRAY_SITE_SWITCH_REQUEST_FAILED')
  }
}

async function readTraySiteState(): Promise<DesktopSiteContext | null> {
  const currentBackend = backend
  if (!currentBackend || currentBackend.getStatus().state !== 'ready') return null
  const runtime = currentBackend.getRuntimeInfo()
  try {
    return await readBackendSiteContext(runtime.baseUrl, runtime.apiToken)
  } catch {
    logger('ELECTRON_TRAY_SITE_CONTEXT_REFRESH_FAILED')
    return null
  }
}

async function refreshTraySiteState(runtime?: BackendRuntimeInfo): Promise<DesktopSiteContext | null> {
  const context = runtime
    ? await readBackendSiteContext(runtime.baseUrl, runtime.apiToken).catch(() => null)
    : await readTraySiteState()
  await trayController?.refreshTraySiteState(context)
  if (!context) logger('ELECTRON_TRAY_SITE_CONTEXT_REFRESH_FAILED')
  return context
}

async function restoreBackendSiteContext(runtime: BackendRuntimeInfo, siteId: string): Promise<void> {
  const response = await fetch(`${runtime.baseUrl}/api/v1/sites/${encodeURIComponent(siteId)}/activate`, {
    method: 'POST',
    cache: 'no-store',
    headers: {
      [DESKTOP_SESSION_HEADER]: runtime.apiToken,
      'content-type': 'application/json',
    },
    body: JSON.stringify({ confirmed: true }),
  })
  if (!response.ok) throw new Error(`previous site restore failed: HTTP ${response.status}`)
}

async function readBackendSiteContext(
  baseUrl: string,
  apiToken: string,
): Promise<DesktopSiteContext | null> {
  const headers = { [DESKTOP_SESSION_HEADER]: apiToken }
  const response = await fetch(`${baseUrl}/api/v1/sites/runtime-context`, { cache: 'no-store', headers })
  if (!response.ok) return null
  const payload = await response.json()
  if (!payload || typeof payload !== 'object') return null
  const record = payload as { active_site_id?: unknown; sites?: unknown }
  if (!Array.isArray(record.sites)) return null
  const activeSiteId = typeof record.active_site_id === 'string' ? record.active_site_id : ''
  const sites = record.sites.flatMap((item) => {
    const site = toTraySiteSummary(item)
    return site ? [site] : []
  })
  const active = sites.find((site) => site.siteId === activeSiteId)
  if (!active) return null
  return {
    activeSiteId: active.siteId,
    activeSiteName: active.displayName,
    sites,
  }
}

function toTraySiteSummary(value: unknown): TraySiteSummary | null {
  if (!value || typeof value !== 'object') return null
  const record = value as Record<string, unknown>
  const siteId = typeof record.site_id === 'string' ? record.site_id.trim() : ''
  const displayName = typeof record.display_name === 'string' ? record.display_name : ''
  if (!/^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$/.test(siteId) || !displayName.trim()) {
    return null
  }
  return {
    siteId,
    displayName,
    active: record.active === true,
    selectable: record.active !== true,
  }
}

async function runManagedBackendWorkerTextSmoke(runtime: BackendRuntimeInfo): Promise<void> {
  const headers = {
    [DESKTOP_SESSION_HEADER]: runtime.apiToken,
    'content-type': 'application/json',
  }
  const startedResponse = await fetch(`${runtime.baseUrl}/api/system-maintenance/open-source/tasks`, {
    method: 'POST',
    cache: 'no-store',
    headers,
    body: '{}',
  })
  if (!startedResponse.ok) throw new Error(`冻结 Worker 中文任务提交失败：HTTP ${startedResponse.status}`)
  const started = await startedResponse.json() as { task_id?: unknown }
  const taskId = typeof started.task_id === 'string' ? started.task_id : ''
  if (!taskId) throw new Error('冻结 Worker 中文任务没有返回 task_id')

  let detail: Record<string, unknown> | undefined
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const response = await fetch(`${runtime.baseUrl}/api/job-center/tasks/${encodeURIComponent(taskId)}`, {
      cache: 'no-store',
      headers,
    })
    if (!response.ok) throw new Error(`冻结 Worker 中文任务读取失败：HTTP ${response.status}`)
    detail = await response.json() as Record<string, unknown>
    if (['COMPLETED', 'FAILED', 'CANCELLED'].includes(String(detail.status ?? ''))) break
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 100))
  }
  if (!detail || detail.status !== 'COMPLETED' || detail.text_integrity !== 'ok') {
    throw new Error('冻结 Worker 中文任务未以 text_integrity=ok 完成')
  }
  const logsResponse = await fetch(
    `${runtime.baseUrl}/api/job-center/tasks/${encodeURIComponent(taskId)}/logs?tail=300`,
    { cache: 'no-store', headers },
  )
  if (!logsResponse.ok) throw new Error(`冻结 Worker 中文日志读取失败：HTTP ${logsResponse.status}`)
  const logs = await logsResponse.json() as { lines?: Array<{ message?: unknown }> }
  const messages = (logs.lines ?? []).map((line) => String(line.message ?? ''))
  if (
    JSON.stringify({ detail, logs }).includes('\uFFFD')
    || !messages.includes('正在扫描运行依赖')
    || !messages.includes('后台任务完成')
  ) {
    throw new Error('Electron 受管 Backend 的冻结 Worker 中文事件不完整或包含替换字符')
  }
  logger('ELECTRON_FROZEN_WORKER_TEXT_SMOKE_PASSED')
}

function installManagedWindowDiagnostics(window: BrowserWindow, smoke = false): void {
  installRendererDiagnostics(window, {
    logger,
    canRetry: () => Boolean(windowRendererTargets.get(window)),
    surface: window === mainWindow ? 'main' : 'workspace-window',
    getLatestWorkload: () => latestRendererWorkloads.get(window.webContents.id),
    hasRecentGpuFailure: () => (
      recentGpuProcessFailureAt > 0
      && Date.now() - recentGpuProcessFailureAt <= RECENT_GPU_FAILURE_WINDOW_MS
    ),
    onProcessGone: (failure) => rendererProcessFailures.set(window.webContents.id, failure),
    ...(smoke ? { onLoadStarted: handleRendererLoadStarted, onLoadStopped: handleRendererLoadStopped } : {}),
    showError: (title, detail, retryable, actions) => (
      showManagedWindowError(window, title, detail, retryable, actions)
    ),
  })
}

async function openTaskWindow(context: TaskWindowContext): Promise<NativeActionResult> {
  if (shuttingDown || !rendererUrl || !workspaceWindowController || explicitQuitRequested) {
    return { success: false, error: '任务中心尚未就绪' }
  }
  await restoreApplicationWindow()
  const target = workspaceWindowController.getMainWindow() as BrowserWindow | undefined
  if (!target || target.isDestroyed()) return { success: false, error: '任务中心尚未就绪' }
  target.webContents.send(DESKTOP_IPC.taskCenterOpenRequested, context)
  logger('ELECTRON_TASK_CENTER_DRAWER_REQUESTED')
  return { success: true }
}

async function openWorkspaceWindow(request: WorkspaceWindowOpenRequest, source?: unknown): Promise<NativeActionResult> {
  if (shuttingDown || !rendererUrl || !workspaceWindowController || explicitQuitRequested) {
    return { success: false, error: '工作区窗口尚未就绪' }
  }
  if (request.detach) {
    if (!(source instanceof BrowserWindow)) return { success: false }
    const bounds = source.getBounds()
    const point = screen.getCursorScreenPoint()
    const margin = 24
    const outside = point.x < bounds.x - margin || point.y < bounds.y - margin
      || point.x >= bounds.x + bounds.width + margin || point.y >= bounds.y + bounds.height + margin
    if (!outside) return { success: false }
  }
  return workspaceWindowController.open(request, source)
}

function getWorkspaceWindowState(window: unknown): WorkspaceWindowStateResult {
  if (!workspaceWindowController) throw new Error('工作区窗口尚未就绪')
  return workspaceWindowController.getWindowState(window)
}

function saveWorkspaceWindowState(window: unknown, snapshot: WorkspaceWindowSnapshot): void {
  if (!workspaceWindowController) throw new Error('工作区窗口尚未就绪')
  workspaceWindowController.saveWindowState(window, snapshot)
}

function buildWorkspaceRendererTarget(
  routeFullPath: string,
  windowId: string,
  role: 'main' | 'workspace',
): string {
  if (!rendererUrl) throw new Error('工作区窗口尚未就绪')
  const target = new URL(routeFullPath, rendererUrl)
  target.searchParams.set('netconsole_host', 'electron')
  if (role === 'workspace') target.searchParams.set('workspace_window', '1')
  target.searchParams.set('workspace_window_id', windowId)
  return target.toString()
}

async function loadStatusPage(
  window: BrowserWindow,
  title: string,
  detail: string,
  retryable = false,
  openMainTasks = false,
  failureActions?: RendererFailureActions,
): Promise<void> {
  const retryNavigation = windowRetryNavigations.get(window)
  retryNavigation?.disarm()
  const statusTheme = desktopTheme
  const statusBackground = resolveDesktopBackgroundColor(statusTheme)
  const statusPanel = statusTheme === 'dark' ? '#18212d' : '#ffffff'
  const statusText = statusTheme === 'dark' ? '#f2f4f7' : '#182230'
  const statusMuted = statusTheme === 'dark' ? '#98a2b3' : '#667085'
  const statusBorder = statusTheme === 'dark' ? '#344054' : '#e4e7ec'
  const statusShadow = statusTheme === 'dark'
    ? '0 14px 38px rgb(0 0 0 / 42%)'
    : '0 14px 38px rgb(7 16 31 / 12%)'
  window.setBackgroundColor(statusBackground)
  const safeRecovery = failureActions?.safeRecovery
    ? `<a href="${MANAGED_RENDERER_SAFE_RECOVERY_ACTION}">安全恢复</a>`
    : ''
  const retry = retryable || failureActions?.directRetry
    ? `<a${safeRecovery ? ' class="secondary"' : ''} href="${MANAGED_RENDERER_RETRY_ACTION}">${safeRecovery ? '直接重试' : '重试'}</a>`
    : ''
  const openLogs = failureActions?.openLogs
    ? `<a class="secondary" href="${MANAGED_RENDERER_OPEN_LOGS_ACTION}">打开日志目录</a>`
    : ''
  const mainTasks = openMainTasks
    ? `<a class="secondary" href="${MANAGED_RENDERER_OPEN_MAIN_TASKS_ACTION}">在主窗口打开任务中心</a>`
    : ''
  const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><title>${escapeHtml(title)}</title><style>body{display:grid;place-items:center;min-height:100vh;margin:0;background:${statusBackground};color:${statusText};font-family:Segoe UI,Microsoft YaHei,sans-serif}main{width:min(620px,calc(100vw - 48px));padding:36px;border:1px solid ${statusBorder};border-radius:14px;background:${statusPanel};text-align:center;box-shadow:${statusShadow}}h1{font-size:22px;margin:0 0 12px}p{color:${statusMuted};line-height:1.7;margin:0 0 18px;white-space:pre-line}.actions{display:flex;justify-content:center;gap:10px;flex-wrap:wrap}a{display:inline-block;padding:8px 18px;border-radius:8px;background:#0078d4;color:#fff;text-decoration:none}.secondary{background:transparent;color:${statusText};border:1px solid ${statusBorder}}</style></head><body><main><h1>${escapeHtml(title)}</h1><p>${escapeHtml(detail)}</p><div class="actions">${safeRecovery}${retry}${openLogs}${mainTasks}</div></main></body></html>`
  const statusPageUrl = `data:text/html;charset=utf-8,${encodeURIComponent(html)}`
  await window.loadURL(statusPageUrl)
  if ((retryable || openMainTasks || failureActions) && !window.isDestroyed()) {
    retryNavigation?.armForStatusPage(statusPageUrl)
  }
}

function handleRendererReady(report: RendererHostReport, sourceWindow: unknown): void {
  const window = resolveManagedDesktopWindow(sourceWindow)
  if (window && !terminalWindowManager?.windows.has(window)) workspaceWindowController?.acceptRendererReport(report, window)
  if ('resolvedTheme' in report) {
    if (window) {
      desktopTheme = report.resolvedTheme
      if (overlayWindows.has(window)) {
        window.setTitleBarOverlay(workspaceTitleBarOverlay(report.resolvedTheme))
      }
      windowDisplayGates.get(window)?.acceptResolvedTheme()
    }
    return
  }
  if (report.phase === 'failed' && window && windowDisplayGates.get(window)?.isWaiting()) {
    void showManagedWindowError(
      window,
      'NetConsole 界面启动失败',
      '界面运行时初始化失败，请检查本机日志后重试。',
      Boolean(windowRendererTargets.get(window)),
    )
  }
  if (window !== mainWindow) return
  if (report.phase === 'mounted') startupTimeline?.mark('renderer.mounted')
  if (report.phase === 'interactive' && report.healthOk) {
    startupTimeline?.mark('desktop.interactive')
    restartTimer ??= setInterval(() => {
      void restartSchedule.tick(
        plannedAt => attemptApplicationRestart('scheduled_restart', plannedAt),
        async plannedAt => {
          logger('ELECTRON_APPLICATION_RESTART_SKIPPED', JSON.stringify({
            planned_at: plannedAt.toISOString(), cause: 'maintenance_window_expired',
          }))
          await recordRestartResult('skipped')
        },
      )
    }, 15_000)
    if (!restartRecoveryReported && Number.isSafeInteger(recoveredRestartStartedAt) && recoveredRestartStartedAt > 0) {
      restartRecoveryReported = true
      void recordRestartResult('recovered')
      logger('ELECTRON_APPLICATION_RESTART_RECOVERED', JSON.stringify({
        result: 'interactive', elapsed_ms: Math.max(0, Date.now() - recoveredRestartStartedAt),
        startup_ms: Math.round(process.uptime() * 1000),
      }))
    }
    const summary = startupTimeline?.performanceSummary()
    if (summary) logger('STARTUP_PERFORMANCE_SUMMARY', JSON.stringify(summary))
    if (process.env.NETCONSOLE_ELECTRON_STARTUP_PROFILE === '1') {
      const processMetrics = app.getAppMetrics().map((metric) => ({
        type: metric.type,
        pid: metric.pid,
        working_set_bytes: metric.memory.workingSetSize * 1024,
        peak_working_set_bytes: metric.memory.peakWorkingSetSize * 1024,
        cpu_percent: metric.cpu.percentCPUUsage,
      }))
      logger('ELECTRON_STARTUP_PROCESS_METRICS', JSON.stringify(processMetrics))
    }
    void logTraySyncDiagnostic(report.siteId)
    if (process.env.NETCONSOLE_ELECTRON_STARTUP_PROFILE === '1') {
      logger('ELECTRON_STARTUP_PROFILE_COMPLETE')
      setTimeout(() => requestExit(0), 250)
    }
  }
  if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST !== '1' || report.phase === 'mounted') return
  if (!smokeMainWindowStartupValidated) {
    if (!validateMainWindowStartupState()) {
      logger('ELECTRON_MAIN_WINDOW_STARTUP_SMOKE_FAILED')
      requestExit(2)
      return
    }
    smokeMainWindowStartupValidated = true
    logger('ELECTRON_MAIN_WINDOW_STARTUP_SMOKE_PASSED')
  }
  logger('ELECTRON_SMOKE_RENDERER_READY', `phase=${report.phase} health_ok=${report.healthOk}`)
  if (smokeStableTimer) clearTimeout(smokeStableTimer)
  if (!report.healthOk || report.phase === 'failed') {
    smokeStableTimer = undefined
    requestExit(2)
    return
  }
  smokeRendererHealthy = true
  if (process.env.NETCONSOLE_ELECTRON_TASK_CENTER_SMOKE === '1') {
    if (smokeStableTimer) {
      clearTimeout(smokeStableTimer)
      smokeStableTimer = undefined
    }
    if (!taskCenterSmokeStarted) {
      taskCenterSmokeStarted = true
      void runTaskCenterSmoke()
    }
    return
  }
  if (process.env.NETCONSOLE_ELECTRON_WORKSPACE_TRAY_SMOKE === '1') {
    if (!workspaceTraySmokeStarted) {
      workspaceTraySmokeStarted = true
      void runWorkspaceTraySmoke()
    }
    return
  }
  scheduleSmokeStableExit()
}

async function logTraySyncDiagnostic(rendererSiteId?: string): Promise<void> {
  const backendSiteContext = await readTraySiteState()
  await trayController?.refreshTraySiteState(backendSiteContext)
  const diagnostic = formatTraySyncDiagnostic({
    backendSiteId: backendSiteContext?.activeSiteId,
    rendererSiteId,
    traySiteId: backendSiteContext?.activeSiteId,
  })
  logger('TRAY_SITE_SYNC_DIAGNOSTIC', diagnostic)
}

function handleRendererWorkload(report: RendererWorkloadReport, sourceWindow: unknown): void {
  const window = resolveManagedDesktopWindow(sourceWindow)
  if (!window || window.isDestroyed()) return
  const webContentsId = window.webContents.id
  latestRendererWorkloads.set(webContentsId, report)
  logger(
    'ELECTRON_RENDERER_WORKLOAD',
    [
      `web_contents_id=${webContentsId}`,
      `surface=${window === mainWindow ? 'main' : 'workspace-window'}`,
      `module=${report.module}`,
      `phase=${report.phase}`,
      `session_id=${report.sessionId ?? 'none'}`,
      `source_file_id=${report.sourceFileId ?? 'none'}`,
      `radio=${report.radio ?? 'none'}`,
      `series_count=${report.seriesCount ?? 'none'}`,
      `point_count=${report.pointCount ?? 'none'}`,
      `metadata_count=${report.metadataCount ?? 'none'}`,
      `conflict_edge_count=${report.conflictEdgeCount ?? 'none'}`,
      `mesh_instances=${report.meshInstanceCount ?? 'none'}`,
      `trackside_caches=${report.tracksideCacheCount ?? 'none'}`,
      `trackside_charts=${report.tracksideChartCount ?? 'none'}`,
      `active_detail_requests=${report.activeDetailRequests ?? 'none'}`,
      `returned_link_points=${report.returnedLinkPoints ?? 'none'}`,
      `returned_frames=${report.returnedFrames ?? 'none'}`,
      `report_revision=${report.reportRevision}`,
    ].join(' '),
  )
  const rendererPid = window.webContents.getOSProcessId()
  const memory = app.getAppMetrics().find((metric) => metric.pid === rendererPid)?.memory
  const meshWindowReports = getAllDesktopWindows()
    .map((candidate) => latestRendererWorkloads.get(candidate.webContents.id))
    .filter((candidate): candidate is RendererWorkloadReport => candidate?.module === 'mesh-analysis')
  const sum = (field: keyof RendererWorkloadReport): number => meshWindowReports.reduce((total, item) => {
    const value = item[field]
    return total + (typeof value === 'number' ? value : 0)
  }, 0)
  logger(
    'MESH_MEMORY_PROFILE',
    [
      `web_contents_id=${webContentsId}`,
      `session_id=${report.sessionId ?? 'none'}`,
      `mesh_tabs=${sum('meshInstanceCount')}`,
      `mesh_windows=${meshWindowReports.length}`,
      `rendered_trackside_charts=${sum('tracksideChartCount')}`,
      `trackside_caches=${sum('tracksideCacheCount')}`,
      `series=${report.seriesCount ?? 0}`,
      `points=${report.pointCount ?? 0}`,
      `metadata=${report.metadataCount ?? 0}`,
      `conflict_edges=${report.conflictEdgeCount ?? 0}`,
      `echarts_instances=${report.echartsInstanceCount ?? 0}`,
      `canvas=${report.canvasCount ?? 0}`,
      `active_session_api=${sum('activeDetailRequests')}`,
      `cache_builds=${report.tracksideCacheBuildCount ?? 0}`,
      `cache_disposes=${report.tracksideCacheDisposeCount ?? 0}`,
      `echarts_inits=${report.chartInitCount ?? 0}`,
      `echarts_disposes=${report.chartDisposeCount ?? 0}`,
      `heap_used_mb=${report.heapUsedBytes == null ? 'unavailable' : (report.heapUsedBytes / 1024 / 1024).toFixed(1)}`,
      'array_buffer_mb=unavailable',
      `private_memory_mb=${memory?.privateBytes == null ? 'unavailable' : (memory.privateBytes / 1024).toFixed(1)}`,
      `resident_set_mb=${memory == null ? 'unavailable' : (memory.workingSetSize / 1024).toFixed(1)}`,
    ].join(' '),
  )
  const recovery = rendererRecoveries.get(webContentsId)
  if (report.phase !== 'echarts-interactive' || !recovery) return
  rendererRecoveries.delete(webContentsId)
  rendererProcessFailures.delete(webContentsId)
  logger(
    'ELECTRON_RENDERER_RECOVERED',
    [
      `previous_reason=${recovery.previousReason}`,
      `module=${recovery.module}`,
      `session_id=${recovery.sessionId ?? 'none'}`,
      `recovery_mode=${recovery.mode}`,
    ].join(' '),
  )
}

function getRendererRecoveryState(sourceWindow: unknown): RendererRecoveryState | null {
  const window = resolveManagedDesktopWindow(sourceWindow)
  if (!window || window.isDestroyed()) return null
  return rendererRecoveries.get(window.webContents.id) ?? null
}

async function runTaskCenterSmoke(): Promise<void> {
  try {
    const result = await openTaskWindow({ module: 'rail' })
    logger(result.success ? 'ELECTRON_TASK_CENTER_SMOKE_PASSED' : 'ELECTRON_TASK_CENTER_SMOKE_FAILED')
    requestExit(result.success ? 0 : 2)
  } catch {
    logger('ELECTRON_TASK_CENTER_SMOKE_FAILED')
    requestExit(2)
  }
}

async function runWorkspaceTraySmoke(): Promise<void> {
  try {
    const created = await openWorkspaceWindow({ routeFullPath: '/', title: 'Dashboard' })
    if (!created.success) throw new Error('workspace window create failed')
    const additional = workspaceWindowController?.getAllManagedWindows()
      .find((window) => window !== mainWindow) as BrowserWindow | undefined
    if (!additional || additional.isDestroyed()) throw new Error('workspace window missing')
    additional.close()
    if (!mainWindow || mainWindow.isDestroyed() || !trayAvailable) {
      throw new Error('tray runtime unavailable')
    }
    mainWindow.unmaximize()
    mainWindow.setSize(1_100, 720)
    const restoredSize = mainWindow.getSize()
    if (mainWindow.isMaximized()) throw new Error('main window could not be restored')
    mainWindow.close()
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 150))
    if (mainWindow.isVisible() || backend?.getStatus().state !== 'ready') {
      throw new Error('close-to-tray did not preserve backend')
    }
    await workspaceWindowController?.showMainWindow()
    if (
      !mainWindow.isVisible()
      || mainWindow.isMaximized()
      || mainWindow.getSize().some((value, index) => value !== restoredSize[index])
    ) {
      throw new Error('tray restore reapplied main window startup state')
    }
    logger('ELECTRON_WORKSPACE_TRAY_SMOKE_PASSED')
    requestExplicitQuit()
  } catch {
    logger('ELECTRON_WORKSPACE_TRAY_SMOKE_FAILED')
    requestExit(2)
  }
}

function validateMainWindowStartupState(): boolean {
  if (!mainWindow || mainWindow.isDestroyed()) return false
  const primaryDisplay = screen.getPrimaryDisplay()
  const currentDisplay = screen.getDisplayMatching(mainWindow.getBounds())
  return (
    mainWindow.isMaximized()
    && !mainWindow.isFullScreen()
    && currentDisplay.id === primaryDisplay.id
  )
}

function scheduleSmokeStableExit(): void {
  if (
    process.env.NETCONSOLE_ELECTRON_TASK_CENTER_SMOKE === '1'
    || process.env.NETCONSOLE_ELECTRON_WORKSPACE_TRAY_SMOKE === '1'
  ) return
  if (!smokeRendererHealthy || smokeRendererLoading || smokeStableTimer) return
  smokeStableTimer = setTimeout(() => {
    logger('ELECTRON_SMOKE_RENDERER_STABLE')
    smokeStableTimer = undefined
    requestExit(0)
  }, 1_500)
}

function handleRendererLoadStarted(): void {
  smokeRendererLoading = true
  if (smokeStableTimer) {
    clearTimeout(smokeStableTimer)
    smokeStableTimer = undefined
    logger('ELECTRON_SMOKE_STABILITY_RESET')
  }
}

function handleRendererLoadStopped(): void {
  smokeRendererLoading = false
  scheduleSmokeStableExit()
}

function startSmokeWatchdog(): void {
  if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST !== '1') return
  if (smokeWatchdogTimer) clearTimeout(smokeWatchdogTimer)
  smokeRendererHealthy = false
  smokeRendererLoading = true
  taskCenterSmokeStarted = false
  workspaceTraySmokeStarted = false
  logger('ELECTRON_SMOKE_WATCHDOG_STARTED')
  smokeWatchdogTimer = setTimeout(() => {
    logger('ELECTRON_SMOKE_WATCHDOG_EXPIRED')
    requestExit(2)
  }, 30_000)
}

function getAllDesktopWindows(): BrowserWindow[] {
  const windows = [
    ...(workspaceWindowController?.getAllManagedWindows() ?? []),
    ...(terminalWindowManager?.windows ?? []),
  ] as BrowserWindow[]
  return [...new Set(windows)]
}

function resolveManagedDesktopWindow(value: unknown): BrowserWindow | undefined {
  return getAllDesktopWindows().find((window) => window === value)
}

function handleVisibleBusinessWindowCount(count: number): void {
  trayController?.updateContext({ visibleWindowCount: count })
}

function getCloseToTrayState(): CloseToTrayState {
  return { enabled: closeToTrayEnabled, available: trayAvailable }
}

async function updateCloseToTrayEnabled(enabled: boolean): Promise<CloseToTrayState> {
  closeToTrayEnabled = enabled
  await uiPreferenceStore?.set('desktop.close-to-tray', enabled)
  const state = getCloseToTrayState()
  trayController?.updateContext({ closeToTrayEnabled: enabled })
  for (const window of getAllDesktopWindows()) {
    if (!window.isDestroyed()) window.webContents.send(DESKTOP_IPC.closeToTrayChanged, state)
  }
  if (!enabled && (workspaceWindowController?.countVisibleBusinessWindows() ?? 0) === 0) {
    requestExit(0)
  }
  return state
}

async function restoreApplicationWindow(): Promise<void> {
  if (shuttingDown) return
  try {
    await workspaceWindowController?.showMainWindow()
  } catch {
    const fallback = workspaceWindowController?.getMostRecentlyFocusedWindow() as BrowserWindow | undefined
    if (!fallback || fallback.isDestroyed()) return
    if (fallback.isMinimized()) fallback.restore()
    if (!fallback.isVisible()) fallback.show()
    fallback.focus()
  }
}

function requestExplicitQuit(): void {
  if (explicitQuitRequested && shutdownPromise) return
  explicitQuitRequested = true
  logger('ELECTRON_TRAY_EXPLICIT_QUIT')
  requestExit(0)
}

function requestExit(code: number): void {
  requestedExitCode = Math.max(requestedExitCode, code)
  beginShutdownAndExit()
}

function beginShutdownAndExit(): void {
  if (shutdownPromise) return
  shuttingDown = true
  shutdownStartedAt = process.hrtime.bigint()
  logger('ELECTRON_SHUTDOWN_REQUESTED', `source=${explicitQuitRequested ? 'tray' : 'system'}`)
  for (const window of getAllDesktopWindows()) {
    if (window !== mainWindow && !window.isDestroyed()) window.close()
  }
  if (!integerRuntimeStartup && mainWindow && !mainWindow.isDestroyed()) {
    shutdownProgressPage = new ShutdownProgressPage({
      window: mainWindow,
      isDark: () => desktopTheme === 'dark',
    })
    void shutdownProgressPage.load().then(() => {
      if (!mainWindow || mainWindow.isDestroyed()) return
      if (!mainWindow.isVisible()) mainWindow.show()
      mainWindow.focus()
    })
  }
  const restart = plannedApplicationRestart
  shutdownPromise = shutdown(restart).then(async (complete) => {
    plannedApplicationRestart = undefined
    if (restart) {
      // The replacement marks success only after confirming Renderer health.
      await recordRestartResult('failed', new Date(restart.startedAt))
      logger('ELECTRON_APPLICATION_RESTART_STOPPED', JSON.stringify({
        result: complete && requestedExitCode === 0 ? 'stopped' : 'failed',
        reason: restart.reason, elapsed_ms: Date.now() - restart.startedAt,
      }))
      if (complete && requestedExitCode === 0) {
        try {
          if (!app.isPackaged && process.env.NETCONSOLE_ELECTRON_DEV_SUPERVISOR === '1') {
            requestedExitCode = developmentRestartExitCode
          } else {
            app.relaunch({ args: [
              ...process.argv.slice(1).filter(arg => !arg.startsWith(restartLaunchArgument)),
              restartLaunchArgument + restart.startedAt,
            ] })
          }
        } catch {
          logger('ELECTRON_APPLICATION_RELAUNCH_FAILED', 'reason=relaunch_failed')
          requestedExitCode = 1
        }
      }
      await flushShutdownLogs()
    }
    if (!complete) {
      shutdownPromise = undefined
      return
    }
    allowQuit = true
    traceSmoke('EXIT_REQUESTED')
    app.exit(requestedExitCode)
    traceSmoke('EXIT_RETURNED')
  })
}

async function shutdown(restart?: BackendRestartShutdown): Promise<boolean> {
  runtimeResourceMonitor?.stop()
  runtimeResourceMonitor = undefined
  if (restartTimer) clearInterval(restartTimer)
  restartTimer = undefined
  if (smokeWatchdogTimer) clearTimeout(smokeWatchdogTimer)
  if (smokeStableTimer) clearTimeout(smokeStableTimer)
  smokeWatchdogTimer = undefined
  smokeStableTimer = undefined
  smokeRendererHealthy = false
  smokeRendererLoading = false
  smokeMainWindowStartupValidated = false
  logger('ELECTRON_SHUTDOWN_STARTED')
  shutdownProgressPage?.update('blocking_new_work', '正在停止新的后台任务')
  logger('ELECTRON_SHUTDOWN_STAGE', 'stage=blocking_new_work')
  traceSmoke('SHUTDOWN_STARTED')
  let backendStopped = false
  let exitWithUnconfirmedDrain = false
  try {
    taskNotificationController = undefined
    workspaceWindowController?.flush()
  } catch {
    requestedExitCode = Math.max(requestedExitCode, 1)
  }
  try {
    logger('ELECTRON_SHUTDOWN_STAGE', 'stage=draining_downloads')
    shutdownProgressPage?.update('draining_downloads', '正在结束文件保存')
    await desktopIpc?.shutdown()
    logger('ELECTRON_DOWNLOADS_STOPPED')
    traceSmoke('DOWNLOADS_STOPPED')
  } catch {
    requestedExitCode = Math.max(requestedExitCode, 1)
  }
  try {
    logger('ELECTRON_SHUTDOWN_STAGE', 'stage=stopping_backend')
    shutdownProgressPage?.update('stopping_backend', '正在停止本地核心服务')
    const managedBackends = new Set([
      ...(backend ? [backend] : []),
      ...retiringBackends,
    ])
    if (integerRuntimeSession) {
      await integerRuntimeSession.stop()
      integerRuntimeSession = undefined
      logger('ELECTRON_V2_INTEGER_TEST_WINDOW_STOPPED')
    }
    const restartShutdown = restart ? { ticket: restart.ticket, reason: restart.reason } : undefined
    const managers = [...managedBackends]
    const stops = managers.map((value) => value.stop(value === backend ? restartShutdown : undefined))
    if (restart) {
      await Promise.all(stops)
    } else {
      const outcomes = await Promise.allSettled(stops)
      const failed = managers.filter((_, index) => outcomes[index].status === 'rejected')
      exitWithUnconfirmedDrain = failed.length > 0
        && failed.every(value => value.hasExitedAfterUnconfirmedDrain())
        && !managers.some(value => value.isOwnedProcessAlive())
      if (failed.length && !exitWithUnconfirmedDrain) {
        throw new Error('owned backend shutdown was not confirmed')
      }
    }
    if (managers.some((value) => value.isOwnedProcessAlive())) {
      throw new Error('owned backend process is still alive')
    }
    if (!exitWithUnconfirmedDrain) {
      retiringBackends.clear()
      backendStopped = true
      logger('ELECTRON_BACKEND_STOPPED')
      traceSmoke('BACKEND_STOPPED')
      shutdownProgressPage?.update('backend_stopped', '本地核心服务已停止')
    }
  } catch {
    // BackendManager has already moved to the failed state and logged the reason.
    requestedExitCode = Math.max(requestedExitCode, 1)
  }
  if (exitWithUnconfirmedDrain) {
    requestedExitCode = Math.max(requestedExitCode, 1)
    logger('ELECTRON_SHUTDOWN_INCOMPLETE', 'backend_alive=false drain=unconfirmed')
    shutdownProgressPage?.update('shutdown_incomplete', '后台进程已退出，但未能确认采集数据已安全保存。')
    await flushShutdownLogs()
    try {
      const options = {
        type: 'warning' as const,
        title: 'NetConsole 未能确认安全退出',
        message: '后台进程已退出，但未能确认采集数据已安全保存。',
        detail: '退出后请查看诊断日志，核对最后一次采集。',
        buttons: ['暂不退出', '仍然退出'],
        defaultId: 0,
        cancelId: 0,
        noLink: true,
      }
      const { response } = mainWindow && !mainWindow.isDestroyed()
        ? await dialog.showMessageBox(mainWindow, options) : await dialog.showMessageBox(options)
      if (response !== 1) return false
    } catch {
      logger('ELECTRON_SHUTDOWN_CONFIRMATION_UNAVAILABLE')
      return false
    }
    retiringBackends.clear()
  } else if (!backendStopped) {
    const backendAlive = backend?.isOwnedProcessAlive() === true
      || [...retiringBackends].some((value) => value.isOwnedProcessAlive())
    if (backendAlive) logger('ELECTRON_BACKEND_PROCESS_STILL_ALIVE')
    const detail = `backend_alive=${backendAlive}`
    logger('ELECTRON_SHUTDOWN_INCOMPLETE', detail)
    shutdownProgressPage?.update(
      'shutdown_incomplete',
      `后台服务尚未完成清退（${detail}），请查看日志并重试退出。`,
    )
    await flushShutdownLogs()
    return false
  }
  logger('ELECTRON_SHUTDOWN_STAGE', 'stage=finalizing_windows')
  shutdownProgressPage?.update('finalizing_windows', '正在完成退出')
  workspaceWindowController?.closeAllForQuit()
  for (const window of terminalWindowManager?.windows ?? []) if (!window.isDestroyed()) window.destroy()
  trayController?.dispose()
  const preCompleteLogFlush = await flushShutdownLogs()
  workspaceWindowController?.dispose()
  workspaceWindowController = undefined
  trayController = undefined
  pathRegistry.clear()
  if (preCompleteLogFlush === false) {
    requestedExitCode = Math.max(requestedExitCode, 1)
    logger('ELECTRON_SHUTDOWN_LOG_FLUSH_TIMEOUT')
  } else {
    logger(
      exitWithUnconfirmedDrain ? 'ELECTRON_EXIT_WITH_UNCONFIRMED_DRAIN' : 'ELECTRON_SHUTDOWN_COMPLETE',
      `elapsed_ms=${Math.round(Number(process.hrtime.bigint() - (shutdownStartedAt ?? process.hrtime.bigint())) / 1_000_000)}`,
    )
    if ((await flushShutdownLogs()) === false) requestedExitCode = Math.max(requestedExitCode, 1)
  }
  if (!exitWithUnconfirmedDrain) shutdownProgressPage?.update('complete', '退出完成')
  shutdownProgressPage?.dispose()
  shutdownProgressPage = undefined
  return true
}

async function flushShutdownLogs(): Promise<boolean | undefined> {
  return managedLogger?.flush()
}

function traceSmoke(event: string): void {
  if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') {
    process.stderr.write(`[netconsole-smoke] ${event}\n`)
  }
}

function assertElectronStoragePaths(): void {
  const expected: Array<[string, string]> = [
    ['userData', desktopStorageContext.userDataRoot],
    ['sessionData', desktopStorageContext.sessionDataRoot],
    ['cache', desktopStorageContext.cacheRoot],
    ['logs', desktopStorageContext.logsRoot],
    ['crashDumps', desktopStorageContext.crashDumpsRoot],
    ['temp', desktopStorageContext.tempRoot],
  ]
  const pathProvider = app as unknown as { getPath: (name: string) => string }
  for (const [name, target] of expected) {
    if (resolve(pathProvider.getPath(name)) !== resolve(target)) {
      throw new Error(`Electron ${name} 路径未重定向到统一数据根。`)
    }
  }
}

async function handleFatalStartup(cause: unknown): Promise<void> {
  if (!mainWindow) {
    Menu.setApplicationMenu(null)
    mainWindow = createMainWindow(false)
    await loadStatusPage(
      mainWindow,
      'NetConsole 启动失败',
      cause instanceof Error ? cause.message : 'Electron Desktop 初始化失败。',
    )
    mainWindow.show()
  }
  if (process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1') requestExit(2)
}

function armRendererThemeDisplay(window: BrowserWindow): void {
  windowRetryNavigations.get(window)?.disarm()
  windowErrorCoordinators.get(window)?.reset()
  windowDisplayGates.get(window)?.arm()
}

async function retryManagedRenderer(
  window: BrowserWindow,
  recoveryMode: RendererRecoveryState['mode'] = 'normal',
): Promise<void> {
  const failure = rendererProcessFailures.get(window.webContents.id)
  const workload = failure?.workload
  let target = windowRendererTargets.get(window)
  if (workload?.module === 'mesh-analysis' && failure?.actions.safeRecovery) {
    rendererRecoveries.set(window.webContents.id, {
      mode: recoveryMode,
      previousReason: failure.reason,
      module: 'mesh-analysis',
      route: '/rail-transit/mesh-analysis',
      ...(workload.sessionId ? { sessionId: workload.sessionId } : {}),
      ...(workload.sourceFileId == null ? {} : { sourceFileId: workload.sourceFileId }),
      ...(workload.radio === undefined ? {} : { radio: workload.radio }),
    })
    target = new URL('/rail-transit/mesh-analysis', rendererUrl).toString()
    rememberManagedRendererTarget(window, target)
    logger(
      'ELECTRON_RENDERER_RECOVERY_STARTED',
      `mode=${recoveryMode} reason=${failure.reason} module=mesh-analysis session_id=${workload.sessionId ?? 'none'}`,
    )
  }
  if (
    window.isDestroyed()
    || !target
    || !isAllowedNavigation(target, [...rendererOrigins])
  ) {
    logger('ELECTRON_RENDERER_RETRY_REJECTED')
    return
  }
  logger('ELECTRON_RENDERER_RETRY_STARTED')
  armRendererThemeDisplay(window)
  try {
    await window.loadURL(target)
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : String(cause)
    if (/ERR_ABORTED/.test(message)) {
      logger('ELECTRON_RENDERER_RETRY_SUPERSEDED')
      return
    }
    logger(
      'ELECTRON_RENDERER_RETRY_NAVIGATION_FAILED',
      `type=${cause instanceof Error ? cause.name : 'unknown'}`,
    )
    await showManagedWindowError(
      window,
      'NetConsole 界面加载失败',
      '界面资源加载失败，请检查本机日志后重试。',
      true,
    )
  }
}

async function openElectronLogs(): Promise<void> {
  const result = await shell.openPath(app.getPath('logs'))
  logger(result ? 'ELECTRON_RENDERER_LOGS_OPEN_FAILED' : 'ELECTRON_RENDERER_LOGS_OPENED')
}

async function openTasksInMainWindow(): Promise<void> {
  if (!mainWindow || mainWindow.isDestroyed() || !rendererUrl) return
  const target = new URL('/tasks', rendererUrl).toString()
  rememberManagedRendererTarget(mainWindow, target)
  armRendererThemeDisplay(mainWindow)
  await mainWindow.loadURL(target)
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.focus()
}

function rememberManagedRendererTarget(window: BrowserWindow, target: string): void {
  if (!isAllowedNavigation(target, [...rendererOrigins])) {
    throw new Error('managed Renderer target is not trusted')
  }
  windowRendererTargets.set(window, target)
}

async function showManagedWindowError(
  window: BrowserWindow,
  title: string,
  detail: string,
  retryable = false,
  failureActions?: RendererFailureActions,
): Promise<void> {
  const coordinator = windowErrorCoordinators.get(window)
  const show = async () => {
    const render = () => loadStatusPage(window, title, detail, retryable, false, failureActions)
    const gate = windowDisplayGates.get(window)
    if (gate?.isWaiting()) {
      await gate.revealFallback('renderer-failed', render)
      return
    }
    await render()
    if (!window.isDestroyed() && !window.isVisible()) window.show()
  }
  if (coordinator) {
    await coordinator.show(show)
  } else {
    await show()
  }
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[character] ?? character)
}

app.on('child-process-gone', (_event, details) => {
  const diagnostic = buildChildProcessGoneDiagnostic(details)
  if (diagnostic.event === 'ELECTRON_GPU_PROCESS_GONE') recentGpuProcessFailureAt = Date.now()
  logger(diagnostic.event, diagnostic.detail)
})
