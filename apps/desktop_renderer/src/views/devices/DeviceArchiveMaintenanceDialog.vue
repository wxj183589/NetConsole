<script setup lang="ts">
import { engineeringProjectName } from '../../components/rail-transit/base-data/infrastructurePresentation'
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  executeDeviceMaintenance,
  getDeviceEditProfile,
  getDeviceMaintenanceOptions,
  patchDeviceMaintenance,
  previewDeviceMaintenance,
  retryDeviceMaintenance,
  startDeviceMaintenanceResultExport,
} from '../../api/deviceManagement'
import { useUserSelectedExport } from '../../composables/useUserSelectedExport'
import type {
  DeviceListItem,
  DeviceMaintenanceBatchResult,
  DeviceMaintenanceField,
  DeviceMaintenanceOptions,
  DeviceMaintenancePreview,
  ProjectPhase,
  WorkScopeStatus,
  DebuggingStatus,
} from '../../types/deviceManagement'

type EditGroup = 'basic' | 'engineering' | 'relationships'

const props = defineProps<{
  modelValue: boolean
  mode: 'single' | 'batch'
  group: EditGroup
  device?: DeviceListItem | null
  deviceUuids: string[]
  selectedDevices: Array<{ device_uuid: string; name: string; primary_address?: string; project_phase?: ProjectPhase | null; work_scope_status?: WorkScopeStatus | null; debugging_status?: DebuggingStatus | null; device_role?: string; device_type?: string | null }>
  basicOnly?: boolean
  engineeringOnly?: boolean
  categories: Array<{ code: string; label: string; subcategories: Array<{ code: string; label: string }> }>
  vendors: Array<{ value: string; label: string }>
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  saved: [deviceUuids: string[]]
}>()

const loading = ref(false)
const exporting = ref(false)
const userSelectedExport = useUserSelectedExport()
const step = ref<'form' | 'preview' | 'result'>('form')
const preview = ref<DeviceMaintenancePreview | null>(null)
const result = ref<DeviceMaintenanceBatchResult | null>(null)
const options = ref<DeviceMaintenanceOptions | null>(null)
const profile = ref<Record<string, unknown>>({})
const original = ref<Record<string, unknown>>({})
const enabled = reactive<Partial<Record<DeviceMaintenanceField, boolean>>>({})
let initialiseGeneration = 0

const phaseOptions: Array<{ value: ProjectPhase; label: string }> = [
  { value: 'phase_1', label: '一期' }, { value: 'phase_2', label: '二期' },
  { value: 'phase_3', label: '三期' }, { value: 'other', label: '其他' },
  { value: 'unspecified', label: '未指定' },
]
const participationOptions: Array<{ value: WorkScopeStatus; label: string }> = [
  { value: 'included', label: '参与收集' }, { value: 'excluded', label: '不参与收集' },
]
const protocolOptions = ['SSH', 'TELNET', 'SNMP']

const title = computed(() => props.mode === 'batch' ? `批量设置 · ${props.deviceUuids.length} 台设备` : ({
  basic: '编辑基本资料', engineering: '编辑工程属性', relationships: '编辑关联关系',
}[props.group]))
const categoryOptions = computed(() => props.categories)
const subcategoryOptions = computed(() => {
  const category = String(profile.value.device_category || '')
  return categoryOptions.value.find(item => item.code === category)?.subcategories ?? []
})
const selectedSummary = computed(() => props.selectedDevices.slice(0, 20))
const failedCount = computed(() => result.value?.items.filter(item => item.status === 'failed').length ?? 0)

const basicFields: DeviceMaintenanceField[] = ['device_vendor', 'device_category', 'device_subcategory', 'login_protocol', 'remark']
const engineeringFields: DeviceMaintenanceField[] = ['project_phase', 'debugging_status', 'work_scope_status', 'work_scope_reason', 'location']
const relationshipFields: DeviceMaintenanceField[] = ['line_uid', 'station_uid', 'section_uid', 'engineering_node_uid', 'construction_project_uid', 'service_station_uids']
const batchFields = [...engineeringFields, ...relationshipFields, ...basicFields]

function reset(): void {
  step.value = 'form'
  preview.value = null
  result.value = null
  profile.value = {}
  original.value = {}
  for (const key of batchFields) enabled[key] = false
}

async function initialise(): Promise<void> {
  const generation = ++initialiseGeneration
  const targetKey = `${props.mode}:${props.group}:${props.device?.device_uuid || ''}:${props.deviceUuids.join(',')}`
  const isCurrent = (): boolean => generation === initialiseGeneration
    && props.modelValue
    && targetKey === `${props.mode}:${props.group}:${props.device?.device_uuid || ''}:${props.deviceUuids.join(',')}`
  reset()
  loading.value = true
  try {
    const optionRequest = getDeviceMaintenanceOptions()
    if (props.mode === 'single' && props.device) {
      const [editProfile, maintenanceOptions] = await Promise.all([
        getDeviceEditProfile(props.device.device_uuid), optionRequest,
      ])
      if (!isCurrent()) return
      const values = {
        ...editProfile,
        base_revision: editProfile.base_revision || maintenanceOptions?.revision || '',
        station_uid: editProfile.station_uid || '',
        engineering_node_uid: editProfile.engineering_node_uid || '',
        section_uid: editProfile.section_uid || '',
        service_station_uids: editProfile.service_station_uids || [],
      }
      profile.value = values
      original.value = structuredClone(values)
      options.value = maintenanceOptions
    } else {
      const maintenanceOptions = await optionRequest
      if (!isCurrent()) return
      options.value = maintenanceOptions
      profile.value = {
        project_phase: 'unspecified', work_scope_status: 'included', debugging_status: 'included', work_scope_reason: '', location: '',
        device_vendor: '', device_category: '', device_subcategory: '', login_protocol: 'SSH', remark: '',
        line_uid: '', station_uid: '', section_uid: '', engineering_node_uid: '', construction_project_uid: '', service_station_uids: [],
      }
    }
    if (!isCurrent()) return
  } catch (cause) {
    if (!isCurrent()) return
    ElMessage.error(cause instanceof Error ? cause.message : '设备维护资料加载失败')
    emit('update:modelValue', false)
  } finally {
    if (isCurrent()) loading.value = false
  }
}

watch(() => [props.modelValue, props.mode, props.group, props.device?.device_uuid, props.deviceUuids.join(',')], values => {
  if (values[0]) void initialise()
  else {
    initialiseGeneration += 1
    loading.value = false
  }
})

function valuesEqual(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

const singleChangedFields = computed(() => {
  const fields = props.group === 'basic'
    ? ['name', 'system_name', 'primary_address', 'backup_address', 'mac_address', ...basicFields] as DeviceMaintenanceField[]
    : props.group === 'engineering' ? engineeringFields : relationshipFields
  return fields.filter(field => isFieldWritable(field) && !valuesEqual(profile.value[field], original.value[field]))
})

function enabledPayload(): Partial<Record<DeviceMaintenanceField, unknown>> {
  const fields = props.basicOnly ? basicFields : batchFields
  return Object.fromEntries(fields.filter(field => enabled[field] && isFieldWritable(field)).map(field => [field, profile.value[field]]))
}

function allTargetsAreAc(): boolean {
  const targets = props.mode === 'single' && props.device ? [props.device] : props.selectedDevices
  return targets.length === props.deviceUuids.length && targets.every(device => ['AC', 'WIRELESS_CONTROLLER'].includes(String(device.device_role || device.device_type).toUpperCase()))
}

function isFieldWritable(field: DeviceMaintenanceField): boolean {
  if (!options.value?.writable_fields.includes(field)) return false
  if (field === 'service_station_uids' && !allTargetsAreAc()) return false
  return true
}

function fieldRestriction(field: DeviceMaintenanceField): string {
  if (field === 'service_station_uids' && !allTargetsAreAc()) return '工程服务站点仅支持全部目标均为 AC 的批次'
  return options.value?.unsupported_fields.find(item => item.field === field)?.message || '当前数据 Authority 不支持维护此关联'
}

function selectRelationship(field: DeviceMaintenanceField, value: unknown): void {
  if (!value) return
  if (field === 'station_uid') profile.value.engineering_node_uid = ''
  if (field === 'engineering_node_uid') profile.value.station_uid = ''
}

async function previewChanges(): Promise<void> {
  if (props.mode === 'single') {
    if (!singleChangedFields.value.length) {
      ElMessage.info('没有需要保存的变更')
      return
    }
    step.value = 'preview'
    return
  }
  const fields = enabledPayload()
  if (!Object.keys(fields).length) {
    ElMessage.warning('请先启用至少一个需要修改的字段')
    return
  }
  loading.value = true
  try {
    preview.value = await previewDeviceMaintenance({ device_uuids: props.deviceUuids, fields, base_revision: options.value?.revision })
    step.value = 'preview'
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '批量变更预览失败')
  } finally {
    loading.value = false
  }
}

async function execute(): Promise<void> {
  loading.value = true
  try {
    if (props.mode === 'single' && props.device) {
      const baseRevision = String(profile.value.base_revision || options.value?.revision || '')
      if (!baseRevision) throw new Error('缺少设备维护 revision，请刷新后重试')
      const fields = Object.fromEntries(singleChangedFields.value.map(field => [field, profile.value[field]]))
      await patchDeviceMaintenance(props.device.device_uuid, { base_revision: baseRevision, fields })
      ElMessage.success('设备档案已更新')
      emit('saved', [props.device.device_uuid])
      emit('update:modelValue', false)
      return
    }
    if (!preview.value) return
    result.value = await executeDeviceMaintenance({
      preview_id: preview.value.preview_id,
      base_revision: preview.value.base_revision,
      explicit_confirmation: true,
    })
    step.value = 'result'
    emit('saved', result.value.items.filter(item => item.status === 'success').map(item => item.device_uuid))
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '设备档案保存失败')
  } finally {
    loading.value = false
  }
}

async function retryFailed(): Promise<void> {
  if (!result.value || !failedCount.value) return
  loading.value = true
  try {
    result.value = await retryDeviceMaintenance(result.value.batch_id)
    emit('saved', result.value.items.filter(item => item.status === 'success').map(item => item.device_uuid))
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '失败设备重试失败')
  } finally {
    loading.value = false
  }
}

async function exportResult(): Promise<void> {
  if (!result.value || exporting.value) return
  const batchId = result.value.batch_id
  exporting.value = true
  try {
    await userSelectedExport.submitExportAfterDestinationSelected({
      action: 'devices.maintenance_results',
      suggestedName: `设备档案维护结果-${batchId}.csv`,
      context: { batchId },
      submit: () => startDeviceMaintenanceResultExport(batchId),
      taskId: task => task.task_id,
    })
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '设备档案维护结果导出失败')
  } finally {
    exporting.value = false
  }
}

function fieldLabel(field: string): string {
  return ({
    name: '设备名称', system_name: '系统名称', primary_address: '管理 IP', backup_address: '备用地址',
    mac_address: 'MAC 地址', serial_number: '序列号', device_vendor: '厂商', device_category: '设备大类',
    device_subcategory: '设备子类', device_model: '设备型号', login_protocol: '登录协议', remark: '备注',
    project_phase: '建设阶段', work_scope_status: '参与收集', debugging_status: '参与调试', work_scope_reason: '不参与原因', location: '安装位置',
    line_uid: '所属线路', station_uid: '所属站点', section_uid: '所属区间', engineering_node_uid: '工程节点',
    construction_project_uid: '建设项目', service_station_uids: '工程服务站点',
  } as Record<string, string>)[field] || field
}

function displayValue(value: unknown): string {
  if (Array.isArray(value)) return value.join('、') || '—'
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}
</script>

<template>
  <el-dialog :model-value="modelValue" :title="title" width="min(980px, 94vw)" destroy-on-close :close-on-click-modal="!loading" @update:model-value="emit('update:modelValue', $event)">
    <div v-loading="loading" class="maintenance-dialog">
      <template v-if="step === 'form'">
        <div v-if="mode === 'batch'" class="selection-summary">
          <strong>已选择 {{ deviceUuids.length }} 台设备</strong>
          <span v-for="device in selectedSummary" :key="device.device_uuid">
            {{ device.name }} · {{ device.primary_address || '—' }} <template v-if="!basicOnly">· {{ phaseOptions.find(item => item.value === device.project_phase)?.label || '未指定' }} · {{ device.debugging_status === 'excluded' ? '不参与调试' : device.debugging_status === 'included' ? '参与调试' : '未指定' }} · {{ device.work_scope_status === 'excluded' ? '不参与收集' : device.work_scope_status === 'included' ? '参与收集' : '—' }}</template>
          </span>
          <small v-if="deviceUuids.length > selectedSummary.length">另有 {{ deviceUuids.length - selectedSummary.length }} 台跨页选择设备</small>
        </div>

        <section v-if="mode === 'single' && group === 'basic'" class="field-section">
          <h3>基础资料</h3>
          <div class="field-grid">
            <el-form-item label="设备名称"><el-input v-model="profile.name" :disabled="!isFieldWritable('name')" /></el-form-item>
            <el-form-item label="系统名称"><el-input v-model="profile.system_name" :disabled="!isFieldWritable('system_name')" /></el-form-item>
            <el-form-item label="管理 IP"><el-input v-model="profile.primary_address" :disabled="!isFieldWritable('primary_address')" /></el-form-item>
            <el-form-item label="备用地址"><el-input v-model="profile.backup_address" :disabled="!isFieldWritable('backup_address')" /></el-form-item>
            <el-form-item label="MAC 地址"><el-input v-model="profile.mac_address" :disabled="!isFieldWritable('mac_address')" /></el-form-item>
            <el-form-item label="设备型号"><el-input :model-value="displayValue(profile.device_model)" disabled /></el-form-item>
            <el-form-item label="序列号"><el-input :model-value="displayValue(profile.serial_number)" disabled /></el-form-item>
          </div>
          <small class="readonly-note">设备型号和序列号来自采集事实，当前为采集只读（NOT_SUPPORTED），不会写入设备基础资料。</small>
        </section>

        <section v-if="!engineeringOnly && (group === 'basic' || mode === 'batch')" class="field-section">
          <h3>基础资料</h3>
          <div class="field-grid">
            <el-form-item v-for="field in basicFields" :key="field" :label="fieldLabel(field)" class="switch-field">
              <el-switch v-if="mode === 'batch'" v-model="enabled[field]" :disabled="!isFieldWritable(field)" :aria-label="`启用${fieldLabel(field)}`" />
              <el-select v-if="field === 'device_vendor'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])" filterable>
                <el-option v-for="item in vendors" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
              <el-select v-else-if="field === 'device_category'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])">
                <el-option v-for="item in categoryOptions" :key="item.code" :label="item.label" :value="item.code" />
              </el-select>
              <el-select v-else-if="field === 'device_subcategory'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])">
                <el-option v-for="item in subcategoryOptions" :key="item.code" :label="item.label" :value="item.code" />
              </el-select>
              <el-select v-else-if="field === 'login_protocol'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])">
                <el-option v-for="item in protocolOptions" :key="item" :label="item" :value="item" />
              </el-select>
              <el-input v-else v-model="profile[field]" :type="field === 'remark' ? 'textarea' : 'text'" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])" />
            </el-form-item>
          </div>
        </section>

        <section v-if="!basicOnly && (group === 'engineering' || mode === 'batch')" class="field-section">
          <h3>工程属性</h3>
          <div class="field-grid">
            <el-form-item v-for="field in engineeringFields" :key="field" :label="fieldLabel(field)" class="switch-field">
              <el-switch v-if="mode === 'batch'" v-model="enabled[field]" :disabled="!isFieldWritable(field)" :aria-label="`启用${fieldLabel(field)}`" />
              <el-select v-if="field === 'project_phase'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])">
                <el-option v-for="item in phaseOptions" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
              <el-select v-else-if="field === 'work_scope_status'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])">
                <el-option v-for="item in participationOptions" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
              <el-select v-else-if="field === 'debugging_status'" v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])">
                <el-option label="参与调试" value="included" /><el-option label="不参与调试" value="excluded" /><el-option label="未指定" value="unspecified" />
              </el-select>
              <el-input v-else v-model="profile[field]" :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])" />
            </el-form-item>
          </div>
        </section>

        <section v-if="!basicOnly && !engineeringOnly && (group === 'relationships' || mode === 'batch')" class="field-section">
          <h3>工程关联</h3>
          <el-alert v-if="!options" title="工程关联选项暂不可用，不允许使用自由文本建立关联" type="warning" :closable="false" />
          <div class="field-grid">
            <el-form-item v-for="field in relationshipFields" :key="field" :label="fieldLabel(field)" class="switch-field">
              <el-switch v-if="mode === 'batch'" v-model="enabled[field]" :disabled="!isFieldWritable(field)" :aria-label="`启用${fieldLabel(field)}`" />
              <el-select v-model="profile[field]" :multiple="field === 'service_station_uids'" filterable clearable :disabled="!isFieldWritable(field) || (mode === 'batch' && !enabled[field])" @change="selectRelationship(field, $event)">
                <el-option v-for="item in options?.[field === 'line_uid' ? 'lines' : field === 'station_uid' ? 'stations' : field === 'section_uid' ? 'sections' : field === 'engineering_node_uid' ? 'engineering_nodes' : field === 'construction_project_uid' ? 'construction_projects' : 'service_stations'] ?? []" :key="item.value" :label="field === 'construction_project_uid' ? engineeringProjectName(item.value, item.label) : item.label" :value="item.value" />
              </el-select>
              <small v-if="!isFieldWritable(field)" class="field-restriction">{{ fieldRestriction(field) }}</small>
            </el-form-item>
          </div>
        </section>
      </template>

      <template v-else-if="step === 'preview'">
        <el-alert title="确认后才会写入；未列出的字段保持原值" type="warning" :closable="false" />
        <div v-if="mode === 'single'" class="change-list">
          <div v-for="field in singleChangedFields" :key="field" class="change-row">
            <strong>{{ fieldLabel(field) }}</strong><span>{{ displayValue(original[field]) }}</span><span>{{ displayValue(profile[field]) }}</span>
          </div>
        </div>
        <el-table v-else :data="preview?.items ?? []" max-height="480" row-key="device_uuid">
          <el-table-column prop="device_name" label="设备" min-width="150" show-overflow-tooltip />
          <el-table-column prop="primary_address" label="管理 IP" width="150" />
          <el-table-column label="变更" min-width="300">
            <template #default="{ row }"><span>{{ row.changes.filter((item: { changed: boolean }) => item.changed).map((item: { label: string; before: unknown; after: unknown }) => `${item.label}: ${displayValue(item.before)} → ${displayValue(item.after)}`).join('；') || '无变化' }}</span></template>
          </el-table-column>
          <el-table-column prop="message" label="状态" min-width="130" />
        </el-table>
      </template>

      <template v-else>
        <div class="result-summary"><strong>成功 {{ result?.success ?? 0 }}</strong><strong>失败 {{ result?.failed ?? 0 }}</strong><strong>跳过 {{ result?.skipped ?? 0 }}</strong><span>审计批次 {{ result?.audit_batch_id }}</span></div>
        <el-table :data="result?.items ?? []" max-height="480" row-key="device_uuid">
          <el-table-column prop="device_name" label="设备" min-width="150" /><el-table-column prop="primary_address" label="管理 IP" width="150" />
          <el-table-column prop="status" label="结果" width="100" /><el-table-column prop="message" label="说明" min-width="220" show-overflow-tooltip />
        </el-table>
      </template>
    </div>
    <template #footer>
      <el-button v-if="step === 'form'" :disabled="loading" @click="emit('update:modelValue', false)">取消</el-button>
      <el-button v-if="step === 'form'" type="primary" :loading="loading" @click="previewChanges">预览变更</el-button>
      <el-button v-if="step === 'preview'" :disabled="loading" @click="step = 'form'">返回修改</el-button>
      <el-button v-if="step === 'preview'" type="primary" :loading="loading" @click="execute">确认执行</el-button>
      <el-button v-if="step === 'result' && failedCount" :loading="loading" @click="retryFailed">仅重试失败设备</el-button>
      <el-button v-if="step === 'result'" :loading="exporting" :disabled="loading" @click="exportResult">导出结果</el-button>
      <el-button v-if="step === 'result'" type="primary" @click="emit('update:modelValue', false)">完成</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.maintenance-dialog { display: grid; gap: 12px; min-height: 180px; max-height: min(72vh, 760px); overflow: auto; }
.selection-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; padding: 10px 12px; background: var(--nc-bg-muted); }
.selection-summary strong { flex-basis: 100%; }.selection-summary span,.selection-summary small { color: var(--nc-text-secondary); font-size: 12px; }
.field-section { padding: 12px; border: 1px solid var(--nc-border); border-radius: 6px; }.field-section h3 { margin: 0 0 12px; font-size: 15px; }
.readonly-note,.field-restriction { color: var(--nc-text-secondary); font-size: 12px; }.readonly-note { display: block; margin-top: 2px; }.field-restriction { flex-basis: 100%; }
.field-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }.field-grid :deep(.el-select),.field-grid :deep(.el-input) { flex: 1; min-width: 0; }
.switch-field :deep(.el-form-item__content) { display: flex; flex-wrap: nowrap; gap: 8px; }.switch-field :deep(.el-switch) { flex: none; }
.change-list { display: grid; border: 1px solid var(--nc-border); }.change-row { display: grid; grid-template-columns: 140px minmax(0,1fr) minmax(0,1fr); gap: 12px; padding: 9px 12px; border-bottom: 1px solid var(--nc-divider); }.change-row:last-child { border-bottom: 0; }.change-row span { overflow-wrap: anywhere; }
.result-summary { display: flex; flex-wrap: wrap; gap: 12px 20px; align-items: center; }.result-summary span { color: var(--nc-text-secondary); }
@media (max-width: 760px) { .field-grid { grid-template-columns: 1fr; }.change-row { grid-template-columns: 1fr; gap: 4px; } }
</style>
