import { describe, expect, it } from 'vitest'
import { syslogMessageDownloadRequest } from './v2WmeshEventExport'

const binding = { siteId: '11', launchId: 'a'.repeat(32) }
const target = {
  deviceId: '9007199254740993', addressId: '9007199254740995', role: 'BACKUP' as const,
  startTime: '2026-02-27T00:00:00.011Z', endTime: '2026-02-27T00:00:00.012Z',
}

describe('exact mapped Syslog export', () => {
  it('sends the selected address and both millisecond bounds unchanged', () => {
    const request = syslogMessageDownloadRequest(binding, target)
    expect(request.apiPath).toBe('/api/v2/integer/history-index/wmesh-event-export')
    expect(request.query).toEqual({
      site_id: binding.siteId, requested_launch_id: binding.launchId,
      device_id: target.deviceId, address_id: target.addressId, role: 'BACKUP',
      from_at: target.startTime, before_at: target.endTime, event_type: 'SYSLOG_ALL', format: 'json',
    })
  })

  it('accepts a window of exactly 31 days', () => {
    expect(() => syslogMessageDownloadRequest(binding, { ...target, startTime: '2026-01-27T00:00:00.012Z' })).not.toThrow()
  })

  it.each([
    { endTime: '2026-02-30T00:00:00.012Z' },
    { endTime: '2026-02-27T00:00:00.012001Z' },
    { endTime: '2026-02-27T08:00:00.012+08:00' },
    { endTime: target.startTime },
    { startTime: '2026-01-27T00:00:00.011Z' },
  ])('rejects a noncanonical or invalid range before handing it to the save bridge (%j)', bounds => {
    expect(() => syslogMessageDownloadRequest(binding, { ...target, ...bounds })).toThrow()
  })
})
