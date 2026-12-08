<script setup lang="ts">
import { computed } from 'vue'
import type { RailDesignEngineeringSummary, RailDesignStatisticRow } from '../../api/railApDesign'
import NcDataTable from '../table/NcDataTable.vue'
import type { NcTableColumn } from '../table/NcTableColumn'
import { designLabel as label } from './railApDesignFields'

const props = defineProps<{ summary: RailDesignEngineeringSummary }>()
const emit = defineEmits<{ drill: [row: RailDesignStatisticRow]; manual: [id: string] }>()
type StationSummary = RailDesignEngineeringSummary['stations'][number]
type FacilitySummary = RailDesignEngineeringSummary['facilities'][number]
type AccessSummary = RailDesignEngineeringSummary['access'][number]

function numberColumn<Row extends object>(key: keyof Row & string, title: string): NcTableColumn<Row> {
  return { key, label: label(title), valueType: 'number', align: 'right', sortable: true }
}

const stations = computed<NcTableColumn<StationSummary>[]>(() => [
  { key: 'name', label: label('车站名称'), valueType: 'name', fixed: 'left', sortable: true },
  numberColumn('count', '归属站 AP'), numberColumn('left', '左线'), numberColumn('left_low', '左线 · 小里程'),
  numberColumn('left_high', '左线 · 大里程'), numberColumn('left_pending', '左线 · 待确定'),
  numberColumn('right', '右线'), numberColumn('right_low', '右线 · 小里程'), numberColumn('right_high', '右线 · 大里程'),
  numberColumn('right_pending', '右线 · 待确定'), numberColumn('stabling', '存车线及折返线'),
  numberColumn('auxiliary', '辅助线路'), numberColumn('access', '出入线 AP'), { key: 'remark', label: label('备注'), valueType: 'description' },
])
const facilities = computed<NcTableColumn<FacilitySummary>[]>(() => [
  { key: 'name', label: label('区域名称'), valueType: 'name', sortable: true },
  { key: 'type', label: label('区域类型'), displayValue: row => label(row.type === 'depot' ? '车辆段' : '停车场') },
  numberColumn('indoor_count', '库内 AP'), numberColumn('yard_count', '场站内 AP'),
  numberColumn('other_count', '其他区域 AP'), numberColumn('count', '合计'),
  { key: 'source', label: label('数量来源'), displayValue: () => label('人工数量') },
  { key: 'remark', label: label('备注'), valueType: 'description' },
])
const access = computed<NcTableColumn<AccessSummary>[]>(() => [
  { key: 'name', label: label('出入线名称'), valueType: 'name', sortable: true },
  { key: 'type', label: label('线路类型'), displayValue: row => label(accessTypes[row.type] || '出入线 AP') },
  numberColumn('count', '设计点位'),
])
const accessTypes: Record<string, string> = {
  depot_entry: '车辆段入段线', depot_exit: '车辆段出段线', depot_access: '车辆段出入线',
  yard_entry: '停车场入场线', yard_exit: '停车场出场线', yard_access: '停车场出入线',
}
const ranked = computed(() => [...props.summary.stations].sort((a, b) => b.count - a.count).slice(0, 7))
</script>

<template>
  <section class="engineering-summary" :aria-label="label('全线 AP 数量汇总')">
    <div class="summary-metrics">
      <template v-if="summary.fiber?.rows.length">
        <article><span>{{ label('ODF 点位（融二备二）') }}</span><strong>{{ summary.fiber.two_spare_odf ?? label('待核验') }}</strong></article>
        <article><span>{{ label('ODF 点位（融二备一）') }}</span><strong>{{ summary.fiber.one_spare_odf ?? label('待核验') }}</strong></article>
      </template>
      <article><span>{{ label('全线 AP 总数') }}</span><strong>{{ summary.total }}</strong></article>
      <article><span>{{ label('设计点位') }}</span><strong>{{ summary.point_total }}</strong></article>
      <article><span>{{ label('人工数量') }}</span><strong>{{ summary.manual_total }}</strong></article>
    </div>
    <div class="summary-main">
      <section>
        <h3>{{ label('工程总量核对') }}</h3>
        <button v-for="row in summary.totals" :key="row.id" type="button" class="engineering-statistic summary-row"
          :disabled="row.source !== 'points' || !row.point_ids.length" @click="emit('drill', row)">
          <span>{{ label(row.name) }}</span>
          <span class="summary-source">{{ label(row.source === 'manual' ? '人工数量' : '设计点位') }}</span>
          <strong>{{ row.count }}</strong>
        </button>
      </section>
      <section>
        <h3>{{ label('车站 AP 数量分布') }}</h3>
        <button v-for="row in ranked" :key="row.id" type="button" class="engineering-statistic chart-row"
          :disabled="!row.point_ids.length" @click="emit('drill', row)">
          <span>{{ row.name }}</span><i :style="{ width: `${100 * row.count / Math.max(ranked[0]?.count || 0, 1)}%` }"></i><strong>{{ row.count }}</strong>
        </button>
      </section>
    </div>
    <section>
      <h3>{{ label('归属站点统计') }}</h3>
      <NcDataTable table-id="ap-engineering-summary-stations" route-key="/rail-transit/ap-design"
        row-key="id" :max-height="420" :data="summary.stations" :columns="stations" compact @row-click="emit('drill', $event)">
        <template #cell-name="{ row }"><button class="summary-link" type="button" @click.stop="emit('drill', row)">{{ row.name }}</button></template>
      </NcDataTable>
    </section>
    <div class="summary-main">
      <section>
        <h3>{{ label('车辆段与停车场') }}</h3>
        <NcDataTable table-id="ap-engineering-summary-facilities" route-key="/rail-transit/ap-design"
          row-key="id" :max-height="360" :data="summary.facilities" :columns="facilities" compact @row-click="emit('manual', $event.id)">
          <template #cell-name="{ row }"><button class="summary-link" type="button" @click.stop="emit('manual', row.id)">{{ row.name }}</button></template>
        </NcDataTable>
      </section>
      <section>
        <h3>{{ label('出入线 AP') }}</h3>
        <NcDataTable table-id="ap-engineering-summary-access" route-key="/rail-transit/ap-design"
          row-key="id" :max-height="360" :data="summary.access" :columns="access" compact @row-click="emit('drill', $event)">
          <template #cell-name="{ row }"><button class="summary-link" type="button" @click.stop="emit('drill', row)">{{ row.name }}</button></template>
        </NcDataTable>
      </section>
    </div>
  </section>
</template>

<style scoped>
.engineering-summary { display: grid; gap: 12px; min-width: 0; }
.summary-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.summary-metrics article, .summary-main > section, .engineering-summary > section { min-width: 0; border: 1px solid var(--nc-border); border-radius: 6px; background: var(--nc-bg-panel); padding: 9px 10px; }
.summary-metrics article { display: grid; gap: 4px; }
.summary-metrics strong { font-size: 19px; font-variant-numeric: tabular-nums; }
.summary-metrics span, .summary-source { font-size: 12px; color: var(--nc-text-secondary); }
.summary-main { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
h3 { margin: 0 0 6px; font-size: 13px; }
button { cursor: pointer; border: 0; color: var(--nc-text-primary); background: transparent; text-align: left; }
button:disabled { cursor: default; }
.summary-row, .chart-row { display: grid; align-items: center; grid-template-columns: minmax(80px, 1fr) auto 34px; gap: 6px; padding: 4px; width: 100%; font-size: 12px; }
.chart-row { grid-template-columns: clamp(70px, 25%, 145px) 1fr 30px; }
.summary-row strong, .chart-row strong { text-align: right; font-variant-numeric: tabular-nums; }
.chart-row i { min-width: 2px; height: 7px; border-radius: 4px; background: var(--el-color-primary); }
.summary-row:not(:disabled):hover, .chart-row:not(:disabled):hover { background: var(--el-color-primary-light-9); }
.summary-link { color: var(--el-color-primary); }
@media (max-width: 1000px) { .summary-main { grid-template-columns: minmax(0, 1fr); } }
</style>
