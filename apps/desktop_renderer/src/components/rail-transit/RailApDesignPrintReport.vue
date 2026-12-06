<script setup lang="ts">
import { computed } from 'vue'
import type { RailDesignData, RailDesignEngineeringPreview } from '../../api/railApDesign'
import { formatRailChainage, formatRailDesignChainage } from '../../utils/railChainage'
import { designLabel as label } from './railApDesignFields'

const props = defineProps<{
  data: RailDesignData
  engineering?: RailDesignEngineeringPreview
  project: string
  version: string
  scope: { kind: string; id?: string }
  intervalLabels?: Record<string, string>
}>()
const stationNames = computed(() => new Map(props.data.stations.map(row => [row.id, row.name])))
const lineNames = computed(() => new Map(props.data.auxiliary.map(row => [row.id, row.name])))
const summary = computed(() => props.engineering?.engineering_summary)
const auxiliary = computed(() => new Map(props.data.auxiliary.map(line => [line.id, line])))
const intervalIds = computed(() => new Set(Object.values(props.engineering?.alignments || {}).flatMap(axis => (
  axis?.points.filter(point => point.interval_id === props.scope.id).map(point => point.id) || []
))))
const points = computed(() => props.data.points.filter(point => point.active !== false && (
  props.scope.kind === 'all'
  || (props.scope.kind === 'station' && (point.owner_station_id === props.scope.id || point.station_id === props.scope.id
    || auxiliary.value.get(point.auxiliary_id || '')?.station_id === props.scope.id))
  || (props.scope.kind === 'interval' && (point.interval_id === props.scope.id || intervalIds.value.has(point.id)))
)))
const scopeName = computed(() => {
  if (props.scope.kind === 'station') return stationNames.value.get(props.scope.id || '') || label('分车站 AP 布点表')
  if (props.scope.kind === 'interval') return Object.values(props.engineering?.alignments || {})
    .flatMap(axis => axis?.intervals || []).find(interval => interval.id === props.scope.id)?.name || label('分区间 AP 布点表')
  return label(({ all: '全线 AP 布点总览', conditions: '工程条件统计表', facilities: '车辆段及停车场 AP 统计表' } as Record<string, string>)[props.scope.kind] || '全线 AP 布点总览')
})
const pointIds = computed(() => new Set(points.value.map(point => point.id)))
const drawings = computed(() => (['left', 'right'] as const).flatMap(side => {
  const axis = props.engineering?.alignments[side]
  if (!axis || axis.length_m <= 0) return []
  const selected = axis.intervals.find(row => props.scope.kind === 'interval' && row.id === props.scope.id)
  if (props.scope.kind === 'interval' && !selected) return []
  const bounds = [selected?.start_m ?? 0, selected?.end_m ?? axis.length_m] as const
  const position = (meters: number) => 38 + (meters - bounds[0]) / (bounds[1] - bounds[0]) * 824
  return [{
    side, direction: axis.direction,
    anchors: axis.anchors.filter(anchor => anchor.position_m >= bounds[0] && anchor.position_m <= bounds[1])
      .map(anchor => ({ ...anchor, x: position(anchor.position_m) })),
    points: axis.points.filter(point => pointIds.value.has(point.id) && point.position_m >= bounds[0] && point.position_m <= bounds[1])
      .map(point => ({ ...point, x: position(point.position_m) })),
  }]
}))
const facilityAccess = computed(() => summary.value?.access.filter(row => (
  props.scope.kind !== 'facilities' || !props.scope.id || auxiliary.value.get(row.id)?.region_id === props.scope.id
)) || [])
</script>

<template>
  <article class="nc-ap-design-print">
    <header>
      <h1>{{ project }} · {{ scopeName }}</h1>
      <p>{{ data.project_engineering?.line_name || data.rules.line_name }} {{ version }}</p>
    </header>
    <section v-if="['all', 'station', 'interval'].includes(scope.kind) && drawings.length" class="nc-ap-design-print-axis">
      <h2>{{ label('工程线路示意') }}</h2>
      <svg v-for="axis in drawings" :key="axis.side" viewBox="0 0 900 105" role="img" :aria-label="label(axis.side === 'left' ? '左线' : '右线')">
        <text x="38" y="16">{{ label(axis.side === 'left' ? '左线' : '右线') }} · {{ axis.direction === 'down' ? '← ' + label('下行') : label('上行') + ' →' }}</text>
        <line x1="38" x2="862" y1="58" y2="58" stroke="#1b4269" stroke-width="2" />
        <g v-for="(anchor, index) in axis.anchors" :key="anchor.id">
          <line :x1="anchor.x" :x2="anchor.x" y1="48" y2="66" stroke="#1b4269" />
          <text :x="anchor.x" :y="index % 2 ? 42 : 30" :text-anchor="anchor.x < 130 ? 'start' : anchor.x > 770 ? 'end' : 'middle'">{{ anchor.name }}</text>
          <text :x="anchor.x" :y="index % 2 ? 98 : 84" :text-anchor="anchor.x < 130 ? 'start' : anchor.x > 770 ? 'end' : 'middle'">{{ formatRailChainage(anchor.mileage_m, { side: axis.side }) }}</text>
        </g>
        <circle v-for="point in axis.points" :key="point.id" :cx="point.x" cy="58" r="2" fill="#14578c" />
      </svg>
    </section>
    <template v-if="scope.kind === 'all' && summary">
      <h2>{{ label('全线 AP 数量汇总') }}</h2>
      <table>
        <thead><tr><th>{{ label('工程区域') }}</th><th>{{ label('数量来源') }}</th><th>{{ label('数量') }}</th></tr></thead>
        <tbody>
          <tr v-for="row in summary.totals" :key="row.id"><td>{{ label(row.name) }}</td><td>{{ label(row.source === 'manual' ? '人工数量' : '设计点位') }}</td><td>{{ row.count }}</td></tr>
          <tr><th colspan="2">{{ label('全线 AP 总数') }}</th><th>{{ summary.total }}</th></tr>
        </tbody>
      </table>
      <h2>{{ label('出入线 AP') }}</h2>
      <table>
        <thead><tr><th>{{ label('出入线名称') }}</th><th>{{ label('设计点位') }}</th></tr></thead>
        <tbody><tr v-for="row in facilityAccess" :key="row.id"><td>{{ row.name }}</td><td>{{ row.count }}</td></tr></tbody>
      </table>
    </template>
    <template v-if="scope.kind === 'all' || scope.kind === 'conditions'">
      <section v-for="side in (['left', 'right'] as const)" :key="side">
        <h2>{{ label(side === 'left' ? '左线工程条件' : '右线工程条件') }}</h2>
        <table>
          <thead><tr><th>{{ label('工程属性') }}</th><th>{{ label('起点') }}</th><th>{{ label('终点') }}</th></tr></thead>
          <tbody>
            <tr v-for="(row, index) in data[side].curves" :key="`curve-${index}`"><td>{{ row.code || label('曲线') }} · R {{ row.radius_m }} m</td><td>{{ row.start_m }}</td><td>{{ row.end_m }}</td></tr>
            <tr v-for="row in data.chainage_segments?.filter(item => item.side === side)" :key="row.id"><td>{{ label('长短链') }} {{ row.number }}</td><td>{{ row.start_m }}</td><td>{{ row.end_m }}</td></tr>
            <tr v-for="(row, index) in data.chainages.filter(item => item.side === side)" :key="`chainage-${index}`"><td>{{ label('里程修正') }}</td><td>{{ row.before_m }}</td><td>{{ row.after_m }}</td></tr>
          </tbody>
        </table>
      </section>
    </template>
    <template v-if="(scope.kind === 'all' || scope.kind === 'facilities') && summary">
      <h2>{{ label('车辆段与停车场') }}</h2>
      <table>
        <thead><tr><th>{{ label('区域名称') }}</th><th>{{ label('库内 AP') }}</th><th>{{ label('场站内 AP') }}</th><th>{{ label('其他区域 AP') }}</th><th>{{ label('人工数量') }}</th></tr></thead>
        <tbody><tr v-for="row in summary.facilities.filter(row => !scope.id || row.id === scope.id)" :key="row.id">
          <td>{{ row.name }}</td><td>{{ row.indoor_count }}</td><td>{{ row.yard_count }}</td><td>{{ row.other_count }}</td><td>{{ row.count }}</td>
        </tr></tbody>
      </table>
    </template>
    <template v-if="points.length">
      <h2>{{ label('AP 点位') }}</h2>
      <table>
        <thead><tr><th>{{ label('设计编号') }}</th><th>{{ label('工程公里标（m）') }}</th><th>{{ label('归属车站') }}</th><th>{{ label('物理区间') }}</th><th>{{ label('辅助线路') }}</th><th>{{ label('备注') }}</th></tr></thead>
        <tbody><tr v-for="point in points" :key="point.id">
          <td>{{ point.code }}</td><td>{{ formatRailDesignChainage(point) || '—' }}</td>
          <td>{{ stationNames.get(point.owner_station_id) || '—' }}</td><td>{{ intervalLabels?.[point.id] || '—' }}</td>
          <td>{{ lineNames.get(point.auxiliary_id || '') || '—' }}</td><td>{{ point.remark }}</td>
        </tr></tbody>
      </table>
    </template>
  </article>
</template>

<style>
@media screen { .nc-ap-design-print { display: none; } }
@media print {
  @page nc-ap-design { size: A4 landscape; margin: 10mm; }
  body:has(> .nc-ap-design-print) > :not(.nc-ap-design-print) { display: none !important; }
  html:has(.nc-ap-design-print), body:has(> .nc-ap-design-print) {
    --ap-print-paper: white;
    --ap-print-ink: #141414;
    --ap-print-rule: #767676;
    overflow: visible !important;
    height: auto !important;
    background: var(--ap-print-paper) !important;
  }
  .nc-ap-design-print { page: nc-ap-design; color: var(--ap-print-ink); background: var(--ap-print-paper); font: 10pt/1.35 sans-serif; }
  .nc-ap-design-print h2 { margin: 12pt 0 4pt; break-after: avoid; }
  .nc-ap-design-print table { width: 100%; border-collapse: collapse; }
  .nc-ap-design-print thead { display: table-header-group; }
  .nc-ap-design-print tr { break-inside: avoid; }
  .nc-ap-design-print td, .nc-ap-design-print th { border: .5pt solid var(--ap-print-rule); padding: 3pt; overflow-wrap: anywhere; }
  .nc-ap-design-print-axis { break-inside: avoid; }
  .nc-ap-design-print-axis svg { width: 100%; font-size: 11px; }
}
</style>
