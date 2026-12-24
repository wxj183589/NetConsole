// @vitest-environment happy-dom
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import GroundCopyUnassociatedSyslog from './GroundCopyUnassociatedSyslog.vue'

const mocks = vi.hoisted(() => ({ read: vi.fn() }))
vi.mock('../../api/v2CopySyslogHistory', () => ({
  getEnrolledUnassociatedSyslogHistory: mocks.read,
  getCopyUnassociatedSyslogHistory: vi.fn(),
}))

const scope = { siteId: '19', launchId: 'a'.repeat(32) }
const range = [new Date('2026-12-21T00:00:00Z'), new Date('2026-12-22T00:00:00Z')]
const selection = { ...scope, sourceIp: '192.0.2.5', mappingState: 'UNMAPPED',
  from: '2026-12-21T00:00:00.000Z', before: '2026-12-22T00:00:00.000Z' }
const cursor = { received_ns: '1797811200000000001', session_id: 1, raw_stream_id: 2, sequence: 3 }
const first = { items: [{ ...cursor, message: '已核验原记录' }], has_more: true, next_cursor: cursor }
const second = { items: [{ ...cursor, sequence: 4, message: '第二页记录' }], has_more: false, next_cursor: null }

const input = defineComponent({ emits: ['update:modelValue'], setup(_, { emit }) {
  return () => h('input', { onInput: (event: Event) => emit('update:modelValue', (event.target as HTMLInputElement).value) })
} })
const button = defineComponent({ props: { disabled: Boolean }, emits: ['click'], setup(props, { emit, slots }) {
  return () => h('button', { disabled: props.disabled, onClick: () => emit('click') }, slots.default?.())
} })
const alert = defineComponent({ props: { title: String }, setup(props) {
  return () => h('div', { role: 'alert' }, props.title)
} })
const table = defineComponent({ props: { data: Array<{ message: string }> }, setup(props) {
  return () => h('div', props.data?.map(row => h('p', row.message)))
} })

async function open() {
  mocks.read.mockResolvedValueOnce(first)
  const wrapper = mount(GroundCopyUnassociatedSyslog, { props: { scope, range, enrolled: true }, global: { stubs: {
    ElInput: input, ElButton: button, ElAlert: alert, ElSelect: true, ElOption: true, NcDataTable: table,
  } } })
  const findButton = (name: string) => wrapper.findAll('button').find(el => el.text() === name)!
  const click = async (name: string) => { await findButton(name).trigger('click'); await flushPromises() }
  await wrapper.get('input').setValue(selection.sourceIp)
  await click('查询未关联日志')
  expect(wrapper.text()).toContain('已核验原记录')
  return { wrapper, click, findButton }
}

afterEach(() => vi.resetAllMocks())

it('retains the verified source page and retries the same cursor after the next page fails', async () => {
  const { wrapper, click } = await open()
  try {
    mocks.read.mockRejectedValueOnce(new Error('selected history temporarily unavailable'))
    await click('未关联下一页')
    expect(wrapper.text()).toContain('已核验原记录')
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.text()).toContain('已保留当前页')
    mocks.read.mockResolvedValueOnce(second)
    await click('未关联下一页')
    expect(mocks.read).toHaveBeenNthCalledWith(2, selection, expect.objectContaining({ after: cursor }))
    expect(mocks.read).toHaveBeenNthCalledWith(3, selection, expect.objectContaining({ after: cursor }))
    expect(wrapper.text()).toContain('第二页记录')
    expect(wrapper.text()).toContain('第 2 页')
  } finally { wrapper.unmount() }
})

it('retains the verified page on stop and ignores the cancelled response', async () => {
  const { wrapper, click, findButton } = await open()
  try {
    let late!: (value: typeof second) => void
    mocks.read.mockReturnValueOnce(new Promise(resolve => { late = resolve }))
    await click('未关联下一页')
    expect(wrapper.text()).toContain('已核验原记录')
    expect(findButton('未关联下一页').attributes('disabled')).toBeDefined()
    await click('停止查询')
    expect(mocks.read.mock.calls[1]?.[1].signal.aborted).toBe(true)
    late(second)
    await flushPromises()
    expect(wrapper.text()).toContain('已核验原记录')
    expect(wrapper.text()).not.toContain('第二页记录')
    expect(findButton('未关联下一页').attributes('disabled')).toBeUndefined()
  } finally { wrapper.unmount() }
})

it('clears retained evidence when the exact selected time range changes', async () => {
  const { wrapper, click } = await open()
  try {
    let late!: (value: typeof second) => void
    mocks.read.mockReturnValueOnce(new Promise(resolve => { late = resolve }))
    await click('未关联下一页')
    await wrapper.setProps({ range: [range[0]!, new Date('2026-12-21T00:30:00Z')] })
    expect(mocks.read.mock.calls[1]?.[1].signal.aborted).toBe(true)
    late(second)
    await flushPromises()
    expect(wrapper.text()).not.toContain('已核验原记录')
    expect(wrapper.text()).not.toContain('第二页记录')
    expect(wrapper.text()).not.toContain('未关联下一页')
  } finally { wrapper.unmount() }
})

it('drops the verified page and cancels its continuation when the date picker is cleared', async () => {
  const { wrapper, click, findButton } = await open()
  try {
    let late!: (value: typeof second) => void
    mocks.read.mockReturnValueOnce(new Promise(resolve => { late = resolve }))
    await click('未关联下一页')
    await wrapper.setProps({ range: null })
    expect(mocks.read.mock.calls[1]?.[1].signal.aborted).toBe(true)
    late(second)
    await flushPromises()
    expect(findButton('查询未关联日志').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).not.toContain('已核验原记录')
    expect(wrapper.text()).not.toContain('第二页记录')
    expect(wrapper.text()).not.toContain('复制当前页')
    expect(mocks.read).toHaveBeenCalledTimes(2)
  } finally { wrapper.unmount() }
})
