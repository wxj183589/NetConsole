import { apiRequest } from './client'
import {
  assertSwitchPortInventoryPage, switchPortInventoryPath,
} from './v2SwitchPortInventoryScope'
import type { SwitchPortInventoryPage, SwitchPortInventoryScope } from './v2SwitchPortInventoryScope'
import type { V2NativeCollectionResult } from '../../../desktop_electron/src/shared/bridge'
import { canRequestV2NativeCollection, requestV2NativeCollection } from '../platform/v2NativeCollection'

export async function getSwitchPortInventory(
  scope: SwitchPortInventoryScope, signal?: AbortSignal,
): Promise<SwitchPortInventoryPage> {
  const page = await apiRequest<SwitchPortInventoryPage>(switchPortInventoryPath(scope), {
    signal, coalesce: false,
  })
  assertSwitchPortInventoryPage(scope, page)
  return page
}

export function canRequestSwitchPortInventory(deviceId: string, addressId: string): boolean {
  return canRequestV2NativeCollection('switch-port-inventory', deviceId, addressId)
}

export async function requestSwitchPortInventoryCollection(
  deviceId: string, addressId: string,
): Promise<V2NativeCollectionResult> {
  if (!canRequestSwitchPortInventory(deviceId, addressId)) {
    throw new Error('当前交换机端口采集范围未获批准')
  }
  return requestV2NativeCollection({ operation: 'switch-port-inventory', deviceId, addressId })
}
