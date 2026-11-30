// @vitest-environment happy-dom

import { flushPromises, shallowMount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import WirelessDashboardView from './RailTransitWirelessDashboardView.vue'
import source from './RailTransitWirelessDashboardView.vue?raw'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const { getDashboard } = vi.hoisted(() => ({ getDashboard: vi.fn() }))
vi.mock('../../api/wirelessDashboard', () => ({ getWirelessDashboard: getDashboard }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}))

describe('rail transit wireless dashboard', () => {
  it('retries the full read after initial failure, invalidates it on site change and stops requests after unmount', async () => {
    vi.useFakeTimers()
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    let rejectOld!: (reason: Error) => void
    getDashboard
      .mockRejectedValueOnce(new Error('读取失败'))
      .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectOld = reject }))
      .mockImplementation(() => new Promise(() => {}))
    const wrapper = shallowMount(WirelessDashboardView, {
      global: { stubs: { ElAlert: true, ElButton: true, ElSkeleton: true, ElSelect: true, ElOption: true, ElTag: true } },
    })
    try {
      await flushPromises()
      expect(getDashboard).toHaveBeenCalledTimes(1)
      expect(wrapper.get('el-alert-stub').attributes('title')).toBe('读取失败')
      await vi.advanceTimersByTimeAsync(10_000)
      expect(getDashboard).toHaveBeenCalledTimes(2)
      const oldSignal: AbortSignal = getDashboard.mock.calls[1]![0]
      window.dispatchEvent(new Event(SITE_CONTEXT_CHANGED_EVENT))
      await flushPromises()
      expect(oldSignal.aborted).toBe(true)
      expect(getDashboard).toHaveBeenCalledTimes(3)
      rejectOld(new Error('旧局点'))
      await flushPromises()
      expect(wrapper.find('el-alert-stub').exists()).toBe(false)
      const latestSignal: AbortSignal = getDashboard.mock.calls[2]![0]
      wrapper.unmount()
      await vi.advanceTimersByTimeAsync(30_000)
      expect(latestSignal.aborted).toBe(true)
      expect(getDashboard).toHaveBeenCalledTimes(3)
    } finally {
      if (wrapper.exists()) wrapper.unmount()
      vi.restoreAllMocks()
      vi.useRealTimers()
    }
  })

  it('is a read-only aggregation view with domain-specific sections', () => {
    expect(source).toContain('轨道交通无线综合看板')
    expect(source).toContain('基础设施状态')
    expect(source).toContain('在线列车通信')
    expect(source).toContain('CT / TC 独立展示')
    expect(source).toContain('告警与异常')
    expect(source).toContain('数据时效')
    expect(source).toContain('最近任务')
    expect(source).toContain('Mesh 离线分析')
    expect(source).not.toContain('Agent 状态')
    expect(source).not.toContain('客户端数')
    expect(source).not.toMatch(/>\s*(启动采集|停止采集|刷新 AC|删除|导入|生成报告)\s*</)
  })

  it('uses layered timeout polling and keeps previous data after failures', () => {
    expect(source).toContain('active.value ? 2_000 : 10_000')
    expect(source).toContain('failureCount.value >= 3 ? 30_000')
    expect(source).toContain('due.infrastructure = now + 30_000')
    expect(source).toContain('due.mesh = now + 5_000')
    expect(source).toContain('due.alerts = now + 5_000')
    expect(source).toContain('onBeforeUnmount')
    expect(source).toContain("document.visibilityState !== 'visible'")
    expect(source).toContain('已保留最后成功数据')
    expect(source).toContain('Promise.allSettled')
    expect(source).toContain("label: '汇总指标'")
    expect(source).toContain("label: '列车通信'")
    expect(source).toContain("label: '最近任务与会话'")
    expect(source).toContain('部分看板数据刷新失败')
    expect(source).not.toContain('const core = await Promise.all')
    expect(source).not.toContain('setInterval')
  })

  it('does not render unloaded metrics as real zero values', () => {
    expect(source).toContain("return data.value ? (value ?? 0) : '—'")
    expect(source).toContain("s ? `${s.registered_trains} / ${s.registered_mrs}` : '—'")
    expect(source).toContain("data ? `${data.alerts.total} 条` : '—'")
  })

  it('uses typed compact data tables with stable dashboard identities', () => {
    expect(source).toContain("import NcDataTable")
    expect(source).toContain('NcTableColumn<WirelessDashboardAlert>')
    expect(source.match(/<NcDataTable\b/g)).toHaveLength(4)
    expect(source).toContain('table-id="rail-wireless-dashboard-mesh-links"')
    expect(source).toContain('table-id="rail-wireless-dashboard-trains"')
    expect(source).toContain('table-id="rail-wireless-dashboard-alerts"')
    expect(source).toContain('table-id="rail-wireless-dashboard-freshness"')
    expect(source).not.toContain('table-id="rail-wireless-dashboard-agents"')
    expect(source).toContain("alignmentReason: 'long-text'")
    expect(source).not.toContain('<el-table')
  })
})
