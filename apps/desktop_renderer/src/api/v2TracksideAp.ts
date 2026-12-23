import { apiRequest } from './client'
import { assertTracksideApPage, assertTracksideApSummary, assertTracksideApPlacement, tracksideApPath, tracksideApSummaryPath, tracksideApPlacementPath } from './v2TracksideApScope'
import type { TracksideApBusinessPage, TracksideApBusinessScope, TracksideApFilters, TracksideApInventorySummary, TracksideApPlacement } from './v2TracksideApScope'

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

export async function getTracksideApPlacement(
  scope: TracksideApBusinessScope, fitApId: number | string, options: { after?: number | string; signal?: AbortSignal } = {},
): Promise<TracksideApPlacement> {
  const result = await apiRequest<TracksideApPlacement>(tracksideApPlacementPath(scope, fitApId, options.after), {
    signal: options.signal, coalesce: false,
  })
  assertTracksideApPlacement(scope, fitApId, result, options.after)
  return result
}
