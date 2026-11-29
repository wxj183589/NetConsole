import { effectScope } from 'vue'
import { describe, expect, it } from 'vitest'
import { usePageLoad } from './usePageLoad'

describe('usePageLoad', () => {
  it('deduplicates the active request and ignores results from an invalidated context', async () => {
    const scope = effectScope()
    const loader = scope.run(() => usePageLoad<string[]>(rows => !rows.length))!
    let respond!: (rows: string[]) => void
    const request = new Promise<string[]>(resolve => { respond = resolve })
    const old = loader.load('site-a', () => request)
    expect(loader.load('site-a', () => Promise.resolve([]))).toBe(old)
    loader.clear()
    await loader.load('site-b', () => Promise.resolve([]))
    respond(['site-a'])
    await old
    expect(loader.state.value).toBe('EMPTY')
    expect(loader.data.value).toEqual([])
    await loader.load('site-b', () => Promise.reject(new Error('unavailable')))
    expect(loader.state.value).toBe('ERROR')
    await loader.load('site-b', () => Promise.resolve(['site-b']))
    expect(loader.state.value).toBe('SUCCESS')
    expect(loader.showSkeleton.value).toBe(false)
    scope.stop()
  })
})
