import type { BackendDownloadRequest } from '../../../desktop_electron/src/shared/bridge'
import type { HistoryRole } from './v2IntegerHistoryIndex'

export type V2UnattendedExportOperation = 'QUICK_PING' | 'HEARTBEAT' | 'SYSLOG' | 'PROBE_COMBINED' | 'FIT_AP_OPTICAL'

function validRole(role: unknown): role is HistoryRole {
  return role === 'PRIMARY' || role === 'BACKUP'
}

export interface V2UnattendedExportSelection {
  siteId: string
  launchId: string
  operation: V2UnattendedExportOperation
  from: string
  before: string
  deviceId?: string
  addressId?: string
  collectionId?: string
  role?: HistoryRole
  targets?: readonly { deviceId: string; addressId: string; role: HistoryRole }[]
}

export function v2UnattendedHistoryDownloadRequest(selection: V2UnattendedExportSelection): BackendDownloadRequest {
  if (!selection.siteId || !selection.launchId || !selection.from || !selection.before) throw new Error('V2 导出缺少局点或时间范围')
  const fromMs = Date.parse(selection.from)
  const beforeMs = Date.parse(selection.before)
  if (!Number.isFinite(fromMs) || !Number.isFinite(beforeMs) || fromMs >= beforeMs) {
    throw new Error('V2 导出时间范围无效')
  }
  const targets = selection.targets
  if (targets !== undefined) {
    const validId = (id: string) => /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n
    if (selection.operation === 'SYSLOG' || selection.deviceId !== undefined || selection.addressId !== undefined || selection.collectionId !== undefined || selection.role !== undefined
      || targets.length < 1 || targets.length > 16 || targets.some(t => !validId(t.deviceId) || !validId(t.addressId) || !validRole(t.role))
      || new Set(targets.map(t => t.deviceId + ':' + t.addressId)).size !== targets.length) throw new Error('V2 多地址导出范围无效')
  }
  if (targets === undefined && selection.operation === 'PROBE_COMBINED') throw new Error('联合探测导出必须明确选择管理地址')
  if (targets !== undefined && selection.operation === 'FIT_AP_OPTICAL') throw new Error('FIT-AP 光衰导出不接受多地址范围')
  if (targets === undefined && selection.operation !== 'SYSLOG' && (!selection.deviceId || !selection.addressId)) throw new Error('V2 导出缺少整数设备或地址')
  if ((selection.operation === 'QUICK_PING' || selection.operation === 'FIT_AP_OPTICAL') && targets === undefined && !validRole(selection.role)) throw new Error(selection.operation === 'FIT_AP_OPTICAL' ? 'FIT-AP 光衰导出缺少管理地址角色' : 'V2 导出缺少所选管理地址角色')
  if (selection.role !== undefined && !validRole(selection.role)) throw new Error('V2 导出的管理地址角色无效')
  if (selection.operation === 'SYSLOG' && (selection.deviceId || selection.addressId || selection.collectionId !== undefined || selection.role !== undefined)) throw new Error('Syslog V2 导出不接受设备或地址筛选')
  if (selection.collectionId !== undefined && selection.operation === 'FIT_AP_OPTICAL') throw new Error('FIT-AP 光衰导出不接受运行或会话筛选')
  if (selection.collectionId !== undefined && (!/^[1-9][0-9]{0,18}$/.test(selection.collectionId) || BigInt(selection.collectionId) > 9223372036854775807n)) throw new Error('V2 运行或会话筛选无效')
  const query: Record<string, string> = {
    site_id: selection.siteId,
    requested_launch_id: selection.launchId,
    operation: selection.operation,
    from_at: selection.from,
    before_at: selection.before,
    format: 'json',
  }
  if (targets !== undefined) {
    query.targets = JSON.stringify(targets.map(t => [t.deviceId,t.addressId,t.role]))
  } else if (selection.operation !== 'SYSLOG') {
    query.device_id = selection.deviceId!
    query.address_id = selection.addressId!
    if (selection.role !== undefined) query.role = selection.role
  }
  if (selection.collectionId !== undefined) query.collection_id = selection.collectionId
  return {
    apiPath: '/api/v2/integer/unattended/history/export',
    query,
    suggestedName: `netconsole-v2-unattended-${selection.operation.toLowerCase()}.json`,
    filters: [{ name: 'V2 无人值守 JSON', extensions: ['json'] }],
  }
}
