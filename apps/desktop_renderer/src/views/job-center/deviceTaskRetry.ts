import type { DeviceExecution, DeviceTaskResult } from '../../api/deviceOperations'

/**
 * A retry is a new execution of a terminal failure, not a way to resurrect
 * a cancelled or still-running task. Keep the UI gate aligned with the
 * backend lifecycle contract so the result dialog never offers a request the
 * API must reject.
 */
export function canRetryDeviceTaskResult(
  lifecycle: DeviceTaskResult['lifecycle'],
  generatedConfig: boolean,
  items: ReadonlyArray<Pick<DeviceExecution, 'status'>>,
): boolean {
  return !generatedConfig
    && (lifecycle === 'FAILED' || lifecycle === 'PARTIAL_SUCCESS')
    && items.some((item) => item.status === 'failed')
}
