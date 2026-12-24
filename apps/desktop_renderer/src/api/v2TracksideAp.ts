import { assertTracksideApReportedPage, tracksideApReportedStatesPath, type TracksideApReportedPage } from "./v2TracksideApScope"
import { apiRequest } from './client'
import { assertTracksideApPage, assertTracksideApSummary, assertTracksideApPlacement, tracksideApPath, tracksideApSummaryPath, tracksideApPlacementPath, tracksideApSelectionPath, assertTracksideApSelection } from './v2TracksideApScope'
import type { TracksideApBusinessPage, TracksideApBusinessScope, TracksideApFilters, TracksideApEvidenceFilters, TracksideApInventorySummary, TracksideApPlacement, TracksideApSelection, TracksideApSelectionRole } from './v2TracksideApScope'

export async function getTracksideApBusinessPage(
  scope: TracksideApBusinessScope, options: TracksideApFilters & TracksideApEvidenceFilters & { after?: number | string; signal?: AbortSignal } = {},
): Promise<TracksideApBusinessPage> {
  const page = await apiRequest<TracksideApBusinessPage>(tracksideApPath(scope, options.after, options), {
    signal: options.signal, coalesce: false,
  })
  assertTracksideApPage(scope, page, options.after,options)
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

export async function getTracksideApSelection(scope: TracksideApBusinessScope,
  options: TracksideApFilters & { role: TracksideApSelectionRole; signal?: AbortSignal }): Promise<TracksideApSelection> {
  const result = await apiRequest<TracksideApSelection>(tracksideApSelectionPath(scope, options, options.role), {
    signal: options.signal, coalesce: false,
  })
  assertTracksideApSelection(scope, options, options.role, result)
  return result
}

export async function getTracksideApReportedStates(scope:TracksideApBusinessScope,
  options:TracksideApFilters & {after?:number|string;signal?:AbortSignal}={}):Promise<TracksideApReportedPage>{
  const page=await apiRequest<TracksideApReportedPage>(tracksideApReportedStatesPath(scope,options,options.after),{
    signal:options.signal,coalesce:false,
  })
  assertTracksideApReportedPage(scope,page,options.after)
  return page
}
