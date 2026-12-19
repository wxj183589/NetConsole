import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { dirname, isAbsolute, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

import { expect, it } from 'vitest'

import { PythonBackendManager } from '../src/main/backend-manager'

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const python = process.env.NETCONSOLE_PYTHON

it.skipIf(!python || !['linux', 'darwin'].includes(process.platform))(
  'never marks a stale authenticated Python health response ready after observed natural exit', async () => {
    if (!python || !isAbsolute(python)) throw new Error('An absolute NETCONSOLE_PYTHON test executable is required')
    const testRoot = process.env.NETCONSOLE_DATA_ROOT
    if (!testRoot || !isAbsolute(testRoot)) throw new Error('Vitest must establish isolated test storage')
    const parent = resolve(dirname(testRoot), '_runs', 'startup-process')
    await mkdir(parent, { recursive: true })
    const root = await mkdtemp(resolve(parent, 'run-'))
    const active = resolve(root, 'active')
    await mkdir(active, { mode: 0o700 })
    let child: ChildProcessWithoutNullStreams | undefined
    let exit: unknown[] | undefined
    let observedHealth = false
    const logs: string[] = []
    const startupStages: string[] = []
    const manager = new PythonBackendManager({
      executable: python, projectRoot, dataRoot: active, storageMode: 'isolated_test',
      runtimeMode: 'desktop-development', pythonPath: resolve(projectRoot, 'src'),
      argumentsPrefix: ['-c', [
        'from netconsole.backend.api import main as api',
        'from netconsole.backend import electron_runtime',
        'api.find_iperf_tool = lambda paths: None',
        'raise SystemExit(electron_runtime.main())',
      ].join('\n')],
      environment: {
        NETCONSOLE_COLLECTION_MODE: 'disabled',
        NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
        NETCONSOLE_V2_REPOSITORY_ROOT: undefined,
        NETCONSOLE_V2_SITE_UUID: undefined,
        NETCONSOLE_V2_REPOSITORY_PROFILE: undefined,
        NETCONSOLE_DEV_MODE: '0',
      },
      spawnProcess: (file, args, options) => {
        child = spawn(file, args, { ...options, stdio: 'pipe' })
        return child
      },
      fetchImpl: async (input, options) => {
        const response = await fetch(input, options)
        if (!response.ok) return response
        const body = await response.text()
        if (JSON.parse(body).status !== 'ok') return new Response(body, { status: response.status })
        observedHealth = true
        if (!child) throw new Error('No owned process')
        const owned = child
        const exited = once(owned, 'exit', { signal: AbortSignal.timeout(10_000) })
        const lines = createInterface({ input: owned.stdout })
        lines.on('line', line => {
          if (line.includes('"event":"netconsole.electron_backend.shutdown_complete"')) {
            owned.stdin.write('{"command":"exit"}\n')
          }
        })
        try {
          owned.stdin.write('{"command":"shutdown"}\n')
          exit = await exited
        } finally {
          lines.close()
        }
        // Deliberately deliver valid buffered HTTP evidence only after the
        // real child has naturally exited and the manager observed its exit.
        return new Response(body, { status: response.status })
      },
      logger: event => logs.push(event),
      onStartupMilestone: stage => startupStages.push(stage),
    })
    try {
      await expect(manager.start()).rejects.toThrow(/exited unexpectedly \(code=0/)
      expect(observedHealth).toBe(true)
      expect(exit).toEqual([0, null])
      expect(manager.isOwnedProcessAlive()).toBe(false)
      expect(manager.getStatus()).toMatchObject({ state: 'failed' })
      expect(manager.getStatus()).not.toHaveProperty('baseUrl')
      expect(logs).not.toContain('ELECTRON_BACKEND_READY')
      expect(logs).not.toContain('ELECTRON_BACKEND_TERMINATE_REQUESTED')
      expect(startupStages).not.toContain('backend.health_ready')
    } finally {
      await manager.stop().catch(() => undefined)
      if (!manager.isOwnedProcessAlive()) await rm(root, { recursive: true })
    }
  }, 60_000,
)
