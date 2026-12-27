import { apiRequest } from './client'
import { validIntegerId } from './v2IntegerCatalog'
import { getRuntimeConfig } from '../platform/runtime'

export interface DeviceSoftwareVersionCurrent {
  site_id: string
  launch_id: string
  device_id: string
  address_id: string
  status: 'absent' | 'observed'
  source_id?: string
  generation_id?: string
  role?: 'PRIMARY' | 'BACKUP'
  observed_at_ns: string | null
  evidence: string | null
  software_version: string | null
  software_major: string | null
  software_release: string | null
}

export async function getDeviceSoftwareVersionCurrent(
  siteId: string, launchId: string, deviceId: string, addressId: string, signal?: AbortSignal,
): Promise<DeviceSoftwareVersionCurrent> {
  const runtime = getRuntimeConfig()
  if (runtime.hostType !== 'electron' || runtime.integerPersistentReadOnly?.siteId !== siteId
      || runtime.integerPersistentReadOnly.launchId !== launchId
      || ![siteId, deviceId, addressId].every(validIntegerId)) {
    throw new Error('设备软件版本读取范围已变化')
  }
  const params = new URLSearchParams({
    site_id: siteId, requested_launch_id: launchId, device_id: deviceId, address_id: addressId,
  })
  const result = await apiRequest<DeviceSoftwareVersionCurrent>(
    `/api/v2/integer/catalog/device-diagnostic/software-version/current?${params}`,
    { ...(signal ? { signal } : {}), coalesce: false },
  )
  const current = getRuntimeConfig().integerPersistentReadOnly
  if (current?.siteId !== siteId || current.launchId !== launchId
      || result.site_id !== siteId || result.launch_id !== launchId
      || result.device_id !== deviceId || result.address_id !== addressId
      || !['absent', 'observed'].includes(result.status)) {
    throw new Error('设备软件版本响应范围已变化')
  }
  if (result.status === 'observed'
      && (!validIntegerId(result.source_id ?? '') || !validIntegerId(result.generation_id ?? '')
        || !['PRIMARY', 'BACKUP'].includes(result.role ?? '')
        || typeof result.observed_at_ns !== 'string' || !/^[1-9][0-9]{0,18}$/.test(result.observed_at_ns)
        || typeof result.evidence !== 'string' || !/^[a-f0-9]{64}$/.test(result.evidence)
        || typeof result.software_version !== 'string' || !result.software_version.trim())) {
    throw new Error('设备软件版本事实未通过核验')
  }
  return result
}
