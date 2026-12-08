import { describe, expect, it } from 'vitest'

import source from './AcManagementView.vue?raw'
import omniPeekSource from './AcOmniPeekExportDialog.vue?raw'

describe('AC Management resource view', () => {
  it('keeps AP collection behind AC actions and removes the independent AP workspace', () => {
    expect(source).toContain('store.startFitApRefresh')
    expect(source).toContain('store.startOpticalRefresh')
    expect(source).toContain('store.startAcInfoRefresh')
    expect(source).toContain('store.loadDiff')
    expect(source).not.toContain('ac-fit-ap-resources')
    expect(source).not.toContain('FIT-AP 详情')
    expect(source).not.toContain('openDetailById')
  })
  it('uses the full routed workspace width instead of centering a fixed-width shell', () => {
    expect(source).toContain('.ac-management { width: 100%; max-width: none; margin: 0; }')
    expect(source).not.toContain('max-width: 1780px')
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
    expect(source).toContain(':ap-ids="[]"')
    expect(omniPeekSource).toContain('startAcOmniPeekPreview(props.acId, props.apIds')
    expect(omniPeekSource).toContain('startAcOmniPeekExport(props.acId, props.apIds')
    expect(omniPeekSource).toContain('selected_item_keys')
    expect(omniPeekSource).toContain('force_export_keys')
    expect(omniPeekSource).toContain('downloadBackendResource')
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
