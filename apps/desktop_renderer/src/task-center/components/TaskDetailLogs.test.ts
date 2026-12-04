// @vitest-environment happy-dom

import ElementPlus from 'element-plus'
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import type { TaskLogLine } from '../../types/task'
import TaskDetailLogs from './TaskDetailLogs.vue'

const line: TaskLogLine = {
  sequence: 10,
  time: '2026-12-04T06:01:02Z',
  level: 'warning',
  type: 'probe',
  source: 'job',
  message: 'AP01 重试后恢复',
  details: { device_name: 'AP01', reason_code: 'BUSY' },
}

function renderLogs() {
  return mount(TaskDetailLogs, {
    props: {
      lines: [line],
      total: 20,
      expanded: true,
      following: true,
      query: '重试',
      level: '',
      device: '',
      devices: ['AP01', 'AP02'],
      hasOlder: true,
      lineTone: (entry) => entry.level,
      lineLabel: (entry) => entry.type,
      lineDevice: (entry) => String(entry.details?.device_name || ''),
      reasonLabel: () => '设备忙',
    },
    global: { plugins: [ElementPlus] },
  })
}

describe('TaskDetailLogs', () => {
  it('renders formatted logs and emits the selected filters and copy actions', async () => {
    const wrapper = renderLogs()
    expect(wrapper.get('h3').text()).toBe('实时日志')
    expect(wrapper.get('.log-heading p').text()).toMatch(/已加载 20 条.*匹配 1 条/)
    expect(wrapper.get('.log-line.warning').text()).toContain('设备忙')
    expect(wrapper.get('mark').text()).toBe('重试')

    await wrapper.get('input[aria-label="搜索任务日志"]').setValue('恢复')
    await wrapper.get('select[aria-label="日志级别"]').setValue('warning')
    await wrapper.get('select[aria-label="筛选日志设备"]').setValue('AP01')
    await wrapper.findAll('.log-toolbar button')[0].trigger('click')
    await wrapper.findAll('.log-toolbar button')[1].trigger('click')

    expect(wrapper.emitted('update:query')).toEqual([['恢复']])
    expect(wrapper.emitted('update:level')).toEqual([['warning']])
    expect(wrapper.emitted('update:device')).toEqual([['AP01']])
    expect(wrapper.emitted('copy-filtered')).toHaveLength(1)
    expect(wrapper.emitted('copy-all')).toHaveLength(1)
  })

  it('toggles log layout and exposes earlier and latest log navigation', async () => {
    const wrapper = renderLogs()
    const buttons = wrapper.findAll('.log-toolbar button')
    await buttons[2].trigger('click')
    await buttons[3].trigger('click')
    await buttons[4].trigger('click')

    expect(wrapper.get('.task-log').classes()).toEqual(expect.arrayContaining(['task-log--nowrap', 'task-log--taller']))
    expect(wrapper.emitted('load-older')).toHaveLength(1)

    await wrapper.setProps({ lines: [], finishedTime: line.time, hasOlder: false, following: false })
    expect(wrapper.get('h3').text()).toBe('历史日志')
    expect(wrapper.text()).toContain('暂无匹配日志')
    expect(wrapper.text()).not.toContain('加载更早日志')
    await wrapper.findAll('.log-heading button').find((button) => button.text() === '跳到最新')!.trigger('click')
    expect(wrapper.emitted('update:following')).toEqual([[true]])
  })
})
