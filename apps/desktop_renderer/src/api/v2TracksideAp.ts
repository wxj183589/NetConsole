import { apiRequest } from './client'
import { assertTracksideApPage, assertTracksideApSummary, tracksideApPath, tracksideApSummaryPath } from './v2TracksideApScope'
import type { TracksideApBusinessPage, TracksideApBusinessScope, TracksideApFilters, TracksideApInventorySummary } from './v2TracksideApScope'

export async function getTracksideApBusinessPage(
  scope: TracksideApBusinessScope, options: TracksideApFilters & { after?: number | string; signal?: AbortSignal } = {},
): Promise<TracksideApBusinessPage> {
  const page = await apiRequest<TracksideApBusinessPage>(tracksideApPath(scope, options.after, options), {
    signal: options.signal, coalesce: false,
  })
  assertTracksideApPage(scope, page, options.after)
  return page
}

export async function getTracksideApInventorySummary(
  scope: TracksideApBusinessScope, options: TracksideApFilters & { signal?: AbortSignal } = {},
): Promise<TracksideApInventorySummary> {
  const summary = await apiRequest<TracksideApInventorySummary>(tracksideApSummaryPath(scope, options), {
    signal: options.signal, coalesce: false,
  })
  assertTracksideApSummary(scope, summary)
  return summary
}
