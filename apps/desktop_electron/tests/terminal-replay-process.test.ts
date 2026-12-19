import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, mkdtemp, readFile, readdir, rm } from 'node:fs/promises'
import { dirname, isAbsolute, resolve } from 'node:path'
import { createInterface } from 'node:readline/promises'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

import { expect, it } from 'vitest'

import { PythonBackendManager } from '../src/main/backend-manager'
import type { SpawnProcess } from '../src/main/backend-manager'
import { DESKTOP_SESSION_HEADER } from '../src/shared/bridge'

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const python = process.env.NETCONSOLE_PYTHON
const authority = '00000000-0000-0000-0000-000000000001'
type WriterHandoff = {
  pin: Parameters<typeof PythonBackendManager.terminalReplaySidecar>[1]['terminalPin']
  expected: { state: string; progress: { persisted: number; received: number } }
}

// Explicit POSIX subprocess acceptance; no Electron binary, renderer or real sources.
it.skipIf(!python || !['linux', 'darwin'].includes(process.platform))('carries a confirmed writer receipt to the actual Python sidecar after process exit', async () => {
  if (!python || !isAbsolute(python)) throw new Error('An absolute NETCONSOLE_PYTHON test executable is required')
  const globalRoot = process.env.NETCONSOLE_DATA_ROOT
  if (!globalRoot || !isAbsolute(globalRoot)) throw new Error('Vitest must establish isolated test storage')
  const runs = resolve(dirname(globalRoot), '_runs', 'terminal-replay-process')
  await mkdir(runs, { recursive: true })
  const root = await mkdtemp(resolve(runs, 'run-'))
  const active = resolve(root, 'active')
  const ledger = resolve(root, 'ground-run-ledger')
  const repo = resolve(root, 'v2-shadow')
  const digest = async (path: string) => Object.fromEntries(await Promise.all((await readdir(path)).sort().map(async name => [
    name, createHash('sha256').update(await readFile(resolve(path, name))).digest('hex'),
  ])))
  await mkdir(active, { mode: 0o700 })
  const writer = spawn(python, [resolve(projectRoot, 'apps/desktop_electron/tests/fixtures/terminal-replay-writer.py')], {
    cwd: projectRoot,
    env: {
      PATH: process.env.PATH, PYTHONPATH: resolve(projectRoot, 'src'),
      NETCONSOLE_RUNTIME_MODE: 'test', NETCONSOLE_COLLECTION_MODE: 'disabled',
      NETCONSOLE_ALLOW_PRODUCTION_WRITE: '0', NETCONSOLE_DATA_ROOT: active,
      PYTHONUTF8: '1',
    },
    stdio: ['pipe', 'pipe', 'ignore'],
  })
  const lines = createInterface({ input: writer.stdout, crlfDelay: Infinity })
  let writerExited = false
  const writerClosed = new Promise<void>((finish, fail) => {
    writer.once('error', fail)
    writer.once('close', (status) => {
      if (status !== 0) {
        fail(new Error('Synthetic writer exited unsuccessfully'))
      } else {
        writerExited = true
        finish()
      }
    })
  })
  // Attach a rejection handler while waiting for the earlier handoff frame.
  void writerClosed.catch(() => undefined)
  let sidecar: ReturnType<typeof PythonBackendManager.terminalReplaySidecar> | undefined
  let spawns = 0
  const spawnProcess: SpawnProcess = (command, args, opts) => {
    expect(writerExited).toBe(true)
    spawns += 1
    return spawn(command, args, { ...opts, stdio: 'pipe' })
  }
  const handoffDeadline = new AbortController()
  try {
    const handoff = await Promise.race([
      lines[Symbol.asyncIterator]().next(),
      writerClosed.then(() => { throw new Error('Writer exited without a handoff') }),
      delay(10_000, undefined, { signal: handoffDeadline.signal, ref: false }).then(() => {
        throw new Error('Synthetic writer handoff timed out')
      }),
    ])
    handoffDeadline.abort()
    if (handoff.done || handoff.value.length > 4096) throw new Error('Invalid synthetic writer handoff length')
    const evidence = JSON.parse(handoff.value) as WriterHandoff
    expect(evidence.expected).toMatchObject({ state: 'COMPLETED', progress: { persisted: 1, received: 1 } })
    const before = await Promise.all([digest(ledger), digest(repo)])
    sidecar = PythonBackendManager.terminalReplaySidecar(
      { isPackaged: false, runtimeMode: 'desktop-development', executable: python, projectRoot },
      { activeDataRoot: active, authoritySite: authority, terminalPin: evidence.pin, writerClosed },
      { spawnProcess },
    )
    const starting = sidecar.start()
    void starting.catch(() => undefined)
    await new Promise<void>(finish => setImmediate(finish))
    expect(spawns).toBe(0)
    expect(writer.exitCode).toBeNull()
    writer.stdin.end('exit\n')
    const runtime = await starting
    expect(spawns).toBe(1)
    expect(new URL(runtime.baseUrl).hostname).toBe('127.0.0.1')
    const base = '/api/rail-transit/ground-unattended'
    const params = new URLSearchParams({ mode: evidence.pin.mode, expected_site_id: evidence.pin.site })
    const url = `${runtime.baseUrl}${base}/execution-runs/${evidence.pin.run_id}?${params}`
    const headers = { [DESKTOP_SESSION_HEADER]: runtime.apiToken }
    const request = (location: string, init?: RequestInit) => fetch(location, { ...init, signal: AbortSignal.timeout(3_000) })
    expect((await request(url)).status).toBe(401)
    const terminal = await request(url, { headers })
    expect(terminal.status).toBe(200)
    expect(terminal.headers.get('cache-control')).toBe('no-store')
    await expect(terminal.json()).resolves.toEqual(evidence.expected)
    expect((await request(`${runtime.baseUrl}${base}/start`, { method: 'POST', headers })).status).toBe(404)
    await sidecar.stop()
    await expect(request(`${runtime.baseUrl}/api/health`, { headers })).rejects.toThrow()
    expect(await Promise.all([digest(ledger), digest(repo)])).toEqual(before)
    expect(await readdir(active)).toEqual([])
  } finally {
    handoffDeadline.abort()
    lines.close()
    if (writer.exitCode === null && writer.signalCode === null) writer.kill('SIGKILL')
    await writerClosed.catch(() => undefined)
    try {
      await sidecar?.stop()
    } finally {
      await rm(root, { recursive: true })
    }
  }
}, 60_000)
