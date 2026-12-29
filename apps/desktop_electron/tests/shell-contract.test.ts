import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const source = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'main', 'index.ts'),
  'utf8',
)
const persistentCatalogSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'main', 'persistent-catalog-entry.ts'),
  'utf8',
)
const persistentCatalogLaunchSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'persistent-catalog-launch.mjs'),
  'utf8',
)
const brandingSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'main', 'branding.ts'),
  'utf8',
)
const displayGateSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'main', 'renderer-theme-display-gate.ts'),
  'utf8',
)
const devSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'dev.mjs'),
  'utf8',
)
const devRuntimeSource = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'dev-runtime.mjs'),
  'utf8',
)

describe('Electron shell product contract', () => {
  it('exposes configuration-save and device diagnostic schema upgrades through the Product menu', () => {
    expect(persistentCatalogLaunchSource).toContain('config_save_force_schema_upgrade')
    expect(persistentCatalogLaunchSource).toContain("'CONFIG_SAVE_FORCE_SCHEMA_V1'")
    expect(persistentCatalogSource).toContain("[owned.prepareConfigSaveForceSchemaUpgrade, '设备配置保存']")
    expect(persistentCatalogSource).toContain("[owned.prepareDeviceDiagnosticSchemaUpgrade, '设备诊断与软件版本']")
  })

  it('isolates the packaged V2 smoke operator profile and exits at first run', () => {
    expect(persistentCatalogSource).toContain("process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'")
    expect(persistentCatalogSource).toContain('resolveDesktopStorageContext(process.env).runtimeRoot')
    expect(persistentCatalogSource).toContain('NETCONSOLE_V2_PRODUCT_FIRST_RUN_READY')
    expect(persistentCatalogSource).toContain("join(approved.operatorDirectory,'catalog-runtime')")
  })

  it('uses the frozen V2 Backend and the isolated V2 Electron profile for package smoke', () => {
    const packageSmokeSource = readFileSync(
      resolve(dirname(fileURLToPath(import.meta.url)), '..', 'scripts', 'package-smoke.mjs'),
      'utf8',
    )
    expect(packageSmokeSource).toContain('NETCONSOLE_V2_PRODUCT_FIRST_RUN_READY')
    expect(packageSmokeSource).toContain('validateFrozenV2Backend(smokeRoot)')
    expect(packageSmokeSource).toContain("NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0'")
    expect(packageSmokeSource).toContain('NETCONSOLE_DATA_ROOT: smokeDataRoot')
    expect(persistentCatalogSource).toContain("join(app.getPath('appData'), 'NetConsole-V2-Operator')")
  })

  it('requires an existing absolute explicit isolated data root and preserves it on exit', () => {
    expect(devSource).toContain("import { dirname, isAbsolute, relative, resolve, sep } from 'node:path'")
    expect(devSource).toContain('isolatedDataArgument >= 0 && (!explicitIsolatedDataRoot || !isAbsolute(explicitIsolatedDataRoot))')
    expect(devRuntimeSource).toContain('Explicit isolated test data root must already exist as a directory')
    expect(devSource).toContain('explicitIsolatedDataRoot ? null : isolatedRuntime')
    expect(devSource).toContain('explicit data root will be preserved')
  })

  it('allows startup profiling only against an explicitly selected real-data site', () => {
    expect(devSource).toContain("process.argv.includes('--profile-startup')")
    expect(devSource).toContain('--profile-startup requires --real-dev with an isolated DataRoot')
    expect(devSource).toContain('--profile-startup requires an explicit isolated NETCONSOLE_DEV_REAL_DATA_ROOT')
    expect(devSource).toContain('isProtectedDataRoot(realDevDataRoot)')
    expect(devSource).toContain('NetConsoleData-dev')
    expect(devSource).toContain('NETCONSOLE_DEV_REAL_SITE_ID')
    expect(devSource).toContain("NETCONSOLE_ELECTRON_STARTUP_PROFILE: '1'")
    expect(source).toContain("logger('ELECTRON_STARTUP_PROFILE_COMPLETE')")
  })

  it('connects real-data Electron playback to the read-only Ground archive root', () => {
    expect(devSource).toContain('NETCONSOLE_GROUND_ARCHIVE_ROOT: realDevDataRoot')
    expect(devSource).toContain("NETCONSOLE_SITE_DATA_MODE: 'read_only'")
    expect(devSource).toContain("NETCONSOLE_COLLECTION_MODE: 'disabled'")
  })

  it('keeps renderer loading and reload visibility changes from requesting application exit', () => {
    const start = source.indexOf('function handleVisibleBusinessWindowCount(')
    const end = source.indexOf('function getCloseToTrayState(', start)
    const visibilityHandler = source.slice(start, end)
    expect(start).toBeGreaterThan(0)
    expect(visibilityHandler).toContain('visibleWindowCount: count')
    expect(visibilityHandler).not.toContain('requestExit(')
    expect(source).toContain("app.on('window-all-closed'")
  })

  it('uses the branded product title, icon, and hides the default menu unless development opts in', () => {
    expect(brandingSource).toContain("NETCONSOLE_WINDOW_TITLE = 'NetConsole'")
    expect(brandingSource).not.toContain('NETCONSOLE_TASK_WINDOW_TITLE')
    expect(brandingSource).toContain("resolve(context.resourcesPath, 'branding', 'netconsole.ico')")
    expect(brandingSource).toContain("resolve(context.appPath, '..', '..', 'resources', 'branding', 'netconsole.ico')")
    expect(source).toContain('title = NETCONSOLE_WINDOW_TITLE')
    expect(source).toContain('title,')
    expect(source).toContain('icon: resolveDesktopIconPath')
    expect(source).toContain("window.on('page-title-updated'")
    expect(source).toContain('event.preventDefault()')
    expect(source).toContain('setManagedWindowTitle(window, title)')
    expect(source).not.toContain('NETCONSOLE_TASK_WINDOW_TITLE')
    expect(source).not.toContain("title: 'NetConsole'")
    expect(source).not.toContain("window.setTitle('NetConsole 任务中心')")
    expect(source).toContain('autoHideMenuBar: !developmentMenu')
    expect(source).toContain('Menu.setApplicationMenu(null)')
    expect(source).toContain('isDevelopmentMenuEnabled(config.devServerUrl)')
    expect(source).toContain("logger('ELECTRON_UNMANAGED_DOWNLOAD_BLOCKED')")
  })

  it('handles DataRoot configuration failures after app readiness with a recovery dialog', () => {
    expect(source).toContain('desktopStartupConfigurationError')
    expect(source).toContain('showDesktopStartupConfigurationError')
    expect(source).toContain('NetConsole 启动配置未完成')
    expect(source).toContain('app.whenReady().then(async () =>')
    expect(source).toContain('formatDesktopDataRootConfigurationError')
  })

  it('starts the smoke watchdog before awaiting the renderer navigation', () => {
    expect(source.indexOf('startSmokeWatchdog()')).toBeLessThan(
      source.indexOf('void rendererWindow.loadURL(mainRendererTarget)'),
    )
    expect(source).toContain("logger('ELECTRON_SMOKE_WATCHDOG_EXPIRED')")
    expect(source).toContain("logger('ELECTRON_SMOKE_RENDERER_STABLE')")
    expect(source).toContain("logger('ELECTRON_SMOKE_STABILITY_RESET')")
    const backendStopped = source.indexOf("logger('ELECTRON_BACKEND_STOPPED')")
    const finalizing = source.indexOf("logger('ELECTRON_SHUTDOWN_STAGE', 'stage=finalizing_windows')")
    const firstLoggerFlush = source.indexOf('const preCompleteLogFlush = await flushShutdownLogs()')
    const shutdownComplete = source.indexOf("'ELECTRON_SHUTDOWN_COMPLETE'")
    expect(backendStopped).toBeGreaterThanOrEqual(0)
    expect(finalizing).toBeGreaterThan(backendStopped)
    expect(firstLoggerFlush).toBeGreaterThan(finalizing)
    expect(shutdownComplete).toBeGreaterThan(firstLoggerFlush)
    expect(source).toContain('function beginShutdownAndExit(): void')
    expect(source).toContain("app.on('window-all-closed'")
    expect(source).toContain('if (trayAvailable && closeToTrayEnabled && !explicitQuitRequested) return')
    expect(source).toContain('async function refreshTraySiteState')
    const confirmedShutdown = source.indexOf('shutdown(restart).then')
    const relaunch = source.indexOf('app.relaunch({ args:')
    expect(confirmedShutdown).toBeGreaterThan(-1)
    expect(relaunch).toBeGreaterThan(confirmedShutdown)
    expect(source.slice(confirmedShutdown, relaunch)).toContain('complete && requestedExitCode === 0')
    expect(source).toContain('runtime_mode: desktopRuntimeMode')
    expect(source).toContain('workspaceWindowController?.closeAllForQuit()')
    expect(source).not.toContain('process.exit(requestedExitCode)')
    expect(source).toContain("logger('ELECTRON_BACKEND_PROCESS_STILL_ALIVE')")
    expect(source).toContain("logger('ELECTRON_SHUTDOWN_INCOMPLETE'")
    expect(source).toContain('后台服务尚未完成清退')
    expect(source).toContain('请查看日志并重试退出')
    expect(source).toContain('if (!complete) {')
    expect(source).toContain('shutdownPromise = undefined')
    expect(source.lastIndexOf('allowQuit = true')).toBeGreaterThan(
      source.indexOf('shutdownPromise = shutdown().then((complete)'),
    )
  })

  it('uses a dark startup surface and the resolved application theme for subsequent status pages', () => {
    expect(source).toContain('show: false')
    expect(source).toContain('frame: true')
    expect(source).toContain('fullscreen: false')
    expect(source).toContain("let desktopTheme: DesktopResolvedTheme = 'dark'")
    expect(source).toContain('isDark: () => true')
    const statusPage = source.slice(source.indexOf('async function loadStatusPage'), source.indexOf('function handleRendererReady'))
    expect(statusPage).toContain('const statusTheme = desktopTheme')
    expect(statusPage).toContain('window.setBackgroundColor(statusBackground)')
    expect(source).toContain("isDark: () => desktopTheme === 'dark'")
    const themeReportStart = source.lastIndexOf("if ('resolvedTheme' in report)")
    const themeReport = source.slice(themeReportStart, source.indexOf("if (report.phase === 'failed'", themeReportStart))
    expect(themeReport).toContain('desktopTheme = report.resolvedTheme')
    expect(themeReport.indexOf('desktopTheme = report.resolvedTheme')).toBeLessThan(
      themeReport.indexOf('windowDisplayGates.get(window)?.acceptResolvedTheme()'),
    )
    expect(source).toContain('armRendererThemeDisplay(rendererWindow)')
    expect(source).toContain("windowDisplayGates.get(window)?.acceptResolvedTheme()")
    expect(displayGateSource).toContain('if (this.window.isVisible?.()) this.window.hide()')
    expect(source).toContain('installMainWindowStartup(')
    expect(source).toContain('screen.getPrimaryDisplay().workArea')
    expect(source).toContain('validateMainWindowStartupState()')
    expect(source).toContain('!mainWindow.isFullScreen()')
    expect(source).toContain('currentDisplay.id === primaryDisplay.id')
    expect(source).not.toMatch(/startupTimeline\.mark\('electron\.loading_view_shown'\)\r?\n\s+mainWindow\.show\(\)/)
    expect(source.indexOf("startupTimeline.mark('electron.loading_view_shown')")).toBeLessThan(
      source.indexOf('const runtime = await startBackendWithSiteRecovery(backend, mainWindow, config.dataRoot)'),
    )
    expect(source.indexOf('armRendererThemeDisplay(rendererWindow)')).toBeLessThan(
      source.indexOf('void rendererWindow.loadURL(mainRendererTarget)'),
    )
  })

  it('retries a fallback only through the Main-managed renderer target', () => {
    const retrySource = source.slice(
      source.indexOf('async function retryManagedRenderer'),
      source.indexOf('async function showManagedWindowError'),
    )
    expect(source).toContain('MANAGED_RENDERER_RETRY_ACTION')
    expect(source).not.toContain('href="${escapeHtml(retryUrl)}"')
    expect(source).toContain('rememberManagedRendererTarget(mainWindow, mainRendererTarget)')
    expect(source).toContain('prepareNavigation: (window, target) => {')
    expect(source).toContain('const windowRendererTargets = new WeakMap<BrowserWindow, string>()')
    expect(source.indexOf('rememberManagedRendererTarget(mainWindow, mainRendererTarget)')).toBeLessThan(
      source.indexOf('void rendererWindow.loadURL(mainRendererTarget)'),
    )
    expect(retrySource).toContain('let target = windowRendererTargets.get(window)')
    expect(retrySource).toContain('isAllowedNavigation(target, [...rendererOrigins])')
    expect(retrySource.indexOf('armRendererThemeDisplay(window)')).toBeLessThan(
      retrySource.indexOf('await window.loadURL(target)'),
    )
    expect(retrySource).not.toContain('window.loadURL(rendererUrl)')
  })

  it('cleans up the dev server for either Electron child completion event', () => {
    expect(devSource).toContain("electron.once('exit', finish)")
    expect(devSource).toContain("electron.once('close', finish)")
  })

  it('can be launched directly without a global pnpm command', () => {
    expect(devSource).not.toContain('npm_execpath')
    expect(devSource).toContain("require.resolve('typescript/package.json')")
    expect(devSource).toContain('Electron main/preload build')
    expect(devSource).toContain('delete electronEnv.ELECTRON_RUN_AS_NODE')
    expect(devSource).toContain("process.env.NETCONSOLE_ELECTRON_SMOKE_TEST === '1'")
  })

  it('keeps Codex backend coordinates identical for persistent and isolated development', () => {
    expect(devSource).toContain('resolveCodexBackendPort(process.env.NETCONSOLE_DEV_BACKEND_PORT)')
    expect(devSource).toContain('resolveCodexSessionToken(process.env.NETCONSOLE_DEV_SESSION_TOKEN)')
    expect(devSource).toContain("NETCONSOLE_DEV_BACKEND_PORT: String(codexBackendPort)")
    expect(devSource).toContain("NETCONSOLE_DEV_SESSION_TOKEN: codexSessionToken")
    const isolatedBlock = devSource.slice(
      devSource.indexOf('...(isolated ? {'),
      devSource.indexOf('...(codex ? {', devSource.indexOf('...(isolated ? {')),
    )
    expect(isolatedBlock).not.toContain('NETCONSOLE_DEV_BACKEND_PORT')
    expect(isolatedBlock).not.toContain('NETCONSOLE_DEV_SESSION_TOKEN')
  })

  it('warms the renderer entry before Electron starts', () => {
    expect(devSource).toContain("process.stdout.write('Vite process started\\n')")
    expect(devSource).toContain("process.stdout.write('Vite HTTP ready\\n')")
    expect(devSource).toContain("process.stdout.write('Vite warmup ready\\n')")
    expect(devSource).toContain('await warmRendererModules()')
    expect(devSource.indexOf('await waitForVite(vite)')).toBeLessThan(
      devSource.indexOf("process.stdout.write('Electron starting\\n')"),
    )
  })

  it('opens the task center in the main renderer without creating a dedicated BrowserWindow', () => {
    const taskCenterSource = source.slice(
      source.indexOf('async function openTaskWindow'),
      source.indexOf('async function openWorkspaceWindow'),
    )
    expect(source).not.toContain('let taskWindow: BrowserWindow | undefined')
    expect(source).not.toContain("url.searchParams.set('task_window', '1')")
    expect(source).not.toContain('new TaskWindowController')
    expect(taskCenterSource).toContain('await restoreApplicationWindow()')
    expect(taskCenterSource).toContain('workspaceWindowController.getMainWindow()')
    expect(taskCenterSource).toContain('target.webContents.send(DESKTOP_IPC.taskCenterOpenRequested, context)')
    expect(source).toContain('for (const window of getAllDesktopWindows())')
    expect(source).toContain("error: '本地后端不可用'")
  })

  it('restores an existing process window without reapplying startup maximization', () => {
    const restoreSource = source.slice(
      source.indexOf('async function restoreApplicationWindow'),
      source.indexOf('function requestExplicitQuit'),
    )
    expect(restoreSource).not.toContain('.maximize()')
    expect(restoreSource).toContain('workspaceWindowController?.showMainWindow()')
    expect(source).toContain("throw new Error('tray restore reapplied main window startup state')")
  })

  it('blocks business actions once shutdown starts and handles Windows session end', () => {
    const taskSource = source.slice(
      source.indexOf('async function openTaskWindow'),
      source.indexOf('async function openWorkspaceWindow'),
    )
    const workspaceSource = source.slice(
      source.indexOf('async function openWorkspaceWindow'),
      source.indexOf('function getWorkspaceWindowState'),
    )
    const switchSource = source.slice(
      source.indexOf('async function requestTraySiteSwitch'),
      source.indexOf('async function refreshTraySiteState'),
    )
    expect(taskSource).toContain('shuttingDown')
    expect(workspaceSource).toContain('shuttingDown')
    expect(switchSource).toContain('shuttingDown')
    expect(source).toContain(";(event as { preventDefault?: () => void }).preventDefault?.()")
    expect(source).toContain("logger('ELECTRON_SECOND_INSTANCE_IGNORED', 'reason=shutdown_in_progress')")
  })
})
