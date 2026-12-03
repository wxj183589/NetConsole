import { describe, expect, it } from 'vitest'

import type { DeviceListItem } from '../../types/deviceManagement'
import { deviceDeleteResultRows } from './deviceDeletionPresentation'

const rows = [
  {
    device_uuid: 'device-1',
    name: 'SW01',
    primary_address: '192.0.2.1',
  },
  {
    device_uuid: 'device-2',
    name: 'SW02',
    primary_address: '192.0.2.2',
  },
] as DeviceListItem[]

describe('device deletion presentation', () => {
  it('uses the server per-device results when available', () => {
    const results = [{
      device_uuid: 'device-1',
      status: 'failed' as const,
      message: '并发修改',
    }]

    expect(deviceDeleteResultRows(rows, {
      deleted: 0,
      device_uuids: [],
      results,
    })).toBe(results)
  })

  it('projects legacy delete responses into display rows', () => {
    expect(deviceDeleteResultRows(rows, {
      deleted: 1,
      device_uuids: ['device-1'],
    })).toEqual([
      {
        device_uuid: 'device-1',
        name: 'SW01',
        primary_address: '192.0.2.1',
        status: 'deleted',
        message: '设备主体已删除',
      },
      {
        device_uuid: 'device-2',
        name: 'SW02',
        primary_address: '192.0.2.2',
        status: 'already_deleted',
        message: '设备已不存在，按幂等成功处理',
      },
    ])
  })
})
