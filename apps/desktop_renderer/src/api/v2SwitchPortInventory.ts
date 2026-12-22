import { apiRequest } from './client'
import {
  assertSwitchPortInventoryPage, switchPortInventoryPath,
} from './v2SwitchPortInventoryScope'
import type { SwitchPortInventoryPage, SwitchPortInventoryScope } from './v2SwitchPortInventoryScope'
import type { V2NativeCollectionResult } from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter, getRuntimeConfig } from '../platform/runtime'

type SwitchPortNativeCollectionRequest = {
  readonly operation: 'switch-port-inventory'
  readonly deviceId: string
  readonly addressId: string
}

type SwitchPortNativeCollectionScope = SwitchPortNativeCollectionRequest

export async function getSwitchPortInventory(
  scope: SwitchPortInventoryScope, signal?: AbortSignal,
): Promise<SwitchPortInventoryPage> {
  const page = await apiRequest<SwitchPortInventoryPage>(switchPortInventoryPath(scope), {
    signal, coalesce: false,
  })
  assertSwitchPortInventoryPage(scope, page)
  return page
}

function approvedScopes(): readonly SwitchPortNativeCollectionScope[] | undefined {
  return getRuntimeConfig().v2NativeCollectionScopes as readonly SwitchPortNativeCollectionScope[] | undefined
}

export function canRequestSwitchPortInventory(deviceId: string, addressId: string): boolean {
  return approvedScopes()?.some(scope => scope.operation === 'switch-port-inventory'
    && scope.deviceId === deviceId && scope.addressId === addressId) === true
}

export async function requestSwitchPortInventoryCollection(
  deviceId: string, addressId: string,
): Promise<V2NativeCollectionResult> {
  if (!canRequestSwitchPortInventory(deviceId, addressId)) {
    throw new Error('当前交换机端口采集范围未获批准')
  }
  const action = getPlatformAdapter().requestV2NativeCollection as unknown as
    ((request: SwitchPortNativeCollectionRequest) => Promise<V2NativeCollectionResult>) | undefined
  if (!action) throw new Error('当前产品未提供交换机端口 V2 原生采集入口')
  return action({ operation: 'switch-port-inventory', deviceId, addressId })
}
