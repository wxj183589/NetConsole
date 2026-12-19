import { execFile } from 'node:child_process'
import { mkdir, mkdtemp, readFile, readdir, rm } from 'node:fs/promises'
import { dirname, isAbsolute, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

import { expect, it, vi } from 'vitest'

import { PythonBackendManager } from '../src/main/backend-manager'
import { DESKTOP_SESSION_HEADER } from '../src/shared/bridge'

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const python = process.env.NETCONSOLE_PYTHON
const authority = '00000000-0000-0000-0000-000000000001'
const ordinaryToken = 'configured-main-backend-token-abcdefghijklmnopqrstuvwxyz'
const runExecFile = promisify(execFile)

it.skipIf(!python || !['linux', 'darwin'].includes(process.platform))('runs and stops fixed demo Syslog through the actual isolated Node-managed Python child', async () => {
  if (!python || !isAbsolute(python)) throw new Error('An absolute NETCONSOLE_PYTHON test executable is required')
  const globalRoot = process.env.NETCONSOLE_DATA_ROOT
  if (!globalRoot || !isAbsolute(globalRoot)) throw new Error('Vitest must establish isolated test storage')
  const parent = resolve(dirname(globalRoot), '_runs', 'synthetic-syslog-process')
  await mkdir(parent, { recursive: true })
  const root = await mkdtemp(resolve(parent, 'run-'))
  const dataRoot = resolve(root, 'active')
  const rawRoot = resolve(root, 'v2-capture')
  let sidecar: ReturnType<typeof PythonBackendManager.syntheticSyslogSidecar> | undefined
  try {
    await mkdir(dataRoot, { mode: 0o700 })
    await runExecFile(python, ['-c', [
      'from pathlib import Path',
      'from sys import argv',
      'from netconsole.repositories.v2_shadow import Shadow',
      'Shadow(Path(argv[1]), argv[2]).create()',
    ].join('\n'), resolve(root, 'v2-shadow'), authority], {
      cwd: projectRoot, timeout: 10_000,
      env: {
        PATH: process.env.PATH, PYTHONPATH: resolve(projectRoot, 'src'), NETCONSOLE_DATA_ROOT: dataRoot,
        NETCONSOLE_RUNTIME_MODE: 'test', NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0',
      },
    })
    vi.stubEnv('NETCONSOLE_DEV_SESSION_TOKEN', ordinaryToken)
    vi.stubEnv('NETCONSOLE_DEV_BACKEND_PORT', '43434')
    vi.stubEnv('NETCONSOLE_ALLOW_PRODUCTION_WRITE', '1')
    const host = { isPackaged: false, runtimeMode: 'desktop-development', executable: python, projectRoot } as const
    const scope = { activeDataRoot: dataRoot, authoritySite: authority }
    const target = { ...scope, target: '192.0.2.1' }
    expect(() => PythonBackendManager.syntheticSyslogSidecar(host, target)).toThrow('only an enrolled isolated scope')
    expect(() => PythonBackendManager.syntheticSyslogSidecar({ ...host, isPackaged: true }, scope)).toThrow('development host')
    sidecar = PythonBackendManager.syntheticSyslogSidecar(host, scope)
    const runtime = await sidecar.start()
    const base = runtime.baseUrl + '/api/rail-transit/ground-unattended'
    const body = { mode: 'COLLECT_ONLY', expected_site_id: 'demo' }
    const headers = { [DESKTOP_SESSION_HEADER]: runtime.apiToken, 'Content-Type': 'application/json' }
    const fetchLocal = (url: string, init: RequestInit = {}) => fetch(url, { ...init, signal: AbortSignal.timeout(3_000) })
    const post = (path: string, data: object) => fetchLocal(base + path, { headers, method: 'POST', body: JSON.stringify(data) })
    expect(new URL(runtime.baseUrl).hostname).toBe('127.0.0.1')
    expect(runtime.apiToken).not.toBe(ordinaryToken)
    expect((await fetchLocal(runtime.baseUrl + '/api/health', {
      headers: { [DESKTOP_SESSION_HEADER]: ordinaryToken },
    })).status).toBe(401)
    await expect(fetchLocal(runtime.baseUrl + '/api/health', { headers }).then(r => r.json()))
      .resolves.toEqual({ status: 'ok', runtime: 'v2_synthetic_syslog' })
    expect((await post('/start', { ...body, expected_site_id: 'other' })).status).toBe(409)
    expect((await post('/start', { ...body, payload: 'external', target: '192.0.2.1' })).status).toBe(422)
    const started = await post('/start', body)
    expect(started.status).toBe(202)
    const { run_id: runId } = await started.json() as { run_id: string }
    const path = '/execution-runs/' + runId
    await vi.waitFor(async () => {
      const streams = await readdir(rawRoot)
      expect(streams).toHaveLength(1)
      await expect(readFile(resolve(rawRoot, streams[0], '1.raw'), 'utf8'))
        .resolves.toBe('<31>NetConsole synthetic Syslog sample 1\r\n')
    }, { interval: 10, timeout: 5_000 })
    expect((await post(path + '/stop', body)).status).toBe(200)
    await vi.waitFor(async () => {
      const response = await fetchLocal(base + path + '?' + new URLSearchParams(body), { headers })
      expect(response.status).toBe(200)
      expect(await response.json()).toMatchObject({
        state: 'CANCELLED',
        progress: { received: 1, persisted: 1, raw_segment_state: 'SEALED_PARTIAL' },
      })
    }, { interval: 10, timeout: 5_000 })
    await sidecar.stop()
    await expect(fetchLocal(runtime.baseUrl + '/api/health', { headers })).rejects.toThrow()
    expect(await readdir(dataRoot)).toEqual([])
  } finally {
    vi.unstubAllEnvs()
    try {
      await sidecar?.stop()
    } finally {
      await rm(root, { recursive: true })
    }
  }
}, 60_000)
