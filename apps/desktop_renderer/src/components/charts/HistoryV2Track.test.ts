// @vitest-environment happy-dom
import { defineComponent } from 'vue'
import { shallowMount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import HistoryV2Track from './HistoryV2Track.vue'
import { createHistoryV2Track } from './historyV2Chart'
import type { HistoryV2Result } from '../../types/historyV2'

const ElButtonStub = defineComponent({
  inheritAttrs: true,
  emits: ['click'],
  template: '<button v-bind="$attrs" @click="$emit(\'click\')"><slot /></button>',
})

const ElTagStub = defineComponent({ template: '<span><slot /></span>' })

const result: HistoryV2Result = {
  domain: 'ground',
  query: { start_time: '2026-12-10T00:00:00.000Z', end_time: '2026-12-10T01:00:00.000Z', resolution: '1m', limit: 100 },
  points: [{ timestamp: '2026-12-10T00:00:00.000Z', metric: 'ping_rtt', value: 12, unit: 'ms', source_id: 'ground.fleet_ping', data_quality: 'raw', aggregation_type: 'raw' }],
  events: [],
  full_start_time: '2026-12-10T00:00:00.000Z',
  full_end_time: '2026-12-10T01:00:00.000Z',
  next_cursor: null,
  truncated: false,
  cache: 'miss',
  source_mode: 'synthetic-isolated',
}

describe('HistoryV2Track layout interactions', () => {
  it('emits collapse, expand and bounded height changes without querying', async () => {
    const track = createHistoryV2Track({ key: 'ping_rtt', label: 'Ping RTT', unit: 'ms', category: 'Ping / Heartbeat', kind: 'continuous' })
    const wrapper = shallowMount(HistoryV2Track, {
      props: { result, track, selectedTime: null, viewport: null },
      global: { stubs: { 'el-button': ElButtonStub, 'el-tag': ElTagStub, HistoryV2Chart: true } },
    })

    await wrapper.find('button[aria-label="折叠轨道"]').trigger('click')
    await wrapper.find('button[aria-label="放大轨道"]').trigger('click')
    expect(wrapper.emitted('toggle-collapse')?.[0]?.[0]).toMatchObject({ id: track.id })
    expect(wrapper.emitted('toggle-expand')?.[0]?.[0]).toMatchObject({ id: track.id })

    await wrapper.find('.track-resize-handle').trigger('pointerdown', { clientY: 100 })
    const move = new Event('pointermove')
    Object.defineProperty(move, 'clientY', { value: 180 })
    window.dispatchEvent(move)
    const resize = wrapper.emitted('resize') || []
    expect(resize.at(-1)?.[0]).toMatchObject({ id: track.id })
    expect(resize.at(-1)?.[1]).toBe(290)
    window.dispatchEvent(new Event('pointerup'))
    wrapper.unmount()
  })
})
