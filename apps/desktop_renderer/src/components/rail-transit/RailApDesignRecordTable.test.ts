// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { defineComponent, reactive } from 'vue'
import { expect, it } from 'vitest'
import RailApDesignRecordTable from './RailApDesignRecordTable.vue'
import { curveFields } from './railApDesignFields'

it('keeps curve records compatible while hiding an unused curve number', () => {
  expect(curveFields('left', 'ZDK').map(field => field.key)).not.toContain('code')
  expect(curveFields('left', 'ZDK').map(field => field.key)).toEqual(expect.arrayContaining([
    'start_m', 'end_m', 'radius_m', 'curve_direction', 'length_m', 'transition_length_m',
  ]))
})

it('uses a responsive wide editor for AP point rows', async () => {
  const wrapper = mount(RailApDesignRecordTable<{ id: string }>, {
    props: { tableId: 'ap-design-left-points', title: 'AP 点位', rows: [], fields: [], editable: true,
      newRow: () => ({ id: 'new' }) },
    global: { stubs: { NcDataTable: true, ElInput: true,
      ElButton: { template: '<button><slot /></button>' },
      ElDialog: { props: ['modelValue', 'width', 'top'], template: '<div v-if="modelValue" :data-width="width" :data-top="top"><slot /></div>' },
    } },
  })
  await wrapper.find('button').trigger('click')
  expect(wrapper.get('[data-width]').attributes('data-width')).toBe('min(88vw, 1800px)')
  expect(wrapper.get('[data-width]').attributes('data-top')).toBe('min(9vh, 60px)')
  wrapper.unmount()
})

it('updates the existing raw record when the table supplies a reactive row', async () => {
  const first = { id: 'existing', remark: 'before' }
  const second = { id: 'other', remark: '' }
  const Table = defineComponent({
    props: { data: { type: Array, required: true } },
    setup(props) {
      return { row: reactive(props.data[0] as object) }
    },
    template: '<div><slot name="cell-actions" :row="row" /></div>',
  })
  const wrapper = mount(RailApDesignRecordTable<typeof first>, {
    props: {
      tableId: 'regression', title: 'AP 点位', rows: [first, second],
      fields: [{ key: 'remark', label: '备注' }], editable: true,
    },
    global: {
      stubs: {
        NcDataTable: Table, ElInput: true,
        ElButton: { template: '<button><slot /></button>' },
        ElDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
      },
    },
  })
  await wrapper.findAll('button').find(button => button.text() === '修改')!.trigger('click')
  await wrapper.setProps({ rows: [second, first] })
  await wrapper.get('form input').setValue('after')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.emitted('change')).toEqual([[[second, { id: 'existing', remark: 'after' }]]])
  expect(first.remark).toBe('before')
  wrapper.unmount()
})

it('retains the selected stable point through new source objects and clears only the chosen field', async () => {
  const first = { id: 'existing', owner: 'station-a', remark: 'before' }
  const second = { id: 'other', owner: 'station-b', remark: 'keep' }
  const Table = defineComponent({
    props: { data: { type: Array, required: true } },
    emits: ['selection-change'],
    template: '<button @click="$emit(\'selection-change\', [data[0]])">Select row</button>',
  })
  const wrapper = mount(RailApDesignRecordTable<typeof first>, {
    props: {
      tableId: 'regression-batch', title: 'AP 点位', rows: [first, second],
      fields: [{ key: 'remark', label: '备注' }], editable: true, rowKey: row => row.id,
      batchFields: [{ key: 'owner', label: '归属车站', type: 'select', options: [{ value: 'station-b', label: '车站乙' }] }],
    },
    global: {
      stubs: {
        NcDataTable: Table, ElInput: true,
        ElButton: { template: '<button><slot /></button>' },
        ElDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
      },
    },
  })
  await wrapper.findAll('button').find(button => button.text() === 'Select row')!.trigger('click')
  await wrapper.setProps({ rows: [second, { ...first, remark: 'updated' }] })
  await wrapper.findAll('button').find(button => button.text().includes('批量修改'))!.trigger('click')
  await wrapper.get('form select').setValue('')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.emitted('change')).toEqual([[[second, { ...first, owner: '', remark: 'updated' }]]])
  wrapper.unmount()
})
