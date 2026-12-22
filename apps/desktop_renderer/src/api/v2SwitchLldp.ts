import { apiRequest } from './client'
import { assertSwitchLldpPage, switchLldpPath } from './v2SwitchLldpScope'
import type { SwitchLldpPage, SwitchLldpScope } from './v2SwitchLldpScope'

export async function getSwitchLldpPage(
  scope: SwitchLldpScope, options: { cursor?: string; signal?: AbortSignal } = {},
): Promise<SwitchLldpPage> {
  const page = await apiRequest<SwitchLldpPage>(switchLldpPath(scope, options.cursor), {
    signal: options.signal, coalesce: false,
  })
  assertSwitchLldpPage(scope, page, options.cursor)
  return page
}
