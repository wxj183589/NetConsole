import { describe, expect, it } from 'vitest'

import source from './DeviceArchiveMaintenanceDialog.vue?raw'

describe('device archive maintenance dialog', () => {
  it('only submits explicitly enabled batch fields and requires preview confirmation', () => {
    expect(source).toContain("props.basicOnly ? basicFields : batchFields")
    expect(source).toContain("fields.filter(field => enabled[field] && isFieldWritable(field))")
    expect(source).toContain('previewDeviceMaintenance({ device_uuids: props.deviceUuids, fields')
    expect(source).toContain('explicit_confirmation: true')
    expect(source).toContain('未列出的字段保持原值')
  })

  it('uses a revision-bound single-device patch and supports failed-only retry', () => {
    expect(source).toContain('getDeviceEditProfile(props.device.device_uuid)')
    expect(source).toContain('patchDeviceMaintenance(props.device.device_uuid, { base_revision: baseRevision, fields })')
    expect(source).toContain('singleChangedFields.value.map(field => [field, profile.value[field]])')
    expect(source).toContain('retryDeviceMaintenance(result.value.batch_id)')
    expect(source).toContain('仅重试失败设备')
  })

  it('does not allow free-text engineering relationships', () => {
    expect(source).toContain('工程关联选项暂不可用，不允许使用自由文本建立关联')
    expect(source).toContain('getDeviceMaintenanceOptions()')
    expect(source).toContain(':disabled="!isFieldWritable(field)')
    expect(source).toContain("if (field === 'station_uid') profile.value.engineering_node_uid = ''")
    expect(source).toContain('工程服务站点仅支持全部目标均为 AC 的批次')
  })

  it('keeps collected model and serial facts read-only', () => {
    expect(source).toContain('设备型号和序列号来自采集事实')
    expect(source).toContain('采集只读（NOT_SUPPORTED）')
    expect(source).not.toContain("'device_model', 'login_protocol'")
  })

  it('exports persisted batch results through the shared Save As coordinator', () => {
    expect(source).toContain("action: 'devices.maintenance_results'")
    expect(source).toContain('submitExportAfterDestinationSelected')
    expect(source).toContain('startDeviceMaintenanceResultExport(batchId)')
    expect(source).not.toContain('new Blob(')
  })

  it('ignores late profile and options responses after the dialog target changes or closes', () => {
    expect(source).toContain('let initialiseGeneration = 0')
    expect(source).toContain('const generation = ++initialiseGeneration')
    expect(source).toContain('const isCurrent = (): boolean => generation === initialiseGeneration')
    expect(source).toContain('&& props.modelValue')
    expect(source).toContain('if (!isCurrent()) return')
    expect(source).toContain('initialiseGeneration += 1')
  })
})
