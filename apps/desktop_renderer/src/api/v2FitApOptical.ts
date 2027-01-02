import { apiRequest } from './client'
import { getVerifiedRawEvidence } from './v2CollectionHistory'
import { assertFitApOpticalPage, fitApOpticalPath, localOpticalHistoryPath, localOpticalHistoryRawPath, assertLocalOpticalHistoryPage } from './v2FitApOpticalScope'
import type { FitApOpticalPage, FitApOpticalScope, LocalOpticalHistoryPage, LocalOpticalHistoryRange, LocalOpticalHistoryRawReference } from './v2FitApOpticalScope'

export async function getFitApOpticalPage(
  scope: FitApOpticalScope, options: { after?: string; signal?: AbortSignal } = {},
): Promise<FitApOpticalPage> {
  const page = await apiRequest<FitApOpticalPage>(fitApOpticalPath(scope, options.after), {
    signal: options.signal, coalesce: false,
  })
  assertFitApOpticalPage(scope, page, options.after)
  return page
}

export async function getLocalOpticalHistory(scope:FitApOpticalScope, range:LocalOpticalHistoryRange, signal?:AbortSignal):Promise<LocalOpticalHistoryPage>{
  const page=await apiRequest<LocalOpticalHistoryPage>(localOpticalHistoryPath(scope,range),{signal,coalesce:false})
  assertLocalOpticalHistoryPage(scope,range,page)
  return page
}

export function getLocalOpticalHistoryRaw(
  scope: FitApOpticalScope, item: LocalOpticalHistoryRawReference, signal?: AbortSignal,
): Promise<Uint8Array> {
  return getVerifiedRawEvidence(localOpticalHistoryRawPath(scope, item), item.raw_receipt_sha256, signal)
}
