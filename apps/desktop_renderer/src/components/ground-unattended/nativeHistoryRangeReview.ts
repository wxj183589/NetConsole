/** Read bounded, individually validated pages without accumulating the result set. */
export const MAX_HISTORY_REVIEW_ROWS = 2000
export type HistoryReviewStatus = 'RUNNING' | 'END_REACHED' | 'ROW_LIMIT' | 'CANCELLED' | 'FAILED'

export interface HistoryReviewResult {
  status: HistoryReviewStatus
  pages: number
  rows: number
  first: string | null
  last: string | null
}

type CursorPage<Row, Cursor> = {items: Row[]; has_more: boolean; next_cursor: Cursor | null}

export async function reviewHistoryRange<Row, Cursor>(options: {
  readPage: (after: Cursor | undefined, limit: number, signal: AbortSignal) => Promise<CursorPage<Row, Cursor>>
  received: (row: Row) => string
  cursorKey: (cursor: Cursor) => string
  compareReceived: (left: string, right: string) => number
  pageSize: number
  signal: AbortSignal
  progress: (result: HistoryReviewResult) => void
}): Promise<HistoryReviewResult> {
  const { signal, pageSize, progress } = options
  let state: HistoryReviewResult = { status: 'RUNNING', pages: 0, rows: 0, first: null, last: null }
  let cursor: Cursor | undefined
  const seenCursors = new Set<string>()
  const notify = (status: HistoryReviewStatus) => { state = { ...state, status }; progress(state); return state }
  if (!Number.isInteger(pageSize) || pageSize < 1 || pageSize > 100) return notify('FAILED')
  progress(state)
  try {
    while (state.rows < MAX_HISTORY_REVIEW_ROWS) {
      if (signal.aborted) return notify('CANCELLED')
      const limit = Math.min(pageSize, MAX_HISTORY_REVIEW_ROWS - state.rows)
      const page = await options.readPage(cursor, limit, signal)
      if (signal.aborted) return notify('CANCELLED')
      if (!Array.isArray(page.items) || page.items.length > limit || typeof page.has_more !== 'boolean'
          || (page.has_more ? page.items.length !== limit || page.next_cursor == null : page.next_cursor !== null)) return notify('FAILED')
      if (page.has_more) {
        const nextKey = options.cursorKey(page.next_cursor!)
        if (seenCursors.has(nextKey)) return notify('FAILED')
        seenCursors.add(nextKey)
      }
      let first = state.first, last = state.last
      for (const row of page.items) {
        const received = options.received(row)
        if (typeof received !== 'string' || !received || (last !== null && options.compareReceived(last, received) > 0)) return notify('FAILED')
        first ??= received
        last = received
      }
      // Count only complete validated pages; no partially verified rows on failure.
      state = { ...state, pages: state.pages + 1, rows: state.rows + page.items.length, first, last }
      if (!page.has_more) return notify('END_REACHED')
      cursor = page.next_cursor!
      if (state.rows >= MAX_HISTORY_REVIEW_ROWS) return notify('ROW_LIMIT')
      progress(state)
    }
    return notify('ROW_LIMIT')
  } catch {
    return notify(signal.aborted ? 'CANCELLED' : 'FAILED')
  }
}
