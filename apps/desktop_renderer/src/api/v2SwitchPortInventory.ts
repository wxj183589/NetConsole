import { apiRequest } from './client'
import {
  assertSwitchPortInventoryPage, switchPortInventoryPath,
} from './v2SwitchPortInventoryScope'
import type { SwitchPortInventoryPage, SwitchPortInventoryScope } from './v2SwitchPortInventoryScope'

export async function getSwitchPortInventory(
  scope: SwitchPortInventoryScope, signal?: AbortSignal,
): Promise<SwitchPortInventoryPage> {
  const page = await apiRequest<SwitchPortInventoryPage>(switchPortInventoryPath(scope), {
    signal, coalesce: false,
  })
  assertSwitchPortInventoryPage(scope, page)
  return page
}
