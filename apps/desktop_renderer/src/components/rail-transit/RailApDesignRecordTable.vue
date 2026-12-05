<script setup lang="ts" generic="Row extends object">
import { computed, ref, shallowRef, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import NcDataTable from '../table/NcDataTable.vue'
import type { NcTableColumn } from '../table/NcTableColumn'
import { designLabel, type DesignField } from './railApDesignFields'

const props = defineProps<{
  tableId: string
  title: string
  rows: readonly Row[]
  fields: readonly DesignField<Row>[]
  editable: boolean
  newRow?: () => Row
  prepareRow?: (row: Row, original: Row | undefined) => Row
  ordered?: boolean
}>()
const emit = defineEmits<{ change: [rows: Row[]]; select: [row: Row] }>()

const query = ref('')
const editing = ref(false)
const editIndex = ref(-1)
const record = shallowRef<Row>()
const selected = shallowRef<Row[]>([])
const page = ref(1)
const pageSize = 100

function displayValue(row: Row, field: DesignField<Row>): unknown {
  if (field.display) return field.display(row)
  const value = row[field.key]
  if (Array.isArray(value)) return value.map(item => field.options?.find(option => option.value === item)?.label || item)
  return field.options?.find(option => option.value === value)?.label ?? value
}

const highlightedFields = computed(() => props.fields.filter(field => field.danger))

const filtered = computed(() => {
  const needle = query.value.trim().toLocaleLowerCase()
  if (!needle) return props.rows
  return props.rows.filter(row => props.fields.some(field => String(displayValue(row, field) ?? '').toLocaleLowerCase().includes(needle)))
})
const pageRows = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))

const columns = computed<NcTableColumn<Row>[]>(() => {
  const fields: NcTableColumn<Row>[] = props.fields.filter(field => !field.hiddenColumn).map(field => ({
    key: field.key,
    prop: field.key,
    label: field.label,
    sortable: true,
    valueType: field.type === 'number' ? 'number' : 'text',
    displayValue: row => displayValue(row, field),
  }))
  if (!props.editable) return fields
  return [
    { key: 'selection', label: '', type: 'selection', width: 42, columnAttrs: { reserveSelection: false } },
    ...fields,
    { key: 'actions', label: designLabel('操作'), valueType: 'actions', minWidth: props.ordered ? 159 : 93 },
  ]
})

function edit(row?: Row): void {
  const value = row || props.newRow?.()
  if (!value) return
  editIndex.value = row ? props.rows.indexOf(row) : -1
  record.value = { ...value }
  editing.value = true
}

function input(field: DesignField<Row>, event: Event): void {
  const target = event.target as HTMLInputElement
  if (!record.value) return
  let value: unknown = target.value
  if (field.type === 'number') value = target.value === '' ? undefined : target.valueAsNumber
  if (field.type === 'boolean') value = target.checked
  if (field.type === 'multiple') {
    value = Array.from((event.target as HTMLSelectElement).selectedOptions, option => option.value)
  }
  record.value = { ...record.value, [field.key]: value }
}

function commitRow(): void {
  if (!record.value || !props.editable) return
  const rows = [...props.rows]
  const updated = props.prepareRow ? props.prepareRow(record.value, props.rows[editIndex.value]) : record.value
  if (editIndex.value < 0) rows.push(updated)
  else rows[editIndex.value] = updated
  emit('change', rows)
  editing.value = false
}

async function removeRows(targets: readonly Row[]): Promise<void> {
  if (!targets.length || !props.editable) return
  try {
    await ElMessageBox.confirm(designLabel('确认移除选中的记录？'), designLabel('移除'), { type: 'warning' })
  } catch {
    return
  }
  if (!props.editable) return
  emit('change', props.rows.filter(row => !targets.includes(row)))
  selected.value = []
}

function reorder(row: Row, offset: number): void {
  const index = props.rows.indexOf(row)
  if (!props.editable || index < 0 || !props.rows[index + offset]) return
  const updated = [...props.rows]
  const [moved] = updated.splice(index, 1)
  updated.splice(index + offset, 0, moved!)
  emit('change', updated)
}

watch(() => props.rows, () => { selected.value = [] })
watch(query, () => { page.value = 1 })
watch(() => filtered.value.length, length => {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(length / pageSize)))
})
watch(() => props.editable, editable => { if (!editable) editing.value = false })
</script>

<template>
  <section class="design-record-table" :aria-label="title">
    <header>
      <h3>{{ title }}</h3>
      <el-input v-if="rows.length" v-model="query" type="search" clearable :aria-label="designLabel('筛选记录')" :placeholder="designLabel('筛选记录')" />
      <el-button v-if="editable && newRow" @click="edit()">{{ designLabel('新增') }}</el-button>
      <el-button v-if="editable && selected.length" type="danger" plain @click="removeRows(selected)">{{ designLabel('批量移除') }} ({{ selected.length }})</el-button>
    </header>
    <NcDataTable
      :table-id="tableId"
      route-key="/rail-transit/ap-design"
      :data="pageRows"
      :columns="columns"
      :max-height="380"
      compact
      @selection-change="selected = $event"
      @row-click="emit('select', $event)"
    >
      <template v-for="field in highlightedFields" :key="field.key" #[`cell-${field.key}`]="{ row }">
        <strong v-if="field.danger?.(row)" class="source-review-marker">{{ displayValue(row, field) }}</strong>
        <span v-else>{{ displayValue(row, field) === 0 ? 0 : displayValue(row, field) || '—' }}</span>
      </template>
      <template #cell-actions="{ row }">
        <el-button link type="primary" @click.stop="edit(row)">{{ designLabel('修改') }}</el-button>
        <el-button link type="danger" @click.stop="removeRows([row])">{{ designLabel('移除') }}</el-button>
        <template v-if="ordered && !query">
          <el-button link :disabled="rows.indexOf(row) <= 0" :aria-label="designLabel('上移')" @click.stop="reorder(row, -1)">↑</el-button>
          <el-button link :disabled="rows.indexOf(row) >= rows.length - 1" :aria-label="designLabel('下移')" @click.stop="reorder(row, 1)">↓</el-button>
        </template>
      </template>
    </NcDataTable>
    <el-pagination v-if="filtered.length > pageSize" v-model:current-page="page" :page-size="pageSize"
      :total="filtered.length" layout="total, prev, pager, next" @current-change="selected = []" />
    <el-dialog v-model="editing" :title="title" width="min(720px, 92vw)" destroy-on-close>
      <form v-if="record" class="design-record-form" @submit.prevent="commitRow">
        <label v-for="field in fields" :key="field.key">
          <span>{{ field.label }}</span>
          <select
            v-if="field.type === 'select' || field.type === 'multiple'"
            :multiple="field.type === 'multiple'"
            :disabled="field.readOnly"
            :required="field.required"
            @change="input(field, $event)"
          >
            <option v-if="field.type === 'select' && !field.required" value="" :selected="!record[field.key]">—</option>
            <option
              v-if="field.type === 'select' && record[field.key] && !field.options?.some(option => option.value === record?.[field.key])"
              :value="String(record[field.key])"
              selected
            >{{ displayValue(record, field) }}</option>
            <option
              v-for="option in field.options"
              :key="option.value"
              :value="option.value"
              :selected="field.type === 'multiple' ? (record[field.key] as unknown[] | undefined)?.includes(option.value) : record[field.key] === option.value"
            >{{ option.label }}</option>
          </select>
          <input
            v-else-if="field.type === 'boolean'"
            type="checkbox"
            :checked="Boolean(record[field.key])"
            :disabled="field.readOnly"
            @change="input(field, $event)"
          >
          <input
            v-else
            :type="field.type || 'text'"
            :value="String(record[field.key] ?? '')"
            :readonly="field.readOnly"
            :required="field.required"
            :min="field.min"
            step="any"
            @input="input(field, $event)"
          >
        </label>
        <footer>
          <el-button @click="editing = false">{{ designLabel('取消') }}</el-button>
          <el-button type="primary" native-type="submit">{{ designLabel('应用到草稿') }}</el-button>
        </footer>
      </form>
    </el-dialog>
  </section>
</template>

<style scoped>
.design-record-table { min-width: 0; border: 1px solid var(--nc-border); border-radius: 6px; overflow: hidden; }
.design-record-table > header { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 8px 10px; }
.design-record-table h3 { margin: 0 auto 0 0; font-size: 13px; }
.design-record-table > header :deep(.el-input) { width: min(230px, 100%); }
.source-review-marker { color: var(--el-color-danger); }
.design-record-table :deep(.el-pagination) { justify-content: flex-end; padding: 5px 10px; }
.design-record-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px 16px; }
.design-record-form label { display: grid; gap: 5px; font-size: 12px; }
.design-record-form input:not([type='checkbox']), .design-record-form select {
  box-sizing: border-box;
  width: 100%;
  min-height: 31px;
  padding: 3px 8px;
  border: 1px solid var(--nc-border);
  border-radius: 4px;
  color: var(--nc-text-primary);
  background: var(--nc-bg-panel);
}
.design-record-form input[type='checkbox'] { justify-self: start; }
.design-record-form footer { display: flex; justify-content: flex-end; gap: 7px; grid-column: 1 / -1; }
</style>
