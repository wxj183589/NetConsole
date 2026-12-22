import { apiRequest } from './client'
import { assertTracksideApPage, tracksideApPath } from './v2TracksideApScope'
import type { TracksideApBusinessPage, TracksideApBusinessScope } from './v2TracksideApScope'

export async function getTracksideApBusinessPage(
  scope: TracksideApBusinessScope, options: { after?: number | string; apName?: string; station?: string; signal?: AbortSignal } = {},
): Promise<TracksideApBusinessPage> {
  const page = await apiRequest<TracksideApBusinessPage>(tracksideApPath(scope, options.after, options), {
    signal: options.signal, coalesce: false,
  })
  assertTracksideApPage(scope, page, options.after)
  return page
}
