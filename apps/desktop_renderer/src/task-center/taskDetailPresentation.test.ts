import { describe, expect, it } from 'vitest'
import type { TaskItem } from '../types/task'
import { presentTaskDetail } from './taskDetailPresentation'

function task(overrides: Partial<TaskItem> = {}): TaskItem {
  return {
    id: 'task-one', type: 'device_detail_collect', name: '设备详情采集', status: 'COMPLETED', progress: 100,
    phase: '', stage: '', message: '', site_name: 'site-a', owner: '', executor: '', source: '', device_id: '',
    device_name: '', agent: '', mr_name: '', session_id: '', mapping_state: '', created_time: '',
    started_time: '', finished_time: '', updated_time: '', duration_seconds: 0, error_code: '',
    error_summary: '', has_warning: false, snapshot_id: null, records_count: null, parser_version: '',
    ...overrides,
  }
}

describe('task detail presentation', () => {
  it('shows partial success, real counts and original device identity', () => {
    const detail = presentTaskDetail(task({
      business_status: 'PARTIAL_SUCCESS',
      failed_count: 1,
      details: {
        total: 2, success: 1, failed: 1, warnings: 0,
        results: [{ device_uuid: 'ap-1', device_name: 'AP-01', primary_address: '192.0.2.5', collect_status: 'failed', error_message: '连接超时' }],
      },
    }))
    expect(detail.status).toEqual({ label: '部分成功', tone: 'warning' })
    expect(detail.stats.map(({ key, value }) => [key, value])).toEqual([['total', 2], ['success', 1], ['failed', 1], ['warning', 0]])
    expect(detail.devices).toEqual([{ id: 'ap-1', name: 'AP-01', address: '192.0.2.5', model: '', status: 'failed', reason: '连接超时' }])
    expect(detail.failure).toEqual({ summary: '连接超时', code: '', count: 1, details: [] })
  })

  it('omits unavailable stats when a legacy record only has lifecycle metadata', () => {
    const detail = presentTaskDetail(task({ total: 7, success_count: 0, failed_count: 0, skipped_count: 0, warning_count: 0 }))
    expect(detail.stats).toEqual([])
    expect(detail.devices).toEqual([])
    expect(detail.failure).toBeNull()
    expect(detail.elapsedSeconds).toBeNull()
  })

  it('retains the legacy error and reads a positive running duration from UTC', () => {
    const legacy = presentTaskDetail(task({ status: 'FAILED', error_summary: '历史错误', error_code: 'IO_ERROR' }))
    expect(legacy.failure).toEqual({ summary: '历史错误', code: 'IO_ERROR', count: null, details: [] })
    expect(presentTaskDetail(task({ status: 'RUNNING', started_time: '2026-12-04 00:00:00' }), [], Date.parse('2026-12-04T00:00:58Z')).elapsedSeconds).toBe(58)
  })

  it('retains distinct FIT-AP failure snapshots when the result records the same controller UUID', () => {
    const detail = presentTaskDetail(task({
      details: { failures: [
        { target_type: 'FIT_AP', device_uuid: 'controller', device_name: 'AP-01', message: '第一项失败' },
        { target_type: 'FIT_AP', device_uuid: 'controller', device_name: 'AP-02', message: '第二项失败' },
      ] },
    }))
    expect(detail.devices.map(({ name }) => name)).toEqual(['AP-01', 'AP-02'])
    expect(detail.failure?.details).toEqual(['第二项失败'])
  })

  it('shows skipped targets with stable labels, addresses, and distinct statuses', () => {
    const detail = presentTaskDetail(task({
      details: {
        skipped: [
          { target_type: 'FIT_AP', target_name: 'AP-missing', target_ip: '192.0.2.10', reason: 'connection_incomplete' },
          { target_type: 'AP', name: 'AP-excluded', host: '192.0.2.11', reason: 'excluded_work_scope' },
          { target_type: 'SWITCH', name: 'SW-cancelled', host: '192.0.2.12', reason: 'cancelled' },
        ],
      },
    }))
    expect(detail.devices).toEqual([
      { id: '', name: 'AP-missing', address: '192.0.2.10', model: '', status: 'CONNECTION_INCOMPLETE', reason: 'connection_incomplete' },
      { id: '', name: 'AP-excluded', address: '192.0.2.11', model: '', status: 'EXCLUDED', reason: 'excluded_work_scope' },
      { id: '', name: 'SW-cancelled', address: '192.0.2.12', model: '', status: 'CANCELLED', reason: 'cancelled' },
    ])
  })
})
