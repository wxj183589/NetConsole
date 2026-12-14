import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'

import { afterEach, describe, expect, it, vi } from 'vitest'

import { cleanupIsolatedRuntime, createIsolatedRuntime, discoverProjectPython, resolveDevelopmentIsolation, writeIsolatedRuntimeFailure } from './dev-runtime.mjs'

const roots = []
afterEach(() => { for (const root of roots.splice(0)) rmSync(root, { recursive: true }) })

describe('Electron development runtime isolation', () => {
  it('makes Codex development isolated while keeping plain development persistent', () => {
    expect(resolveDevelopmentIsolation({ codex: true })).toBe(true)
    expect(resolveDevelopmentIsolation({ smoke: true })).toBe(true)
    expect(resolveDevelopmentIsolation({ explicitRoot: 'C:\\test-data\\run' })).toBe(true)
    expect(resolveDevelopmentIsolation()).toBe(false)
  })

  it('creates one isolated root with data, runtime, and Electron userData', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-test-'))
    roots.push(temp)
    const runtime = createIsolatedRuntime(temp)
    expect(existsSync(runtime.dataRoot)).toBe(true)
    expect(existsSync(runtime.runtimeRoot)).toBe(true)
    expect(existsSync(runtime.userDataRoot)).toBe(true)
    cleanupIsolatedRuntime(runtime.root, temp)
    expect(existsSync(runtime.root)).toBe(false)
  })

  it('rejects sibling-prefix and persistent-root fallbacks', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-boundary-'))
    roots.push(temp)
    expect(() => createIsolatedRuntime(temp, `${temp}-sibling`)).toThrow('unexpected isolated runtime')
    expect(() => createIsolatedRuntime(temp, 'D:\\NetConsoleData\\runtime')).toThrow('unexpected isolated runtime')
  })

  it('can start and clean two isolated runtimes without reusing the first one', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-repeat-'))
    roots.push(temp)
    const first = createIsolatedRuntime(temp)
    cleanupIsolatedRuntime(first.root, temp)
    const second = createIsolatedRuntime(temp)
    expect(second.root).not.toBe(first.root)
    cleanupIsolatedRuntime(second.root, temp)
    expect(existsSync(second.root)).toBe(false)
  })

  it('preserves explicitly reused and unowned run directories', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-unowned-'))
    roots.push(temp)
    const root = join(temp, '_runs', 'electron-dev', 'preexisting')
    mkdirSync(root, { recursive: true })
    writeFileSync(join(root, 'fixture.txt'), 'fixture')
    createIsolatedRuntime(temp, root)
    expect(() => cleanupIsolatedRuntime(root, temp)).toThrow('does not own')
    expect(readFileSync(join(root, 'fixture.txt'), 'utf8')).toBe('fixture')
  })

  it('fails closed when an explicit isolated data root is missing', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-missing-'))
    roots.push(temp)
    const missing = join(temp, '_runs', 'electron-dev', 'missing-sample')

    expect(() => createIsolatedRuntime(temp, missing))
      .toThrow('must already exist as a directory')
    expect(existsSync(missing)).toBe(false)
  })

  it('preserves a directory that replaces a run owned by this process', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-replaced-'))
    roots.push(temp)
    const { root } = createIsolatedRuntime(temp)
    renameSync(root, join(temp, 'relocated'))
    mkdirSync(root)
    expect(() => cleanupIsolatedRuntime(root, temp)).toThrow('changed identity')
    expect(existsSync(root)).toBe(true)
    expect(existsSync(join(temp, 'relocated', 'runtime'))).toBe(true)
  })

  it('removes owned test files and keeps failure evidence outside the run', () => {
    const temp = mkdtempSync(join(tmpdir(), 'netconsole-dev-runtime-evidence-'))
    roots.push(temp)
    const { root, userDataRoot } = createIsolatedRuntime(temp)
    writeFileSync(join(userDataRoot, 'scratch.txt'), 'scratch')
    const evidence = writeIsolatedRuntimeFailure(root, 'test-smoke', temp)
    cleanupIsolatedRuntime(root, temp)
    expect(existsSync(root)).toBe(false)
    expect(JSON.parse(readFileSync(evidence, 'utf8'))).toMatchObject({
      taskId: 'electron-dev', status: 'FAIL', stage: 'test-smoke',
    })
  })

  it('fails Python discovery without creating or changing storage', () => {
    const log = vi.fn()
    expect(() => discoverProjectPython({ projectRoot: 'C:\\missing', environment: {}, platform: 'win32', probe: false, log }))
      .toThrow('未找到项目 Python 运行时')
    expect(log).toHaveBeenCalledWith('ELECTRON_PYTHON_DISCOVERY_FAILED')
  })
})
