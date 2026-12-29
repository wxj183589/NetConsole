import { describe, expect, it } from 'vitest'
import { v2UnattendedHistoryDownloadRequest } from './v2UnattendedExport'

const base = { siteId: '19', launchId: 'a'.repeat(32), from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }

describe('v2UnattendedHistoryDownloadRequest', () => {
  it('rejects invalid or reversed time windows before creating an export request', () => {
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', from: 'not-a-date' }))
      .toThrow('时间范围无效')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', from: base.before }))
      .toThrow('时间范围无效')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', from: base.before, before: base.from }))
      .toThrow('时间范围无效')
  })

  it('creates an exact FIT-AP optical History JSON scope with role', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', deviceId: '17', addressId: '13', role: 'BACKUP' })
    expect(request.query).toMatchObject({ operation: 'FIT_AP_OPTICAL', device_id: '17', address_id: '13', role: 'BACKUP', format: 'json' })
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', deviceId: '17', addressId: '13' })).toThrow('管理地址角色')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', deviceId: '17', addressId: '13', role: 'PRIMARY', collectionId: '8' })).toThrow('运行或会话')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'FIT_AP_OPTICAL', targets: [{ deviceId: '17', addressId: '13', role: 'PRIMARY' }] })).toThrow('多地址')
  })
  it('creates a bounded Heartbeat V2 export request with integer target identity', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'HEARTBEAT', deviceId: '17', addressId: '13' })
    expect(request.apiPath).toBe('/api/v2/integer/unattended/history/export')
    expect(request.query).toEqual({site_id:'19',requested_launch_id:base.launchId,operation:'HEARTBEAT',
      from_at:base.from,before_at:base.before,format:'json',device_id:'17',address_id:'13'})
  })

  it('requests the exact selected Quick Ping address, not all addresses', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'QUICK_PING', deviceId: '17', addressId: '14', role: 'BACKUP' })
    expect(request.apiPath).toBe('/api/v2/integer/unattended/history/export')
    expect(request.query).toEqual({site_id:'19',requested_launch_id:base.launchId,operation:'QUICK_PING',
      from_at:base.from,before_at:base.before,format:'json',device_id:'17',address_id:'14',role:'BACKUP'})
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'QUICK_PING', deviceId: '17' })).toThrow('整数设备或地址')
  })

  it('does not carry a device target into site-level Syslog export', () => {
    const request = v2UnattendedHistoryDownloadRequest({ ...base, operation: 'SYSLOG' })
    expect(request.query?.operation).toBe('SYSLOG')
    expect(request.query).not.toHaveProperty('device_id')
    expect(request.query).not.toHaveProperty('address_id')
    expect(request.query).not.toHaveProperty('role')
  })

  it('rejects incomplete export scopes before invoking the platform download', () => {
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'HEARTBEAT', deviceId: '17' })).toThrow('整数设备或地址')
    expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'SYSLOG', deviceId: '17', addressId: '13' })).toThrow('不接受设备或地址')
  })
})

it('encodes only explicit distinct multi-address QP/HB targets and never widens Syslog', () => {
  const targets=[{deviceId:'17',addressId:'13',role:'PRIMARY'},{deviceId:'17',addressId:'14',role:'BACKUP'}] as const
  const request=v2UnattendedHistoryDownloadRequest({...base,operation:'HEARTBEAT',targets})
  expect(JSON.parse(request.query!.targets!)).toEqual([['17','13','PRIMARY'],['17','14','BACKUP']])
  expect(request.query).not.toHaveProperty('device_id')
  expect(request.query).not.toHaveProperty('address_id')
  expect(()=>v2UnattendedHistoryDownloadRequest({...base,operation:'SYSLOG',targets})).toThrow('多地址')
  expect(()=>v2UnattendedHistoryDownloadRequest({...base,operation:'QUICK_PING',targets:[targets[0]!,{...targets[0]!,role:'BACKUP'}]})).toThrow('多地址')
  expect(()=>v2UnattendedHistoryDownloadRequest({...base,operation:'QUICK_PING',targets,deviceId:'17'})).toThrow('多地址')
})

it('requires explicit address roles for combined probe exports',()=>{
  const targets=[{deviceId:'17',addressId:'13',role:'PRIMARY'},{deviceId:'17',addressId:'14',role:'BACKUP'}] as const
  expect(v2UnattendedHistoryDownloadRequest({...base,operation:'PROBE_COMBINED',targets}).query).toEqual({
    site_id:base.siteId,requested_launch_id:base.launchId,operation:'PROBE_COMBINED',format:'json',from_at:base.from,before_at:base.before,
    targets:'[["17","13","PRIMARY"],["17","14","BACKUP"]]'})
  expect(()=>v2UnattendedHistoryDownloadRequest({...base,operation:'PROBE_COMBINED',deviceId:'17',addressId:'13'})).toThrow('明确选择')
})


it('adds collection_id for Heartbeat and Quick Ping exports', () => {
  expect(v2UnattendedHistoryDownloadRequest({ ...base, operation: 'HEARTBEAT', deviceId: '17', addressId: '13', collectionId: '21' }).query).toMatchObject({ collection_id: '21' })
  expect(v2UnattendedHistoryDownloadRequest({ ...base, operation: 'QUICK_PING', deviceId: '17', addressId: '13', role: 'BACKUP', collectionId: '22' }).query).toMatchObject({ collection_id: '22' })
})

it('rejects collection_id for Syslog and invalid values', () => {
  expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'SYSLOG', collectionId: '21' })).toThrow('Syslog')
  expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'HEARTBEAT', deviceId: '17', addressId: '13', collectionId: '0' })).toThrow('筛选无效')
})


it('requires the selected Quick Ping role and keeps it out of site-level Syslog', () => {
  expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'QUICK_PING', deviceId: '17', addressId: '13' })).toThrow('管理地址角色')
  expect(() => v2UnattendedHistoryDownloadRequest({ ...base, operation: 'SYSLOG', role: 'BACKUP' })).toThrow('Syslog')
})
