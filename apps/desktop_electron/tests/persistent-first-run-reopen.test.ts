import { EventEmitter } from 'node:events'
import { mkdtempSync, unlinkSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { startSelectedPersistentCatalog } from '../src/main/persistent-catalog-entry'

const { exit, relaunch, packaged, message, firstImport, spawn } = vi.hoisted(() => ({
  exit: vi.fn(), relaunch: vi.fn(), packaged: { value: true }, message: vi.fn(),
  firstImport: vi.fn(), spawn: vi.fn(),
}))

vi.mock('electron', () => ({
  app: Object.defineProperty(Object.assign(new EventEmitter(), {
    setName: vi.fn(), whenReady: vi.fn(), isReady: () => true, exit, relaunch,
  }), 'isPackaged', { get: () => packaged.value }),
  dialog: { showMessageBox: message },
}))
vi.mock('node:child_process', async importOriginal => ({
  ...await importOriginal<typeof import('node:child_process')>(), spawn,
}))
vi.mock('../scripts/persistent-first-run.mjs', () => ({ runPersistentFirstImport: firstImport }))

let fixture: string
const start = () => startSelectedPersistentCatalog(async () => ({
  operatorDirectory: join(fixture, 'operator'), backendExecutable: 'unused-test-backend.exe',
}), 'product')

beforeEach(() => {
  vi.resetAllMocks()
  packaged.value = true
  fixture = mkdtempSync(join(process.env.NETCONSOLE_DATA_ROOT!, 'first-run-reopen-'))
  vi.stubEnv('NETCONSOLE_ELECTRON_SMOKE_TEST', undefined)
  vi.stubEnv('PORTABLE_EXECUTABLE_DIR', undefined)
  vi.stubEnv('PORTABLE_EXECUTABLE_FILE', undefined)
  vi.stubEnv('PORTABLE_EXECUTABLE_APP_FILENAME', undefined)
  message.mockResolvedValueOnce({ response: 1 })
  firstImport.mockResolvedValue('created')
})
afterEach(() => vi.unstubAllEnvs())

function portableFixture() {
  const wrapper = join(fixture, 'Moved NetConsole.exe')
  writeFileSync(wrapper, 'simulated executable')
  vi.stubEnv('PORTABLE_EXECUTABLE_DIR', fixture)
  vi.stubEnv('PORTABLE_EXECUTABLE_FILE', wrapper)
  vi.stubEnv('PORTABLE_EXECUTABLE_APP_FILENAME', 'netconsole-v2-product')
  return wrapper
}

it.runIf(process.platform === 'win32')('starts a relocated Portable launcher after first-run confirmation', async () => {
  const wrapper = portableFixture()
  const forwarded = ['--enable-logging', '--log-file=first run.log']
  const child = Object.assign(new EventEmitter(), { unref: vi.fn() })
  spawn.mockImplementation(() => {
    expect(firstImport).toHaveBeenCalledOnce()
    expect(exit).not.toHaveBeenCalled()
    queueMicrotask(() => child.emit('spawn'))
    return child
  })

  const oldArgv = process.argv
  try {
    process.argv = [process.execPath, ...forwarded]
    await start()
  } finally {
    process.argv = oldArgv
  }

  expect(spawn).toHaveBeenCalledExactlyOnceWith(wrapper, forwarded, {
    cwd: fixture, detached: true, shell: false, stdio: 'ignore',
  })
  expect(child.unref).toHaveBeenCalledOnce()
  expect(relaunch).not.toHaveBeenCalled()
  expect(exit).toHaveBeenCalledWith(0)
})

it.runIf(process.platform === 'win32').each([
  'relative', 'network-share', 'file-stream', 'different-directory', 'missing', 'missing-marker', 'running-executable',
])(
  'asks the user to reopen Portable when the launcher evidence is %s', async variant => {
    const wrapper = portableFixture()
    if (variant === 'relative') vi.stubEnv('PORTABLE_EXECUTABLE_FILE', 'Moved NetConsole.exe')
    if (variant === 'network-share') {
      vi.stubEnv('PORTABLE_EXECUTABLE_FILE', '\\host\portable\Moved NetConsole.exe')
      vi.stubEnv('PORTABLE_EXECUTABLE_DIR', '\\host\portable')
    }
    if (variant === 'file-stream') vi.stubEnv('PORTABLE_EXECUTABLE_FILE', wrapper + ':stream.exe')
    if (variant === 'different-directory') vi.stubEnv('PORTABLE_EXECUTABLE_DIR', join(fixture, 'other'))
    if (variant === 'missing') unlinkSync(wrapper)
    if (variant === 'missing-marker') vi.stubEnv('PORTABLE_EXECUTABLE_APP_FILENAME', undefined)
    if (variant === 'running-executable') {
      vi.stubEnv('PORTABLE_EXECUTABLE_FILE', process.execPath)
      vi.stubEnv('PORTABLE_EXECUTABLE_DIR', dirname(process.execPath))
    }

    await start()

    expect(spawn).not.toHaveBeenCalled()
    expect(relaunch).not.toHaveBeenCalled()
    expect(message).toHaveBeenLastCalledWith(expect.objectContaining({ title: 'NetConsole V2 · 请重新打开软件' }))
    expect(exit).toHaveBeenCalledWith(78)
  },
)

it.runIf(process.platform === 'win32')('asks the user to reopen Portable if the launcher fails to start', async () => {
  portableFixture()
  const child = new EventEmitter()
  spawn.mockImplementation(() => {
    queueMicrotask(() => child.emit('error', new Error('launcher denied')))
    return child
  })

  await start()

  expect(relaunch).not.toHaveBeenCalled()
  expect(message).toHaveBeenLastCalledWith(expect.objectContaining({ title: 'NetConsole V2 · 请重新打开软件' }))
  expect(exit).toHaveBeenCalledWith(78)
})

it.each(['installed or unpacked', 'source'])('uses ordinary Electron relaunch when started as %s', async mode => {
  if (mode === 'source') {
    packaged.value = false
    portableFixture()
  }

  await start()

  expect(spawn).not.toHaveBeenCalled()
  expect(relaunch).toHaveBeenCalledExactlyOnceWith()
  expect(exit).toHaveBeenCalledWith(0)
})

it('does not reopen an unconfirmed first-run enrollment', async () => {
  portableFixture()
  firstImport.mockResolvedValue('unconfirmed')

  await start()

  expect(spawn).not.toHaveBeenCalled()
  expect(relaunch).not.toHaveBeenCalled()
  expect(exit).toHaveBeenCalledWith(78)
})
