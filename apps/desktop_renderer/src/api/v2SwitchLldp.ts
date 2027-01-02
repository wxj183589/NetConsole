import { apiRequest } from './client'
import {
  assertSwitchLldpCollectionResult, assertSwitchLldpCollectionStatus, assertSwitchLldpPage,
  switchLldpCollectionPath, switchLldpPath,
} from './v2SwitchLldpScope'
import type { SwitchLldpCollectionResult, SwitchLldpCollectionStatus, SwitchLldpPage, SwitchLldpScope } from './v2SwitchLldpScope'

export async function getSwitchLldpPage(
  scope: SwitchLldpScope, options: { cursor?: string; signal?: AbortSignal } = {},
): Promise<SwitchLldpPage> {
  const page = await apiRequest<SwitchLldpPage>(switchLldpPath(scope, options.cursor), {
    signal: options.signal, coalesce: false,
  })
  assertSwitchLldpPage(scope, page, options.cursor)
  return page
}

export async function getSwitchLldpCollectionStatus(
  scope: SwitchLldpScope, signal?: AbortSignal,
): Promise<SwitchLldpCollectionStatus> {
  const result = await apiRequest<SwitchLldpCollectionStatus>(switchLldpCollectionPath(scope, true), {
    signal, coalesce: false,
  })
  assertSwitchLldpCollectionStatus(scope, result)
  return result
}

export async function collectSwitchLldp(scope: SwitchLldpScope, signal?: AbortSignal): Promise<SwitchLldpCollectionResult> {
  const result = await apiRequest<SwitchLldpCollectionResult>(switchLldpCollectionPath(scope), {
    method: 'POST', signal, coalesce: false,
  })
  assertSwitchLldpCollectionResult(scope, result)
  return result
}
