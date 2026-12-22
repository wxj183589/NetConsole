import { apiRequest } from './client'
import { assertFitApOpticalPage, fitApOpticalPath } from './v2FitApOpticalScope'
import type { FitApOpticalPage, FitApOpticalScope } from './v2FitApOpticalScope'

export async function getFitApOpticalPage(
  scope: FitApOpticalScope, options: { after?: string; signal?: AbortSignal } = {},
): Promise<FitApOpticalPage> {
  const page = await apiRequest<FitApOpticalPage>(fitApOpticalPath(scope, options.after), {
    signal: options.signal, coalesce: false,
  })
  assertFitApOpticalPage(scope, page, options.after)
  return page
}
