import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { dirname, isAbsolute, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, it, vi } from 'vitest'

import { PythonBackendManager } from '../src/main/backend-manager'

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const python = process.env.NETCONSOLE_PYTHON

it.skipIf(!python || !['linux', 'darwin'].includes(process.platform))(
  'reports actual Desktop Ground drain failure without forcing the naturally exiting Python child', async () => {
    if (!python || !isAbsolute(python)) throw new Error('An absolute NETCONSOLE_PYTHON test executable is required')
    const testRoot = process.env.NETCONSOLE_DATA_ROOT
    if (!testRoot || !isAbsolute(testRoot)) throw new Error('Vitest must establish isolated test storage')
    const parent = resolve(dirname(testRoot), '_runs', 'shutdown-failure-process')
    await mkdir(parent, { recursive: true })
    const root = await mkdtemp(resolve(parent, 'run-'))
    const active = resolve(root, 'active')
    await mkdir(active, { mode: 0o700 })
    const code = [
      'from netconsole.backend import electron_runtime',
      'from netconsole.backend.api import main as api',
      'api.find_iperf_tool = lambda paths: None',
      'original = electron_runtime.create_app',
      'def unconfirmed():',
      '    raise OSError("synthetic Ground drain failure")',
      'def configure(*args, **kwargs):',
      '    app = original(*args, **kwargs)',
      '    app.state.ground_unattended_application_service.close = unconfirmed',
      '    return app',
      'electron_runtime.create_app = configure',
      'raise SystemExit(electron_runtime.main())',
    ].join('\n')
    const logs: string[] = []
    const manager = new PythonBackendManager({
      executable: python, argumentsPrefix: ['-c', code], projectRoot, dataRoot: active,
      runtimeMode: 'desktop-development', storageMode: 'isolated_test', pythonPath: resolve(projectRoot, 'src'),
      environment: {
        NETCONSOLE_COLLECTION_MODE: 'disabled',
        NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
        NETCONSOLE_V2_REPOSITORY_ROOT: undefined,
        NETCONSOLE_V2_SITE_UUID: undefined,
        NETCONSOLE_V2_REPOSITORY_PROFILE: undefined,
        NETCONSOLE_DEV_MODE: '0',
      },
      logger: (event, detail) => logs.push(`${event} ${detail ?? ''}`),
    })
    try {
      const { baseUrl } = await manager.start()
      await expect(manager.stop()).rejects.toThrow(/unconfirmed shutdown drain|code=4/)
      await vi.waitFor(() => expect(manager.isOwnedProcessAlive()).toBe(false), { timeout: 4_000, interval: 25 })
      await expect(fetch(`${baseUrl}/api/health`, { signal: AbortSignal.timeout(1_000) })).rejects.toThrow()
      expect(manager.getStatus().state).toBe('failed')
      expect(manager.hasExitedAfterUnconfirmedDrain()).toBe(true)
      expect(logs.join('\n')).toContain('code=4')
      expect(logs.join('\n')).not.toMatch(/ELECTRON_BACKEND_(STOPPED|TERMINATE_REQUESTED|SHUTDOWN_COMPLETE_TIMEOUT)/)
    } finally {
      await manager.stop().catch(() => undefined)
      if (!manager.isOwnedProcessAlive()) await rm(root, { recursive: true })
    }
  }, 60_000,
)
