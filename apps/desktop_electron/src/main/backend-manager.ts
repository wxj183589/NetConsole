import { spawn as spawnChild } from 'node:child_process'
import type { SpawnOptionsWithoutStdio } from 'node:child_process'
import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { EventEmitter } from 'node:events'
import { delimiter, dirname, isAbsolute, resolve } from 'node:path'
import type { Readable, Writable } from 'node:stream'

import {
  DESKTOP_SESSION_HEADER,
  type BackendStatus,
} from '../shared/bridge'
import { redactSensitiveText, type DesktopLogger } from './logger'
import type { StartupMilestone } from './startup-timeline'
import type { DesktopStorageMode } from './development-data-root'

export interface BackendRuntimeInfo {
  baseUrl: string
  apiToken: string
}

export class BackendActiveSiteStartupError extends Error {
  constructor(message: string, readonly recoverySites: ReadonlyArray<{ siteId: string; displayName: string }>) {
    super(message)
  }
}

export interface BackendRestartReservation {
  ticket: string
  ready: boolean
  reason: string
  activity: Record<string, number | boolean>
}

export interface BackendRestartShutdown {
  ticket: string
  reason: 'scheduled_restart' | 'manual_restart'
}

interface BackendBuildIdentity {
  status?: unknown
  build_id?: unknown
  backend_commit?: unknown
  frontend_commit?: unknown
  edition?: unknown
  packaged_dirty?: unknown
  build_timestamp?: unknown
}

export interface BackendStartupProgress {
  stage: string
  elapsedMs: number
  pid?: number
}

export interface BackendShutdownProgress {
  phase: string
  activeTasks?: number
  activeWorkers?: number
}

export interface BackendShutdownComponentTrace {
  componentName: string
  status: string
  phase: string
  shutdownDurationMs?: number
  activeTasks?: number
  activeWorkers?: number
  activeConnections?: number
  activeThreads?: number
  activeSockets?: number
  activeProcesses?: number
  pendingTransactions?: number
  failureReason?: string
}

export interface ManagedChildProcess extends EventEmitter {
  pid?: number
  stdin: Writable
  stdout: Readable
  stderr: Readable
  exitCode: number | null
  kill(signal?: NodeJS.Signals | number): boolean
}

export type SpawnProcess = (
  command: string,
  args: string[],
  options: SpawnOptionsWithoutStdio,
) => ManagedChildProcess

export interface PythonBackendManagerOptions {
  executable: string
  argumentsPrefix: string[]
  projectRoot: string
  dataRoot: string
  activeSiteId?: string
  activeSiteMode?: 'startup_hint' | 'authorized_switch'
  warmHandoffOwnerId?: string
  runtimeMode: 'desktop-development' | 'desktop-packaged'
  storageMode?: DesktopStorageMode
  pythonPath?: string
  rendererOrigin?: string
  startupTimeoutMs?: number
  startupHardTimeoutMs?: number
  /** Timeout waiting for the runtime to acknowledge shutdown (3-5s in production). */
  shutdownAckTimeoutMs?: number
  /** Timeout waiting for FastAPI lifespan/task drain to complete. */
  shutdownGracefulTimeoutMs?: number
  /** Timeout for each OS process-exit observation/escalation step. */
  processExitTimeoutMs?: number
  /** Minimum OS exit wait after a confirmed restart drain. */
  restartProcessExitTimeoutMs?: number
  stopTimeoutMs?: number
  pollIntervalMs?: number
  environment?: NodeJS.ProcessEnv
  spawnProcess?: SpawnProcess
  fetchImpl?: typeof fetch
  createToken?: () => string
  delay?: (milliseconds: number) => Promise<void>
  /** Retained for test/config compatibility; production always waits for exit. */
  awaitProcessExit?: boolean
  forceTerminateProcessTree?: (pid: number) => Promise<boolean>
  logger?: DesktopLogger
  onStartupMilestone?: (event: Extract<StartupMilestone, `backend.${string}`>) => void
  onStartupProgress?: (progress: BackendStartupProgress) => void
  onShutdownProgress?: (progress: BackendShutdownProgress) => void
  onShutdownComponent?: (trace: BackendShutdownComponentTrace) => void
}

interface GroundTerminalPin {
  authority_site: string
  site: string
  mode: 'COLLECT_ONLY' | 'OFFLINE_REPLAY'
  run_id: string
  ledger_sha256: string
  directory_identity: readonly [number, number]
  lock_identity: readonly [number, number]
  ledger_identity: readonly [number, number]
}

interface IsolatedSidecarScope {
  activeDataRoot: string
  authoritySite: string
}

interface SyntheticSyslogScope extends IsolatedSidecarScope {
  bindFixtureSite?: true
}

interface TerminalReplayDescriptor extends IsolatedSidecarScope {
  terminalPin: GroundTerminalPin
  /** Trusted launcher resolves only after its writer has exited successfully. */
  writerClosed: Promise<void>
}

interface IsolatedSidecarHost {
  isPackaged: boolean
  runtimeMode: PythonBackendManagerOptions['runtimeMode']
  executable: string
  projectRoot: string
}

type IsolatedSidecarHarness = Pick<PythonBackendManagerOptions, 'spawnProcess' | 'fetchImpl' | 'delay'>
type IsolatedSidecar =
  | { kind: 'terminal-replay'; pin: GroundTerminalPin }
  | { kind: 'synthetic-syslog'; fixtureAlias?: string }
type SidecarControl = { start: () => Promise<BackendRuntimeInfo>; stop: () => Promise<void> }

function copyGroundTerminalPin(pin: GroundTerminalPin): GroundTerminalPin {
  const identityKeys = ['directory_identity', 'lock_identity', 'ledger_identity'] as const
  const scopeKeys = ['authority_site', 'site', 'mode', 'run_id', 'ledger_sha256'] as const
  const keys = [...scopeKeys, ...identityKeys]
  if (
    !pin || Object.keys(pin).sort().join(',') !== keys.sort().join(',')
    || scopeKeys.some((key) => typeof pin[key] !== 'string')
    || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(pin.authority_site)
    || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$/.test(pin.site)
    || (pin.mode !== 'COLLECT_ONLY' && pin.mode !== 'OFFLINE_REPLAY')
    || !/^v2run_[a-f0-9]{32}$/.test(pin.run_id)
    || !/^[a-f0-9]{64}$/.test(pin.ledger_sha256)
    || identityKeys.some((key) => {
      const id = pin[key]
      return !Array.isArray(id) || id.length !== 2
        || ![id[0], id[1]].every((n) => Number.isSafeInteger(n) && n >= 0) || id[1] === 0
    })
  ) throw new Error('Invalid writer terminal pin')
  return {
    authority_site: pin.authority_site, site: pin.site, mode: pin.mode,
    run_id: pin.run_id, ledger_sha256: pin.ledger_sha256,
    directory_identity: [...pin.directory_identity],
    lock_identity: [...pin.lock_identity],
    ledger_identity: [...pin.ledger_identity],
  }
}

export class PythonBackendManager {
  private state: BackendStatus['state'] = 'stopped'
  private runtime?: BackendRuntimeInfo
  private error?: string
  private child?: ManagedChildProcess
  private startPromise?: Promise<BackendRuntimeInfo>
  private stopPromise?: Promise<void>
  private gracefulShutdownRequested = false
  private stopRequested = false
  private startupFailure?: Error
  private startupStage?: string
  private startupStageElapsedMs?: number
  private startupStartedAt?: number
  private startupLastProgressAt?: number
  private readonly expectedExit = new WeakSet<ManagedChildProcess>()
  private readonly shutdownReceived = new WeakSet<ManagedChildProcess>()
  private readonly shutdownComplete = new WeakSet<ManagedChildProcess>()
  private readonly shutdownFailed = new WeakSet<ManagedChildProcess>()
  private readonly childExits = new WeakMap<ManagedChildProcess, { code: number | null; signal: NodeJS.Signals | null }>()
  private ordinaryShutdownFailure?: string
  private ordinaryFailedStopChild?: ManagedChildProcess
  private readonly forcedShutdownChildren = new WeakSet<ManagedChildProcess>()
  private readonly restartDrainComplete = new WeakSet<ManagedChildProcess>()
  private readonly restartShutdownChildren = new WeakSet<ManagedChildProcess>()
  private restartProbe?: {
    child: ManagedChildProcess
    ticket: string
    resolve: (result: BackendRestartReservation) => void
  }
  private readonly listeners = new Set<(status: BackendStatus) => void>()
  private readonly shutdownReceivedListeners = new Set<(child: ManagedChildProcess) => void>()
  private readonly shutdownCompleteListeners = new Set<(child: ManagedChildProcess) => void>()
  private readonly shutdownFailedListeners = new Set<(child: ManagedChildProcess) => void>()
  private readonly options: Required<Pick<
    PythonBackendManagerOptions,
    'startupTimeoutMs' | 'startupHardTimeoutMs' | 'shutdownAckTimeoutMs' | 'shutdownGracefulTimeoutMs' | 'processExitTimeoutMs' | 'stopTimeoutMs' | 'pollIntervalMs' | 'spawnProcess' | 'fetchImpl' | 'createToken' | 'delay' | 'forceTerminateProcessTree' | 'logger'
  >> & PythonBackendManagerOptions

  private readonly startupAbortControllers = new Set<AbortController>()

  constructor(options: PythonBackendManagerOptions) {
    this.options = {
      ...options,
      startupTimeoutMs: options.startupTimeoutMs ?? 30_000,
      startupHardTimeoutMs: options.startupHardTimeoutMs ?? Math.max(60_000, (options.startupTimeoutMs ?? 30_000) * 2),
      stopTimeoutMs: options.stopTimeoutMs ?? 5_000,
      shutdownAckTimeoutMs: options.shutdownAckTimeoutMs ?? options.stopTimeoutMs ?? 5_000,
      shutdownGracefulTimeoutMs: options.shutdownGracefulTimeoutMs ?? 30_000,
      processExitTimeoutMs: options.processExitTimeoutMs ?? options.stopTimeoutMs ?? 5_000,
      pollIntervalMs: options.pollIntervalMs ?? 100,
      spawnProcess: options.spawnProcess ?? defaultSpawn,
      fetchImpl: options.fetchImpl ?? fetch,
      createToken: options.createToken ?? (() => randomBytes(32).toString('base64url')),
      delay: options.delay ?? ((milliseconds) => new Promise((resolvePromise) => setTimeout(resolvePromise, milliseconds))),
      forceTerminateProcessTree: options.forceTerminateProcessTree ?? defaultForceTerminateProcessTree,
      logger: options.logger ?? (() => undefined),
    }
  }

  private isolatedSidecar?: IsolatedSidecar

  /** Explicit source-dev sidecar for a trusted in-memory writer handoff only. */
  static terminalReplaySidecar(
    host: IsolatedSidecarHost,
    descriptor: TerminalReplayDescriptor,
    harness: IsolatedSidecarHarness = {},
  ): SidecarControl {
    const { authoritySite, terminalPin, writerClosed } = descriptor
    if (!writerClosed || typeof writerClosed.then !== 'function') {
      throw new Error('Terminal replay sidecar requires a writer exit')
    }
    const pin = copyGroundTerminalPin(terminalPin)
    if (authoritySite !== pin.authority_site) throw new Error('Terminal pin differs from the enrolled repository')
    const manager = this.createIsolatedSidecar(host, descriptor, { kind: 'terminal-replay', pin }, harness)
    const writerExit = Promise.resolve(writerClosed).then(() => true, () => false)
    return this.sidecarControl(manager, async () => {
      if (!await writerExit) throw new Error('Terminal replay writer exit was not confirmed')
    })
  }

  /** Explicit source-dev launch for a fixed synthetic Syslog fixture. */
  static syntheticSyslogSidecar(
    host: IsolatedSidecarHost,
    scope: SyntheticSyslogScope,
    harness: IsolatedSidecarHarness = {},
  ): SidecarControl & { readonly siteAlias: string } {
    const keys = Object.keys(scope).sort().join(',')
    if (keys !== 'activeDataRoot,authoritySite'
        && !(keys === 'activeDataRoot,authoritySite,bindFixtureSite' && scope.bindFixtureSite === true)) {
      throw new Error('Synthetic Syslog sidecar accepts only an enrolled isolated scope')
    }
    // A fixture alias is derived, not caller-selectable. The child verifies
    // this against its approved canonical data root and the repository authority.
    const fixtureAlias = scope.bindFixtureSite
      ? 'fixture-' + createHash('sha256')
        .update(`netconsole-syslog-fixture-v1\0${scope.activeDataRoot}\0${scope.authoritySite}`)
        .digest('hex').slice(0, 24)
      : undefined
    const manager = this.createIsolatedSidecar(host, scope, { kind: 'synthetic-syslog', fixtureAlias }, harness)
    return Object.freeze({ ...this.sidecarControl(manager), siteAlias: fixtureAlias ?? 'demo' })
  }

  private static createIsolatedSidecar(
    host: IsolatedSidecarHost,
    { activeDataRoot, authoritySite }: IsolatedSidecarScope,
    sidecar: IsolatedSidecar,
    harness: IsolatedSidecarHarness,
  ): PythonBackendManager {
    if (host.isPackaged !== false || host.runtimeMode !== 'desktop-development'
        || !['linux', 'darwin'].includes(process.platform)) {
      throw new Error('Isolated sidecar requires a POSIX development host')
    }
    if (![host.executable, host.projectRoot, activeDataRoot].every((path) => isAbsolute(path) && resolve(path) === path)
        || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(authoritySite)) {
      throw new Error('Isolated sidecar requires trusted absolute development roots and an authority')
    }
    const flag = sidecar.kind === 'terminal-replay' ? '--v2-repository-replay' : '--v2-synthetic-syslog'
    const manager = new PythonBackendManager({
      executable: host.executable,
      argumentsPrefix: ['-m', 'netconsole.backend.electron_runtime', flag],
      projectRoot: host.projectRoot,
      dataRoot: activeDataRoot,
      pythonPath: resolve(host.projectRoot, 'src'),
      runtimeMode: 'desktop-development',
      storageMode: 'isolated_test',
      environment: {
        PATH: process.env.PATH,
        LANG: process.env.LANG,
        NETCONSOLE_COLLECTION_MODE: 'disabled',
        NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
        NETCONSOLE_V2_REPOSITORY_ROOT: resolve(dirname(activeDataRoot), 'v2-shadow'),
        NETCONSOLE_V2_SITE_UUID: authoritySite,
      },
      spawnProcess: harness.spawnProcess,
      fetchImpl: harness.fetchImpl,
      delay: harness.delay,
    })
    manager.isolatedSidecar = sidecar
    return manager
  }

  private static sidecarControl(manager: PythonBackendManager, beforeStart?: () => Promise<void>): SidecarControl {
    let closed = false
    return {
      start: async () => {
        await beforeStart?.()
        if (closed) throw new Error('Isolated sidecar has been stopped')
        return manager.start()
      },
      stop: async () => {
        closed = true
        await manager.stop()
      },
    }
  }

  start(): Promise<BackendRuntimeInfo> {
    if (this.state === 'ready' && this.runtime) return Promise.resolve({ ...this.runtime })
    if (this.startPromise) return this.startPromise
    if (this.stopPromise) return this.stopPromise.then(() => this.start())
    if (this.child?.exitCode === null) {
      return Promise.reject(new Error('Python backend process is still running after a failed stop'))
    }
    // A previous child's graceful stop cannot carry over to a new startup.
    // Retrying stop on the same child still retains its graceful drain requirement.
    this.gracefulShutdownRequested = false
    this.stopRequested = false
    this.startPromise = this.startInternal()
      .catch((cause) => {
        const message = this.safeError(cause, this.runtime?.apiToken ?? '')
        if (!this.stopRequested && this.state !== 'failed') {
          this.error = message
          this.runtime = undefined
          this.transition('failed')
          this.options.logger('ELECTRON_BACKEND_START_FAILED', message)
        }
        throw cause instanceof Error && cause.message === message
          ? cause
          : new Error(message)
      })
      .finally(() => {
        this.startPromise = undefined
      })
    return this.startPromise
  }

  waitUntilReady(): Promise<BackendRuntimeInfo> {
    return this.start()
  }

  getRuntimeInfo(): BackendRuntimeInfo {
    if (this.state !== 'ready' || !this.runtime) throw new Error('Python backend is not ready')
    return { ...this.runtime }
  }

  getStatus(): BackendStatus {
    return {
      state: this.state,
      ...(this.runtime ? { baseUrl: this.runtime.baseUrl } : {}),
      ...(this.error ? { error: this.error } : {}),
    }
  }

  onStatusChange(listener: (status: BackendStatus) => void): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  async prepareRestart(): Promise<BackendRestartReservation> {
    const child = this.child
    const ticket = randomUUID()
    const unavailable = (reason: string): BackendRestartReservation => ({ ticket, ready: false, reason, activity: {} })
    if (!child || child.exitCode !== null || this.state !== 'ready' || this.stopPromise || this.restartProbe) {
      return unavailable('runtime_unavailable')
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    const result = new Promise<BackendRestartReservation>((resolvePromise) => {
      this.restartProbe = { child, ticket, resolve: resolvePromise }
      timer = setTimeout(() => resolvePromise(unavailable('probe_timeout')), this.options.shutdownAckTimeoutMs)
      this.sendRestartControl(child, { command: 'prepare_restart', ticket })
    })
    try {
      const reservation = await result
      if (!reservation.ready) this.cancelRestart(ticket)
      return reservation
    } catch {
      this.cancelRestart(ticket)
      return unavailable('control_unavailable')
    } finally {
      clearTimeout(timer)
      this.restartProbe = undefined
    }
  }

  cancelRestart(ticket: string): void {
    const child = this.child
    if (!child || child.exitCode !== null || !child.stdin.writable) return
    try {
      this.sendRestartControl(child, { command: 'cancel_restart', ticket })
    } catch {
      // The Backend reservation will expire if the control pipe is unavailable.
    }
  }

  private sendRestartControl(child: ManagedChildProcess, payload: Record<string, string>): void {
    child.stdin.write(JSON.stringify(payload) + '\n', 'utf8')
  }

  stop(restart?: BackendRestartShutdown): Promise<void> {
    if (this.stopPromise) return this.stopPromise
    if (this.state === 'ready' || this.gracefulShutdownRequested) {
      this.gracefulShutdownRequested = true
    }
    this.stopRequested = true
    for (const controller of this.startupAbortControllers) controller.abort()
    // Do not await a potentially stuck startup promise. The owned child is
    // terminated immediately; startInternal observes stopRequested and exits.
    this.stopPromise = this.stopInternal(restart).finally(() => {
      this.stopPromise = undefined
    })
    return this.stopPromise
  }

  /** True while the child owned by this manager has not emitted exit/close. */
  isOwnedProcessAlive(): boolean {
    return this.child?.exitCode === null
  }

  /** A failed drain remains failed even after an observed natural process exit. */
  hasExitedAfterUnconfirmedDrain(): boolean {
    const child = this.ordinaryFailedStopChild
    const exit = child && this.childExits.get(child)
    return Boolean(child && exit && exit.code !== null && exit.signal === null && !this.forcedShutdownChildren.has(child))
  }

  configureStorage(dataRoot: string, activeSiteId: string): void {
    if (this.child?.exitCode === null || this.state !== 'stopped') {
      throw new Error('Python backend must be stopped before storage reconfiguration')
    }
    if (!isAbsolute(dataRoot) || /[\u0000-\u001f]/.test(dataRoot)) throw new TypeError('dataRoot is invalid')
    if (!/^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$/.test(activeSiteId)) throw new TypeError('activeSiteId is invalid')
    this.options.dataRoot = dataRoot
    this.options.activeSiteId = activeSiteId
    this.options.activeSiteMode = 'authorized_switch'
  }

  private async startInternal(): Promise<BackendRuntimeInfo> {
    this.startupFailure = undefined
    this.startupStage = undefined
    this.startupStageElapsedMs = undefined
    this.startupStartedAt = undefined
    this.startupLastProgressAt = undefined
    this.error = undefined
    this.ordinaryShutdownFailure = undefined
    this.ordinaryFailedStopChild = undefined
    this.transition('starting')
    if (this.stopRequested) throw new Error('Python backend startup was cancelled')
    const isolated = this.isolatedSidecar
    const developmentMode = this.options.runtimeMode === 'desktop-development'
      && (Boolean(isolated) || (this.options.environment?.NETCONSOLE_DEV_MODE ?? process.env.NETCONSOLE_DEV_MODE) === '1')
    const configuredToken = developmentMode && !isolated
      ? (this.options.environment?.NETCONSOLE_DEV_SESSION_TOKEN ?? process.env.NETCONSOLE_DEV_SESSION_TOKEN)
      : undefined
    const apiToken = configuredToken || this.options.createToken()
    if (!/^[A-Za-z0-9_-]{32,256}$/.test(apiToken)) {
      throw new Error('Python backend token generator returned an invalid token')
    }
    if (this.options.warmHandoffOwnerId && !/^[a-f0-9]{32}$/.test(this.options.warmHandoffOwnerId)) {
      throw new Error('Python backend warm handoff owner is invalid')
    }
    const requestedPort = developmentMode && !isolated
      ? parseDevelopmentPort(
        this.options.environment?.NETCONSOLE_DEV_BACKEND_PORT ?? process.env.NETCONSOLE_DEV_BACKEND_PORT,
      )
      : 0
    const args = [
      ...this.options.argumentsPrefix,
      '--host',
      '127.0.0.1',
      '--port',
      String(requestedPort),
      ...(this.options.rendererOrigin ? ['--renderer-origin', this.options.rendererOrigin] : []),
      ...(developmentMode ? ['--dev-mode'] : []),
    ]
    const environment: NodeJS.ProcessEnv = {
      ...(isolated ? {} : process.env),
      ...this.options.environment,
      PYTHONUNBUFFERED: '1',
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
      NETCONSOLE_DATA_ROOT: this.options.dataRoot,
      NETCONSOLE_STORAGE_MODE: this.options.storageMode ?? 'persistent',
      ...(this.options.activeSiteId ? { NETCONSOLE_ACTIVE_SITE_ID: this.options.activeSiteId } : {}),
      ...(this.options.activeSiteId && this.options.activeSiteMode === 'authorized_switch'
        ? { NETCONSOLE_ACTIVE_SITE_MODE: 'authorized_switch' }
        : {}),
      NETCONSOLE_RUNTIME_MODE: this.options.storageMode === 'isolated_test' ? 'test' : this.options.runtimeMode,
    }
    if (this.options.pythonPath) {
      const existingPythonPath = isolated ? undefined : this.options.environment?.PYTHONPATH ?? process.env.PYTHONPATH
      environment.PYTHONPATH = existingPythonPath
        ? `${this.options.pythonPath}${delimiter}${existingPythonPath}`
        : this.options.pythonPath
    } else {
      delete environment.PYTHONPATH
    }
    if (!this.options.activeSiteId) delete environment.NETCONSOLE_ACTIVE_SITE_ID
    if (this.options.activeSiteMode !== 'authorized_switch') delete environment.NETCONSOLE_ACTIVE_SITE_MODE
    delete environment.NETCONSOLE_DEV_SESSION_TOKEN

    let child: ManagedChildProcess | undefined
    try {
      const spawnedAt = Date.now()
      this.startupStartedAt = spawnedAt
      this.startupLastProgressAt = spawnedAt
      child = this.options.spawnProcess(this.options.executable, args, {
        cwd: this.options.projectRoot,
        env: environment,
        shell: false,
        windowsHide: true,
        stdio: 'pipe',
      })
      this.options.onStartupMilestone?.('backend.spawn_started')
      this.child = child
      this.attachProcessHandlers(child, apiToken)
      const runtimeAnnouncement = this.waitForRuntimeAnnouncement(child, apiToken, requestedPort, spawnedAt)
      child.stdin.write(`${JSON.stringify({
        session_token: apiToken,
        ...(isolated?.kind === 'terminal-replay' ? { ground_terminal_pin: isolated.pin } : {}),
        ...(isolated?.kind === 'synthetic-syslog' && isolated.fixtureAlias
          ? { synthetic_syslog_alias: isolated.fixtureAlias } : {}),
        ...(this.options.warmHandoffOwnerId
          ? { warm_handoff_owner_id: this.options.warmHandoffOwnerId }
          : {}),
      })}\n`, 'utf8')
      const runtime = await runtimeAnnouncement
      this.options.onStartupMilestone?.('backend.handshake_received')
      this.runtime = runtime
      const buildIdentity = await this.pollUntilReady(child, runtime)
      // A buffered health response may arrive after the child already exited
      // or reported a startup failure. Publish only for the still-owned child.
      this.requireActiveStartupChild(child)
      this.options.onStartupMilestone?.('backend.health_ready')
      this.requireActiveStartupChild(child)
      this.error = undefined
      this.transition('ready')
      this.options.logger('ELECTRON_BACKEND_READY', `base_url=${runtime.baseUrl}`)
      this.options.logger(
        'ELECTRON_BUILD_IDENTITY',
        [
          `build_id=${String(buildIdentity.build_id ?? 'unknown')}`,
          `backend_commit=${String(buildIdentity.backend_commit ?? 'unknown')}`,
          `frontend_commit=${String(buildIdentity.frontend_commit ?? 'unknown')}`,
          `edition=${String(buildIdentity.edition ?? 'unknown')}`,
          `packaged_dirty=${String(buildIdentity.packaged_dirty ?? 'unknown')}`,
          `build_timestamp=${String(buildIdentity.build_timestamp ?? '')}`,
        ].join(' '),
      )
      return { ...runtime }
    } catch (cause) {
      const message = this.safeError(cause, apiToken)
      if (!this.stopRequested) {
        this.error = message
        this.transition('failed')
        this.options.logger('ELECTRON_BACKEND_START_FAILED', message)
      }
      // stop() may win the race before spawnProcess returns. In that case the
      // stop path had no child to own, so the startup failure must close it.
      if (child && this.child === child && child.exitCode === null && !this.stopPromise) {
        try {
          await this.terminateOwnedChild(child, false)
        } catch (cleanupCause) {
          const cleanupMessage = this.safeError(cleanupCause, apiToken)
          this.error = `${message}; ${cleanupMessage}`
          this.options.logger('ELECTRON_BACKEND_CLEANUP_FAILED', cleanupMessage)
        }
      }
      this.runtime = undefined
      const detail = this.error ?? message
      throw cause instanceof BackendActiveSiteStartupError
        ? new BackendActiveSiteStartupError(detail, cause.recoverySites)
        : new Error(detail)
    }
  }

  private waitForRuntimeAnnouncement(
    child: ManagedChildProcess,
    apiToken: string,
    requestedPort: number,
    spawnedAt: number,
  ): Promise<BackendRuntimeInfo> {
    return new Promise((resolvePromise, reject) => {
      let settled = false
      let firstStdoutSeen = false
      const timeout = setInterval(() => {
        if (this.stopRequested) {
          finish(new Error('Python backend startup was cancelled'))
          return
        }
        const timeoutError = this.currentStartupTimeoutError()
        if (timeoutError) finish(timeoutError)
      }, Math.max(10, Math.min(this.options.pollIntervalMs, 250)))
      const onError = (cause: Error) => finish(cause)
      const onExit = (code: number | null, signal: NodeJS.Signals | null) => finish(
        new Error(`Python backend exited before port handshake (code=${code ?? 'none'}, signal=${signal ?? 'none'})`),
      )
      const finish = (cause?: Error, runtime?: BackendRuntimeInfo): void => {
        if (settled) return
        settled = true
        clearInterval(timeout)
        child.removeListener('error', onError)
        child.removeListener('exit', onExit)
        if (cause) reject(cause)
        else resolvePromise(runtime!)
      }
      child.once('error', onError)
      child.once('exit', onExit)
      attachLineLogger(child.stdout, 'stdout', apiToken, this.options.logger, (line) => {
        if (!firstStdoutSeen) {
          firstStdoutSeen = true
          this.options.logger(
            'ELECTRON_BACKEND_FIRST_STDOUT',
            `pid=${child.pid ?? 'none'} elapsed_ms=${Date.now() - spawnedAt}`,
          )
        }
        let payload: unknown
        try {
          payload = JSON.parse(line)
        } catch {
          return
        }
        const event = payloadEvent(payload)
        if (event === 'netconsole.electron_backend.restart_prepared' && payload && typeof payload === 'object') {
          const value = payload as Record<string, unknown>
          const probe = this.restartProbe
          if (probe?.child === child && value.ticket === probe.ticket) {
            const activity: BackendRestartReservation['activity'] = {}
            for (const key of ['active_requests', 'active_tasks', 'active_workers', 'active_sessions', 'ground_active', 'raw_queue', 'parser_queue', 'sqlite_pending']) {
              const count = value[key]
              if (typeof count === 'boolean' || (typeof count === 'number' && Number.isSafeInteger(count) && count >= 0)) {
                activity[key] = count
              }
            }
            const reason = typeof value.reason === 'string' && /^[a-z_]{0,32}$/.test(value.reason) ? value.reason : 'activity_unknown'
            probe.resolve({ ticket: probe.ticket, ready: value.ready === true && reason === '', reason, activity })
          }
          return
        }
        if (event === 'netconsole.electron_backend.restart_drain' && payload && typeof payload === 'object') {
          if ('successful' in payload && payload.successful === true) this.restartDrainComplete.add(child)
          return
        }
        if (event === 'netconsole.electron_backend.startup_stage') {
          if (this.child === child && isStartupStage(payload)) {
            this.startupStage = payload.stage
            this.startupStageElapsedMs = payload.elapsed_ms
            this.startupLastProgressAt = Date.now()
            this.options.onStartupProgress?.({
              stage: payload.stage,
              elapsedMs: payload.elapsed_ms,
              ...(Number.isInteger(child.pid) && (child.pid ?? 0) > 0 ? { pid: child.pid } : {}),
            })
          }
          return
        }
        if (isStartupFailure(payload)) {
          // Node can report exit before a retired child's pipes finish delivering data.
          if (this.child !== child) return
          const recovery = payload.active_site_recovery
          const failure = Array.isArray(recovery)
            ? new BackendActiveSiteStartupError(payload.message, recovery.flatMap(parseRecoverySite))
            : new Error(payload.message)
          this.startupFailure = failure
          finish(failure)
          return
        }
        if (event === 'netconsole.electron_backend.shutdown_received') {
          this.shutdownReceived.add(child)
          for (const listener of this.shutdownReceivedListeners) listener(child)
          return
        }
        if (event === 'netconsole.electron_backend.shutdown_failed') {
          this.shutdownFailed.add(child)
          for (const listener of this.shutdownFailedListeners) listener(child)
          return
        }
        if (event === 'netconsole.electron_backend.shutdown_complete') {
          this.shutdownComplete.add(child)
          for (const listener of this.shutdownCompleteListeners) listener(child)
          return
        }
        if (isShutdownComponentTrace(payload)) {
          const trace = payload
          this.options.logger(
            'ELECTRON_BACKEND_SHUTDOWN_COMPONENT',
            [
              `component=${trace.component_name}`,
              `status=${trace.status}`,
              `phase=${trace.phase}`,
              optionalLogValue('duration_ms', trace.shutdown_duration_ms),
              optionalLogValue('active_tasks', trace.active_tasks),
              optionalLogValue('active_workers', trace.active_workers),
              optionalLogValue('connections', trace.active_connections),
              optionalLogValue('threads', trace.active_threads),
              optionalLogValue('sockets', trace.active_sockets),
              optionalLogValue('processes', trace.active_processes),
              optionalLogValue('transactions', trace.pending_transactions),
              trace.failure_reason ? `failure=${trace.failure_reason}` : '',
            ].filter(Boolean).join(' '),
          )
          this.options.onShutdownComponent?.({
            componentName: trace.component_name,
            status: trace.status,
            phase: trace.phase,
            ...(trace.shutdown_duration_ms == null ? {} : { shutdownDurationMs: trace.shutdown_duration_ms }),
            ...(trace.active_tasks == null ? {} : { activeTasks: trace.active_tasks }),
            ...(trace.active_workers == null ? {} : { activeWorkers: trace.active_workers }),
            ...(trace.active_connections == null ? {} : { activeConnections: trace.active_connections }),
            ...(trace.active_threads == null ? {} : { activeThreads: trace.active_threads }),
            ...(trace.active_sockets == null ? {} : { activeSockets: trace.active_sockets }),
            ...(trace.active_processes == null ? {} : { activeProcesses: trace.active_processes }),
            ...(trace.pending_transactions == null ? {} : { pendingTransactions: trace.pending_transactions }),
            ...(trace.failure_reason ? { failureReason: trace.failure_reason } : {}),
          })
          return
        }
        if (isShutdownProgress(payload)) {
          this.options.onShutdownProgress?.({
            phase: payload.phase,
            ...(payload.active_tasks == null ? {} : { activeTasks: payload.active_tasks }),
            ...(payload.active_workers == null ? {} : { activeWorkers: payload.active_workers }),
          })
          return
        }
        if (event === 'netconsole.electron_backend.shutdown_ack') {
          // Legacy ACK proves command receipt only. It must not be promoted to
          // shutdown_complete because lifespan cleanup may still be running.
          this.shutdownReceived.add(child)
          for (const listener of this.shutdownReceivedListeners) listener(child)
          return
        }
        if (settled) return
        if (!isRuntimeAnnouncement(payload)) return
        if (requestedPort && payload.port !== requestedPort) {
          finish(new Error('Python backend announced an unexpected fixed development port'))
          return
        }
        finish(undefined, {
          baseUrl: `http://127.0.0.1:${payload.port}`,
          apiToken,
        })
      })
    })
  }

  private requireActiveStartupChild(child: ManagedChildProcess): void {
    if (this.stopRequested) throw new Error('Python backend startup was cancelled')
    if (this.startupFailure) throw this.startupFailure
    const timeoutError = this.currentStartupTimeoutError()
    if (timeoutError) throw timeoutError
    if (this.child !== child || child.exitCode !== null || this.childExits.has(child)) {
      throw new Error('Python backend exited before becoming ready')
    }
  }

  private async pollUntilReady(
    child: ManagedChildProcess,
    runtime: BackendRuntimeInfo,
  ): Promise<BackendBuildIdentity> {
    while (true) {
      this.requireActiveStartupChild(child)
      const controller = new AbortController()
      this.startupAbortControllers.add(controller)
      const remainingHardDeadline = this.options.startupHardTimeoutMs - (
        Date.now() - (this.startupStartedAt ?? Date.now())
      )
      const requestTimeoutMs = Math.max(
        1,
        Math.min(1_000, this.options.pollIntervalMs * 5, remainingHardDeadline),
      )
      const timeout = setTimeout(() => controller.abort(), requestTimeoutMs)
      try {
        const response = await this.options.fetchImpl(`${runtime.baseUrl}/api/health`, {
          cache: 'no-store',
          headers: { [DESKTOP_SESSION_HEADER]: runtime.apiToken },
          signal: controller.signal,
        })
        if (response.ok) {
          const payload = await response.json() as BackendBuildIdentity
          if (payload.status === 'ok') return payload
        }
      } catch {
        // 连接拒绝和启动期短超时均由下一轮重试处理。
      } finally {
        clearTimeout(timeout)
        this.startupAbortControllers.delete(controller)
      }
      await this.options.delay(this.options.pollIntervalMs)
    }
  }

  private attachProcessHandlers(child: ManagedChildProcess, apiToken: string): void {
    attachLineLogger(child.stderr, 'stderr', apiToken, this.options.logger)
    child.stdin.once('error', (cause: Error) => {
      if (this.child !== child || this.expectedExit.has(child)) return
      const message = this.safeError(cause, apiToken)
      this.startupFailure = new Error(message)
      if (this.state === 'ready') {
        this.error = message
        this.runtime = undefined
        this.transition('failed')
      }
    })
    child.once('error', (cause: Error) => {
      if (this.child !== child || this.expectedExit.has(child)) return
      const message = this.safeError(cause, apiToken)
      this.startupFailure = new Error(message)
      if (this.state === 'ready') {
        this.error = message
        this.runtime = undefined
        this.transition('failed')
      }
    })
    child.once('exit', (code: number | null, signal: NodeJS.Signals | null) => {
      this.childExits.set(child, { code, signal })
      this.options.logger(
        'ELECTRON_BACKEND_PROCESS_EXITED',
        `pid=${child.pid ?? 'none'} code=${code ?? 'none'} signal=${signal ?? 'none'}`,
      )
      if (this.child !== child) return
      this.child = undefined
      if (this.expectedExit.has(child)) return
      const detail = `Python backend exited unexpectedly (code=${code ?? 'none'}, signal=${signal ?? 'none'})`
      this.startupFailure ??= new Error(detail)
      if (this.state === 'ready') {
        this.ordinaryShutdownFailure = detail
        this.ordinaryFailedStopChild = child
        this.error = detail
        this.runtime = undefined
        this.transition('failed')
        this.options.logger('ELECTRON_BACKEND_UNEXPECTED_EXIT', detail)
      }
    })
  }

  private async stopInternal(restart?: BackendRestartShutdown): Promise<void> {
    const child = this.child
    if (restart && (!child || child.exitCode !== null)) throw new Error('Backend restart drain was not confirmed')
    if (!restart && !child && this.ordinaryShutdownFailure) throw new Error(this.ordinaryShutdownFailure)
    if (child) {
      this.options.logger('ELECTRON_BACKEND_STOPPING')
      try {
        const stopped = await this.terminateOwnedChild(child, this.gracefulShutdownRequested || Boolean(restart), restart)
        if (!stopped) throw new Error('Python backend did not complete graceful shutdown')
      } catch (cause) {
        const message = this.safeError(cause, this.runtime?.apiToken ?? '')
        this.runtime = undefined
        this.error = message
        this.transition('failed')
        this.options.logger('ELECTRON_BACKEND_STOP_FAILED', message)
        if (!restart && this.gracefulShutdownRequested) {
          this.ordinaryShutdownFailure = message
          this.ordinaryFailedStopChild = child
        }
        throw new Error(message)
      }
    }
    this.child = undefined
    this.runtime = undefined
    this.error = undefined
    this.ordinaryShutdownFailure = undefined
    this.ordinaryFailedStopChild = undefined
    this.transition('stopped')
    this.options.logger('ELECTRON_BACKEND_STOPPED')
  }

  private async terminateOwnedChild(
    child: ManagedChildProcess,
    graceful: boolean,
    restart?: BackendRestartShutdown,
  ): Promise<boolean> {
    if (restart) this.restartShutdownChildren.add(child)
    this.expectedExit.add(child)
    if (child.exitCode !== null || this.childExits.has(child)) {
      if (!restart && graceful) this.throwOrdinaryShutdownFailure(child, true)
      child.stdin.end()
      return true
    }
    if (!graceful) {
      await this.escalateTermination(child)
      return true
    }
    if (!restart) this.throwOrdinaryShutdownFailure(child, true)
    let endUnconfirmed!: () => void
    const failure = new Promise<false>((resolvePromise) => { endUnconfirmed = () => resolvePromise(false) })
    const onFailure = (value: ManagedChildProcess) => { if (value === child) endUnconfirmed() }
    if (!restart) {
      this.shutdownFailedListeners.add(onFailure)
      child.once('exit', endUnconfirmed)
      if (this.shutdownFailed.has(child) || this.childExits.has(child)) endUnconfirmed()
    }
    const checkpoint = (signal: Promise<boolean>) => restart ? signal : Promise.race([signal, failure])
    try {
      let receivedListener!: (value: ManagedChildProcess) => void
      const received = new Promise<boolean>((resolvePromise) => {
        if (this.shutdownReceived.has(child)) {
          resolvePromise(true)
          return
        }
        receivedListener = (value) => {
          if (value === child) resolvePromise(true)
        }
        this.shutdownReceivedListeners.add(receivedListener)
      })
      try {
        this.sendRestartControl(child, { command: 'shutdown', ...restart })
        this.options.logger('ELECTRON_BACKEND_SHUTDOWN_SENT')
      } catch {
        this.shutdownReceivedListeners.delete(receivedListener)
        this.options.logger('ELECTRON_BACKEND_SHUTDOWN_SEND_FAILED')
        return false
      }
      const acknowledged = await this.waitForSignal(checkpoint(received), this.options.shutdownAckTimeoutMs)
      this.shutdownReceivedListeners.delete(receivedListener)
      if (!acknowledged) {
        if (!restart) this.throwOrdinaryShutdownFailure(child, true)
        this.options.logger('ELECTRON_BACKEND_SHUTDOWN_RECEIVED_TIMEOUT')
        return false
      }
      this.options.logger('ELECTRON_BACKEND_SHUTDOWN_ACKNOWLEDGED')
      let completeListener!: (value: ManagedChildProcess) => void
      const complete = new Promise<boolean>((resolvePromise) => {
        if (this.shutdownComplete.has(child)) {
          resolvePromise(true)
          return
        }
        completeListener = (value) => {
          if (value === child) resolvePromise(true)
        }
        this.shutdownCompleteListeners.add(completeListener)
      })
      const shutdownComplete = await this.waitForSignal(checkpoint(complete), this.options.shutdownGracefulTimeoutMs)
      this.shutdownCompleteListeners.delete(completeListener)
      if (!shutdownComplete) {
        if (!restart) this.throwOrdinaryShutdownFailure(child, true)
        this.options.logger('ELECTRON_BACKEND_SHUTDOWN_COMPLETE_TIMEOUT')
        return false
      }
      if (!restart) this.throwOrdinaryShutdownFailure(child, false)
      this.options.logger('ELECTRON_BACKEND_SHUTDOWN_COMPLETE', 'backend marker received; waiting for process exit')
      if (child.exitCode === null && !this.childExits.has(child)) {
        try {
          child.stdin.write(`${JSON.stringify({ command: 'exit' })}\n`, 'utf8')
        } catch {
          // stdin may already be closed after the runtime completed its shutdown.
        }
        child.stdin.end()
      }
      this.options.logger('ELECTRON_BACKEND_CONTROL_CLOSED')
      const exitTimeoutMs = restart && this.restartDrainComplete.has(child)
        ? Math.max(this.options.processExitTimeoutMs, this.options.restartProcessExitTimeoutMs ?? 15_000)
        : this.options.processExitTimeoutMs
      if (!(await this.waitForProcessExitWithin(child, exitTimeoutMs))) {
        if (this.restartShutdownChildren.has(child)) return false
        if (!this.childExits.has(child) && child.exitCode === null) {
          if (!restart) this.throwOrdinaryShutdownFailure(child, false)
          await this.escalateTermination(child)
          throw new Error('Python backend required forced termination after the graceful shutdown marker')
        }
      }
      if (!restart) this.throwOrdinaryShutdownFailure(child, false, true)
      if (restart && (!this.restartDrainComplete.has(child) || child.exitCode !== 0)) return false
      this.options.logger('ELECTRON_BACKEND_PROCESS_RELEASED')
      return true
    } finally {
      this.shutdownFailedListeners.delete(onFailure)
      child.removeListener('exit', endUnconfirmed)
    }
  }

  private throwOrdinaryShutdownFailure(child: ManagedChildProcess, incomplete: boolean, requireExit = false): void {
    if (this.shutdownFailed.has(child)) throw new Error('Python backend reported unconfirmed shutdown drain')
    const exit = this.childExits.get(child)
    const code = exit ? exit.code : child.exitCode
    if ((requireExit || exit || code !== null) && (incomplete || code !== 0 || exit?.signal)) {
      throw new Error(`Python backend exited without confirmed graceful shutdown (code=${code ?? 'none'} signal=${exit?.signal ?? 'none'})`)
    }
  }

  private async waitForSignal(signal: Promise<boolean>, timeoutMs: number): Promise<boolean> {
    let timer: ReturnType<typeof setTimeout> | undefined
    const timeout = new Promise<boolean>((resolvePromise) => {
      timer = setTimeout(() => resolvePromise(false), timeoutMs)
    })
    try {
      return await Promise.race([signal, timeout])
    } finally {
      if (timer) clearTimeout(timer)
    }
  }

  private async waitForProcessExitWithin(child: ManagedChildProcess, timeoutMs: number): Promise<boolean> {
    if (child.exitCode !== null || this.childExits.has(child)) return true
    return new Promise((resolvePromise) => {
      const finish = (exited: boolean): void => {
        clearTimeout(timer)
        child.removeListener('exit', onExit)
        child.removeListener('close', onExit)
        resolvePromise(exited)
      }
      const onExit = (): void => finish(true)
      const timer = setTimeout(() => finish(false), timeoutMs)
      child.once('exit', onExit)
      child.once('close', onExit)
    })
  }

  private async escalateTermination(child: ManagedChildProcess): Promise<void> {
    const hasExited = () => child.exitCode !== null || this.childExits.has(child)
    if (hasExited()) return
    child.stdin.end()
    this.forcedShutdownChildren.add(child)
    this.options.logger('ELECTRON_BACKEND_TERMINATE_REQUESTED')
    child.kill('SIGTERM')
    if (await this.waitForProcessExitWithin(child, this.options.processExitTimeoutMs) || hasExited()) return
    child.kill('SIGKILL')
    if (await this.waitForProcessExitWithin(child, this.options.processExitTimeoutMs) || hasExited()) return
    const pid = child.pid
    if (process.platform === 'win32' && typeof pid === 'number' && Number.isInteger(pid) && pid > 0) {
      const terminated = await this.options.forceTerminateProcessTree(pid)
      if (terminated && await this.waitForProcessExitWithin(child, this.options.processExitTimeoutMs)) return
    }
    throw new Error('Python backend did not exit after termination escalation')
  }

  private transition(state: BackendStatus['state']): void {
    this.state = state
    const snapshot = this.getStatus()
    for (const listener of this.listeners) listener(snapshot)
  }

  private safeError(cause: unknown, apiToken: string): string {
    const message = cause instanceof Error ? cause.message : String(cause)
    return redactSensitiveText(message, [apiToken]) || 'Python backend failed'
  }

  private startupTimeoutMessage(reason: string, now: number): string {
    const stage = this.startupStage ?? 'before first startup stage'
    const elapsed = this.startupStageElapsedMs == null ? 'unknown' : `${this.startupStageElapsedMs}ms`
    const startedAt = this.startupStartedAt ?? now
    const idleMs = now - (this.startupLastProgressAt ?? startedAt)
    return `Python backend startup timed out (${reason}); last_stage=${stage}; stage_reported_at=${elapsed}; no_progress=${idleMs}ms; startup_total=${now - startedAt}ms`
  }

  private currentStartupTimeoutError(now = Date.now()): Error | undefined {
    const startedAt = this.startupStartedAt ?? now
    if (now - startedAt >= this.options.startupHardTimeoutMs) {
      return new Error(this.startupTimeoutMessage('hard deadline', now))
    }
    const lastProgressAt = this.startupLastProgressAt ?? startedAt
    const stageTimeoutMs = this.startupStage && DISK_HEAVY_STARTUP_STAGES.has(this.startupStage)
      ? Math.max(this.options.startupTimeoutMs, 45_000)
      : this.options.startupTimeoutMs
    if (now - lastProgressAt >= stageTimeoutMs) {
      return new Error(this.startupTimeoutMessage('stage watchdog', now))
    }
    return undefined
  }
}

const DISK_HEAVY_STARTUP_STAGES = new Set([
  'storage_manifest_preparing',
  'upgrade_recovery_started',
  'active_site_database_initializing',
  'ap_identity_index_initializing',
])

function parseDevelopmentPort(value: string | undefined): number {
  if (!value) return 0
  const port = Number(value)
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error('NETCONSOLE_DEV_BACKEND_PORT must be between 1 and 65535')
  }
  return port
}

function defaultSpawn(
  command: string,
  args: string[],
  options: SpawnOptionsWithoutStdio,
): ManagedChildProcess {
  return spawnChild(command, args, options) as ManagedChildProcess
}

function defaultForceTerminateProcessTree(pid: number): Promise<boolean> {
  return new Promise((resolvePromise) => {
    const taskkill = spawnChild('taskkill.exe', ['/PID', String(pid), '/T', '/F'], {
      shell: false,
      windowsHide: true,
      stdio: 'ignore',
    })
    const finish = (value: boolean): void => resolvePromise(value)
    taskkill.once('error', () => finish(false))
    taskkill.once('exit', (code) => finish(code === 0 || code === 128))
  })
}

function attachLineLogger(
  stream: Readable,
  source: string,
  secret: string,
  logger: DesktopLogger,
  onLine?: (line: string) => void,
): void {
  let pending = ''
  stream.setEncoding('utf8')
  stream.on('data', (chunk: string) => {
    pending += chunk
    const lines = pending.split(/\r?\n/)
    pending = lines.pop() ?? ''
    for (const line of lines) {
      onLine?.(line)
      logBackendOutput(source, line, secret, logger)
    }
  })
  stream.on('end', () => {
    if (pending) onLine?.(pending)
    logBackendOutput(source, pending, secret, logger)
  })
  stream.on('error', (cause: Error) => {
    // Windows can close an owned child pipe before the exit event is delivered.
    // Keep that expected teardown observable without turning it into an uncaught Electron error.
    const message = redactSensitiveText(cause instanceof Error ? cause.message : String(cause), [secret])
    logger('ELECTRON_BACKEND_PIPE_ERROR', `source=${source} reason=${message || 'unknown'}`)
  })
}

function logBackendOutput(
  source: string,
  line: string,
  secret: string,
  logger: DesktopLogger,
): void {
  const safe = redactSensitiveText(line, [secret])
  if (!safe) return
  if (source === 'stdout') {
    let event = ''
    let startupSqlSummary = ''
    try {
      const payload = JSON.parse(safe) as {
        event?: unknown
        duration_ms?: unknown
        sql_count?: unknown
        sql_ms?: unknown
      }
      event = typeof payload.event === 'string' ? payload.event : ''
      if (event === 'netconsole.electron_backend.startup_sql_profile') {
        startupSqlSummary = JSON.stringify({
          duration_ms: payload.duration_ms,
          sql_count: payload.sql_count,
          sql_ms: payload.sql_ms,
        })
      }
    } catch {
      // Non-JSON stdout is useful only in explicitly enabled development logging.
    }
    const lifecycleEvents = new Set([
      'netconsole.electron_backend.startup_stage',
      'netconsole.electron_backend.startup_sql_profile',
      'netconsole.electron_backend.listening',
      'netconsole.electron_backend.startup_failed',
      'netconsole.electron_backend.shutdown_received',
      'netconsole.electron_backend.shutdown_progress',
      'netconsole.electron_backend.shutdown_component',
      'netconsole.electron_backend.shutdown_complete',
      'netconsole.electron_backend.shutdown_failed',
    ])
    logger(
      event === 'netconsole.electron_backend.startup_sql_profile' ? 'ELECTRON_BACKEND_STARTUP_SQL_PROFILE' : 'ELECTRON_BACKEND_STDOUT',
      startupSqlSummary || (event ? `event=${event}` : safe),
      lifecycleEvents.has(event) ? 'INFO' : 'DEBUG',
    )
    return
  }
  const level = /^LOG_WRITE_RECOVERED\b/.test(safe)
    ? 'INFO'
    : /(?:^|\s)(?:ERROR|CRITICAL|Traceback|Exception|Error:)/i.test(safe)
      ? 'ERROR'
      : 'WARNING'
  logger('ELECTRON_BACKEND_STDERR', safe, level)
}

function isRuntimeAnnouncement(value: unknown): value is {
  event: 'netconsole.electron_backend.listening'
  host: '127.0.0.1'
  port: number
} {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const payload = value as Record<string, unknown>
  return payload.event === 'netconsole.electron_backend.listening'
    && payload.host === '127.0.0.1'
    && Number.isInteger(payload.port)
    && Number(payload.port) >= 1
    && Number(payload.port) <= 65535
}

function isStartupFailure(value: unknown): value is {
  event: 'netconsole.electron_backend.startup_failed'
  message: string
  active_site_recovery?: unknown
} {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const payload = value as Record<string, unknown>
  return payload.event === 'netconsole.electron_backend.startup_failed'
    && typeof payload.message === 'string'
    && payload.message.trim().length > 0
}

function parseRecoverySite(value: unknown): { siteId: string; displayName: string }[] {
  if (!value || typeof value !== 'object') return []
  const site = value as Record<string, unknown>
  if (typeof site.site_id !== 'string' || !/^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$/.test(site.site_id)) return []
  if (typeof site.display_name !== 'string' || !site.display_name.trim() || site.display_name.length > 128) return []
  return [{ siteId: site.site_id, displayName: site.display_name }]
}

function payloadEvent(value: unknown): string {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    && typeof (value as Record<string, unknown>).event === 'string'
    ? String((value as Record<string, unknown>).event)
    : ''
}

function isStartupStage(value: unknown): value is { stage: string; elapsed_ms: number } {
  return payloadEvent(value) === 'netconsole.electron_backend.startup_stage'
    && typeof (value as Record<string, unknown>).stage === 'string'
    && typeof (value as Record<string, unknown>).elapsed_ms === 'number'
}

function isShutdownProgress(value: unknown): value is {
  event: 'netconsole.electron_backend.shutdown_progress'
  phase: string
  active_tasks?: number
  active_workers?: number
} {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const payload = value as Record<string, unknown>
  return payload.event === 'netconsole.electron_backend.shutdown_progress'
    && typeof payload.phase === 'string'
    && payload.phase.length > 0
    && isOptionalNonNegativeInteger(payload.active_tasks)
    && isOptionalNonNegativeInteger(payload.active_workers)
}

function isShutdownComponentTrace(value: unknown): value is {
  event: 'netconsole.electron_backend.shutdown_component'
  component_name: string
  status: string
  phase: string
  shutdown_duration_ms?: number | null
  active_tasks?: number | null
  active_workers?: number | null
  active_connections?: number | null
  active_threads?: number | null
  active_sockets?: number | null
  active_processes?: number | null
  pending_transactions?: number | null
  failure_reason?: string
} {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const payload = value as Record<string, unknown>
  return payload.event === 'netconsole.electron_backend.shutdown_component'
    && typeof payload.component_name === 'string'
    && payload.component_name.length > 0
    && typeof payload.status === 'string'
    && typeof payload.phase === 'string'
    && isOptionalNonNegativeNumber(payload.shutdown_duration_ms)
    && isOptionalNonNegativeInteger(payload.active_tasks)
    && isOptionalNonNegativeInteger(payload.active_workers)
    && isOptionalNonNegativeInteger(payload.active_connections)
    && isOptionalNonNegativeInteger(payload.active_threads)
    && isOptionalNonNegativeInteger(payload.active_sockets)
    && isOptionalNonNegativeInteger(payload.active_processes)
    && isOptionalNonNegativeInteger(payload.pending_transactions)
    && (payload.failure_reason == null || typeof payload.failure_reason === 'string')
}

function isOptionalNonNegativeInteger(value: unknown): boolean {
  return value == null || (Number.isInteger(value) && Number(value) >= 0)
}

function isOptionalNonNegativeNumber(value: unknown): boolean {
  return value == null || (typeof value === 'number' && Number.isFinite(value) && value >= 0)
}

function optionalLogValue(name: string, value: number | null | undefined): string {
  return value == null ? '' : `${name}=${value}`
}
