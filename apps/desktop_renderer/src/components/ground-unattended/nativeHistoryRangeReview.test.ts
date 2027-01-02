import { expect, it, vi } from 'vitest'
import { MAX_HISTORY_REVIEW_ROWS, reviewHistoryRange } from './nativeHistoryRangeReview'

const review = (readPage: (after: number | undefined, limit: number, signal: AbortSignal) => Promise<{items: string[]; has_more: boolean; next_cursor: number | null}>, signal = new AbortController().signal) => {
  const progress = vi.fn()
  return reviewHistoryRange({ readPage, received: row => row, cursorKey: String, compareReceived: (a,b) => Number(a) - Number(b), pageSize:100, signal, progress })
}

it('seeks each approved page and retains only evidence counts and actual first/last timestamps', async () => {
  const readPage = vi.fn(async (after: number | undefined, limit: number) => {
    const start = after ?? 0, length = Math.min(limit, 240 - start)
    return { items: Array.from({length}, (_, i) => String(start + i + 1)), has_more: start + length < 240, next_cursor: start + length < 240 ? start + length : null }
  })
  expect(await review(readPage)).toEqual({status:'END_REACHED', pages:3, rows:240, first:'1', last:'240'})
  expect(readPage.mock.calls.map(([after, limit]) => [after,limit])).toEqual([[undefined,100],[100,100],[200,100]])
})

it('stops at a bounded cap without implying the remaining records were read', async () => {
  const readPage = vi.fn(async (after: number | undefined, limit: number) => {
    const start = after ?? 0
    return { items: Array.from({length:limit}, (_, i) => String(start + i + 1)), has_more:true, next_cursor:start + limit }
  })
  const result = await review(readPage)
  expect(result.status).toBe('ROW_LIMIT')
  expect(result.rows).toBe(MAX_HISTORY_REVIEW_ROWS)
  expect(readPage).toHaveBeenCalledTimes(20)
})

it('keeps only completed verified pages if authority changes, pagination regresses, or cancellation interrupts a page', async () => {
  const first = { items: Array.from({length:100}, (_, i) => String(i+1)), has_more:true, next_cursor:100 }
  const readPage = vi.fn().mockResolvedValueOnce(first).mockRejectedValueOnce(new Error('approval revoked'))
  expect(await review(readPage)).toMatchObject({ status:'FAILED', rows:100, pages:1, last:'100' })
  const regress = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce({...first})
  expect(await review(regress)).toMatchObject({ status:'FAILED', rows:100, pages:1 })
  const malformed = vi.fn().mockResolvedValueOnce({ ...first, next_cursor: undefined })
  expect(await review(malformed)).toMatchObject({status:'FAILED', rows:0, pages:0})
  const abort = new AbortController()
  const cancelled = vi.fn().mockResolvedValueOnce(first).mockImplementationOnce(async () => { abort.abort(); return {items:['101'],has_more:false,next_cursor:null} })
  expect(await review(cancelled, abort.signal)).toMatchObject({ status:'CANCELLED', rows:100, pages:1 })
})

it('rejects a cursor cycle that repeats a non-adjacent page', async () => {
  const readPage = vi.fn()
    .mockResolvedValueOnce({ items: Array.from({length:100}, (_, i) => String(i + 1)), has_more:true, next_cursor:100 })
    .mockResolvedValueOnce({ items: Array.from({length:100}, (_, i) => String(i + 101)), has_more:true, next_cursor:200 })
    .mockResolvedValueOnce({ items: Array.from({length:100}, (_, i) => String(i + 201)), has_more:true, next_cursor:100 })

  expect(await review(readPage)).toMatchObject({ status:'FAILED', rows:200, pages:2, last:'200' })
  expect(readPage).toHaveBeenCalledTimes(3)
})
