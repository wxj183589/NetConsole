import type { BackendDownloadRequest } from '../../../desktop_electron/src/shared/bridge'

export type V2UnattendedExportOperation = 'HEARTBEAT' | 'SYSLOG'

export interface V2UnattendedExportSelection {
  siteId: string
  launchId: string
  operation: V2UnattendedExportOperation
  from: string
  before: string
  deviceId?: string
  addressId?: string
}

export function v2UnattendedHistoryDownloadRequest(selection: V2UnattendedExportSelection): BackendDownloadRequest {
  if (!selection.siteId || !selection.launchId || !selection.from || !selection.before) throw new Error('V2 导出缺少局点或时间范围')
  if (selection.operation === 'HEARTBEAT' && (!selection.deviceId || !selection.addressId)) throw new Error('Heartbeat V2 导出缺少整数设备或地址')
  if (selection.operation === 'SYSLOG' && (selection.deviceId || selection.addressId)) throw new Error('Syslog V2 导出不接受设备或地址筛选')
  const query = new URLSearchParams({
    site_id: selection.siteId,
    requested_launch_id: selection.launchId,
    operation: selection.operation,
    from_at: selection.from,
    before_at: selection.before,
    format: 'json',
  })
  if (selection.operation === 'HEARTBEAT') {
    query.set('device_id', selection.deviceId!)
    query.set('address_id', selection.addressId!)
  }
  return {
    apiPath: `/api/v2/integer/unattended/history/export?${query.toString()}`,
    suggestedName: `netconsole-v2-unattended-${selection.operation.toLowerCase()}.json`,
    filters: [{ name: 'V2 无人值守 JSON', extensions: ['json'] }],
  }
}
