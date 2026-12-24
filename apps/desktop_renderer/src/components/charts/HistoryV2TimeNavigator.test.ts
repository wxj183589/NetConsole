// @vitest-environment happy-dom

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import HistoryV2TimeNavigator from './HistoryV2TimeNavigator.vue'

describe('HistoryV2TimeNavigator live lifecycle controls', () => {
  it('shows pause and resume for an archive-backed live session', () => {
    const wrapper = mount(HistoryV2TimeNavigator, {
      props: {
        fullStart: '2026-12-13T00:00:00.000Z',
        fullEnd: '2026-12-13T00:01:00.000Z',
        viewport: null,
        sourceMode: 'archive-read-only',
        mode: 'live',
      },
    })

    expect(wrapper.text()).toContain('暂停')
    expect(wrapper.text()).not.toContain('播放回放')
    wrapper.unmount()
  })

  it('keeps historical replay controls for an archive session', () => {
    const wrapper = mount(HistoryV2TimeNavigator, {
      props: {
        fullStart: '2026-12-13T00:00:00.000Z',
        fullEnd: '2026-12-13T00:01:00.000Z',
        viewport: null,
        sourceMode: 'archive-read-only',
        mode: 'history',
      },
    })

    expect(wrapper.text()).toContain('播放回放')
    expect(wrapper.text()).not.toContain('继续')
    wrapper.unmount()
  })
})

it('marker-only mode emits the exact selected observation identity, never live/zoom/replay actions', async () => {
  const common = {timestamp:'2026-12-13T00:00:01.123Z',event_type:'COMMITTED_OBSERVATION_INDEX',label:'已提交事实索引',severity:'info' as const,source_id:'4',time_semantic:'receive_time' as const}
  const wrapper = mount(HistoryV2TimeNavigator,{props:{
    fullStart:'2026-12-13T00:00:00.000Z',fullEnd:'2026-12-13T00:00:02.000Z',viewport:null,
    events:[{...common,event_id:'exact-1'},{...common,event_id:'exact-2'}],markersOnly:true,
  }})
  expect(wrapper.text()).toContain('本页接收时间导航')
  expect(wrapper.text()).not.toContain('Live')
  expect(wrapper.text()).not.toContain('播放回放')
  expect(wrapper.findAll('button.navigator-event')).toHaveLength(2)
  await wrapper.get('[aria-label="定位第 2 条已提交记录"]').trigger('click')
  expect(wrapper.emitted('select-event')).toEqual([['exact-2']])
  expect(wrapper.emitted('select-time')).toBeUndefined()
  await wrapper.get('.navigator-overview').trigger('dblclick')
  expect(wrapper.emitted('update:viewport')).toBeUndefined()
  wrapper.unmount()
})

it('keeps timestamp selection by default and supports marker identity with replay and zoom controls', async () => {
  const timestamp = '2026-12-13T00:00:01.123Z'
  const event = {timestamp,event_type:'COMMITTED_OBSERVATION_INDEX',label:'已提交事实索引',severity:'info' as const,source_id:'4',time_semantic:'receive_time' as const}
  const fullStart = '2026-12-13T00:00:00.000Z'
  const fullEnd = '2026-12-13T00:00:02.000Z'
  const wrapper = mount(HistoryV2TimeNavigator,{props:{
    fullStart,fullEnd,viewport:null,sourceMode:'archive-read-only',
    events:[{...event,event_id:'first'},{...event,event_id:'second'}],
  }})
  const clickMarker = (index: number) => wrapper.findAll('button.navigator-event')[index]!.trigger('click')
  await clickMarker(1)
  expect(wrapper.emitted('select-time')).toEqual([[timestamp]])
  expect(wrapper.emitted('select-event')).toBeUndefined()
  await wrapper.setProps({selectMarkerById:true})
  await clickMarker(1)
  await clickMarker(0)
  expect(wrapper.emitted('select-event')).toEqual([['second'],['first']])
  expect(wrapper.emitted('select-time')).toEqual([[timestamp]])
  await wrapper.get('.navigator-overview').trigger('dblclick')
  expect(wrapper.emitted('update:viewport')).toEqual([[{start_time:fullStart,end_time:fullEnd}]])
  expect(wrapper.text()).toContain('播放回放')
  wrapper.unmount()
})
