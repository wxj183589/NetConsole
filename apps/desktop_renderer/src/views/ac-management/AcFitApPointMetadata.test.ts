// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AcFitApPointMetadata from './AcFitApPointMetadata.vue'
import { getFitApPointMetadata, patchFitApPointMetadata } from '../../api/v2FitApPointMetadata'
import type { FitApPointMetadata } from '../../api/v2FitApPointMetadata'

vi.mock('../../api/v2FitApPointMetadata', () => ({ getFitApPointMetadata: vi.fn(), patchFitApPointMetadata: vi.fn() }))

const target = { siteId: '8', launchId: 'a'.repeat(32), deviceId: '41', acId: '3' }
const stored: FitApPointMetadata = {
  site_id: 8, launch_id: target.launchId, fit_ap_id: 41, ac_id: 3,
  assignment_period: '2', updated_at_ns: '972015221577464211', mileage: 'ZDK1+234.567', location_note: '检修门侧', editable: true,
}

function render() {
  return mount(AcFitApPointMetadata, {
    props: { target },
    global: { stubs: {
      ElButton: { props: ['nativeType', 'loading'], template: '<button :type="nativeType || \'button\'"><slot /></button>' },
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
