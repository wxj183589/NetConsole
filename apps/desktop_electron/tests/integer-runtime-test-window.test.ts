import { describe, expect, it } from 'vitest'

import {
  INTEGER_RUNTIME_FLAG,
  readIntegerRuntimeTestStartupArguments,
  startIntegerRuntimeTestWindow,
} from '../src/main/integer-runtime-test-window'
import { WINDOWS_TEST_DATA_ROOT } from '../src/main/development-data-root'

const args = [
  INTEGER_RUNTIME_FLAG,
  '--integer-site-root', `${WINDOWS_TEST_DATA_ROOT}\\_runs\\g6\\fixture`,
  '--integer-site-id', '9223372036854775807',
  '--integer-launch-id', 'a'.repeat(32),
  '--integer-logger-root', `${WINDOWS_TEST_DATA_ROOT}\\_runs\\g6\\logger`,
]

function testEnvironment(): NodeJS.ProcessEnv {
  return {
    NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_STORAGE_MODE: 'isolated_test',
    NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
    NETCONSOLE_DATA_ROOT: `${WINDOWS_TEST_DATA_ROOT}\\_runs\\g6\\desktop`,
  }
}

describe('actual Electron V2 integer TEST startup consumer', () => {
  it('does nothing without the explicit switch and rejects an unscoped environment', () => {
    expect(readIntegerRuntimeTestStartupArguments([], {})).toBeUndefined()
    expect(() => readIntegerRuntimeTestStartupArguments(args, {
      ...testEnvironment(),
      NETCONSOLE_STORAGE_MODE: 'persistent',
    })).toThrow(/NETCONSOLE_STORAGE_MODE=isolated_test/)
  })

  it('requires the actual main process to use only the checked TEST fixture', () => {
    expect(() => readIntegerRuntimeTestStartupArguments([
      ...args,
      '--python', 'D:\\python.exe',
    ], testEnvironment())).toThrow(/does not accept --python/)
    expect(() => readIntegerRuntimeTestStartupArguments(args, {
      ...testEnvironment(),
      NETCONSOLE_DATA_ROOT: 'D:\\NetConsoleData-dev',
    })).toThrow(/one authorized TEST run/)
  })

  it('hands the explicit scope to the authenticated hidden-window caller without defaults', async () => {
    const calls: Record<string, unknown>[] = []
    const browserWindow = class {}
    const session = { window: {}, stop: async () => undefined }
    const result = await startIntegerRuntimeTestWindow({
      BrowserWindow: browserWindow,
      pythonExecutable: 'D:\\NetConsole-Workspace\\.venv\\Scripts\\python.exe',
      cwd: 'D:\\NetConsole-Workspace\\NetConsole\\src',
      argv: args,
      environment: testEnvironment(),
      runWindow: async (options) => {
        calls.push(options)
        return session
      },
    })

    expect(result).toBe(session)
    expect(calls).toHaveLength(1)
    expect(calls[0].BrowserWindow).toBe(browserWindow)
    expect(calls[0].pythonExecutable).toContain('python.exe')
    expect(calls[0].integerSite).toEqual({
      root: `${WINDOWS_TEST_DATA_ROOT}\\_runs\\g6\\fixture`,
      site_id: '9223372036854775807',
      launch_id: 'a'.repeat(32),
    })
    expect(calls[0].loggerRoot).toBe(`${WINDOWS_TEST_DATA_ROOT}\\_runs\\g6\\logger`)
    expect(calls[0].sessionToken).toMatch(/^[A-Za-z0-9_-]{43}$/)
  })
})
