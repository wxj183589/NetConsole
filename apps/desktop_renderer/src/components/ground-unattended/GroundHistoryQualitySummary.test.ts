// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import GroundHistoryQualitySummary from './GroundHistoryQualitySummary.vue'
import type { QualityTarget } from './nativeHistoryQuality'
import type { VerifiedPageProbe } from './nativeHistoryPageProbeEvidence'

it('shows the Quick Ping task for each no-reply event without changing the verified probe counts', () => {
  const receivedAt = '2026-12-21T00:00:00.000Z'
  const quick: QualityTarget = {
    siteId: '19', launchId: 'a'.repeat(32), deviceId: '17', name: '列车', addressId: '13',
    address: '192.0.2.1', role: 'PRIMARY', kind: 'QUICK_PING', from: receivedAt, before: '2026-12-21T01:00:00.000Z',
  }
  const heartbeat = { ...quick, kind: 'HEARTBEAT' as const }
  const noReply: VerifiedPageProbe = {
    target: quick, source: '1', generation: '2', collection: '3', task: '6', sequence: 1n,
    observedAddress: quick.address, returned: false, receivedAt, outcome: 'NO_REPLY', rttMs: null,
  }
  const proofs: VerifiedPageProbe[] = [
    noReply,
    { ...noReply, task: '7', collection: '4' },
    { ...noReply, sequence: 2n, outcome: 'REPLY', rttMs: 4 },
    { ...noReply, target: heartbeat, task: undefined },
  ]
  const wrapper = mount(GroundHistoryQualitySummary, {
    props: { targets: [quick, heartbeat], rows: proofs.map(proof => ({ proof })), contextDisabled: false },
    global: { stubs: { ElButton: true } },
  })
  try {
    expect(wrapper.findAll('[data-testid="quality-loss"]').map(cell => cell.text())).toEqual(['1 / 1', '2 / 3'])
    const events = wrapper.findAll('[data-testid="quality-loss-events"] li')
    expect(events).toHaveLength(3)
    expect(events[0]!.text()).not.toContain('任务 #')
    expect(events[1]!.text()).toContain('任务 #6')
    expect(events[2]!.text()).toContain('任务 #7')
  } finally {
    wrapper.unmount()
  }
})
