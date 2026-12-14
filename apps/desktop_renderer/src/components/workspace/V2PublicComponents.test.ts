// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import V2QueryToolbar from './V2QueryToolbar.vue'
import V2StatusStrip from './V2StatusStrip.vue'
import V2VirtualDataList from './V2VirtualDataList.vue'

describe('V2 public UI contracts', () => {
  it('keeps query fields and actions in one typed submit surface', async () => {
    const wrapper = mount(V2QueryToolbar, {
      slots: { default: '<input aria-label="device" />', actions: '<button type="submit">查询</button>' },
    })
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toHaveLength(1)
    expect(wrapper.get('[aria-label="device"]').element).toBeTruthy()
  })

  it('renders status items without requiring business-specific cards', () => {
    const wrapper = mount(V2StatusStrip, { props: { items: [{ label: '记录', value: 12 }, { label: '缺口', value: 1, tone: 'warning' }] } })
    expect(wrapper.text()).toContain('记录12')
    expect(wrapper.find('.is-warning').text()).toContain('缺口1')
  })

  it('windows large row collections and emits the original row', async () => {
    const items = Array.from({ length: 100 }, (_, index) => ({ id: `row-${index}`, label: `Row ${index}` }))
    const wrapper = mount(V2VirtualDataList, {
      props: { items, rowKey: 'id', rowHeight: 40, height: 120, overscan: 1 },
      slots: { default: '<span class="row-label">row</span>' },
    })
    expect(wrapper.findAll('.v2-virtual-list__row').length).toBeLessThan(items.length)
    await wrapper.find('.v2-virtual-list__row').trigger('click')
    expect(wrapper.emitted('row-click')?.[0]?.[0]).toEqual(items[0])
  })
})
