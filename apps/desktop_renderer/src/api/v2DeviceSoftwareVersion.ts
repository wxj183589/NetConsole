import { apiRequest } from './client'
import { validIntegerId } from './v2IntegerCatalog'
import { getRuntimeConfig, resolveApiUrl } from '../platform/runtime'

const digestPattern = /^[a-f0-9]{64}$/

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

export interface DeviceSoftwareVersionFact {
  task_id: string
  session_id: string
  site_id: string
  device_id: string
  address_id: string
  source_id: string
  generation_id: string
  role: 'PRIMARY' | 'BACKUP'
  observed_at_ns: string
  evidence: string
  raw_receipt_sha256: string | null
  software_version: string
  software_major: string | null
  software_release: string | null
}

export interface DeviceSoftwareVersionHistoryPage {
  site_id: string
  launch_id: string
  device_id: string
  address_id: string
  items: DeviceSoftwareVersionFact[]
  next_cursor: { observed_at_ns: string; task_id: string } | null
}

export async function getDeviceSoftwareVersionHistory(
  siteId: string, launchId: string, deviceId: string, addressId: string,
  options: { after?: { observed_at_ns: string; task_id: string }; limit?: number; signal?: AbortSignal } = {},
): Promise<DeviceSoftwareVersionHistoryPage> {
  const runtime = getRuntimeConfig()
  const limit = options.limit ?? 20
  if (runtime.hostType !== 'electron' || runtime.integerPersistentReadOnly?.siteId !== siteId
      || runtime.integerPersistentReadOnly.launchId !== launchId
      || ![siteId, deviceId, addressId].every(validIntegerId)
      || !Number.isInteger(limit) || limit < 1 || limit > 100
      || (options.after !== undefined && (!validIntegerId(options.after.observed_at_ns)
        || !validIntegerId(options.after.task_id)))) {
    throw new Error('璁惧杞欢鐗堟湰 History 鏌ヨ鑼冨洿宸插彉鍖?')
  }
  const params = new URLSearchParams({
    site_id: siteId, requested_launch_id: launchId, device_id: deviceId, address_id: addressId, limit: String(limit),
    ...(options.after ? { after_observed_at_ns: options.after.observed_at_ns, after_task_id: options.after.task_id } : {}),
  })
  const result = await apiRequest<DeviceSoftwareVersionHistoryPage>(
    `/api/v2/integer/catalog/device-diagnostic/software-version/history?${params}`,
    { ...(options.signal ? { signal: options.signal } : {}), coalesce: false },
  )
  const current = getRuntimeConfig().integerPersistentReadOnly
  if (current?.siteId !== siteId || current.launchId !== launchId
      || result.site_id !== siteId || result.launch_id !== launchId
      || result.device_id !== deviceId || result.address_id !== addressId
      || !Array.isArray(result.items) || result.items.length > limit
      || result.items.some(item => item.site_id !== siteId || item.device_id !== deviceId || item.address_id !== addressId
        || !validIntegerId(item.task_id) || !validIntegerId(item.session_id) || !validIntegerId(item.source_id)
        || !validIntegerId(item.generation_id) || !['PRIMARY', 'BACKUP'].includes(item.role)
        || !validIntegerId(item.observed_at_ns) || !/^[a-f0-9]{64}$/.test(item.evidence)
        || !(item.raw_receipt_sha256 === null || digestPattern.test(item.raw_receipt_sha256))
        || typeof item.software_version !== 'string' || !item.software_version.trim()
        || !(item.software_major === null || typeof item.software_major === 'string')
        || !(item.software_release === null || typeof item.software_release === 'string'))
      || !(result.next_cursor === null || result.next_cursor && validIntegerId(result.next_cursor.observed_at_ns)
        && validIntegerId(result.next_cursor.task_id))
      || (result.next_cursor !== null && (!result.items.length
        || result.next_cursor.observed_at_ns !== result.items[result.items.length - 1]?.observed_at_ns
        || result.next_cursor.task_id !== result.items[result.items.length - 1]?.task_id))) {
    throw new Error('璁惧杞欢鐗堟湰 History 鍝嶅簲鑼冨洿宸插彉鍖?')
  }
  let previous = options.after && {
    observed_at_ns: BigInt(options.after.observed_at_ns), task_id: BigInt(options.after.task_id),
  }
  for (const item of result.items) {
    const currentRow = { observed_at_ns: BigInt(item.observed_at_ns), task_id: BigInt(item.task_id) }
    if (previous && (currentRow.observed_at_ns > previous.observed_at_ns
        || currentRow.observed_at_ns === previous.observed_at_ns && currentRow.task_id >= previous.task_id)) {
      throw new Error('璁惧杞欢鐗堟湰 History 椤哄簭鏈夋晥鎬ф湭纭')
    }
    previous = currentRow
  }
  return result
}

export function deviceSoftwareVersionRawRequest(
  scope: { siteId: string; launchId: string }, item: DeviceSoftwareVersionFact,
) {
  const runtime = getRuntimeConfig()
  if (runtime.hostType !== 'electron' || runtime.integerPersistentReadOnly?.siteId !== scope.siteId
      || runtime.integerPersistentReadOnly.launchId !== scope.launchId || item.site_id !== scope.siteId
      || !validIntegerId(item.task_id) || !validIntegerId(item.session_id)
      || !item.raw_receipt_sha256 || !digestPattern.test(item.raw_receipt_sha256)) {
    throw new Error('软件版本 Raw 证据范围已变化')
  }
  return {
    apiPath: '/api/v2/integer/tasks/history/' + item.task_id + '/raw',
    query: {
      site_id: scope.siteId, requested_launch_id: scope.launchId, session_id: item.session_id,
      receipt_sha256: item.raw_receipt_sha256,
    },
  }
}

export async function replayDeviceSoftwareVersionRaw(
  scope: { siteId: string; launchId: string }, item: DeviceSoftwareVersionFact, signal: AbortSignal,
): Promise<Uint8Array> {
  const { apiPath, query } = deviceSoftwareVersionRawRequest(scope, item)
  const { apiToken } = getRuntimeConfig()
  const response = await fetch(resolveApiUrl(apiPath + '?' + new URLSearchParams(query)), {
    signal, redirect: 'error', credentials: 'include',
    headers: apiToken ? { 'X-NetConsole-Session': apiToken } : undefined,
  })
  if (!response.ok) throw new Error('软件版本 Raw 证据读取失败 (' + response.status + ')')
  if (response.headers.get('cache-control') !== 'no-store'
      || response.headers.get('content-type') !== 'application/octet-stream'
      || response.headers.get('x-netconsole-raw-receipt-sha256') !== query.receipt_sha256
      || response.headers.get('x-netconsole-raw-payload-sha256') !== item.evidence
      || !digestPattern.test(item.evidence)) {
    throw new Error('软件版本 Raw 收据或事实摘要不匹配')
  }
  const payload = await response.arrayBuffer()
  if (payload.byteLength < 1 || payload.byteLength > 4 * 1024 * 1024) throw new Error('软件版本 Raw 证据长度无效')
  const digest = await crypto.subtle.digest('SHA-256', payload)
  const actual = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  if (actual !== item.evidence) throw new Error('软件版本 Raw 字节摘要不匹配')
  signal.throwIfAborted()
  deviceSoftwareVersionRawRequest(scope, item)
  return new Uint8Array(payload)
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
