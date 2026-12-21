import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

import {
  INTEGER_RUNTIME_FLAG,
  readIntegerRuntimeTestStartupArguments,
  startIntegerRuntimeTestWindow,
} from '../src/main/integer-runtime-test-window'
import type { IntegerRuntimeBrowserWindowOptions } from '../scripts/integer-runtime-window.mjs'
import { WINDOWS_TEST_DATA_ROOT } from '../src/main/development-data-root'

const args = [
  INTEGER_RUNTIME_FLAG,
  '--integer-site-root', join(WINDOWS_TEST_DATA_ROOT, '_runs', 'g6', 'fixture'),
  '--integer-site-id', '9223372036854775807',
  '--integer-launch-id', 'a'.repeat(32),
  '--integer-logger-root', join(WINDOWS_TEST_DATA_ROOT, '_runs', 'g6', 'logger'),
]

function testEnvironment(): NodeJS.ProcessEnv {
  return {
    NETCONSOLE_RUNTIME_MODE: 'test',
    NETCONSOLE_STORAGE_MODE: 'isolated_test',
    NETCONSOLE_DEV_TEMP_DATA_ROOT: '1',
    NETCONSOLE_DATA_ROOT: join(WINDOWS_TEST_DATA_ROOT, '_runs', 'g6', 'desktop'),
  }
}

const pingArgs = [
  '--integer-quick-ping-task-id', '11',
  '--integer-quick-ping-session-id', '12',
  '--integer-quick-ping-source-id', '13',
  '--integer-quick-ping-generation-id', '14',
  '--integer-quick-ping-device-id', '15',
  '--integer-quick-ping-address-id', '16',
  '--integer-quick-ping-role', 'PRIMARY',
]

const syslogArgs = [
  '--integer-syslog-run-id', '23',
  '--integer-syslog-session-id', '24',
  '--integer-syslog-stream-id', '25',
]

const heartbeatArgs = pingArgs.map((item) => item.replace('quick-ping', 'heartbeat'))

describe('actual Electron V2 integer TEST startup consumer', () => {
  it('does nothing without the explicit switch and rejects an unscoped environment', () => {
    expect(readIntegerRuntimeTestStartupArguments([], {})).toBeUndefined()
    expect(readIntegerRuntimeTestStartupArguments(pingArgs, {})).toBeUndefined()
    expect(readIntegerRuntimeTestStartupArguments(syslogArgs, {})).toBeUndefined()
    expect(readIntegerRuntimeTestStartupArguments(heartbeatArgs, {})).toBeUndefined()
    expect(() => readIntegerRuntimeTestStartupArguments([...args, ...syslogArgs.slice(0, -2)], testEnvironment()))
      .toThrow(/all explicit TEST run/)
    expect(() => readIntegerRuntimeTestStartupArguments([...args, ...pingArgs.slice(0, -2)], testEnvironment()))
      .toThrow(/all explicit TEST/)
    expect(() => readIntegerRuntimeTestStartupArguments([...args, ...pingArgs], testEnvironment(), true))
      .toThrow(/development-only/)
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
      NETCONSOLE_DATA_ROOT: resolve(WINDOWS_TEST_DATA_ROOT, '..', 'outside-dev'),
    })).toThrow(/one authorized TEST run/)
  })

  it('fails closed when the integer TEST flag is requested by a packaged app', () => {
    expect(() => readIntegerRuntimeTestStartupArguments(args, testEnvironment(), true))
      .toThrow(/TEST is development-only/)
  })

  it('hands the explicit scope to the authenticated hidden-window caller without defaults', async () => {
    expect(readIntegerRuntimeTestStartupArguments(args, testEnvironment())?.dataRoot)
      .toBe(testEnvironment().NETCONSOLE_DATA_ROOT)
    const calls: IntegerRuntimeBrowserWindowOptions[] = []
    const browserWindow = class {
      async loadURL(): Promise<void> {}
      isDestroyed(): boolean { return false }
      destroy(): void {}
    }
    const session = {
      runtime: { baseUrl: 'http://127.0.0.1:43127', port: 43127, stop: async () => undefined },
      snapshot: {
        kind: 'netconsole-v2-static-snapshot' as const,
        schema: 1 as const,
        site_id: '9223372036854775807',
        records: {},
      },
      window: new browserWindow(),
      stop: async () => undefined,
    }
    const result = await startIntegerRuntimeTestWindow({
      BrowserWindow: browserWindow,
      pythonExecutable: 'D:\\NetConsole-Workspace\\.venv\\Scripts\\python.exe',
      cwd: 'D:\\NetConsole-Workspace\\NetConsole\\src',
      rendererOrigin: 'http://127.0.0.1:5173',
      argv: [...args, ...pingArgs, ...syslogArgs, ...heartbeatArgs],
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
      root: join(WINDOWS_TEST_DATA_ROOT, '_runs', 'g6', 'fixture'),
      site_id: '9223372036854775807',
      launch_id: 'a'.repeat(32),
    })
    expect(calls[0].quickPingScope).toEqual({
      task_id: 11, session_id: 12, source_id: 13, generation_id: 14, device_id: 15, address_id: 16, role: 'PRIMARY',
    })
    expect(readIntegerRuntimeTestStartupArguments(args, testEnvironment())?.quickPingScope).toBeUndefined()
    expect(calls[0].syslogScope).toEqual({ run_id: 23, session_id: 24, stream_id: 25 })
    expect(calls[0].heartbeatScope).toEqual(calls[0].quickPingScope)
    expect(calls[0].timeoutMs).toBe(process.platform === 'win32' ? 12_000 : undefined)
    expect(readIntegerRuntimeTestStartupArguments(args, testEnvironment())?.heartbeatScope).toBeUndefined()
    expect(readIntegerRuntimeTestStartupArguments(args, testEnvironment())?.syslogScope).toBeUndefined()
    expect(calls[0].loggerRoot).toBe(join(WINDOWS_TEST_DATA_ROOT, '_runs', 'g6', 'logger'))
    expect(calls[0].rendererOrigin).toBe('http://127.0.0.1:5173')
    expect(calls[0].sessionToken).toMatch(/^[A-Za-z0-9_-]{43}$/)
  })

  it('hands an ordinary canonical site ID to the wire as a Number', async () => {
    const ordinaryArgs = [...args]
    ordinaryArgs[ordinaryArgs.indexOf('--integer-site-id') + 1] = '7001'
    const calls: IntegerRuntimeBrowserWindowOptions[] = []
    const browserWindow = class {
      async loadURL(): Promise<void> {}
      isDestroyed(): boolean { return false }
      destroy(): void {}
    }

    await startIntegerRuntimeTestWindow({
      BrowserWindow: browserWindow,
      pythonExecutable: 'D:\\NetConsole-Workspace\\NetConsole\\.venv\\Scripts\\python.exe',
      cwd: 'D:\\study\\NetConsole-Workspace\\NetConsole\\src',
      argv: [...ordinaryArgs, ...pingArgs, ...syslogArgs],
      environment: testEnvironment(),
      runWindow: async (options) => {
        calls.push(options)
        return {
          runtime: { baseUrl: 'http://127.0.0.1:43127', port: 43127, stop: async () => undefined },
          snapshot: { kind: 'netconsole-v2-static-snapshot', schema: 1, site_id: 7001, records: {} },
          window: new browserWindow(),
          stop: async () => undefined,
        }
      },
    })

    expect(calls[0].integerSite?.site_id).toBe(7001)
    expect(calls[0]).not.toHaveProperty('timeoutMs')
  })
})
