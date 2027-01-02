// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AcFitApPointMetadata from './AcFitApPointMetadata.vue'
import { getFitApPointMetadata, patchFitApPointMetadata } from '../../api/v2FitApPointMetadata'
import type { FitApPointMetadata } from '../../api/v2FitApPointMetadata'
import { readHistoryLocations } from '../../api/v2HistoryLocationScope'

vi.mock('../../api/v2FitApPointMetadata', () => ({ getFitApPointMetadata: vi.fn(), patchFitApPointMetadata: vi.fn() }))
vi.mock('../../api/v2HistoryLocationScope', () => ({ readHistoryLocations: vi.fn() }))

const target = { siteId: '8', launchId: 'a'.repeat(32), deviceId: '41', acId: '3' }
const stored: FitApPointMetadata = {
  site_id: 8, launch_id: target.launchId, fit_ap_id: 41, ac_id: 3,
  assignment_period: '2', updated_at_ns: '972015221577464211', mileage: 'ZDK1+234.567', location_note: '检修门侧', editable: true,
  direction: null, station_override: null, effective_station: { org_id: 6, name: '登记车站' },
}

function render() {
  return mount(AcFitApPointMetadata, {
    props: { target },
    global: { stubs: {
      ElButton: { props: ['nativeType', 'loading'], template: '<button :type="nativeType || \'button\'"><slot /></button>' },
      ElSelect: {
        props: ['modelValue'], emits: ['update:modelValue', 'visible-change'],
        template: `<select :value="modelValue" @focus="$emit('visible-change', true)" @change="$emit('update:modelValue', $event.target.value)"><slot /></select>`,
      },
      ElOption: { props: ['value', 'label'], template: '<option :value="value">{{ label }}</option>' },
      ElInput: {
        props: ['modelValue', 'type'], emits: ['update:modelValue'],
        template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
      },
    } },
  })
}

describe('AcFitApPointMetadata', () => {
  beforeEach(() => vi.resetAllMocks())

  it('clears only the edited field and shows the confirmed readback', async () => {
    vi.mocked(getFitApPointMetadata).mockResolvedValue(stored)
    vi.mocked(patchFitApPointMetadata).mockResolvedValue({ ...stored, location_note: null, updated_at_ns: '972015221577464212' })
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(getFitApPointMetadata).toHaveBeenCalledWith(target, expect.any(AbortSignal))
    const [mileage, note] = wrapper.findAll('input')
    expect(mileage!.element.value).toBe('ZDK1+234.567')
    await note!.setValue('')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchFitApPointMetadata).toHaveBeenCalledWith(target, stored, { location_note: null }, expect.any(AbortSignal))
    expect(wrapper.get('[role=status]').text()).toBe('点位资料已保存')
    expect(mileage!.element.value).toBe('ZDK1+234.567')
    expect(note!.element.value).toBe('')
    wrapper.unmount()
  })

  it('changes only the selected registered station, then clears to the confirmed fallback', async () => {
    vi.mocked(getFitApPointMetadata).mockResolvedValue(stored)
    vi.mocked(readHistoryLocations).mockResolvedValue([
      { kind: 'STATION', id: '97', label: '车站 · 同名车站' },
      { kind: 'STATION', id: '98', label: '车站 · 同名车站' },
      { kind: 'SEGMENT', id: '99', label: '区间' },
    ])
    const override = { org_id: 98, name: '同名车站' }
    const selected = { ...stored, station_override: override, effective_station: override, updated_at_ns: '972015221577464212' }
    vi.mocked(patchFitApPointMetadata).mockResolvedValueOnce(selected).mockResolvedValueOnce({ ...stored, updated_at_ns: '972015221577464213' })
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const select = wrapper.get('select[id$="-station"]')
    await select.trigger('focus')
    await flushPromises()
    expect(select.findAll('option').map(option => option.text())).toEqual(['车站 · 同名车站（97）', '车站 · 同名车站（98）'])
    await select.setValue('98')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchFitApPointMetadata).toHaveBeenLastCalledWith(target, stored, { station_org_id: '98' }, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('有效车站同名车站')
    await wrapper.findAll('button').find(button => button.text() === '清除覆盖')!.trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchFitApPointMetadata).toHaveBeenLastCalledWith(target, selected, { station_org_id: null }, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('有效车站登记车站')
    wrapper.unmount()
  })

  it('writes the selected direction and clears only that field', async () => {
    vi.mocked(getFitApPointMetadata).mockResolvedValue(stored)
    const down: FitApPointMetadata = { ...stored, direction: 'DOWN', updated_at_ns: '972015221577464212' }
    vi.mocked(patchFitApPointMetadata).mockResolvedValueOnce(down)
      .mockResolvedValueOnce({ ...stored, updated_at_ns: '972015221577464213' })
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const select = wrapper.get<HTMLSelectElement>('select[id$="-direction"]')
    expect(select.findAll('option').map(option => option.text())).toEqual(['未设置', '上行', '下行'])
    await select.setValue('DOWN')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchFitApPointMetadata).toHaveBeenLastCalledWith(target, stored, { direction: 'DOWN' }, expect.any(AbortSignal))
    expect(select.element.value).toBe('DOWN')
    await select.setValue('')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchFitApPointMetadata).toHaveBeenLastCalledWith(target, down, { direction: null }, expect.any(AbortSignal))
    expect(select.element.value).toBe('')
    expect(wrapper.findAll('input')[0]!.element.value).toBe('ZDK1+234.567')
    wrapper.unmount()
  })

  it('retains the unsaved draft when a write cannot be confirmed', async () => {
    vi.mocked(getFitApPointMetadata).mockResolvedValue(stored)
    vi.mocked(patchFitApPointMetadata).mockRejectedValue(new Error('stale'))
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const note = wrapper.findAll('input')[1]!
    await note.setValue('区间中部')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(note.element.value).toBe('区间中部')
    expect(wrapper.get('[role=alert]').text()).toContain('保存未确认')
    expect(wrapper.find('[role=status]').exists()).toBe(false)
    wrapper.unmount()
  })
})
