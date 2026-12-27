// @vitest-environment happy-dom

import { expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => ({ apiRequest: mocks.apiRequest }))

import { inspectLocalMeshLog } from './v2LocalMeshLog'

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
