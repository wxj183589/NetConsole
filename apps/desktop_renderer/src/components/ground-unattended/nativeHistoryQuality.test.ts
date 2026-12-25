// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import GroundHistoryQualitySummary from './GroundHistoryQualitySummary.vue'
import { summarizeHistoryQuality, type QualityTarget } from './nativeHistoryQuality'
import type { VerifiedPageProbe } from './nativeHistoryPageProbeEvidence'

const stamp = '2026-12-21T00:00:00.000Z'
const primary: QualityTarget = { siteId:'19', launchId:'a'.repeat(32), deviceId:'17', name:'列车同名', addressId:'13',
  address:'192.0.2.1', role:'PRIMARY', kind:'HEARTBEAT', from:stamp, before:'2026-12-21T01:00:00.000Z' }
const backup = {...primary, addressId:'14', address:'192.0.2.2', role:'BACKUP' as const }
const quick = {...primary, kind:'QUICK_PING' as const }
const other = {...primary, deviceId:'18'}
function probe(target: QualityTarget, sequence: bigint, rttMs: number | null, extra: Partial<VerifiedPageProbe> = {}): VerifiedPageProbe {
  return { target, sequence, source:'1', generation:'2', collection:'3', observedAddress:target.address, returned:false,
    receivedAt:stamp, outcome:rttMs === null ? 'NO_REPLY' : 'REPLY', rttMs, ...extra }
}

it('uses only proven attempts, preserves true zero RTT, and keeps missing backup, other devices and Quick Ping separate', () => {
  const rows = summarizeHistoryQuality([backup, primary, quick, other], [probe(primary, 1n, 0), probe(primary, 2n, 10),
    probe(primary, 3n, 80), probe(primary, 4n, null), probe(quick, 0n, null), probe(other, 1n, 100)])
  expect(rows.map(row => [row.target.deviceId, row.target.kind, row.target.role, row.total])).toEqual([
    ['17','HEARTBEAT','PRIMARY',4], ['17','HEARTBEAT','BACKUP',0], ['17','QUICK_PING','PRIMARY',1], ['18','HEARTBEAT','PRIMARY',1],
  ])
  expect(rows[0]).toMatchObject({ missingReplies:1, min:0, p50:10, p95:80, max:80, rttCount:3 })
  expect(rows[1]).toMatchObject({ returned:null, min:null, missingSequences:null, runs:[] })
  expect(rows[2]).toMatchObject({ missingReplies:1, min:null, rttCount:0, rttBins:[] })
  expect(rows[0]!.lossEvents.map(event => event.sequence)).toEqual([4n])
  expect(rows[1]!.lossEvents).toEqual([])
  expect(rows[0]!.rttBins.map(bin => bin.count)).toEqual([1,1,1,0,0])
  expect(rows[3]!.rttBins.map(bin => bin.count)).toEqual([0,0,0,1,0])
})

it('does not count missing sequence numbers as loss or join streaks across source, generation, run, address or origin', () => {
  const [row, otherIp, returned] = summarizeHistoryQuality([primary], [probe(primary, 3n, null), probe(primary, 1n, null),
    probe(primary, 2n, null), probe(primary, 6n, null), probe(primary, 7n, null, {returned:true}),
    probe(primary, 7n, null, {source:'2'}), probe(primary, 8n, null, {generation:'3'}),
    probe(primary, 9n, null, {collection:'4'}), probe(primary, 10n, null, {observedAddress:'192.0.2.90'}),
    probe(primary, 7n, 0), probe(primary, 8n, null),
  ])
  expect(row).toMatchObject({ returned:false, total:9, missingReplies:8, missingSequences:2n, runs:[{count:3, first:{sequence:1n}, last:{sequence:3n}}] })
  expect(otherIp).toMatchObject({ observedAddress:'192.0.2.90', total:1, missingReplies:1, missingSequences:null })
  expect(returned).toMatchObject({ returned:true, total:1, missingReplies:1, missingSequences:null, continuityKnown:false, runs:[] })
})

it('keeps RTT and verified counts separate across origins even when probe identities collide', () => {
  const rows = summarizeHistoryQuality([primary, backup], [probe(primary, 1n, 80, {returned:true}),
    probe(primary, 1n, 0), probe(primary, 2n, null, {returned:true}), probe(backup, 1n, null, {returned:true})])
  expect(rows.map(row => [row.target.role, row.returned, row.missingReplies, row.total, row.p95])).toEqual([
    ['PRIMARY',false,0,1,0], ['PRIMARY',true,1,2,80], ['BACKUP',true,1,1,null],
  ])
  expect(new Set(rows.map(row => row.key)).size).toBe(3)
  expect(rows.slice(0, 2).map(row => row.rttBins.map(bin => bin.count))).toEqual([[1,0,0,0,0],[0,0,1,0,0]])
})

it.each<[string, Partial<VerifiedPageProbe>]>([
  ['source',{source:'9'}], ['generation',{generation:'9'}], ['address',{observedAddress:'192.0.2.90'}], ['original run',{originSlot:{run:'9',sequence:5n}}],
])('does not join adjacent original slots across different returned %s', (_name, extra) => {
  const rows = summarizeHistoryQuality([primary], [
    probe(primary,1n,null,{returned:true,originSlot:{run:'8',sequence:4n}}),
    probe(primary,1n,null,{returned:true,collection:'4',originSlot:{run:'8',sequence:5n},...extra}),
  ])
  const counts = extra.observedAddress ? [1, 1] : [2]
  expect(rows).toHaveLength(counts.length)
  rows.forEach((row,index) => expect(row).toMatchObject({total:counts[index],missingReplies:counts[index],continuityKnown:false,missingSequences:null,runs:[]}))
})

it('keeps old and current probed IP denominators separate under the same catalog address ID', () => {
  const oldIp = '192.0.2.90'
  const rows = [
    probe(primary, 1n, null, { observedAddress:oldIp }),
    probe(primary, 2n, 12, { observedAddress:primary.address }),
    probe(primary, 3n, null, { observedAddress:null }),
    probe(primary, 4n, null, { observedAddress:null }),
  ]
  const quality = summarizeHistoryQuality([primary], rows)
  expect(quality.map(row => [row.observedAddress,row.missingReplies,row.total,row.rttCount,row.missingSequences])).toEqual([
    [oldIp,1,1,0,null], [primary.address,0,1,1,null], [null,2,2,0,null],
  ])
  const wrapper = mount(GroundHistoryQualitySummary, { props:{targets:[primary], rows:rows.map(proof=>({proof})), contextDisabled:true} })
  expect(wrapper.findAll('[data-testid="quality-observed-address"]').map(node=>node.text())).toEqual([
    '实际探测 IP '+oldIp, '实际探测 IP '+primary.address, '未记录实际探测地址',
  ])
  expect(wrapper.findAll('[data-testid="quality-loss"]').map(node=>node.text())).toEqual(['1 / 1','0 / 1','2 / 2'])
  wrapper.unmount()
})

it('does not join repeated Quick Ping sequence numbers across tasks in one session', () => {
  const quickTask = { ...primary, kind:'QUICK_PING' as const }
  const rows = summarizeHistoryQuality([quickTask], [
    probe(quickTask, 0n, null, { task:'6' }), probe(quickTask, 2n, null, { task:'6' }),
    probe(quickTask, 1n, null, { task:'7' }), probe(quickTask, 2n, null, { task:'7' }),
  ])
  expect(rows).toHaveLength(1)
  expect(rows[0]).toMatchObject({ missingSequences:1n, runs:[{count:2,first:{task:'7',sequence:1n},last:{task:'7',sequence:2n}}] })
})

it('retains a verified single timeout without claiming measured sequence continuity', () => {
  const [row] = summarizeHistoryQuality([primary], [probe(primary, 9n, null)])
  expect(row).toMatchObject({ total:1, missingReplies:1, continuityKnown:false, missingSequences:null, runs:[] })
  expect(row!.lossEvents.map(event => event.sequence)).toEqual([9n])
})

it('distinguishes zero measured sequence gaps from no comparable slots across local collections or tasks', () => {
  const [heartbeat, quickRow] = summarizeHistoryQuality([primary, quick], [
    probe(primary, 1n, null), probe(primary, 2n, 20, { collection:'5' }),
    probe(quick, 0n, null, { task:'6' }), probe(quick, 1n, null, { task:'7' }),
  ])
  expect(heartbeat).toMatchObject({ total:2, missingReplies:1, rttCount:1, continuityKnown:false, missingSequences:null, runs:[] })
  expect(quickRow).toMatchObject({ total:2, missingReplies:2, continuityKnown:false, missingSequences:null, runs:[] })
  const [measured] = summarizeHistoryQuality([primary], [probe(primary, 1n, null), probe(primary, 2n, 20)])
  expect(measured).toMatchObject({ total:2, missingReplies:1, rttCount:1, continuityKnown:true, missingSequences:0n, runs:[] })
})

it('displays an exact timeout alongside indeterminate continuity until a comparable probe is present', async () => {
  const timeout = { proof:probe(primary, 1n, null) }
  const wrapper = mount(GroundHistoryQualitySummary, { props:{targets:[primary],rows:[timeout],contextDisabled:false} })
  try {
    const cells = () => wrapper.findAll('tbody > tr:first-child td').map(cell => cell.text())
    expect(wrapper.get('[data-testid="quality-loss"]').text()).toBe('1 / 1')
    expect(cells().slice(-2)).toEqual(['不可判定','不可判定'])
    await wrapper.setProps({rows:[timeout,{proof:probe(primary, 2n, 20)}]})
    expect(wrapper.get('[data-testid="quality-loss"]').text()).toBe('1 / 2')
    expect(cells().slice(-2)).toEqual(['0','0'])
    expect(wrapper.find('[data-testid="quality-comparable"]').exists()).toBe(false)
  } finally { wrapper.unmount() }
})


it('qualifies sequence counts when a page also contains an isolated sample from a different run', async () => {
  const rows = [probe(primary, 1n, 12), probe(primary, 2n, 20), probe(primary, 7n, null, { collection:'8' })]
  const [summary] = summarizeHistoryQuality([primary], rows)
  expect(summary).toMatchObject({ total:3, missingReplies:1, comparableProbeCount:2, missingSequences:0n, runs:[] })
  const wrapper = mount(GroundHistoryQualitySummary, { props:{targets:[primary],rows:rows.map(proof=>({proof})),contextDisabled:false} })
  try {
    expect(wrapper.get('[data-testid="quality-loss"]').text()).toBe('1 / 3')
    expect(wrapper.get('[data-testid="quality-comparable"]').text()).toBe('序号可比较样本 2 / 3')
    expect(wrapper.text()).toContain('无法计算在线率、在线/离线时长和计划采样率')
    await wrapper.setProps({ rows:[{proof:rows[2]!}] })
    expect(wrapper.get('[data-testid="quality-loss"]').text()).toBe('1 / 1')
    expect(wrapper.find('[data-testid="quality-comparable"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('不可判定')
  } finally { wrapper.unmount() }
})
