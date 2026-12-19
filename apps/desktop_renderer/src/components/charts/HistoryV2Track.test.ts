// @vitest-environment happy-dom
import { defineComponent } from 'vue'
import { shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import HistoryV2Track from './HistoryV2Track.vue'
import { createHistoryV2EventTrack, createHistoryV2Track } from './historyV2Chart'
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
  it('preserves event positions and selection without re-parsing clocks on cursor movement', async () => {
    const start = Date.UTC(2026, 11, 10)
    const stamp = (seconds: number) => new Date(start + seconds * 1000).toISOString()
    const events: HistoryV2Result['events'] = Array.from({ length: 300 }, (_, index) => ({
      event_id: `event-${index}`, timestamp: stamp(index === 0 ? -1 : index === 299 ? 301 : index), event_type: 'observation',
      label: `Observation ${index}`, severity: 'info', source_id: 'synthetic', time_semantic: 'event_time',
    }))
    const initial = { ...result, events, full_start_time: stamp(0), full_end_time: stamp(300) }
    const clocks = new Set([...events.map(event => event.timestamp), initial.full_start_time, initial.full_end_time])
    const track = createHistoryV2EventTrack('ground')
    const wrapper = shallowMount(HistoryV2Track, {
      props: { result: initial, track, selectedTime: null, viewport: null },
      global: { stubs: { 'el-button': ElButtonStub, 'el-tag': ElTagStub, HistoryV2Chart: true } },
    })
    const parse = vi.spyOn(Date, 'parse')
    const dot = (index: number) => wrapper.findAll<HTMLButtonElement>('.event-dot')[index]!
    try {
      expect(dot(150).element.style.left).toBe('50%')
      expect(dot(0).element.style.left).toBe('0%')
      expect(dot(299).element.style.left).toBe('100%')
      for (const index of [100, 150, 200]) {
        await wrapper.setProps({ selectedTime: events[index]!.timestamp })
        expect(dot(index).classes()).toContain('is-selected')
        expect(dot(150).element.style.left).toBe('50%')
      }
      expect(parse.mock.calls.filter(([time]) => clocks.has(time))).toHaveLength(0)

      await wrapper.setProps({ result: { ...initial, full_end_time: stamp(600) } })
      expect(dot(150).element.style.left).toBe('25%')
      const moved = { ...events[150]!, timestamp: stamp(60) }
      await wrapper.setProps({ result: { ...initial, events: events.map((event, index) => index === 150 ? moved : event), full_end_time: stamp(600) } })
      expect(dot(150).element.style.left).toBe('10%')
      await dot(150).trigger('click')
      expect(wrapper.emitted('select-time')).toEqual([[moved.timestamp]])
      await wrapper.setProps({ track: { ...track, visible: false } })
      expect(wrapper.find('.event-dot').exists()).toBe(false)
      await wrapper.setProps({ track })
      expect(dot(150).element.style.left).toBe('10%')
    } finally {
      parse.mockRestore()
      wrapper.unmount()
    }
  })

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
