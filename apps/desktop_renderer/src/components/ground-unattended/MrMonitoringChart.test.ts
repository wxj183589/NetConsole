// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import type { GroundMrMonitoring } from '../../types/groundUnattended'
import MrMonitoringChart from './MrMonitoringChart.vue'

const mocks = vi.hoisted(() => ({
  init: vi.fn(), on: vi.fn(), dispose: vi.fn(), resize: vi.fn(), setOption: vi.fn(),
}))
vi.mock('echarts/core', () => ({ init: mocks.init, use: vi.fn() }))
vi.mock('echarts/charts', () => ({ LineChart: {}, ScatterChart: {}, CustomChart: {} }))
vi.mock('echarts/components', () => ({
  GridComponent: {}, TooltipComponent: {}, LegendComponent: {}, DataZoomComponent: {},
  MarkLineComponent: {}, TitleComponent: {}, ToolboxComponent: {},
}))
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }))

it('owns one active chart and releases it when a cached tab is hidden', async () => {
  mocks.init.mockReturnValue(mocks)
  const chart = mount(MrMonitoringChart, {
    props: {
      data: { series: { points: [] }, peer_intervals: [], mesh_events: [] } as unknown as GroundMrMonitoring,
      start: '2026-12-01T00:00:00Z', end: '2026-12-01T01:00:00Z',
      active: false, mode: 'heartbeat', selectedTime: '',
    },
  })
  await flushPromises()
  expect(mocks.init).not.toHaveBeenCalled()
  for (let cycle = 0; cycle < 3; cycle++) {
    await chart.setProps({ active: true })
    await flushPromises()
    expect(mocks.init).toHaveBeenCalledTimes(cycle + 1)
    const renders = mocks.setOption.mock.calls.length
    await chart.setProps({ selectedTime: `2026-12-01T00:00:0${cycle}Z` })
    expect(mocks.setOption).toHaveBeenCalledTimes(renders)
    await chart.setProps({ active: false })
    expect(mocks.dispose).toHaveBeenCalledTimes(cycle + 1)
  }
  chart.unmount()
  expect(mocks.dispose).toHaveBeenCalledTimes(3)
})
