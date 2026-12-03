import type {
  DeviceDeleteResult,
  DeviceDeleteResultItem,
  DeviceListItem,
} from '../../types/deviceManagement'

export function deviceDeleteResultRows(
  rows: DeviceListItem[],
  response: DeviceDeleteResult,
): DeviceDeleteResultItem[] {
  if (response.results?.length) return response.results
  const deleted = new Set(response.device_uuids)
  return rows.map(row => ({
    device_uuid: row.device_uuid,
    name: row.name,
    primary_address: row.primary_address,
    status: deleted.has(row.device_uuid) ? 'deleted' : 'already_deleted',
    message: deleted.has(row.device_uuid)
      ? '设备主体已删除'
      : '设备已不存在，按幂等成功处理',
  }))
}
