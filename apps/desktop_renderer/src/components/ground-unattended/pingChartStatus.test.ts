// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import type { GroundPingSample } from '../../types/groundUnattended'
import { heartbeatPointValues, heartbeatStatusStatistics, heartbeatWindowStatistics, pingPointValues, pingStatusColor, pingStatusLabel, pingTooltipFormatter } from './pingChartStatus'

function heartbeatSample(overrides: Partial<GroundPingSample>): GroundPingSample {
  return {
    sample_id: '', ts: '', target_ip: '', train_id: '', train_no: '', mr_id: '', mr_name: '', mr_position_code: '', seq: null, ok: false,
    status: 'UNKNOWN', heartbeat_status: 'UNKNOWN', loss_percent: null, rtt_display_ms: null, rtt_ms: null, timeout_ms: null, packet_size: null,
    current_ap_identity: '', current_ap_name: '', current_ap_mac: '', station: '', section: '', mileage: '', rssi: null, ac_snapshot_id: null, ac_received_at: '', position_quality: '',
    ap_transition_context: '', warmup_ignored: false, target_activation_started_at: '', archive_entry: '', data_source: 'ACTIVE',
    ...overrides,
  }
}

describe('Ping chart state mapping', () => {
  it.each([
    ['SUCCESS', { status: 'SUCCESS', rtt_display_ms: 2, loss_percent: 0 }, '#22C55E'],
    ['TIMEOUT', { status: 'TIMEOUT', rtt_display_ms: null, loss_percent: 100 }, '#EF4444'],
    ['PACKET_LOSS', { status: 'PACKET_LOSS', rtt_display_ms: 2, loss_percent: 25 }, '#EF4444'],
    ['UNKNOWN', { status: 'UNKNOWN', rtt_display_ms: null, loss_percent: null }, '#909399'],
  ] as const)('%s keeps its semantic color', (status, sample, color) => {
    expect(pingPointValues(sample)).toMatchObject({ status })
    expect(pingStatusColor(status)).toBe(color)
  })

  it('does not turn successful zero loss into 100 percent or invent RTT for timeout', () => {
    expect(pingPointValues({ status: 'SUCCESS', rtt_display_ms: 2, loss_percent: 0 })).toMatchObject({ status: 'SUCCESS', rtt: 2, loss: 0 })
    expect(pingPointValues({ status: 'TIMEOUT', rtt_display_ms: null, loss_percent: 100 })).toMatchObject({ status: 'TIMEOUT', rtt: null, loss: 100 })
    expect(pingPointValues({ status: 'PACKET_LOSS', rtt_display_ms: 3, loss_percent: 25 })).toMatchObject({ status: 'PACKET_LOSS', rtt: 3, loss: 25 })
    expect(pingPointValues({ status: 'UNKNOWN', rtt_display_ms: null, loss_percent: null })).toMatchObject({ status: 'UNKNOWN', rtt: null, loss: null })
  })

  it('keeps tooltip status, RTT and loss values consistent', () => {
    const points = [
      { target: '10.0.0.1', time: Date.parse('2026-11-07T00:00:00Z'), ...pingPointValues({ status: 'SUCCESS', rtt_display_ms: 2, loss_percent: 0 }) },
      { target: '10.0.0.1', time: Date.parse('2026-11-07T00:00:01Z'), ...pingPointValues({ status: 'TIMEOUT', rtt_display_ms: null, loss_percent: 100 }) },
    ]
    expect(pingTooltipFormatter(points, [{ axisValue: Date.parse('2026-11-07T00:00:00Z'), seriesName: 'RTT（ms）' }])).toContain('状态：正常连通')
    expect(pingTooltipFormatter(points, [{ axisValue: Date.parse('2026-11-07T00:00:01Z'), seriesName: '丢包/超时' }])).toContain('丢包：100%')
  })

  it('uses the persisted Heartbeat result independently of RTT', () => {
    expect(heartbeatPointValues({ heartbeat_status: 'SUCCESS', rtt_ms: null })).toMatchObject({ status: 'SUCCESS', loss: 0 })
    expect(heartbeatPointValues({ heartbeat_status: 'PACKET_LOSS', rtt_ms: 0 })).toMatchObject({ status: 'PACKET_LOSS', loss: 100 })
    expect(heartbeatPointValues({ heartbeat_status: 'TIMEOUT', status: 'SUCCESS', rtt_ms: 3 }).status).toBe('TIMEOUT')
    expect(heartbeatStatusStatistics([
      { heartbeat_status: 'SUCCESS', rtt_ms: null }, { heartbeat_status: 'PACKET_LOSS', rtt_ms: null }, { heartbeat_status: 'UNKNOWN' },
    ])).toEqual({ success: 1, failure: 1, unknown: 1, valid: 2, connectivityRate: 50 })
  })

  it('excludes warmup samples from Heartbeat window counts and state intervals', () => {
    const stats = heartbeatWindowStatistics([
      heartbeatSample({
        ts: '2026-12-25T00:00:00Z', state_effective_at: '2026-12-25T00:00:00Z', heartbeat_status: 'TIMEOUT',
        connection_state: 'OFFLINE', warmup_ignored: true,
      }),
      heartbeatSample({
        ts: '2026-12-25T00:00:01Z', state_effective_at: '2026-12-25T00:00:01Z', heartbeat_status: 'SUCCESS',
        connection_state: 'ONLINE', rtt_ms: 5,
      }),
    ], '2026-12-25T00:00:00Z', '2026-12-25T00:00:02Z')

    expect(stats).toMatchObject({
      success: 1, failure: 0, unknown: 0, offlineIntervals: [], recoveries: 0,
      connectivityRate: 100, averageRtt: 5, maxRtt: 5, state: 'ONLINE',
    })
  })

  it('distinguishes a single packet loss, sustained unreachability, probe error, and unscheduled samples', () => {
    expect(pingStatusLabel('PACKET_LOSS')).toBe('单包丢失')
    expect(pingStatusLabel('UNREACHABLE')).toBe('持续不可达')
    expect(pingStatusLabel('ERROR')).toBe('探测错误')
    expect(pingStatusLabel('NOT_SCHEDULED')).toBe('本周期未调度')
    expect(heartbeatPointValues({ heartbeat_status: 'UNREACHABLE', rtt_ms: null }).loss).toBe(100)
    expect(heartbeatPointValues({ heartbeat_status: 'NOT_SCHEDULED', rtt_ms: null }).loss).toBeNull()
    expect(heartbeatStatusStatistics([
      { heartbeat_status: 'TIMEOUT' }, { heartbeat_status: 'UNREACHABLE' },
      { heartbeat_status: 'ERROR' }, { heartbeat_status: 'NOT_SCHEDULED' },
    ])).toEqual({ success: 0, failure: 2, unknown: 2, valid: 2, connectivityRate: 0 })
  })
})
