import { describe, expect, it } from 'vitest'
import { v2UnattendedHistoryDownloadRequest } from './v2UnattendedExport'

const base = { siteId: '19', launchId: 'a'.repeat(32), from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }

describe('v2UnattendedHistoryDownloadRequest', () => {
  it('creates a bounded Heartbeat V2 export request with integer target identity', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'HEARTBEAT', deviceId: '17', addressId: '13' })
    expect(request.apiPath).toContain('/api/v2/integer/unattended/history/export?')
    expect(request.apiPath).toContain('operation=HEARTBEAT')
    expect(request.apiPath).toContain('from_at=2026-12-21T00%3A00%3A00.000Z')
    expect(request.apiPath).toContain('device_id=17')
    expect(request.apiPath).toContain('address_id=13')
  })

  it('requests the exact selected Quick Ping address, not all addresses', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'QUICK_PING', deviceId: '17', addressId: '14' })
    expect(request.apiPath).toContain('operation=QUICK_PING')
    expect(request.apiPath).toContain('device_id=17')
    expect(request.apiPath).toContain('address_id=14')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'QUICK_PING', deviceId: '17' })).toThrow('整数设备或地址')
  })

  it('does not carry a device target into site-level Syslog export', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'SYSLOG' })
    expect(request.apiPath).toContain('operation=SYSLOG')
    expect(request.apiPath).not.toContain('device_id=')
    expect(request.apiPath).not.toContain('address_id=')
  })

  it('rejects incomplete export scopes before invoking the platform download', () => {
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'HEARTBEAT', deviceId: '17' })).toThrow('整数设备或地址')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'SYSLOG', deviceId: '17', addressId: '13' })).toThrow('不接受设备或地址')
  })
})
