import { describe, expect, it, vi } from 'vitest'
import { getV2CollectionHistory, getV2ImportedMrMeshHistory } from './v2CollectionHistory'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => mocks)

describe('native collection History paging', () => {
  it('forwards the selected exact role into imported Mesh History scope', async () => {
    mocks.apiRequest.mockResolvedValue({ items: [] })
    await getV2ImportedMrMeshHistory({ siteId: '1', launchId: 'a'.repeat(32), deviceId: '4', addressId: '5', operation: 'MR_MESH_LINK', role: 'PRIMARY' },
      { afterObservedAtNs: '10', beforeObservedAtNs: '20' })
    const query = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost').searchParams
    expect(query.get('role')).toBe('PRIMARY')
  })
  it('forwards exact decimal timestamp and task cursor without numeric coercion', async () => {
    const scope = { siteId: '1', launchId: 'a'.repeat(32), operation: 'SWITCH_LLDP' as const, deviceId: '4', addressId: '5' }
    mocks.apiRequest.mockResolvedValue({ items: [] })
    const signal = new AbortController().signal
    await getV2CollectionHistory(scope, {
      afterObservedAtNs: '1760000000000000123', afterTaskId: '9007199254740993',
      beforeObservedAtNs: '1760000000000000124', limit: 2, signal,
    })
    const [uri, opts] = mocks.apiRequest.mock.calls.at(-1)!
    const query = new URL(uri, 'http://localhost').searchParams
    expect(query.get('after_observed_at_ns')).toBe('1760000000000000123')
    expect(query.get('after_task_id')).toBe('9007199254740993')
    expect(query.get('before_observed_at_ns')).toBe('1760000000000000124')
    expect(opts).toEqual({ signal, coalesce: false })
    await getV2CollectionHistory(scope)
    const firstQuery = new URL(mocks.apiRequest.mock.calls.at(-1)![0], 'http://localhost').searchParams
    expect(firstQuery.get('after_observed_at_ns')).toBe('0')
    expect(firstQuery.has('after_task_id')).toBe(false)
  })
})
