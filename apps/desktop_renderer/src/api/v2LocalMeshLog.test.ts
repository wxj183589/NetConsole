// @vitest-environment happy-dom

import { beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => ({ apiRequest: mocks.apiRequest }))

import {
  analyzeLocalMeshLog, inspectLocalMeshLog, localMeshHistory, replayLocalMeshHistory, retryLocalMeshHistory,
  stopLocalMeshHistory,
  type LocalMeshHistoryItem,
} from './v2LocalMeshLog'

beforeEach(() => mocks.apiRequest.mockReset())

it('binds history paging and replay to the current launch and exact integer Task and Session', async () => {
  const scope = { siteId: '41', launchId: 'a'.repeat(32) }
  const signal = new AbortController().signal
  const item: LocalMeshHistoryItem = { task_id: '9007199254740999', session_id: '15', source_name: 'mr.log',
    origin_launch_id: 'd'.repeat(32), input_format: 'text', raw_size: 4, raw_sha256: 'e'.repeat(64),
    state: 'COMPLETED', report_id: 'f'.repeat(32) }
  const page = { site_id: '41', launch_id: scope.launchId, available: true, items: [item], next_before_task: item.task_id }
  mocks.apiRequest.mockResolvedValueOnce(page)
  await expect(localMeshHistory(scope, signal, '9007199254741000')).resolves.toEqual(page)
  expect(new URL(mocks.apiRequest.mock.calls[0][0], 'http://localhost').searchParams.get('before_task'))
    .toBe('9007199254741000')
  mocks.apiRequest.mockResolvedValueOnce({ ...page, launch_id: 'b'.repeat(32) })
  await expect(localMeshHistory(scope, signal)).rejects.toThrow('返回的文件范围或摘要无效')
  mocks.apiRequest.mockResolvedValueOnce({ ...page, items: [{ ...item, input_format: 'zip' }] })
  await expect(localMeshHistory(scope, signal)).rejects.toThrow('返回的文件范围或摘要无效')
  const report = { site_id: scope.siteId, launch_id: scope.launchId, task_id: item.task_id, session_id: item.session_id,
    origin_launch_id: item.origin_launch_id, report_id: item.report_id, report_sha256: '1'.repeat(64), report_format: 'json',
    report_size: 42, record_count: 1, event_count: 0, issue_count: 0, summary: {},
    source: { name: item.source_name, raw_size: item.raw_size, raw_sha256: item.raw_sha256, content_sha256: 'a'.repeat(64) } }
  mocks.apiRequest.mockResolvedValueOnce({ ...report, session_id: '16' })
  await expect(replayLocalMeshHistory(scope, item, signal)).rejects.toThrow('返回的文件范围或摘要无效')
  mocks.apiRequest.mockResolvedValueOnce(report)
  await expect(replayLocalMeshHistory(scope, item, signal)).resolves.toEqual(report)
  expect(new URL(mocks.apiRequest.mock.lastCall![0], 'http://localhost').pathname).toBe('/api/v2/integer/local-mesh-log/inspect/history/' + item.task_id)
})

it('retries the original sealed history identity without uploading the file', async () => {
  const scope = { siteId: '41', launchId: 'a'.repeat(32) }
  const signal = new AbortController().signal
  const item: LocalMeshHistoryItem = { task_id: '9007199254740999', session_id: '15', source_name: 'mr.log',
    origin_launch_id: 'd'.repeat(32), input_format: 'text', raw_size: 4, raw_sha256: 'e'.repeat(64),
    state: 'RAW_ONLY', failure_code: 'REPORT_FAILED', report_id: null }
  const report = { site_id: scope.siteId, launch_id: scope.launchId, task_id: item.task_id, session_id: item.session_id,
    origin_launch_id: item.origin_launch_id, report_id: 'f'.repeat(32), report_sha256: '1'.repeat(64), report_format: 'json',
    report_size: 42, record_count: 1, event_count: 0, issue_count: 0, summary: {},
    source: { name: item.source_name, raw_size: item.raw_size, raw_sha256: item.raw_sha256, content_sha256: 'a'.repeat(64) } }
  await expect(retryLocalMeshHistory(scope, { ...item, failure_code: 'PARSE_FAILED' }, signal)).rejects.toThrow()
  expect(mocks.apiRequest).not.toHaveBeenCalled()
  mocks.apiRequest.mockResolvedValueOnce(report)
  await expect(retryLocalMeshHistory(scope, item, signal)).resolves.toEqual(report)
  const [path, options] = mocks.apiRequest.mock.lastCall!
  const url = new URL(path, 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/local-mesh-log/inspect/history/' + item.task_id + '/retry')
  expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: scope.siteId, requested_launch_id: scope.launchId,
    session_id: item.session_id, origin_launch_id: item.origin_launch_id, raw_sha256: item.raw_sha256 })
  expect(options).toEqual({ method: 'POST', signal, redirect: 'error' })
  mocks.apiRequest.mockResolvedValueOnce({ ...report, session_id: '16' })
  await expect(retryLocalMeshHistory(scope, item, signal)).rejects.toThrow('返回的文件范围或摘要无效')
})

it('requests stop only for an exact live attempt and verifies the pending receipt', async () => {
  const scope = { siteId: '41', launchId: 'a'.repeat(32) }
  const signal = new AbortController().signal
  const item: LocalMeshHistoryItem = { task_id: '9007199254740999', session_id: '15', source_name: 'mr.log',
    origin_launch_id: 'd'.repeat(32), input_format: 'text', raw_size: 4, raw_sha256: 'e'.repeat(64),
    state: 'RAW_READY', report_id: null, stop_attempt_id: 'f'.repeat(32) }
  await expect(stopLocalMeshHistory(scope, { ...item, stop_attempt_id: undefined }, signal)).rejects.toThrow()
  expect(mocks.apiRequest).not.toHaveBeenCalled()
  const receipt = { site_id: scope.siteId, launch_id: scope.launchId, task_id: item.task_id,
    session_id: item.session_id, attempt_id: item.stop_attempt_id, status: 'STOP_REQUESTED' }
  mocks.apiRequest.mockResolvedValueOnce(receipt)
  await expect(stopLocalMeshHistory(scope, item, signal)).resolves.toBeUndefined()
  const [path, options] = mocks.apiRequest.mock.lastCall!
  const url = new URL(path, 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/local-mesh-log/inspect/history/' + item.task_id + '/stop')
  expect(Object.fromEntries(url.searchParams)).toEqual({ site_id: scope.siteId, requested_launch_id: scope.launchId,
    session_id: item.session_id, origin_launch_id: item.origin_launch_id, raw_sha256: item.raw_sha256,
    attempt_id: item.stop_attempt_id })
  expect(options).toEqual({ method: 'POST', signal, redirect: 'error' })
  mocks.apiRequest.mockResolvedValueOnce({ ...receipt, attempt_id: '0'.repeat(32) })
  await expect(stopLocalMeshHistory(scope, item, signal)).rejects.toThrow()
})

it('sends exactly the selected File bytes and validates the bound result and digest', async () => {
  const scope = { siteId: '41', launchId: 'a'.repeat(32) }
  const signal = new AbortController().signal
  const file = new File(['raw'], 'selected.log.gz')
  const expected = 'a'.repeat(64)
  const result = {
    site_id: scope.siteId, launch_id: scope.launchId, scope: 'LOCAL_FILE_PREVIEW_ONLY',
    verification: 'MATCHED_EXPECTED_RAW_SHA256', raw_size: file.size, expanded_size: 100,
    raw_sha256: expected, content_sha256: 'b'.repeat(64), preview_bytes: 0, preview: '', observations: [],
    preview_search: 'INITIAL', next_preview_offset: 0, preview_truncated: true,
    preview_observation_count: 0, preview_issue_count: 0, preview_events: [],
    scan: { complete_clock_blocks: 0, invalid_active_snapshots: 0, zero_count_rows: 0, oversize_clock_blocks: 0 },
  }
  mocks.apiRequest.mockResolvedValueOnce(result)
  await expect(inspectLocalMeshLog(scope, file, expected.toUpperCase(), signal)).resolves.toEqual(result)
  const [path, options] = mocks.apiRequest.mock.calls[0]
  const url = new URL(path, 'http://localhost')
  expect(url.pathname).toBe('/api/v2/integer/local-mesh-log/inspect')
  expect(Object.fromEntries(url.searchParams)).toEqual({
    site_id: scope.siteId, requested_launch_id: scope.launchId, format: 'gzip', expected_sha256: expected,
  })
  expect(options).toMatchObject({ method: 'POST', body: file, signal })
  mocks.apiRequest.mockResolvedValueOnce({ ...result, site_id: '42' })
  await expect(inspectLocalMeshLog(scope, file, expected, signal)).rejects.toThrow('返回的文件范围或摘要无效')

  const eof = { ...result, preview_search: 'EOF_WITHOUT_OBSERVATIONS', next_preview_offset: null, preview_truncated: false }
  mocks.apiRequest.mockResolvedValueOnce(eof)
  await expect(inspectLocalMeshLog(scope, file, expected, signal, 0)).resolves.toEqual(eof)
  const [nextPath, nextOptions] = mocks.apiRequest.mock.calls[2]
  expect(new URL(nextPath, 'http://localhost').searchParams.get('search_from')).toBe('0')
  expect(nextOptions.body).toBe(file)

  mocks.apiRequest.mockResolvedValueOnce({ ...eof, next_preview_offset: 0, preview_truncated: true })
  await expect(inspectLocalMeshLog(scope, file, expected, signal, 0)).rejects.toThrow('返回的文件范围或摘要无效')

  for (const scan of [undefined, { ...eof.scan, zero_count_rows: -1 }, { ...eof.scan, invalid_active_snapshots: 1 }]) {
    mocks.apiRequest.mockResolvedValueOnce({ ...eof, scan })
    await expect(inspectLocalMeshLog(scope, file, expected, signal, 0)).rejects.toThrow('返回的文件范围或摘要无效')
  }
})

it('accepts the declared JSON or ZIP size and digest for the exact selected log', async () => {
  const scope = { siteId: '41', launchId: 'a'.repeat(32) }
  const file = new File(['raw'], 'selected.log.gz')
  const signal = new AbortController().signal
  const expected = 'a'.repeat(64)
  const result = {
    report_id: 'b'.repeat(32), report_sha256: 'c'.repeat(64), report_size: 200,
    record_count: 20001, event_count: 1, issue_count: 0, summary: {},
    source: { name: file.name, raw_size: file.size, raw_sha256: expected, content_sha256: 'd'.repeat(64) },
  }
  for (const format of ['json', 'zip']) {
    const report = { ...result, report_format: format }
    mocks.apiRequest.mockResolvedValueOnce(report)
    await expect(analyzeLocalMeshLog(scope, file, expected, signal)).resolves.toEqual(report)
  }
  for (const report of [{ ...result, report_format: 'exe' }, { ...result, report_format: 'zip',
    source: { ...result.source, raw_sha256: '0'.repeat(64) } }]) {
    mocks.apiRequest.mockResolvedValueOnce(report)
    await expect(analyzeLocalMeshLog(scope, file, expected, signal)).rejects.toThrow('返回的文件范围或摘要无效')
  }
})
