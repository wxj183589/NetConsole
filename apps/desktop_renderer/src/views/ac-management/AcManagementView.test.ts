// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import { getV2CollectionHistory, getV2CollectionHistoryRawEvidence, getV2CollectionTaskStatus } from '../../api/v2CollectionHistory'
import AcResourceBatchEvidence from './AcResourceBatchEvidence.vue'

import source from './AcManagementView.vue?raw'
import omniPeekSource from './AcOmniPeekExportDialog.vue?raw'
import editorSource from '../rail-transit/TracksideApEngineeringEditor.vue?raw'

describe('AC Management resource view', () => {
  it('renders AP groups as navigation while leaving member rows in the resource table', () => {
    expect(source).toContain('全部分组')
    expect(source).toContain('group.models')
    expect(source).toContain('group.description')
    expect(source).toContain('activeGroups.collected_at')
    expect(source).toContain("activeGroups.status === 'PARTIAL'")
    expect(source).toContain('activeGroups.message')
    expect(source).not.toContain('group.members')
    expect(source).toContain('@click="selectApGroup(store.filters.ac_id, group.name)"')
  })
  it('uses the full routed workspace width instead of centering a fixed-width shell', () => {
    expect(source).toContain('.ac-management { width: 100%; max-width: none; margin: 0; }')
    expect(source).not.toContain('max-width: 1780px')
  })

  it('shows real refresh, connection record, radio fields, optical relation and config diff', () => {
    expect(source).toContain('更新 FIT-AP 资源')
    expect(source).toContain('更新 AC 信息')
    expect(source).toContain('打开 AC Web')
    expect(source).toContain('getPlatformAdapter().openExternalUrl')
    expect(source).toContain("getRuntimeConfig().hostType === 'electron'")
    expect(source).toContain('更新当前 AP 详细信息')
    expect(source).not.toContain('store.startOpticalRefresh')
    expect(source).toContain('批量删除')
    expect(source).not.toContain('导入 AP 元数据')
    expect(source).toContain('在轨交中编辑工程关联')
    expect(source).not.toContain('保存手工覆盖')
    expect(source).toContain("openRecentChanges('radio')")
    expect(source).toContain("openRecentChanges('lldp')")
    expect(source).toContain("openRecentChanges('connection')")
    expect(source).toContain('getAcApRecentChanges')
    expect(source).toContain('最近变化：暂无')
    expect(source).toContain('recent_change_counts')
    expect(source).toContain('getAcApCurrentLldp')
    expect(source).toContain('table-id="ac-fit-ap-current-lldp"')
    expect(source).toContain('当前 LLDP 关系（最多 10 条）')
    expect(source).not.toContain('accept=".csv,.xlsx"')
    expect(source).toContain('选择本页')
    expect(source).toContain('反选本页')
    expect(source).toContain('useConfirm')
    expect(source).toContain('confirm({')
    expect(source).toContain('FIT-AP 资源')
    expect(source).toContain('AC 连接记录')
    expect(source).toContain('<h3>Radio</h3>')
    expect(source).toContain('利用率 (%)')
    expect(source).toContain('客户端')
    expect(source).not.toContain('未关联 AP 离线')
    expect(source).toContain('配置采集与对比')
    expect(source).not.toContain('label="FIT-AP 光衰"')
    expect(source).not.toContain('client_count')
    expect(source).toContain('window-id="fit-ap-detail"')
    expect(source).toContain('window-id="ac-detail"')
    expect(source).toContain('display(store.selected.serial_number || store.selected.ap.desktop_serial_number)')
    expect(source).toContain('一键固化新上线 AP')
    expect(source).toContain('一键开启 AP 远程登入')
    expect(source).toContain("prepareAcAction('persist_auto_ap')")
    expect(source).toContain("prepareAcAction('enable_ap_remote_login')")
    expect(source).toContain('createAcActionPlan')
    expect(source).toContain('confirmAcActionPlan')
    expect(source).toContain('executeAcActionPlan')
    expect(source).toContain('getAcActionPlan')
    expect(source).toContain('getAcActionAudit')
    expect(source).not.toContain('save force')
  })

  it('omits Radio 3 from the legacy AC view', () => {
    const legacyTemplate = source.match(/^  <section v-else class="ac-management">([\s\S]*?)^<\/template>$/m)?.[1]
    expect(legacyTemplate).toContain('<h3>Radio</h3>')
    expect(legacyTemplate).not.toContain('Radio 3')
  })

  it.each([
    ['radio', 'Radio 最近变化'],
    ['lldp', 'LLDP 最近变化'],
  ] as const)('uses count-driven %s recent changes for Recent=0/1/10', (kind, label) => {
    expect(source).toContain(`recentChangeCount('${kind}') > 0`)
    expect(source).toContain(`openRecentChanges('${kind}')`)
    expect(source).toContain(label)
    expect(source).toContain('recent_change_counts')
    expect(source).toContain('expected <=10')
  })

  it('keeps AP optical as the current site/AP ledger without a history entry', () => {
    expect(source).toContain('<h3>光衰台账</h3>')
    expect(source).not.toContain("openRecentChanges('optical')")
  })

  it('exposes only the canonical AP optical filter labels', () => {
    expect(source).toContain("normal: '正常'")
    expect(source).toContain("abnormal: '光衰大'")
    expect(source).toContain("no_data: '无数据'")
    expect(source).toContain('v-model="store.multiFilters.optical_statuses"')
    expect(source).not.toContain('v-model="store.multiFilters.stations"')
    expect(source).toContain('store.displayedApFilters')
    expect(source).not.toContain('label="一般告警" value="warning"')
    expect(source).not.toContain('label="严重告警" value="critical"')
  })

  it('removes the page-level AC task banner without leaving its legacy task-window entry', () => {
    expect(source).not.toContain('AC 任务 · 运行中')
    expect(source).not.toContain('打开任务中心')
    expect(source).not.toContain('task-summary')
    expect(source).not.toContain('function openTaskWindow')
    expect(source).not.toContain("openTaskWindow({ module: 'ac'")
    expect(source).toContain('class="ac-info-strip"')
    expect(source).toContain('class="content-card"')
  })

  it('removes the obsolete page alert and wires bounded AC additions', () => {
    expect(source).not.toContain('title="AC / FIT-AP 资源"')
    expect(source).not.toContain('“更新 FIT-AP 资源”通过后台任务连接所选 H3C AC')
    expect(source).not.toContain('readonly-alert')
    expect(source).toContain("isFeatureEnabled('capability.ac.dangerous_actions')")
    expect(source).toContain(':disabled="!store.filters.ac_id || acActionConflict"')
    expect(source).toContain('actionPlan.command_summary.join')
    expect(source).toContain('store.trackActionTask')
    expect(source).not.toContain('actionPlan.confirm_token')
  })

  it('uses current-AC OmniPeek scope and the shared task/artifact flow', () => {
    expect(source).toContain('导出 OmniPeek 名称表')
    expect(source).toContain("isFeatureEnabled('ac.omnipeek_name_table_export')")
    expect(source).toContain('<AcOmniPeekExportDialog')
    expect(source).toContain(':ap-ids="omniPeekScopeIds"')
    expect(omniPeekSource).toContain('startAcOmniPeekPreview(props.acId, props.apIds')
    expect(omniPeekSource).toContain('startAcOmniPeekExport(props.acId, props.apIds')
    expect(omniPeekSource).toContain('selected_item_keys')
    expect(omniPeekSource).toContain('force_export_keys')
    expect(omniPeekSource).toContain('downloadBackendResource')
  })

  it('offers three FIT-AP export scopes and preserves Artifact retry', () => {
    expect(source).toContain("isFeatureEnabled('capability.ac.fit_ap.resource_export')")
    expect(source).toContain('导出当前筛选结果')
    expect(source).toContain('导出已选择 AP')
    expect(source).toContain('导出当前 AC 全部 AP')
    expect(source).toContain(":disabled=\"!selectedApIds.size\"")
    expect(source).toContain('scope === \'filtered\'')
    expect(source).toContain('scope === \'selected\'')
    expect(source).toContain('submitExportAfterDestinationSelected')
    expect(source).toContain("'ac.fit_ap_resources'")
    expect(source).not.toContain('waitForResourceExport')
    expect(source).toContain('saveResourceExportArtifact')
    expect(source).toContain('导出文件仍保留在任务中心')
  })

  it('uses generated selectable options for FIT-AP resource metadata filters', () => {
    expect(source).not.toContain('store.filterOptions.stations')
    expect(source).not.toContain('store.filterOptions.sections')
    expect(source).toContain('store.filterOptions.models')
    expect(source).toContain('store.filterOptions.switches')
    expect(source).not.toContain('placeholder="全部归属站点"')
    expect(source).not.toContain('v-model="store.multiFilters.stations"')
    expect(source).not.toContain('<el-input v-model="store.filters.station"')
    expect(source).not.toContain('<el-input v-model="store.filters.section"')
    expect(source).not.toContain('<el-input v-model="store.filters.model"')
    expect(source).not.toContain('<el-input v-model="store.filters.switch"')
  })

  it('loads every station page within the backend contract and retains bounded export scopes', () => {
    expect(editorSource).toContain('listAllStations')
    expect(editorSource).toContain("filter(item => item.enabled !== false)")
    expect(source).not.toContain('page_size: 500')
    expect(source).toContain('导出当前筛选结果')
    expect(source).toContain('导出已选择 AP')
    expect(source).toContain('导出当前 AC 全部 AP')
  })

  it('adds a bounded row context menu while retaining detail and copy actions', () => {
    expect(source).toContain(':context-menu-items="fitApContextMenuItems"')
    expect(source).toContain('NcDataTableContextMenuItem')
    expect(source).toContain('查看详情')
    expect(source).toContain('打开外部终端')
    expect(source).not.toContain('store.startApOpticalRefresh')
    expect(source).toContain('复制单元格')
    expect(source).toContain('复制整行')
    expect(source).toContain("getRuntimeConfig().hostType === 'electron'")
    expect(source).toContain("isFeatureEnabled('capability.ac.external_terminal')")
    expect(source).toContain('useExternalTerminalLauncher')
    expect(source).toContain('requestFitApTerminal({ apId: row.id, acId: store.filters.ac_id })')
    expect(source).not.toContain('document.addEventListener(\'click\'')
    expect(source).not.toContain('subprocess')
    expect(source).not.toContain('confirm_token')
  })

  it('keeps AP optical observations and delegates engineering fields to rail', () => {
    expect(source).toContain("acColumn('optical_rx_power'")
    expect(source).toContain('store.selected.optical.switch_optical')
    expect(source).toContain("name: 'rail-trackside-ap-business'")
    for (const field of ['station', 'section', 'mileage', 'direction']) {
      expect(source).not.toContain(`acColumn('${field}'`)
    }
  })

  it('uses the shared table component instead of private column sizing and visibility state', () => {
    expect(source).toContain('table-id="ac-fit-ap-resources"')
    expect(source).toContain('operation="AC_MESH_LINK"')
    expect(source).toContain('table-id="ac-config-snapshots"')
    expect(source).toContain('table-id="ac-fit-ap-radios"')
    expect(source).toContain('table-id="ac-fit-ap-recent-changes"')
    expect(source).not.toContain('<el-table')
    expect(source).not.toContain('columnVisibility')
  })

  it('uses topology ordering, short interface display, and keeps LLDP station inference advisory', () => {
    expect(source).toContain("sort_by: 'topology'")
    expect(source).toContain('displayInterfaceName')
    expect(source).not.toContain('自动关联信息（只读）')
    expect(editorSource).toContain('saveAcFitApMetadata(ap.value.ac_id, ap.value.id, { ...form })')
  })

  it('stops polling when hidden and exposes no unapproved device write action', () => {
    expect(source).toContain('document.hidden')
    expect(source).toContain('store.stopPolling()')
    expect(source).toContain('onBeforeUnmount')
    expect(source).toContain('taskStore.releasePolling(pollingConsumer)')
    expect(source).not.toContain('停止任务')
    expect(source).not.toContain('cancelRefreshTask')
    expect(source).not.toContain('下发')
  })
})

vi.mock('../../api/v2CollectionHistory', () => ({
  getV2CollectionHistory: vi.fn(),
  getV2CollectionHistoryRawEvidence: vi.fn(),
  getV2CollectionTaskStatus: vi.fn(),
}))

it('keeps verified AC batch output readable when the optional command returns empty text', async () => {
  const siteId = '3'
  const launchId = 'a'.repeat(32)
  const receipt = 'c'.repeat(64)
  const taskId = '51'
  const sessionId = '61'
  const optionalCommand = 'display wlan ap unauthenticated'
  const item = {
    ac_id: '1', address_id: '11', role: 'BACKUP', address: '192.0.2.9', name: 'Fixture AC', state: 'observed',
    reason: null, task_id: taskId, session_id: sessionId, fact_count: 1, raw_receipt_sha256: receipt,
  } as const
  vi.mocked(getV2CollectionTaskStatus).mockResolvedValue({
    site_id: siteId, launch_id: launchId, task_id: taskId, session_id: sessionId, operation: 'AC_FIT_AP_RESOURCES',
    state: 'COMPLETED', outcome: 'OBSERVED', fact_count: 1, completed_at_ns: '55',
  })
  vi.mocked(getV2CollectionHistory).mockResolvedValue({
    site_id: siteId, launch_id: launchId, operation: 'AC_FIT_AP_RESOURCES',
    device_id: item.ac_id, address_id: item.address_id, evidence: 'COMMITTED_RAW_AND_CURRENT_INDEX',
    items: [{
      site_id: siteId, task_id: taskId, session_id: sessionId, operation: 'AC_FIT_AP_RESOURCES',
      source_id: '2', generation_id: '3', device_id: item.ac_id, address_id: item.address_id, role: item.role,
      observed_at_ns: '55', outcome: 'OBSERVED', fact_count: item.fact_count, raw_receipt_sha256: receipt,
      raw_file_id: 'd'.repeat(32), receipt_file_id: 'e'.repeat(32), raw_locator: `ac_fit_ap_resources/session-${sessionId}/1.raw`,
    }],
  })
  vi.mocked(getV2CollectionHistoryRawEvidence).mockResolvedValue(new TextEncoder().encode(JSON.stringify({
    'display wlan ap all': 'FIT-AP inventory',
    'display wlan ap all address': 'FIT-AP addresses',
    'display wlan ap all radio': 'FIT-AP radios',
    [optionalCommand]: '',
  })))
  const wrapper = mount(AcResourceBatchEvidence, {
    props: { siteId, launchId, batchId: 'b'.repeat(32), stateLabel: '已确认', item },
  })
  try {
    await flushPromises()
    expect(getV2CollectionHistoryRawEvidence).toHaveBeenCalledWith({ siteId, launchId }, taskId, receipt, expect.any(AbortSignal))
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    const command = wrapper.get('[data-testid="native-ac-batch-evidence-command"]')
    const output = '[data-testid="native-ac-batch-evidence-output"]'
    expect(wrapper.get(output).text()).toBe('FIT-AP inventory')
    await command.setValue(optionalCommand)
    expect(wrapper.find(output).exists()).toBe(false)
    expect(wrapper.text()).toContain('此命令的原始回显为空。')
    await command.setValue('display wlan ap all radio')
    expect(wrapper.get(output).text()).toBe('FIT-AP radios')
  } finally {
    wrapper.unmount()
  }
})
