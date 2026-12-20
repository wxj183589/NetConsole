import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import {
  cleanupIsolatedDesktopRuntime,
  resolveDesktopStorageContext,
  resolveDesktopTestDataRoot,
  WINDOWS_TEST_DATA_ROOT,
} from '../src/main/development-data-root'

function isolatedRun(prefix: string): string {
  const runs = join(WINDOWS_TEST_DATA_ROOT, '_runs', 'electron-unit')
  mkdirSync(runs, { recursive: true })
  return mkdtempSync(join(runs, prefix))
}

describe('Electron desktop storage context', () => {
  it('uses one test root for each categorized verification worktree', () => {
    const container = mkdtempSync(join(tmpdir(), 'netconsole-workspace-fixture-'))
    const workspace = join(container, 'NetConsole-Workspace')
    try {
      mkdirSync(join(workspace, 'NetConsole'), { recursive: true })
      writeFileSync(join(workspace, 'NetConsole', '.git'), 'fixture checkout marker')
      const expected = join(workspace, 'test-data', 'NetConsole')
      expect(resolveDesktopTestDataRoot(join(workspace, 'NetConsole'))).toBe(expected)
      for (const category of ['development', 'verification', 'build']) {
        const checkout = join(workspace, 'worktrees', category, 'fixture')
        expect(resolveDesktopTestDataRoot(checkout)).toBe(expected)
      }
    } finally {
      rmSync(container, { recursive: true, force: true })
    }
  })

  it('uses persistent storage without temporary markers', () => {
    expect(resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DATA_ROOT: 'D:\\NetConsoleData',
    }, 'C:\\Temp'))
      .toMatchObject({ mode: 'persistent', persistent: true, dataRoot: 'D:\\NetConsoleData' })
  })

  it('keeps the real DEV runtime outside the business data root', () => {
    expect(resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DATA_ROOT: 'D:\\NetConsoleData-dev',
      NETCONSOLE_RUNTIME_ROOT: 'D:\\NetConsoleRuntime-dev\\R5.0.1',
    }, 'C:\\Temp', 'win32')).toMatchObject({
      dataRoot: 'D:\\NetConsoleData-dev',
      runtimeRoot: 'D:\\NetConsoleRuntime-dev\\R5.0.1',
      userDataRoot: 'D:\\NetConsoleRuntime-dev\\R5.0.1\\electron\\user-data',
    })
  })

  it('rejects a runtime root nested below business data', () => {
    expect(() => resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DATA_ROOT: 'D:\\NetConsoleData-dev',
      NETCONSOLE_RUNTIME_ROOT: 'D:\\NetConsoleData-dev\\runtime',
    }, 'C:\\Temp', 'win32')).toThrow('outside NETCONSOLE_DATA_ROOT')
  })

  it('rejects a persistent root located in a program installation tree', () => {
    expect(() => resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DATA_ROOT: 'D:\\Program Files\\NetConsole\\data',
      ProgramFiles: 'D:\\Program Files',
    }, 'C:\\Temp', 'win32')).toThrow('程序安装目录')
  })

  it('accepts a persistent root on C: while keeping the installation-tree guard', () => {
    expect(resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DATA_ROOT: 'C:\\ProgramData\\NetConsole\\Data',
    }, 'D:\\Temp', 'win32')).toMatchObject({
      mode: 'persistent',
      persistent: true,
      dataRoot: 'C:\\ProgramData\\NetConsole\\Data',
    })
  })

  it('rejects a custom portable root inside the executable directory', () => {
    expect(() => resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DATA_ROOT: 'D:\\Portable\\custom-data',
    }, 'C:\\Temp', 'win32', {
      portableMode: true,
      portableAppRoot: 'D:\\Portable',
    })).toThrow('程序目录')
  })

  it('accepts and cleans only the exact isolated runtime layout', () => {
    const tempRoot = isolatedRun('storage-')
    const runtimeRoot = join(tempRoot, 'NetConsole-Codex-safe')
    const dataRoot = runtimeRoot
    const userDataRoot = join(runtimeRoot, 'runtime', 'electron', 'user-data')
    mkdirSync(dataRoot, { recursive: true })
    mkdirSync(userDataRoot, { recursive: true })
    try {
      const context = resolveDesktopStorageContext({
        NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_RUNTIME_MODE: 'test',
        NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
        NETCONSOLE_DATA_ROOT: dataRoot,
      }, tempRoot)
      expect(context).toMatchObject({ mode: 'isolated_test', persistent: false, dataRoot: runtimeRoot, userDataRoot })
      cleanupIsolatedDesktopRuntime(context.dataRoot)
      expect(existsSync(runtimeRoot)).toBe(false)
    } finally {
      rmSync(tempRoot, { recursive: true, force: true })
    }
  })

  it('rejects persistent markers and incomplete isolated paths', () => {
    expect(() => resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'persistent',
      NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
    }, 'C:\\Temp')).toThrow('must not use temporary')
    expect(() => resolveDesktopStorageContext({
      NETCONSOLE_STORAGE_MODE: 'isolated_test',
      NETCONSOLE_RUNTIME_MODE: 'test',
      NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
    }, 'C:\\Temp')).toThrow('data root is missing')
  })

  it('rejects sibling-prefix paths and redirected isolated roots', () => {
    const tempRoot = mkdtempSync(join(tmpdir(), 'netconsole-electron-boundary-'))
    const root = isolatedRun('boundary-')
    try {
      expect(() => resolveDesktopStorageContext({
        NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_RUNTIME_MODE: 'test',
        NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
        NETCONSOLE_DATA_ROOT: `${WINDOWS_TEST_DATA_ROOT}-sibling`,
      }, tempRoot)).toThrow('unexpected isolated desktop runtime')

      const outside = join(tempRoot, 'outside')
      const redirected = join(root, 'redirected')
      mkdirSync(outside, { recursive: true })
      try {
        symlinkSync(outside, redirected, 'junction')
      } catch {
        return
      }
      expect(() => resolveDesktopStorageContext({
        NETCONSOLE_STORAGE_MODE: 'isolated_test',
        NETCONSOLE_RUNTIME_MODE: 'test',
        NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
        NETCONSOLE_DATA_ROOT: redirected,
      }, tempRoot)).toThrow(/redirected outside|symbolic-link/)
    } finally {
      rmSync(root, { recursive: true, force: true })
      rmSync(tempRoot, { recursive: true, force: true })
    }
  })
})

describe('V2 business reservation before Desktop paths are created', () => {
  it('never initializes the reserved development root or a damaged marker as legacy', () => {
    const sandbox = mkdtempSync(join(tmpdir(), 'nc-v2-admission-'))
    try {
      const named = join(sandbox, 'NetConsoleData-dev-v2', 'sites')
      expect(() => resolveDesktopStorageContext({ NETCONSOLE_DATA_ROOT: named }))
        .toThrow('V2_PERSISTENT_RUNTIME_NOT_WIRED')
      expect(existsSync(named)).toBe(false)
      writeFileSync(join(sandbox, '.netconsole-v2-persistent'), 'damaged')
      expect(() => resolveDesktopStorageContext({ NETCONSOLE_DATA_ROOT: join(sandbox, 'child') }))
        .toThrow('V2_PERSISTENT_RUNTIME_NOT_WIRED')
      expect(existsSync(join(sandbox, 'runtime'))).toBe(false)
    } finally {
      rmSync(sandbox, { recursive: true, force: true })
    }
  })

  it('rejects explicit V2 intent before legacy path selection', () => {
    expect(() => resolveDesktopStorageContext({ NETCONSOLE_V2_PERSISTENT: '1' }))
      .toThrow('V2_PERSISTENT_RUNTIME_NOT_WIRED')
  })
})
