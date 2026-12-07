import { t } from '../../i18n/runtime'
import { formatRailChainage, formatRailDesignChainage } from '../../utils/railChainage'
import { accessLineTypes } from './railApDesignWorkflow'
import type {
  RailDesignAlignment, RailDesignAuxiliaryLine, RailDesignChainage, RailDesignChainageSegment, RailDesignCurve, RailDesignEnvironment, RailDesignSide,
  RailDesignDrawing, RailDesignFacilityCount, RailDesignOwnershipBoundary, RailDesignPoint, RailDesignRegion, RailDesignRuleVariant, RailDesignStation,
} from '../../api/railApDesign'

export function designLabel(label: string): string {
  return t(`rail_ap_design.${label}`, label)
}

export function displayPreviousApDistance(point: RailDesignPoint): string {
  return point.distance_to_prev_display_m || String(point.distance_to_prev_m ?? '')
}

export interface DesignFieldOption {
  value: string
  label: string
}

export interface DesignField<Row extends object> {
  key: keyof Row & string
  label: string
  type?: 'text' | 'number' | 'boolean' | 'select' | 'multiple'
  options?: readonly DesignFieldOption[]
  required?: boolean
  min?: number
  readOnly?: boolean
  hiddenColumn?: boolean
  hiddenEditor?: boolean
  display?: (row: Row) => string
  danger?: (row: Row) => boolean
}

const optionList = (values: Record<string, string>): DesignFieldOption[] => Object.entries(values)
  .map(([value, name]) => ({ value, label: designLabel(name) }))
const numberField = <Key extends string>(key: Key, label: string, required = false, min?: number) => ({
  key, label: designLabel(label), type: 'number' as const, required, min,
})
const textField = <Key extends string>(key: Key, label: string, required = false) => ({
  key, label: designLabel(label), required,
})
const selectField = <Key extends string>(key: Key, label: string, options: DesignFieldOption[], required = false) => ({
  key, label: designLabel(label), type: 'select' as const, options, required,
})

export const directionOptions = () => optionList({ up: '上行', down: '下行' })
const sideOptions = () => optionList({ left: '左线', right: '右线' })
const environmentOptions = () => optionList({ elevated: '高架', underground: '地下', ground: '地面', noise_barrier: '隔音屏' })

export function spacingFields() {
  return [
    numberField('min_spacing_m', '最小间距（m）', true, 1),
    numberField('target_spacing_m', '目标间距（m）', true, 1),
    numberField('max_spacing_m', '最大间距（m）', true, 1),
  ]
}

export function variantFields(): DesignField<RailDesignRuleVariant>[] {
  return [
    selectField('environment', '线路环境', environmentOptions()),
    numberField('radius_max_m', '最大曲线半径（m）', false, 1),
    ...spacingFields(),
  ]
}

export function stationFields(organizationStations: DesignFieldOption[]): DesignField<RailDesignStation>[] {
  const trackOptions = optionList({ single_crossover: '单渡线', double_crossover: '双渡线', single_access: '单出入线', double_access: '双出入线' })
  return [
    textField('code', '车站编号', true),
    { ...textField('official_name', '正式运营站名'), display: row => row.official_name
      || (row.operating_name_status === 'pending' ? `${row.name} · 待核实` : row.name) },
    textField('engineering_name', '工程站名'),
    numberField('sequence', '车站顺序', false, 1),
    textField('station_type', '车站类型'),
    selectField('station_uid', '组织结构车站', organizationStations),
    selectField('environment', '线路环境', environmentOptions()),
    selectField('platform_type', '站台形式', optionList({ side: '侧式', island: '岛式', other: '其他' })),
    { ...numberField('shared_center_m', '共用中心里程（m）'), display: row => formatRailChainage(row.shared_center_m) },
    { ...numberField('left_m', '左线中心里程（m）'), display: row => formatRailChainage(row.left_m, { side: 'left' }) },
    { ...numberField('right_m', '右线中心里程（m）'), display: row => formatRailChainage(row.right_m, { side: 'right' }) },
    numberField('platform_length_m', '站台长度（m）', true, 1),
    { ...numberField('left_segment', '左线长短链分段', false, 0), hiddenColumn: true },
    { ...numberField('right_segment', '右线长短链分段', false, 0), hiddenColumn: true },
    { ...numberField('left_clearance_m', '左线安全距离（m）', false, 0), hiddenColumn: true },
    { ...numberField('right_clearance_m', '右线安全距离（m）', false, 0), hiddenColumn: true },
    { ...numberField('left_low_offset_m', '左线站台小里程端偏移（m）', false, 0), hiddenColumn: true },
    { ...numberField('left_high_offset_m', '左线站台大里程端偏移（m）', false, 0), hiddenColumn: true },
    { ...numberField('right_low_offset_m', '右线站台小里程端偏移（m）', false, 0), hiddenColumn: true },
    { ...numberField('right_high_offset_m', '右线站台大里程端偏移（m）', false, 0), hiddenColumn: true },
    { ...textField('location', '地理位置'), hiddenColumn: true },
    { ...textField('transfer_lines', '换乘线路'), hiddenColumn: true },
    textField('remark', '备注'),
    { key: 'equipment_before', label: designLabel('站前配线'), type: 'multiple', options: trackOptions, hiddenColumn: true },
    { key: 'equipment_after', label: designLabel('站后配线'), type: 'multiple', options: trackOptions, hiddenColumn: true },
    { key: 'equipment_other', label: designLabel('其他配线'), type: 'multiple', options: optionList({
      depot: '接车辆段', parking_yard: '接停车场', stabling: '存车线', turnback: '折返线', transition: '转换轨', throat: '咽喉区', other: '其他',
    }), hiddenColumn: true },
  ]
}

function rangeFields(side?: RailDesignSide, prefix?: RailDesignAlignment['chainage_prefix']) {
  return [
    { ...numberField('start_m', '起点里程（m）', true), display: (row: { start_m: number }) => formatRailChainage(row.start_m, { side, prefix }) },
    { ...numberField('end_m', '终点里程（m）', true), display: (row: { end_m: number }) => formatRailChainage(row.end_m, { side, prefix }) },
    { ...numberField('start_segment', '起点长短链分段', false, 0), hiddenColumn: true },
    { ...numberField('end_segment', '终点长短链分段', false, 0), hiddenColumn: true },
  ]
}

export function curveFields(side?: RailDesignSide, prefix?: string): DesignField<RailDesignCurve>[] {
  return [
    ...rangeFields(side, prefix),
    numberField('radius_m', '曲线半径（m）', true, 1),
    selectField('curve_direction', '曲线方向', optionList({ left: '左偏', right: '右偏' })),
    numberField('length_m', '曲线长度（m）', false, 0),
    numberField('transition_length_m', '缓和曲线长度（m）', false, 0),
    textField('remark', '备注'),
  ]
}

export function environmentFields(side?: RailDesignSide, prefix?: string): DesignField<RailDesignEnvironment>[] {
  return [...rangeFields(side, prefix), selectField('environment', '线路环境', environmentOptions(), true)]
}

export function boundaryFields(stations: DesignFieldOption[], side?: RailDesignSide, prefix?: string): DesignField<RailDesignOwnershipBoundary>[] {
  return [
    selectField('from_station_id', '小里程侧归属车站', stations, true),
    selectField('to_station_id', '大里程侧归属车站', stations, true),
    { ...numberField('mileage_m', '分界里程（m）', true), display: row => formatRailChainage(row.mileage_m, { side, prefix }) },
    numberField('segment', '长短链分段', false, 0),
  ]
}

export function chainageFields(): DesignField<RailDesignChainage>[] {
  return [
    selectField('side', '所属线路', sideOptions(), true),
    { ...numberField('before_m', '修正前里程（m）', true), display: row => formatRailChainage(row.before_m, { side: row.side, prefix: row.before_prefix }) },
    { ...numberField('after_m', '修正后里程（m）', true), display: row => formatRailChainage(row.after_m, { side: row.side, prefix: row.after_prefix }) },
    textField('remark', '备注'),
  ]
}

export function chainageSegmentFields(): DesignField<RailDesignChainageSegment>[] {
  return [
    selectField('side', '所属线路', sideOptions(), true),
    numberField('number', '分段编号', true, 1),
    { ...numberField('start_m', '起点里程（m）', true), display: row => formatRailChainage(row.start_m, { side: row.side }) },
    { ...numberField('end_m', '终点里程（m）', true), display: row => formatRailChainage(row.end_m, { side: row.side }) },
    numberField('start_segment', '起点长短链分段', false, 0),
    numberField('end_segment', '终点长短链分段', false, 0),
    textField('remark', '备注'),
  ]
}

export function regionFields(stations: DesignFieldOption[]): DesignField<RailDesignRegion>[] {
  return [
    textField('name', '区域名称', true),
    selectField('type', '区域类型', optionList({
      station: '车站', station_tracks: '车站配线', stabling: '存车线', depot: '车辆段', parking_yard: '停车场', other: '其他',
    }), true),
    { ...selectField('station_uid', '组织结构车站', stations), display: row => stations.find(item => item.value === row.station_uid)?.label || '' },
    textField('remark', '备注'),
  ]
}

export function auxiliaryFields(
  regions: DesignFieldOption[] = [], stations: DesignFieldOption[] = [], access?: boolean, designStations: DesignFieldOption[] = [],
): DesignField<RailDesignAuxiliaryLine>[] {
  return [
    textField('name', '辅助线路名称', true),
    selectField('type', '辅助线路类型', optionList({
      station_before: '站前配线', station_after: '站后配线', stabling: '存车线', turnback: '折返线',
      single_crossover: '单渡线', double_crossover: '双渡线', front_crossover: '站前渡线', back_crossover: '站后渡线',
      depot_entry: '车辆段入段线', depot_exit: '车辆段出段线', depot_access: '车辆段出入线',
      yard_entry: '停车场入场线', yard_exit: '停车场出场线', yard_access: '停车场出入线', parking_area: '停车区域',
      throat: '咽喉区', operations: '运用库', inspection: '列检库', maintenance: '检修库', scheduled: '定修库',
      wheel_lathe: '镟轮库', test: '试车线', wash: '洗车线', other: '其他',
    }).filter(option => access === undefined || accessLineTypes.has(option.value) === access), true),
    { ...selectField('region_id', '区域', regions), display: row => regions.find(item => item.value === row.region_id)?.label || '' },
    { ...selectField('station_id', '所属设计车站', designStations), display: row => designStations.find(item => item.value === row.station_id)?.label || '' },
    textField('start_name', '起点名称'),
    textField('end_name', '终点名称'),
    { ...selectField('connection_uid', '连接车站或工程对象', stations), hiddenColumn: true,
      display: row => stations.find(item => item.value === row.connection_uid)?.label || '' },
    numberField('length_m', '线路长度（m）', false, 0),
    selectField('positioning', '定位方式', optionList({ local: '局部坐标', chainage: '工程里程' })),
    ...(access ? [selectField('direction', '出入线方向', optionList({ down: '下行', up: '上行' }))] : []),
    { ...textField('chainage_prefix', '公里标前缀'), hiddenColumn: true },
    { ...numberField('start_m', '起点里程（m）'), display: row => formatRailChainage(row.start_m) },
    { ...numberField('end_m', '终点里程（m）'), display: row => formatRailChainage(row.end_m) },
    selectField('connection_mode', '接轨方式', optionList({ single: '单端接轨', double: '双端接轨' })),
    selectField('start_connection_side', '起点接轨正线', sideOptions()),
    numberField('start_connection_m', '起点接轨公里标（m）'),
    selectField('end_connection_side', '终点接轨正线', sideOptions()),
    numberField('end_connection_m', '终点接轨公里标（m）'),
    { key: 'active', label: designLabel('有效状态'), type: 'boolean', hiddenColumn: true },
    textField('remark', '备注'),
  ]
}

export function drawingFields(): DesignField<RailDesignDrawing>[] {
  return [
    textField('name', '图纸名称', true),
    textField('version', '图纸版本'),
    textField('reference', '图纸引用'),
    textField('remark', '备注'),
  ]
}

export function facilityFields(regions: DesignFieldOption[]): DesignField<RailDesignFacilityCount>[] {
  return [
    { ...selectField('region_id', '区域', regions, true), display: row => regions.find(item => item.value === row.region_id)?.label || '' },
    numberField('indoor_count', '库内 AP', true, 0),
    numberField('yard_count', '场站内 AP', true, 0),
    numberField('other_count', '其他区域 AP', true, 0),
    textField('remark', '备注'),
  ]
}

export function pointFields(
  stations: DesignFieldOption[], auxiliary = false, intervals: DesignFieldOption[] = [],
  intervalLabel?: (point: RailDesignPoint) => string,
): DesignField<RailDesignPoint>[] {
  const fields: DesignField<RailDesignPoint>[] = [
    textField('code', '设计编号', true),
    { ...numberField('mileage_m', '工程公里标（m）', !auxiliary), display: formatRailDesignChainage },
    { ...selectField('station_id', '车站', stations), hiddenColumn: true },
    selectField('owner_station_id', '归属车站', stations, !auxiliary),
  ]
  if (auxiliary) fields.push(
    selectField('side', '所属线路', optionList({ left: '左线', right: '右线', shared: '共用' }), true),
    numberField('quantity', '数量', false, 1),
    textField('location', '工程定位'),
  )
  else fields.push(
    { ...numberField('continuous_m', '连续坐标（m）'), readOnly: true },
    {
      ...selectField('interval_id', '物理区间', intervals),
      display: intervalLabel ?? (row => intervals.find(option => option.value === row.interval_id)?.label
        ?? designLabel(row.interval_id ? '待确定' : '未关联')),
    },
    { ...numberField('chainage_segment', '长短链分段', false, 0), hiddenColumn: true },
    { ...numberField('curve_radius_m', '曲线半径（m）'), readOnly: true },
    { ...numberField('curve_start_m', '起点里程（m）'), readOnly: true, hiddenColumn: true,
      display: row => formatRailChainage(row.curve_start_m, { side: row.side, prefix: row.chainage_prefix }) },
    { ...numberField('curve_end_m', '终点里程（m）'), readOnly: true, hiddenColumn: true,
      display: row => formatRailChainage(row.curve_end_m, { side: row.side, prefix: row.chainage_prefix }) },
  )
  return [
    ...fields,
    { ...numberField('distance_to_prev_m', '距上个 AP（m）'), readOnly: true, display: displayPreviousApDistance },
    {
      key: 'uncertain', label: designLabel('来源确认状态'), type: 'boolean', readOnly: true,
      display: row => row.uncertain ? designLabel('待现场确认') : '',
      danger: row => row.uncertain === true,
    },
    { key: 'uncertainty_reasons', label: designLabel('待确认依据'), readOnly: true },
    { ...textField('source_sheet', '来源工作表'), readOnly: true },
    { ...numberField('source_row', '来源行号'), readOnly: true },
    { ...selectField('source', '点位来源', optionList({ generated: '自动生成', manual: '人工编辑', import: '导入' })), readOnly: true },
    { key: 'locked', label: designLabel('锁定点位'), type: 'boolean' },
    { key: 'active', label: designLabel('有效'), type: 'boolean' },
    textField('remark', '备注'),
  ]
}

const pointSourceFields = new Set(['uncertain', 'uncertainty_reasons', 'source_sheet', 'source_row', 'source'])

export function engineeringPointFields(
  stations: DesignFieldOption[], auxiliary = false, intervals: DesignFieldOption[] = [],
  intervalLabel?: (point: RailDesignPoint) => string,
): DesignField<RailDesignPoint>[] {
  return pointFields(stations, auxiliary, intervals, intervalLabel)
    .filter(field => !pointSourceFields.has(field.key))
    .map(field => ['continuous_m', 'chainage_segment', 'curve_start_m', 'curve_end_m'].includes(field.key)
      ? { ...field, hiddenColumn: true, hiddenEditor: field.key !== 'chainage_segment' } : field)
}
