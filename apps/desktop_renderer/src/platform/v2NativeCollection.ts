import type {
  V2NativeCollectionOperation,
  V2NativeCollectionRequest,
  V2NativeCollectionResult,
  V2NativeCollectionScope,
  V2DeviceDiagnosticBatchTarget,
  V2DeviceDiagnosticBatchResult,
} from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter, getRuntimeConfig } from './runtime'

export function hasV2NativeCollectionScope(
  scopes: readonly V2NativeCollectionScope[] | undefined,
  request: V2NativeCollectionRequest,
): boolean {
  return scopes?.some(scope => scope.operation === request.operation
    && scope.deviceId === request.deviceId && scope.addressId === request.addressId) === true
}

export function canRequestV2NativeCollection(
  operation: V2NativeCollectionOperation, deviceId: string, addressId: string,
): boolean {
  const runtime = getRuntimeConfig()
  const valid = (id: string) => /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9_223_372_036_854_775_807n
  return (runtime.v2RuntimeCollectionOperations?.includes(operation) === true && valid(deviceId) && valid(addressId))
    || hasV2NativeCollectionScope(runtime.v2NativeCollectionScopes, { operation, deviceId, addressId })
}

export async function requestV2NativeCollection(
  request: V2NativeCollectionRequest,
): Promise<V2NativeCollectionResult> {
  const action = getPlatformAdapter().requestV2NativeCollection
  if (!action) throw new Error('当前产品未提供 V2 原生采集入口')
  return action(request)
}

export async function requestV2DeviceDiagnosticBatch(
  targets: readonly V2DeviceDiagnosticBatchTarget[],
): Promise<V2DeviceDiagnosticBatchResult> {
  const action = getPlatformAdapter().startV2DeviceDiagnosticBatch
  if (!action) throw new Error('V2 设备诊断批量入口未加载')
  return action({ targets })
}
