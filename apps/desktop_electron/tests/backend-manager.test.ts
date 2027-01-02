import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'

import { describe, expect, it, vi } from 'vitest'

import {
  BackendActiveSiteStartupError,
  PythonBackendManager,
  type ManagedChildProcess,
  type SpawnProcess,
} from '../src/main/backend-manager'
import { DESKTOP_SESSION_HEADER } from '../src/shared/bridge'

const TOKEN = 'electron-test-token-abcdefghijklmnopqrstuvwxyz'

class FakeChild extends EventEmitter implements ManagedChildProcess {
  pid?: number
  readonly stdin = new PassThrough()
  readonly stdout = new PassThrough()
  readonly stderr = new PassThrough()
  exitCode: number | null = null
  readonly signals: Array<NodeJS.Signals | number | undefined> = []

  constructor(
    respondToShutdown = true,
    private readonly respondToKill = true,
    private readonly endOutputOnExit = true,
  ) {
    super()
    if (respondToShutdown) {
      this.stdin.on('data', (chunk) => {
        if (chunk.toString('utf8').includes('"command":"shutdown"')) {
          this.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
          this.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
          this.stdin.on('data', (exitChunk) => {
            if (exitChunk.toString('utf8').includes('"command":"exit"')) queueMicrotask(() => this.exit(0))
          })
        }
      })
    }
  }

  kill(signal?: NodeJS.Signals | number): boolean {
    this.signals.push(signal)
    if (!this.respondToKill) return false
    queueMicrotask(() => this.exit(0, typeof signal === 'string' ? signal : null))
    return true
  }

  announce(port = 43123): void {
    this.stdout.write(`${JSON.stringify({
      event: 'netconsole.electron_backend.listening',
      host: '127.0.0.1',
      port,
    })}\n`)
  }

  announceStartupFailure(message: string, activeSiteRecovery?: unknown[]): void {
    this.stdout.write(`${JSON.stringify({
      event: 'netconsole.electron_backend.startup_failed',
      message,
      active_site_recovery: activeSiteRecovery,
    })}\n`)
  }

  exit(code: number | null, signal: NodeJS.Signals | null = null): void {
    this.exitCode = code
    this.emit('exit', code, signal)
    if (this.endOutputOnExit) {
      this.stdout.end()
      this.stderr.end()
    }
  }
}

function createManager(options: {
  child?: FakeChild
  replacementChild?: FakeChild
  onStartupProgress?: (progress: { stage: string }) => void
  fetchImpl?: typeof fetch
  logger?: (event: string, detail?: string) => void
  awaitProcessExit?: boolean
  environment?: NodeJS.ProcessEnv
  activeSiteId?: string
  activeSiteMode?: 'startup_hint' | 'authorized_switch'
  runtimeMode?: 'desktop-development' | 'desktop-packaged'
  announcedPort?: number
  startupFailure?: string
  startupTimeoutMs?: number
  startupHardTimeoutMs?: number
  delay?: (milliseconds: number) => Promise<void>
  autoAnnounce?: boolean
  shutdownAckTimeoutMs?: number
  shutdownGracefulTimeoutMs?: number
  processExitTimeoutMs?: number
  restartProcessExitTimeoutMs?: number
  onShutdownProgress?: (progress: { phase: string; activeTasks?: number; activeWorkers?: number }) => void
  onShutdownComponent?: (progress: {
    componentName: string
    status: string
    phase: string
    activeConnections?: number
    activeTasks?: number
  }) => void
} = {}) {
  const child = options.child ?? new FakeChild()
  const spawnCalls: Array<{ command: string; args: string[]; options: Record<string, unknown> }> = []
  const spawnProcess: SpawnProcess = (command, args, spawnOptions) => {
    spawnCalls.push({ command, args, options: spawnOptions as Record<string, unknown> })
    const spawned = spawnCalls.length > 1 && options.replacementChild ? options.replacementChild : child
    const developmentPort = options.runtimeMode !== 'desktop-packaged'
      && options.environment?.NETCONSOLE_DEV_MODE === '1'
      ? Number(options.environment.NETCONSOLE_DEV_BACKEND_PORT || 0)
      : 0
    queueMicrotask(() => {
      if (options.autoAnnounce === false) return
      if (options.startupFailure) spawned.announceStartupFailure(options.startupFailure)
      else spawned.announce((options.announcedPort ?? developmentPort) || 43123)
    })
    return spawned
  }
  const manager = new PythonBackendManager({
    executable: 'C:\\Python\\python.exe',
    argumentsPrefix: ['-m', 'netconsole.backend.electron_runtime'],
    projectRoot: 'C:\\NetConsole',
    dataRoot: 'D:\\NetConsoleData',
    ...(options.activeSiteId ? { activeSiteId: options.activeSiteId } : {}),
    ...(options.activeSiteMode ? { activeSiteMode: options.activeSiteMode } : {}),
    runtimeMode: options.runtimeMode ?? 'desktop-development',
    pythonPath: 'C:\\NetConsole\\src',
    startupTimeoutMs: options.startupTimeoutMs ?? 50,
    startupHardTimeoutMs: options.startupHardTimeoutMs,
    shutdownAckTimeoutMs: options.shutdownAckTimeoutMs,
    shutdownGracefulTimeoutMs: options.shutdownGracefulTimeoutMs,
    processExitTimeoutMs: options.processExitTimeoutMs,
    restartProcessExitTimeoutMs: options.restartProcessExitTimeoutMs,
    stopTimeoutMs: 5,
    pollIntervalMs: 1,
    createToken: () => TOKEN,
    delay: options.delay ?? (async () => undefined),
    spawnProcess,
    fetchImpl: options.fetchImpl ?? vi.fn(async (_url, request) => {
      expect(new Headers(request?.headers).get(DESKTOP_SESSION_HEADER)).toBe(TOKEN)
      return new Response(JSON.stringify({ status: 'ok' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }) as typeof fetch,
    logger: options.logger,
    onStartupProgress: options.onStartupProgress,
    onShutdownProgress: options.onShutdownProgress,
    onShutdownComponent: options.onShutdownComponent,
    awaitProcessExit: options.awaitProcessExit,
    environment: options.environment,
  })
  return { manager, child, spawnCalls }
}

describe('PythonBackendManager', () => {
  it('surfaces a backend data-root conflict before the listening handshake', async () => {
    const message = 'D:\\NetConsoleData 当前已由另一个 NetConsole Backend 使用。'
    const { manager } = createManager({ startupFailure: message })

    await expect(manager.start()).rejects.toThrow(message)
  })

  it('surfaces startup failure after listening without waiting for a health timeout', async () => {
    const child = new FakeChild(false)
    const fetchImpl = vi.fn(async () => {
      child.announceStartupFailure('application build failed')
      throw new Error('not ready')
    }) as typeof fetch
    const { manager } = createManager({ child, fetchImpl, startupTimeoutMs: 10_000 })

    await expect(manager.start()).rejects.toThrow('application build failed')

    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(manager.getStatus().state).toBe('failed')
  })

  it.each([
    { failure: 'exited', diagnostic: /code=7/ },
    { failure: 'startup_failed', diagnostic: /startup became unavailable/ },
  ])('does not adopt a valid health body after the child $failure', async ({ failure, diagnostic }) => {
    const child = new FakeChild(false)
    const fetchImpl = vi.fn(async () => {
      const response = new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      const readHealth = response.json.bind(response)
      response.json = async () => {
        const body = await readHealth()
        if (failure === 'exited') child.exit(7)
        else child.announceStartupFailure('startup became unavailable')
        return body
      }
      return response
    }) as typeof fetch
    const logs: string[] = []
    const { manager } = createManager({
      child, fetchImpl, startupTimeoutMs: 10_000, logger: event => logs.push(event),
    })
    const states: string[] = []
    manager.onStatusChange(value => states.push(value.state))

    await expect(manager.start()).rejects.toThrow(diagnostic)
    expect(states).not.toContain('ready')
    expect(manager.getStatus()).toMatchObject({ state: 'failed' })
    expect(manager.getStatus()).not.toHaveProperty('baseUrl')
    expect(logs).not.toContain('ELECTRON_BACKEND_READY')
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    if (failure === 'exited') expect(child.signals).toEqual([])
  })

  it.each(['confirmed stop', 'unexpected exit'])('isolates replacement startup from retired output after %s', async (retirement) => {
    const retired = new FakeChild(true, true, false)
    const replacement = new FakeChild()
    let requests = 0
    const stages: string[] = []
    const fetchImpl = vi.fn(async () => {
      const body = new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
      if (++requests === 2) {
        replacement.stdout.write('{"event":"netconsole.electron_backend.startup_stage","stage":"current_build","elapsed_ms":2}\n')
        // Node's process exit is independent from delivery of buffered stdout.
        expect(retired.exitCode).toBe(retirement === 'confirmed stop' ? 0 : 7)
        retired.stdout.write('{"event":"netconsole.electron_backend.startup_stage","stage":"retired_stage","elapsed_ms":99}\n')
        retired.announceStartupFailure('retired backend failure')
        if (retirement === 'unexpected exit') retired.emit('error', new Error('retired pipe error'))
        retired.stdout.end()
        retired.stderr.end()
      }
      return body
    }) as typeof fetch
    const { manager, spawnCalls } = createManager({
      child: retired, replacementChild: replacement, fetchImpl, startupTimeoutMs: 10_000,
      onStartupProgress: value => stages.push(value.stage),
    })
    await manager.start()
    if (retirement === 'confirmed stop') {
      await manager.stop()
      manager.configureStorage('/isolated/replacement', 'replacement')
    } else {
      retired.exit(7)
      expect(manager.getStatus().error).toContain('code=7')
    }
    await expect(manager.start()).resolves.toHaveProperty('baseUrl')
    expect(manager.getStatus().state).toBe('ready')
    expect(stages).toEqual(['current_build'])
    if (retirement === 'confirmed stop') {
      expect(spawnCalls[1].options.env).toMatchObject({ NETCONSOLE_ACTIVE_SITE_ID: 'replacement' })
    }
    await manager.stop()
    expect(retired.signals).toEqual([])
    expect(replacement.signals).toEqual([])
  })

  it('preserves valid registered choices for an Active Site startup failure', async () => {
    const child = new FakeChild(false)
    const fetchImpl = vi.fn(async () => {
      child.announceStartupFailure('当前局点设备数据库不满足安全启动条件', [
        { site_id: 'line-b', display_name: '备用局点' },
        { site_id: '../unsafe', display_name: '拒绝' },
      ])
      throw new Error('not ready')
    }) as typeof fetch
    const { manager } = createManager({ child, fetchImpl })

    const error = await manager.start().catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(BackendActiveSiteStartupError)
    expect(error).toMatchObject({ recoverySites: [{ siteId: 'line-b', displayName: '备用局点' }] })
  })

  it('starts once, sends the token through stdin, and uses a shell-free hidden child', async () => {
    const { manager, child, spawnCalls } = createManager()
    let handshake = ''
    child.stdin.on('data', (chunk) => { handshake += chunk.toString('utf8') })

    const [first, second] = await Promise.all([manager.start(), manager.start()])

    expect(first).toEqual(second)
    expect(first.baseUrl).toBe('http://127.0.0.1:43123')
    expect(spawnCalls).toHaveLength(1)
    expect(spawnCalls[0].args).not.toContain(TOKEN)
    expect(spawnCalls[0].args).toContain('0')
    expect(spawnCalls[0].options.shell).toBe(false)
    expect(spawnCalls[0].options.windowsHide).toBe(true)
    expect((spawnCalls[0].options.env as NodeJS.ProcessEnv).NETCONSOLE_DATA_ROOT).toBe(
      'D:\\NetConsoleData',
    )
    expect((spawnCalls[0].options.env as NodeJS.ProcessEnv).NETCONSOLE_RUNTIME_MODE).toBe(
      'desktop-development',
    )
    expect((spawnCalls[0].options.env as NodeJS.ProcessEnv).PYTHONUTF8).toBe('1')
    expect((spawnCalls[0].options.env as NodeJS.ProcessEnv).PYTHONIOENCODING).toBe('utf-8')
    expect(JSON.parse(handshake).session_token).toBe(TOKEN)
    expect(manager.getStatus()).toEqual({ state: 'ready', baseUrl: first.baseUrl })

    await manager.stop()

    expect(child.signals).toEqual([])
    expect(manager.getStatus()).toEqual({ state: 'stopped' })
  })

  it('passes an authorized site switch separately from an ordinary startup hint', async () => {
    const ordinary = createManager({ activeSiteId: 'site-a' })
    await ordinary.manager.start()
    const ordinaryEnvironment = ordinary.spawnCalls[0].options.env as NodeJS.ProcessEnv
    expect(ordinaryEnvironment.NETCONSOLE_ACTIVE_SITE_ID).toBe('site-a')
    expect(ordinaryEnvironment.NETCONSOLE_ACTIVE_SITE_MODE).toBeUndefined()
    await ordinary.manager.stop()

    const authorized = createManager({ activeSiteId: 'site-b', activeSiteMode: 'authorized_switch' })
    await authorized.manager.start()
    const authorizedEnvironment = authorized.spawnCalls[0].options.env as NodeJS.ProcessEnv
    expect(authorizedEnvironment.NETCONSOLE_ACTIVE_SITE_ID).toBe('site-b')
    expect(authorizedEnvironment.NETCONSOLE_ACTIVE_SITE_MODE).toBe('authorized_switch')
    await authorized.manager.stop()
  })

  it('records the packaged build identity returned by backend health', async () => {
    const logger = vi.fn()
    const commit = '29541dda879049c54ace0730c44fc6f3eb92b872'
    const { manager } = createManager({
      logger,
      fetchImpl: vi.fn(async () => new Response(JSON.stringify({
        status: 'ok',
        build_id: `v1.4.9+${commit}`,
        backend_commit: commit,
        frontend_commit: commit,
        edition: 'full',
        packaged_dirty: false,
        build_timestamp: '2026-08-14T08:00:00Z',
      }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch,
    })

    await manager.start()

    expect(logger).toHaveBeenCalledWith(
      'ELECTRON_BUILD_IDENTITY',
      `build_id=v1.4.9+${commit} backend_commit=${commit} frontend_commit=${commit} edition=full packaged_dirty=false build_timestamp=2026-08-14T08:00:00Z`,
    )
  })

  it('enables the fixed loopback development API only with an explicit development environment', async () => {
    const developmentToken = 'codex-development-token-abcdefghijklmnopqrstuvwxyz'
    const { manager, child, spawnCalls } = createManager({
      fetchImpl: vi.fn(async (_url, request) => {
        expect(new Headers(request?.headers).get(DESKTOP_SESSION_HEADER)).toBe(developmentToken)
        return new Response(JSON.stringify({ status: 'ok' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }) as typeof fetch,
      environment: {
        NETCONSOLE_DEV_MODE: '1',
        NETCONSOLE_DEV_BACKEND_PORT: '8000',
        NETCONSOLE_DEV_SESSION_TOKEN: developmentToken,
      },
    })
    let handshake = ''
    child.stdin.on('data', (chunk) => { handshake += chunk.toString('utf8') })

    await manager.start()

    expect(spawnCalls[0].args).toContain('--dev-mode')
    expect(spawnCalls[0].args).toContain('8000')
    expect(spawnCalls[0].args).not.toContain(developmentToken)
    expect((spawnCalls[0].options.env as NodeJS.ProcessEnv).NETCONSOLE_DEV_SESSION_TOKEN).toBeUndefined()
    expect(JSON.parse(handshake).session_token).toBe(developmentToken)
    await manager.stop()
  })

  it('never enables development endpoints for the packaged runtime', async () => {
    const { manager, spawnCalls } = createManager({
      runtimeMode: 'desktop-packaged',
      environment: {
        NETCONSOLE_DEV_MODE: '1',
        NETCONSOLE_DEV_BACKEND_PORT: '8000',
        NETCONSOLE_DEV_SESSION_TOKEN: 'codex-development-token-abcdefghijklmnopqrstuvwxyz',
      },
    })

    await manager.start()

    expect(spawnCalls[0].args).not.toContain('--dev-mode')
    expect(spawnCalls[0].args).toContain('0')
    await manager.stop()
  })

  it('rejects an invalid fixed development backend port before spawning', async () => {
    const { manager, spawnCalls } = createManager({
      environment: {
        NETCONSOLE_DEV_MODE: '1',
        NETCONSOLE_DEV_BACKEND_PORT: '70000',
      },
    })

    await expect(manager.start()).rejects.toThrow('between 1 and 65535')
    expect(spawnCalls).toHaveLength(0)
  })

  it('rejects a backend announcement that differs from the fixed development port', async () => {
    const { manager } = createManager({
      announcedPort: 43123,
      environment: {
        NETCONSOLE_DEV_MODE: '1',
        NETCONSOLE_DEV_BACKEND_PORT: '8000',
      },
    })

    await expect(manager.start()).rejects.toThrow('unexpected fixed development port')
  })

  it('reports an unexpected exit after readiness', async () => {
    const { manager, child } = createManager()
    const statuses: string[] = []
    manager.onStatusChange((status) => statuses.push(status.state))
    await manager.waitUntilReady()

    child.exit(7)

    expect(manager.getStatus().state).toBe('failed')
    expect(manager.getStatus().error).toContain('code=7')
    expect(manager.getStatus()).not.toHaveProperty('baseUrl')
    expect(() => manager.getRuntimeInfo()).toThrow('not ready')
    expect(statuses).toEqual(['starting', 'ready', 'failed'])
    await expect(manager.stop()).rejects.toThrow('code=7')
    expect(child.signals).toEqual([])
    expect(manager.getStatus().state).toBe('failed')
  })

  it('contains a Windows child-pipe close error during runtime teardown', async () => {
    const logs: string[] = []
    const { manager, child } = createManager({ logger: event => logs.push(event) })
    await manager.start()

    expect(() => child.stderr.emit('error', new Error('pipe closed during process exit'))).not.toThrow()
    expect(logs).toContain('ELECTRON_BACKEND_PIPE_ERROR')

    await manager.stop()
  })

  it('reports escalation as failure even after a shutdown marker', async () => {
    const child = new FakeChild(false)
    child.stdin.on('data', (chunk) => {
      if (chunk.toString('utf8').includes('"command":"shutdown"')) {
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
      }
    })
    const { manager } = createManager({ child, processExitTimeoutMs: 5 })

    await manager.start()
    await expect(manager.stop()).rejects.toThrow('required forced termination')

    expect(child.signals).toContain('SIGTERM')
    expect(manager.hasExitedAfterUnconfirmedDrain()).toBe(false)
    expect(manager.isOwnedProcessAlive()).toBe(false)
    expect(manager.getStatus().state).toBe('failed')
  })

  it('releases timed-out exit observers without forgetting a still-owned child', async () => {
    const child = new FakeChild(false, false)
    child.stdin.on('data', (chunk) => {
      if (!chunk.toString('utf8').includes('"command":"shutdown"')) return
      child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
      child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
    })
    const { manager } = createManager({ child, processExitTimeoutMs: 5 })
    await manager.start()
    const exitObservers = child.listeners('exit')
    const closeObservers = child.listeners('close')

    await expect(manager.stop()).rejects.toThrow('did not exit after termination escalation')
    expect(child.signals).toEqual(['SIGTERM', 'SIGKILL'])
    expect(child.listeners('exit')).toEqual(exitObservers)
    expect(child.listeners('close')).toEqual(closeObservers)
    expect(manager.isOwnedProcessAlive()).toBe(true)
    expect(manager.getStatus().state).toBe('failed')

    child.exit(4)
    expect(manager.isOwnedProcessAlive()).toBe(false)
  })

  it.each([
    { ack: false, explicit: true, code: 4, reason: /unconfirmed shutdown drain/ },
    { ack: true, explicit: false, code: 7, reason: /code=7/ },
    { ack: false, explicit: false, code: 9, reason: /code=9/ },
    { ack: true, explicit: false, code: null, reason: /signal=SIGTERM/ },
  ])('fails promptly without forcing an already exiting ordinary child ($ack/$explicit/$code)', async (
    { ack, explicit, code, reason },
  ) => {
    const child = new FakeChild(false)
    child.stdin.on('data', (chunk) => {
      if (!chunk.toString('utf8').includes('"command":"shutdown"')) return
      if (ack) child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
      if (explicit) child.stdout.write('{"event":"netconsole.electron_backend.shutdown_failed","reason":"DRAIN_UNCONFIRMED"}\n')
      queueMicrotask(() => child.exit(code, code === null ? 'SIGTERM' : null))
    })
    const logs: string[] = []
    const { manager } = createManager({
      child, shutdownAckTimeoutMs: 5_000, shutdownGracefulTimeoutMs: 5_000,
      logger: event => logs.push(event),
    })
    await manager.start()
    await expect(manager.stop()).rejects.toThrow(reason)
    await expect(manager.stop()).rejects.toThrow(reason) // Preserve the failed exit result, without another kill.
    expect(manager.hasExitedAfterUnconfirmedDrain()).toBe(code !== null)
    expect(manager.getStatus().state).toBe('failed')
    expect(manager.isOwnedProcessAlive()).toBe(false)
    expect(child.signals).toEqual([])
    expect(logs).not.toContain('ELECTRON_BACKEND_STOPPED')
    expect(logs).not.toContain('ELECTRON_BACKEND_SHUTDOWN_COMPLETE_TIMEOUT')
    expect(logs).not.toContain('ELECTRON_BACKEND_SHUTDOWN_RECEIVED_TIMEOUT')
  })

  it('tracks an unconfirmed drain until natural exit without resending or killing', async () => {
    const child = new FakeChild(false)
    const commands: string[] = []
    child.stdin.on('data', (chunk) => {
      const { command } = JSON.parse(chunk.toString('utf8')) as { command: string }
      if (command) commands.push(command)
      if (command === 'shutdown') {
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_failed","reason":"DRAIN_UNCONFIRMED"}\n')
      }
    })
    const { manager } = createManager({ child, processExitTimeoutMs: 5 })
    await manager.start()
    await expect(manager.stop()).rejects.toThrow('unconfirmed shutdown drain')
    expect(manager.isOwnedProcessAlive()).toBe(true)
    expect(manager.hasExitedAfterUnconfirmedDrain()).toBe(false)
    await expect(manager.start()).rejects.toThrow('still running after a failed stop')
    await expect(manager.stop()).rejects.toThrow('unconfirmed shutdown drain')
    expect(commands).toEqual(['shutdown'])
    expect(child.signals).toEqual([])

    child.exit(4)
    expect(manager.isOwnedProcessAlive()).toBe(false)
    expect(manager.hasExitedAfterUnconfirmedDrain()).toBe(true)
    await expect(manager.stop()).rejects.toThrow('unconfirmed shutdown drain')
    expect(manager.getStatus().state).toBe('failed')
    expect(commands).toEqual(['shutdown'])
    expect(child.signals).toEqual([])
  })

  it('does not promote a graceful marker with a nonzero natural process exit', async () => {
    const child = new FakeChild(false)
    child.stdin.on('data', (chunk) => {
      const { command } = JSON.parse(chunk.toString('utf8')) as { command?: string }
      if (command === 'shutdown') {
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
      }
      if (command === 'exit') queueMicrotask(() => child.exit(6))
    })
    const { manager } = createManager({ child })
    await manager.start()
    await expect(manager.stop()).rejects.toThrow('code=6')
    expect(manager.getStatus().state).toBe('failed')
    expect(child.signals).toEqual([])
  })

  it('requires an actual zero exit even if a process emits close after the graceful marker', async () => {
    const child = new FakeChild(false)
    child.stdin.on('data', (chunk) => {
      const { command } = JSON.parse(chunk.toString('utf8')) as { command?: string }
      if (command === 'shutdown') {
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
      }
      if (command === 'exit') queueMicrotask(() => child.emit('close', null, null))
    })
    const { manager } = createManager({ child })
    await manager.start()
    await expect(manager.stop()).rejects.toThrow('without confirmed graceful shutdown')
    expect(manager.getStatus().state).toBe('failed')
    expect(child.signals).toEqual([])
    child.exit(0)
  })

  it.each([
    { exit: true, drain: true, success: true },
    { exit: true, drain: false, success: false },
    { exit: false, drain: true, success: false },
  ])('requires confirmed successful restart drain and OS exit ($exit $drain)', async ({ exit, drain, success }) => {
    const child = new FakeChild(false)
    child.stdin.on('data', (chunk: Buffer) => {
      const request = JSON.parse(chunk.toString('utf8'))
      if (request.command === 'prepare_restart') {
        child.stdout.write(JSON.stringify({
          event: 'netconsole.electron_backend.restart_prepared',
          ready: true, reason: '', ticket: request.ticket, active_tasks: 0,
        }) + '\n')
      } else if (request.command === 'shutdown') {
        expect(request.reason).toBe('scheduled_restart')
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        child.stdout.write(JSON.stringify({
          event: 'netconsole.electron_backend.restart_drain', successful: drain,
        }) + '\n')
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
      } else if (request.command === 'exit' && exit) {
        if (drain) setTimeout(() => child.exit(0), 25)
        else child.exit(0)
      }
    })
    const { manager, spawnCalls } = createManager({ child, processExitTimeoutMs: 10, restartProcessExitTimeoutMs: 75 })
    await manager.start()
    const reservation = await manager.prepareRestart()
    expect(reservation).toMatchObject({ ready: true, activity: { active_tasks: 0 } })
    const stop = manager.stop({ ticket: reservation.ticket, reason: 'scheduled_restart' })
    if (success) await expect(stop).resolves.toBeUndefined()
    else await expect(stop).rejects.toThrow('did not complete graceful shutdown')
    expect(child.signals).toHaveLength(0)
    if (!exit) {
      await expect(manager.start()).rejects.toThrow('is still running')
      expect(spawnCalls).toHaveLength(1)
    }
  })

  it('moves to failed when setup fails before a child is spawned', async () => {
    const spawnProcess = vi.fn()
    const manager = new PythonBackendManager({
      executable: 'python.exe',
      argumentsPrefix: ['-m', 'netconsole.backend.electron_runtime'],
      projectRoot: 'C:\\NetConsole',
      dataRoot: 'C:\\NetConsoleData',
      runtimeMode: 'desktop-development',
      createToken: () => 'invalid',
      spawnProcess,
    })

    await expect(manager.start()).rejects.toThrow('invalid token')
    expect(spawnProcess).not.toHaveBeenCalled()
    expect(manager.getStatus()).toEqual({
      state: 'failed',
      error: 'Python backend token generator returned an invalid token',
    })
  })

  it('fails clearly when the child cannot start', async () => {
    const child = new FakeChild(false)
    const { manager } = createManager({
      child,
      fetchImpl: vi.fn(async () => {
        child.emit('error', new Error('spawn failed'))
        throw new Error('connection refused')
      }) as typeof fetch,
    })

    await expect(manager.start()).rejects.toThrow('spawn failed')
    expect(manager.getStatus().state).toBe('failed')
  })

  it('fails on a health timeout and stops only its owned child', async () => {
    const child = new FakeChild(false)
    const manager = new PythonBackendManager({
      executable: 'python.exe',
      argumentsPrefix: ['-m', 'netconsole.backend.electron_runtime'],
      projectRoot: 'C:\\NetConsole',
      dataRoot: 'C:\\NetConsoleData',
      runtimeMode: 'desktop-development',
      startupTimeoutMs: 2,
      stopTimeoutMs: 1,
      pollIntervalMs: 1,
      createToken: () => TOKEN,
      spawnProcess: () => {
        queueMicrotask(() => child.announce())
        return child
      },
      fetchImpl: vi.fn(async () => { throw new Error('not ready') }) as typeof fetch,
    })

    await expect(manager.start()).rejects.toThrow(/stage watchdog.*stage_reported_at=unknown; no_progress=\d+ms; startup_total=\d+ms/)
    expect(child.signals[0]).toBe('SIGTERM')
    expect(manager.getStatus().state).toBe('failed')
  })

  it('keeps a running backend alive when graceful shutdown acknowledgement times out', async () => {
    const child = new FakeChild(false, false)
    let emitShutdownComplete = false
    child.stdin.on('data', (chunk) => {
      const command = chunk.toString('utf8')
      if (command.includes('"command":"shutdown"')) {
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        if (emitShutdownComplete) {
          child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
        }
      }
      if (command.includes('"command":"exit"')) queueMicrotask(() => child.exit(0))
    })
    const { manager, spawnCalls } = createManager({
      child,
      shutdownGracefulTimeoutMs: 5,
    })
    await manager.start()

    await expect(manager.stop()).rejects.toThrow('did not complete graceful shutdown')

    expect(child.signals).toEqual([])
    expect(manager.isOwnedProcessAlive()).toBe(true)
    expect(manager.getStatus().state).toBe('failed')

    emitShutdownComplete = true
    await manager.stop()

    expect(spawnCalls).toHaveLength(1)
    expect(child.exitCode).toBe(0)
    expect(manager.getStatus().state).toBe('stopped')
  })

  it('redacts a token even if the child writes it to output', async () => {
    const logs: string[] = []
    const { manager, child } = createManager({
      logger: (event, detail) => logs.push(`${event} ${detail ?? ''}`),
    })
    const start = manager.start()
    child.stdout.write(`session_token=${TOKEN}\n`)
    await start
    await manager.stop()

    expect(logs.join('\n')).not.toContain(TOKEN)
    expect(logs.join('\n')).toContain('session_token=***')
  })

  it('does not escalate while graceful shutdown is still draining', async () => {
    vi.useFakeTimers()
    try {
      const child = new FakeChild(false)
      child.stdin.on('data', (chunk) => {
        if (!chunk.toString('utf8').includes('"command":"shutdown"')) return
        child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
        setTimeout(() => child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n'), 20_000)
        child.stdin.on('data', (exitChunk) => {
          if (exitChunk.toString('utf8').includes('"command":"exit"')) queueMicrotask(() => child.exit(0))
        })
      })
      const { manager } = createManager({ child })
      await manager.start()
      const stopping = manager.stop()
      await vi.advanceTimersByTimeAsync(15_000)
      expect(child.signals).toEqual([])
      await vi.advanceTimersByTimeAsync(5_000)
      await stopping
      expect(child.signals).toEqual([])
      expect(manager.getStatus().state).toBe('stopped')
    } finally {
      vi.useRealTimers()
    }
  })

  it('forwards component drain traces with resource counts to the desktop lifecycle', async () => {
    const traces: Array<Record<string, unknown>> = []
    const child = new FakeChild(false)
    const { manager } = createManager({
      child,
      onShutdownComponent: (trace) => traces.push(trace as unknown as Record<string, unknown>),
    })
    await manager.start()
    const stopping = manager.stop()
    child.stdout.write(`${JSON.stringify({
      event: 'netconsole.electron_backend.shutdown_component',
      component_name: 'uvicorn_connections',
      status: 'DRAINING',
      phase: 'http_connections',
      active_connections: 2,
      active_tasks: 1,
      failure_reason: '',
    })}\n`)
    child.stdout.write('{"event":"netconsole.electron_backend.shutdown_received"}\n')
    child.stdout.write('{"event":"netconsole.electron_backend.shutdown_complete"}\n')
    child.stdin.on('data', (chunk) => {
      if (chunk.toString('utf8').includes('"command":"exit"')) {
        queueMicrotask(() => child.exit(0))
      }
    })
    await stopping

    expect(traces).toEqual([{
      componentName: 'uvicorn_connections',
      status: 'DRAINING',
      phase: 'http_connections',
      activeConnections: 2,
      activeTasks: 1,
    }])
  })

  it.each(['before handshake', 'during health check'])('cancels replacement startup %s using its own stop path', async (phase) => {
    const retired = new FakeChild()
    const replacement = new FakeChild(false)
    const commands: string[] = []
    replacement.stdin.on('data', chunk => {
      const value = JSON.parse(chunk.toString('utf8')) as { command?: string }
      if (value.command) commands.push(value.command)
    })
    let enteredHealth!: () => void
    const healthStarted = new Promise<void>(resolve => { enteredHealth = resolve })
    let calls = 0
    const fetchImpl = vi.fn(async (_url, request) => {
      if (++calls === 1) return new Response('{"status":"ok"}', { status: 200 })
      enteredHealth()
      return new Promise<Response>((_resolve, reject) => {
        request?.signal?.addEventListener('abort', () => reject(new Error('aborted')), { once: true })
      })
    }) as typeof fetch
    const logs: string[] = []
    const { manager } = createManager({
      child: retired, replacementChild: replacement, fetchImpl,
      startupTimeoutMs: 10_000, shutdownAckTimeoutMs: 10, processExitTimeoutMs: 30,
      logger: event => logs.push(event),
    })
    await manager.start()
    await manager.stop()
    expect(retired.signals).toEqual([])
    expect(logs).toContain('ELECTRON_BACKEND_SHUTDOWN_ACKNOWLEDGED')

    manager.configureStorage('/isolated/replacement', 'replacement')
    const startup = expect(manager.start()).rejects.toThrow('cancelled')
    if (phase === 'during health check') await healthStarted
    await Promise.all([expect(manager.stop()).resolves.toBeUndefined(), startup])

    expect(commands).toEqual([])
    expect(replacement.signals).toEqual(['SIGTERM'])
    expect(retired.signals).toEqual([])
    expect(logs).not.toContain('ELECTRON_BACKEND_SHUTDOWN_RECEIVED_TIMEOUT')
    expect(manager.isOwnedProcessAlive()).toBe(false)
    expect(manager.getStatus().state).toBe('stopped')
  })

  it('cancels a pre-handshake startup without waiting for the startup watchdog', async () => {
    const child = new FakeChild(false)
    const { manager } = createManager({
      child,
      startupTimeoutMs: 60_000,
      startupHardTimeoutMs: 60_000,
      autoAnnounce: false,
      delay: () => new Promise(() => undefined),
      fetchImpl: vi.fn() as typeof fetch,
    })
    const starting = manager.start()
    await Promise.resolve()
    const stopped = manager.stop()
    await stopped
    await expect(starting).rejects.toThrow()
    expect(child.signals.length).toBeGreaterThan(0)
    expect(manager.getStatus().state).toBe('stopped')
  })

  it('does not leak a child when stop wins during spawn', async () => {
    const child = new FakeChild(false)
    let manager: PythonBackendManager | undefined
    const original = createManager({ child, autoAnnounce: false, fetchImpl: vi.fn() as typeof fetch })
    manager = original.manager
    const spawnProcess = vi.fn(() => {
      void manager?.stop()
      return child
    })
    const raced = new PythonBackendManager({
      executable: 'C:\\Python\\python.exe',
      argumentsPrefix: ['-m', 'netconsole.backend.electron_runtime'],
      projectRoot: 'C:\\NetConsole',
      dataRoot: 'D:\\NetConsoleData',
      runtimeMode: 'desktop-development',
      startupTimeoutMs: 50,
      pollIntervalMs: 1,
      createToken: () => TOKEN,
      spawnProcess,
      fetchImpl: vi.fn() as typeof fetch,
    })
    manager = raced

    await expect(raced.start()).rejects.toThrow()
    expect(child.signals.length).toBeGreaterThan(0)
    expect(raced.isOwnedProcessAlive()).toBe(false)
  })

  it('cancels a slow application build health wait and terminates its startup child', async () => {
    const child = new FakeChild(false)
    const fetchImpl = vi.fn((_url: string | URL | Request, request?: RequestInit) => new Promise<Response>((_resolve, reject) => {
      request?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true })
    })) as typeof fetch
    const { manager } = createManager({
      child,
      startupTimeoutMs: 60_000,
      startupHardTimeoutMs: 60_000,
      fetchImpl,
    })
    const starting = manager.start()
    await vi.waitFor(() => expect(fetchImpl).toHaveBeenCalled())
    await manager.stop()
    await expect(starting).rejects.toThrow('cancelled')
    expect(child.signals.length).toBeGreaterThan(0)
    expect(manager.getStatus().state).toBe('stopped')
  })

  it('allows a disk-heavy startup stage to make valid progress after thirty seconds', async () => {
    vi.useFakeTimers()
    try {
      let releaseSlowStage: (() => void) | undefined
      let healthAttempts = 0
      const { manager, child } = createManager({
        startupTimeoutMs: 30_000,
        startupHardTimeoutMs: 60_000,
        delay: () => new Promise<void>((resolvePromise) => { releaseSlowStage = resolvePromise }),
        fetchImpl: vi.fn(async () => {
          healthAttempts += 1
          if (healthAttempts === 1) throw new Error('application is still building')
          return new Response(JSON.stringify({ status: 'ok' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }) as typeof fetch,
      })
      const starting = manager.start()
      child.stdout.write('{"event":"netconsole.electron_backend.startup_stage","stage":"active_site_database_initializing","elapsed_ms":1}\n')
      await vi.advanceTimersByTimeAsync(31_000)
      expect(manager.getStatus().state).toBe('starting')
      releaseSlowStage?.()
      await starting
      expect(manager.getStatus().state).toBe('ready')
      await manager.stop()
    } finally {
      vi.useRealTimers()
    }
  })

  it('supports twenty complete start-run-stop-restart lifecycle rounds', async () => {
    const children: FakeChild[] = []
    const manager = new PythonBackendManager({
      executable: 'python.exe',
      argumentsPrefix: ['-m', 'netconsole.backend.electron_runtime'],
      projectRoot: 'C:\\NetConsole',
      dataRoot: 'D:\\NetConsoleData',
      runtimeMode: 'desktop-development',
      startupTimeoutMs: 100,
      pollIntervalMs: 1,
      createToken: () => TOKEN,
      spawnProcess: () => {
        const child = new FakeChild()
        children.push(child)
        queueMicrotask(() => child.announce(43_000 + children.length))
        return child
      },
      fetchImpl: vi.fn(async () => new Response(JSON.stringify({ status: 'ok' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch,
    })

    for (let round = 0; round < 20; round += 1) {
      await manager.start()
      expect(manager.getStatus().state).toBe('ready')
      await manager.stop()
      expect(manager.getStatus().state).toBe('stopped')
    }
    expect(children).toHaveLength(20)
    expect(children.every((child) => child.exitCode === 0)).toBe(true)
  })

  it('logs the owned backend process exit with pid, code, and signal', async () => {
    const logs: string[] = []
    const { manager, child } = createManager({
      logger: (event, detail) => logs.push(`${event} ${detail ?? ''}`),
    })
    child.pid = 24680

    await manager.start()
    await manager.stop()

    expect(logs).toContain('ELECTRON_BACKEND_PROCESS_EXITED pid=24680 code=0 signal=none')
  })
})

const SIDECAR_HOST = {
  isPackaged: false, runtimeMode: 'desktop-development',
  executable: '/repo/.venv/bin/python', projectRoot: '/repo',
} as const
const SIDECAR_ROOT = '/test-data/NetConsole/_runs/electron-test/run-test/active'
const SIDECAR_AUTHORITY = '00000000-0000-0000-0000-000000000001'

function sidecarPin() {
  return {
    authority_site: SIDECAR_AUTHORITY, site: 'demo', mode: 'OFFLINE_REPLAY' as const,
    run_id: 'v2run_' + 'a'.repeat(32), ledger_sha256: 'e'.repeat(64),
    directory_identity: [0, 1] as const, lock_identity: [0, 2] as const, ledger_identity: [0, 3] as const,
  }
}

describe.skipIf(process.platform === 'win32')('explicit development terminal replay sidecar', () => {
  it('waits for writer exit and sends only the pinned private stdin handoff with a separate token', async () => {
    const { createServer } = await import('node:http')
    const child = new FakeChild()
    const control: unknown[] = []
    const healthHeaders: unknown[] = []
    const endpoint = createServer((req, res) => {
      healthHeaders.push(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()])
      res.writeHead(req.url === '/api/health' ? 200 : 404, { 'Content-Type': 'application/json' })
      res.end('{"status":"ok"}')
    })
    await new Promise<void>((resolve) => endpoint.listen(0, '127.0.0.1', resolve))
    const address = endpoint.address()
    if (!address || typeof address === 'string') throw new Error('no temporary loopback listener')
    child.stdin.on('data', (chunk) => control.push(JSON.parse(chunk.toString('utf8'))))
    let finishWriter!: () => void
    const writerClosed = new Promise<void>((resolve) => { finishWriter = resolve })
    const spawnProcess = vi.fn<SpawnProcess>(() => {
      queueMicrotask(() => child.announce(address.port))
      return child
    })
    vi.stubEnv('NETCONSOLE_DEV_SESSION_TOKEN', TOKEN)
    vi.stubEnv('NETCONSOLE_DEV_BACKEND_PORT', '43434')
    vi.stubEnv('NETCONSOLE_ALLOW_PRODUCTION_WRITE', '1')
    vi.stubEnv('PYTHONPATH', '/ordinary/main')
    const pin = sidecarPin()
    const expectedPin = sidecarPin()
    const sidecar = PythonBackendManager.terminalReplaySidecar(
      SIDECAR_HOST, { activeDataRoot: SIDECAR_ROOT, authoritySite: SIDECAR_AUTHORITY, terminalPin: pin, writerClosed },
      { spawnProcess },
    )
    try {
      const started = sidecar.start()
      await Promise.resolve()
      expect(spawnProcess).not.toHaveBeenCalled()
      pin.run_id = 'v2run_' + 'b'.repeat(32)
      finishWriter()
      const { apiToken } = await started
      expect(apiToken).not.toBe(TOKEN)
      expect(healthHeaders).toEqual([apiToken])
      expect(control).toEqual([{ session_token: apiToken, ground_terminal_pin: expectedPin }])
      const [[command, args, options]] = spawnProcess.mock.calls
      expect(command).toBe(SIDECAR_HOST.executable)
      expect(args).toEqual([
        '-m', 'netconsole.backend.electron_runtime', '--v2-repository-replay',
        '--host', '127.0.0.1', '--port', '0', '--dev-mode',
      ])
      expect(options.env).toMatchObject({
        NETCONSOLE_COLLECTION_MODE: 'disabled', NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
        NETCONSOLE_STORAGE_MODE: 'isolated_test', NETCONSOLE_RUNTIME_MODE: 'test',
        NETCONSOLE_DATA_ROOT: SIDECAR_ROOT,
        NETCONSOLE_V2_REPOSITORY_ROOT: '/test-data/NetConsole/_runs/electron-test/run-test/v2-shadow',
        PYTHONPATH: '/repo/src',
      })
      const processInputs = JSON.stringify([args, options.env])
      for (const value of [expectedPin.ledger_sha256, expectedPin.run_id, pin.run_id, apiToken, TOKEN, 'ground_terminal_pin']) {
        expect(processInputs).not.toContain(value)
      }
      await sidecar.stop()
      expect(control.slice(1)).toEqual([{ command: 'shutdown' }, { command: 'exit' }])
      expect(child.exitCode).toBe(0)
      expect(child.signals).toEqual([])
      await expect(sidecar.start()).rejects.toThrow('has been stopped')
    } finally {
      await sidecar.stop()
      vi.unstubAllEnvs()
      endpoint.closeAllConnections()
      await new Promise<void>((resolve) => endpoint.close(() => resolve()))
    }
  })

  it('does not spawn on failed writer exit, cancellation, malformed handoff or packaged host', async () => {
    const spawnProcess = vi.fn<SpawnProcess>(() => new FakeChild())
    const activeDataRoot = SIDECAR_ROOT
    const rejected = PythonBackendManager.terminalReplaySidecar(
      SIDECAR_HOST,
      { activeDataRoot, authoritySite: SIDECAR_AUTHORITY, terminalPin: sidecarPin(), writerClosed: Promise.reject(new Error('writer did not exit')) },
      { spawnProcess },
    )
    await expect(rejected.start()).rejects.toThrow('writer exit was not confirmed')
    let finishWriter!: () => void
    const writerClosed = new Promise<void>((resolve) => { finishWriter = resolve })
    const descriptor = { activeDataRoot, authoritySite: SIDECAR_AUTHORITY, terminalPin: sidecarPin(), writerClosed }
    const cancelled = PythonBackendManager.terminalReplaySidecar(SIDECAR_HOST, descriptor, { spawnProcess })
    const started = cancelled.start()
    await cancelled.stop()
    finishWriter()
    await expect(started).rejects.toThrow('has been stopped')
    expect(() => PythonBackendManager.terminalReplaySidecar(
      { ...SIDECAR_HOST, isPackaged: true }, descriptor, { spawnProcess },
    )).toThrow('development host')
    const terminalPin = { ...sidecarPin(), ledger_path: '/not-registered' }
    expect(() => PythonBackendManager.terminalReplaySidecar(
      SIDECAR_HOST, { ...descriptor, terminalPin }, { spawnProcess },
    )).toThrow('Invalid writer terminal pin')
    expect(() => PythonBackendManager.terminalReplaySidecar(
      SIDECAR_HOST, { ...descriptor, authoritySite: 'not-enrolled' }, { spawnProcess },
    )).toThrow('differs from the enrolled repository')
    expect(spawnProcess).not.toHaveBeenCalled()
  })

  it('keeps a normal manager on its unchanged argument and handshake path', async () => {
    const child = new FakeChild()
    const control: unknown[] = []
    child.stdin.on('data', (chunk) => control.push(JSON.parse(chunk.toString('utf8'))))
    const { manager, spawnCalls } = createManager({
      child, environment: { NETCONSOLE_DEV_MODE: '1', NETCONSOLE_DEV_SESSION_TOKEN: TOKEN },
    })
    try {
      await manager.start()
      expect(control).toEqual([{ session_token: TOKEN }])
      expect(spawnCalls[0].args).not.toContain('--v2-repository-replay')
    } finally {
      await manager.stop()
    }
  })
})
