import { effectScope } from 'vue'
import { describe, expect, it, vi } from 'vitest'

import { usePageQuery } from './usePageQuery'

describe('usePageQuery', () => {
  it('joins identical reads, aborts superseded scopes and ignores a late result', async () => {
    const scope = effectScope()
    const pending = new Map<string, { resolve: (value: string) => void; signal: AbortSignal }>()
    const read = vi.fn((key: string, signal: AbortSignal) => new Promise<string>(resolve => {
      pending.set(key, { resolve, signal })
    }))
    const query = scope.run(() => usePageQuery(read))!
    try {
      const first = query.load('site-a')
      expect(query.load('site-a')).toBe(first)
      expect(query.initialLoading.value).toBe(true)
      await Promise.resolve()
      expect(read).toHaveBeenCalledTimes(1)

      query.reset()
      expect(pending.get('site-a')?.signal.aborted).toBe(true)
      const next = query.load('site-b')
      await Promise.resolve()
      pending.get('site-b')?.resolve('current')
      await next
      pending.get('site-a')?.resolve('stale')
      await first
      expect(query.data.value).toBe('current')

      const refresh = query.load('site-b')
      await Promise.resolve()
      expect(query.initialLoading.value).toBe(false)
      expect(query.data.value).toBe('current')
      scope.stop()
      expect(pending.get('site-b')?.signal.aborted).toBe(true)
      pending.get('site-b')?.resolve('disposed')
      await refresh
      expect(query.data.value).toBe('current')
    } finally {
      scope.stop()
    }
  })

  it('keeps displayed data through a refresh failure and supports retry', async () => {
    const scope = effectScope()
    const read = vi.fn(async (_key: string, _signal: AbortSignal) => ['row'])
    const query = scope.run(() => usePageQuery(read))!
    try {
      await query.load('site')
      read.mockRejectedValueOnce(new Error('timeout'))
      await query.load('site')
      expect(query.data.value).toEqual(['row'])
      expect(query.error.value).toEqual(new Error('timeout'))
      read.mockResolvedValueOnce([])
      await query.load('site')
      expect(query.error.value).toBeUndefined()
      expect(query.data.value).toEqual([])
    } finally {
      scope.stop()
    }
  })
})
