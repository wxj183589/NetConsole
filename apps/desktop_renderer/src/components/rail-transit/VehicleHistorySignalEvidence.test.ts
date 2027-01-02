// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import VehicleHistorySignalEvidence from './VehicleHistorySignalEvidence.vue'

describe('经过历史 RSSI 记录分母', () => {
  it('uses only the displayed records and explicit recorded ends, without turning absence into zero signal', async () => {
    const w = mount(VehicleHistorySignalEvidence, { props: { rows: [
      { car_end_label: 'TC1', rssi: 0 }, { car_end: 'CT', rssi: null },
      { car_end: 'CW', rssi: -51 }, { car_end: 'CW', car_end_label: 'TC1', rssi: -24 },
      { ap_name: 'TC1', rssi: 'unknown' }, { car_end_label: 'NEW', rssi: null },
    ] } })
    expect(w.text()).toContain('本次返回 6 条')
    expect(w.findAll('li').map(x => x.text())).toEqual(['TC1：1 / 2', 'TC2：1 / 1', '未明确端：1 / 3'])
    await w.setProps({ rows: [{ car_end_label: 'TC1', rssi: null }] })
    expect(w.findAll('li').map(x => x.text())).toEqual(['TC1：0 / 1', 'TC2：无记录', '未明确端：无记录'])
    await w.setProps({ rows: [] })
    expect(w.text()).toContain('本次返回 0 条')
    expect(w.text()).not.toContain('0 / 0')
  })
})
